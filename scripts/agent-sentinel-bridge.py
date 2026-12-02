#!/usr/bin/env python3
# ==============================================================================
# Agent Sentinel Linux 通用 Agent 状态桥接器 (具备大文本保护与完善生命周期联动)
# ==============================================================================
import argparse
import asyncio
import json
import os
import socket
import subprocess
import sys
import time
import re

from pathlib import Path

_SCRIPT_ROOT = Path(__file__).resolve().parent.parent
DAEMON_DIRS = [
    str(_SCRIPT_ROOT / "daemon"),
    os.path.expanduser("~/.local/share/agent-sentinel/daemon"),
]
for p in DAEMON_DIRS:
    if os.path.isdir(p) and p not in sys.path:
        sys.path.insert(0, p)
        break

try:
    from agent_sentinel.client import rpc_call
    from agent_sentinel.protocol import default_socket_path, now_iso
except ImportError:
    def default_socket_path():
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
        if runtime_dir:
            return os.path.join(runtime_dir, "agent-sentineld.sock")
        return f"/tmp/agent-sentinel-{os.getuid()}/agent-sentineld.sock"

    def now_iso():
        from datetime import datetime, timezone
        return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")

    async def rpc_call(socket_path, method, params, request_id="req-1"):
        reader, writer = await asyncio.open_unix_connection(socket_path)
        try:
            line = json.dumps({"id": request_id, "method": method, "params": params}) + "\n"
            writer.write(line.encode("utf-8"))
            await writer.drain()
            resp = await reader.readline()
            return json.loads(resp.decode("utf-8")) if resp else {}
        finally:
            writer.close()
            await writer.wait_closed()


def is_agent_enabled_in_config(agent: str) -> bool:
    """读取配置 ~/.config/agent-sentinel/config.json 检查该 Agent 是否允许通知"""
    cfg_dir = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    cfg_path = os.path.join(cfg_dir, "agent-sentinel", "config.json")
    if not os.path.isfile(cfg_path):
        return True
    try:
        with open(cfg_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        agents = data.get("agents")
        if not isinstance(agents, dict):
            return True
        key = (agent or "").strip().lower()
        if key in ("agy", "antigravity"):
            return bool(agents.get("agy", {}).get("enabled", True))
        if key in ("claude", "claude-code", "claudecode"):
            return bool(agents.get("claude", {}).get("enabled", True))
        if key in ("codex", "openai"):
            return bool(agents.get("codex", {}).get("enabled", True))
        if key == "pi":
            return bool(agents.get("pi", {}).get("enabled", True))
        if key == "opencode":
            return bool(agents.get("opencode", {}).get("enabled", True))
        return bool(agents.get("other_cli", True))
    except Exception:
        return True


def check_daemon_health(timeout: float = 0.15) -> bool:
    """存活探针：检测 agent-sentineld.sock 连通性并确认 ping 响应"""
    sock_path = default_socket_path()
    if not os.path.exists(sock_path):
        return False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(timeout)
            s.connect(sock_path)
            s.sendall(b'{"id":"check","method":"ping","params":{}}\n')
            resp = s.recv(512)
            return b'"ok":true' in resp or b'"ok": true' in resp
    except Exception:
        return False


def trigger_fallback_notify(agent: str, prompt: str, result: str, status: str, stdin_raw: str = ""):
    """守护进程离线时，自动降级唤起 kitty-notify.py 触发桌面弹窗"""
    kitty_notify = os.path.expanduser("~/.local/bin/kitty-notify.py")
    if not os.path.exists(kitty_notify):
        return
    try:
        cmd = [sys.executable, kitty_notify, "--agent", agent]
        p = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if stdin_raw.strip():
            p.stdin.write(stdin_raw.encode("utf-8"))
        else:
            payload = json.dumps({
                "agent": agent,
                "prompt": prompt,
                "summary": result,
                "terminationReason": "ERROR" if status == "error" else "COMPLETED",
            })
            p.stdin.write(payload.encode("utf-8"))
        p.stdin.close()
    except Exception:
        pass


def get_ancestor_info():
    """沿 /proc 父进程链收集祖先 PID 与进程名"""
    pids = []
    comms = []
    curr = os.getpid()
    visited = set()
    while curr > 1 and curr not in visited:
        visited.add(curr)
        pids.append(curr)
        try:
            with open(f"/proc/{curr}/comm", "r", encoding="utf-8", errors="ignore") as f:
                comms.append(f.read().strip().lower())
            with open(f"/proc/{curr}/stat", "r", encoding="utf-8", errors="ignore") as f:
                stat = f.read()
            rparen = stat.rfind(")")
            if rparen == -1:
                break
            fields = stat[rparen + 2:].split()
            curr = int(fields[1])
        except Exception:
            break
    return pids, comms


def resolve_host_window():
    """
    匹配当前进程所属的 Niri 宿主窗口（Kitty、pi-agent-desktop、Code 等）
    返回: (host_pid: int, app_id: str)
    """
    pids, comms = get_ancestor_info()
    try:
        out = subprocess.check_output(["niri", "msg", "-j", "windows"], timeout=0.8)
        windows = json.loads(out)
        if isinstance(windows, list):
            pid_set = set(pids)
            for w in windows:
                if w.get("pid") in pid_set:
                    return int(w["pid"]), str(w.get("app_id") or "terminal")

            for w in windows:
                app_id = str(w.get("app_id") or "").lower()
                for comm in comms:
                    if app_id and (app_id in comm or comm in app_id):
                        return int(w.get("pid") or os.getppid()), app_id
    except Exception:
        pass

    kitty_pid = os.environ.get("KITTY_PID")
    if kitty_pid:
        try:
            return int(kitty_pid), "kitty"
        except ValueError:
            pass

    return (pids[1] if len(pids) > 1 else os.getppid()), "terminal"


def resolve_antigravity_workspace(host_pid: int) -> str:
    """从宿主进程回溯提取 Antigravity IDE 打开的项目工程路径"""
    candidate_pids = []
    if host_pid and host_pid > 1:
        candidate_pids.append(host_pid)

    pids, _ = get_ancestor_info()
    for p in pids:
        if p not in candidate_pids:
            candidate_pids.append(p)

    try:
        out = subprocess.check_output(["niri", "msg", "-j", "windows"], timeout=0.8)
        windows = json.loads(out)
        if isinstance(windows, list):
            for w in windows:
                if str(w.get("app_id") or "").lower() == "antigravity" and w.get("pid"):
                    apid = int(w["pid"])
                    if apid not in candidate_pids:
                        candidate_pids.append(apid)
    except Exception:
        pass

    home_dir = os.path.expanduser("~")
    for pid in candidate_pids:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                raw = f.read()
            args = [a.decode("utf-8", errors="ignore").strip() for a in raw.split(b"\0") if a]
            for arg in args:
                if arg.startswith("/") and os.path.isdir(arg) and arg != "/" and arg != home_dir and arg != "/home":
                    return os.path.realpath(arg)
        except Exception:
            pass

    for pid in candidate_pids:
        try:
            proc_cwd = os.path.realpath(f"/proc/{pid}/cwd")
            if proc_cwd and os.path.isdir(proc_cwd) and proc_cwd != "/" and proc_cwd != home_dir and proc_cwd != "/home":
                return proc_cwd
        except Exception:
            pass

    return ""


def is_generic_session_title(text: str) -> bool:
    """检查是否属于系统泛化标题（如 AGY 会话、Pi 会话等）"""
    if not text or not text.strip():
        return True
    t = text.strip()
    return bool(re.match(r"^(agy|pi|agent-sentinel|claude|codex|gemini)?\s*会话$", t, re.I)) or t.lower() == "agent-sentinel"


def lookup_agy_summary(cid: str) -> tuple[str, str]:
    """从 Antigravity conversation_summaries.db 只读查询会话窗口标题与工程路径"""
    if not cid:
        return "", ""
    db_path = os.path.expanduser("~/.gemini/antigravity/conversation_summaries.db")
    if not os.path.isfile(db_path):
        return "", ""
    try:
        import sqlite3
        from urllib.parse import unquote, urlparse

        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=0.2)
        try:
            row = conn.execute(
                "SELECT title, workspace_uris FROM conversation_summaries WHERE conversation_id = ?",
                (cid,),
            ).fetchone()
        finally:
            conn.close()
        if not row:
            return "", ""
        raw_title = (row[0] or "").strip()
        if raw_title == "Starting A Conversation":
            raw_title = ""
        project_root = ""
        raw_uris = (row[1] or "").strip()
        if raw_uris:
            try:
                uris = json.loads(raw_uris)
                if isinstance(uris, list):
                    for u in uris:
                        if isinstance(u, str) and u.startswith("file://"):
                            cand = unquote(urlparse(u).path)
                            if cand and os.path.isdir(cand):
                                project_root = cand
                                break
            except Exception:
                pass
        return raw_title, project_root
    except Exception:
        return "", ""


def extract_prompt_and_title(args_prompt: str, stdin_data: dict, cid: str = "") -> tuple[str, str]:
    """提取用户最新输入 prompt 以及会话窗口标题 title"""
    conv_title = ""
    raw_conv_title = stdin_data.get("conversationTitle") or stdin_data.get("title")
    if isinstance(raw_conv_title, str) and raw_conv_title.strip() and not is_generic_session_title(raw_conv_title):
        conv_title = raw_conv_title.strip().replace("\n", " ")[:60]
    if not conv_title and cid:
        db_title, _ = lookup_agy_summary(cid)
        if db_title:
            conv_title = db_title[:60]

    if args_prompt and args_prompt.strip():
        p = args_prompt.strip().replace("\n", " ")
        return p, (conv_title or p[:60])

    candidates = [
        stdin_data.get("lastUserInput"),
        stdin_data.get("prompt"),
        stdin_data.get("userMessage"),
        stdin_data.get("instruction"),
    ]
    for c in candidates:
        if isinstance(c, str) and c.strip():
            clean = c.strip().replace("\n", " ")
            if not is_generic_session_title(clean):
                return clean, (conv_title or clean[:60])

    tpath = stdin_data.get("transcriptPath") or stdin_data.get("transcript_path")
    if not tpath and cid:
        cand_tpath = os.path.expanduser(f"~/.gemini/antigravity/brain/{cid}/.system_generated/logs/transcript.jsonl")
        if os.path.exists(cand_tpath):
            tpath = cand_tpath

    if tpath and isinstance(tpath, str) and os.path.exists(tpath):
        try:
            with open(tpath, "r", encoding="utf-8", errors="ignore") as f:
                f.seek(0, os.SEEK_END)
                size = f.tell()
                f.seek(max(0, size - 300000))
                lines = f.readlines()
            for line in reversed(lines):
                line = line.strip()
                if not line or '"USER_INPUT"' not in line:
                    continue
                try:
                    obj = json.loads(line)
                    if obj.get("type") == "USER_INPUT":
                        content = obj.get("content", "")
                        if "<USER_REQUEST>" in content:
                            content = content.split("<USER_REQUEST>", 1)[1]
                            if "</USER_REQUEST>" in content:
                                content = content.split("</USER_REQUEST>", 1)[0]
                        clean = content.strip().replace("\n", " ")
                        if clean and not is_generic_session_title(clean):
                            return clean, (conv_title or clean[:60])
                except Exception:
                    pass
        except Exception:
            pass

    fallback = "等待下一步指令"
    return fallback, (conv_title or fallback)


def resolve_project_cwd(args_cwd: str, stdin_data: dict, host_pid: int) -> str:
    """提取项目工程路径"""
    if args_cwd and args_cwd.strip():
        return args_cwd.strip()

    if stdin_data.get("cwd") and os.path.isdir(str(stdin_data["cwd"])):
        return str(stdin_data["cwd"])

    ws_paths = stdin_data.get("workspacePaths") or stdin_data.get("workspace_paths")
    if isinstance(ws_paths, list):
        for p in ws_paths:
            if isinstance(p, str) and os.path.isdir(p) and p != "/" and p != os.path.expanduser("~") and p != "/home":
                return p

    tpath = stdin_data.get("transcriptPath") or stdin_data.get("transcript_path")
    if tpath and isinstance(tpath, str) and os.path.exists(tpath):
        try:
            with open(tpath, "r", encoding="utf-8", errors="ignore") as f:
                first_line = f.readline()
            obj = json.loads(first_line)
            cnt = obj.get("content", "")
            cands = []
            for m in re.finditer(r"/home/[^\s\"\'<>]+", cnt):
                cand = m.group(0).rstrip("/.,:;`'\"")
                if os.path.isdir(cand) and cand != os.path.expanduser("~") and not cand.startswith(os.path.expanduser("~/.gemini")):
                    while cand.endswith(("/linux-skeleton", "/scripts", "/.git", "/components", "/lib")):
                        cand = os.path.dirname(cand)
                    if cand not in cands:
                        cands.append(cand)
            if cands:
                cands.sort(key=lambda x: (1 if "/projects/" in x else 0, len(x)), reverse=True)
                return cands[0]
        except Exception:
            pass

    proc_ws = resolve_antigravity_workspace(host_pid)
    if proc_ws:
        return proc_ws

    cwd = os.getcwd()
    if cwd != os.path.expanduser("~") and cwd != "/" and cwd != "/home":
        return cwd

    return ""


async def push_to_daemon(
    agent: str,
    session_id: str,
    status: str,
    cwd: str,
    prompt: str,
    result: str,
    task_id: str = "",
    conv_title: str = "",
) -> bool:
    sock_path = default_socket_path()
    if not os.path.exists(sock_path):
        return False

    host_pid, app_id = resolve_host_window()
    pane_id = os.environ.get("KITTY_WINDOW_ID") or os.environ.get("WEZTERM_PANE")
    ts = now_iso()
    ms_now = int(time.time() * 1000)

    # 安全截断保护：防止巨大文本导致 socket 膨胀与 QML 渲染阻塞
    safe_prompt = prompt.strip().replace("\n", " ")
    if len(safe_prompt) > 200:
        safe_prompt = safe_prompt[:200] + "..."

    # 严禁出现 "AGY 会话"，若为空则回退到 "等待下一步指令"
    title = (conv_title or "").strip().replace("\n", " ")[:60]
    if not title or is_generic_session_title(title):
        title = safe_prompt[:60] if (safe_prompt and not is_generic_session_title(safe_prompt)) else "等待下一步指令"

    safe_result = (result or "任务已就绪").strip().replace("\n", " ")
    if len(safe_result) > 400:
        safe_result = safe_result[:400] + "..."

    try:
        # 1. 如果是 ended 状态，直接触发会话结束
        if status == "ended":
            res = await rpc_call(sock_path, "ingest_event", {
                "event_id": f"evt-end-{session_id}-{ms_now}",
                "session_id": session_id,
                "kind": "session.ended",
                "payload": {"reason": "manual_or_process_exit"},
                "ts": ts,
            })
            return bool(res.get("ok"))

        # 1.5 如果是 cancelled / paused 状态，取消当前运行中的任务以退出进行中
        if status == "cancelled":
            cur_task_id = task_id
            if not cur_task_id:
                try:
                    sess_info = await rpc_call(sock_path, "get_session", {"session_id": session_id})
                    if sess_info.get("ok"):
                        sess_obj = sess_info["result"]["session"]
                        cur_task_id = sess_obj.get("current_task_id")
                        if not cur_task_id:
                            for t in sess_info["result"].get("tasks", []):
                                if t.get("status") == "running":
                                    cur_task_id = t.get("task_id")
                                    break
                except Exception:
                    pass
            if cur_task_id:
                res = await rpc_call(sock_path, "cancel_task", {"task_id": cur_task_id})
                return bool(res.get("ok"))
            return True

        # 2. 如果是 running 状态，上报 session.started 与 task.started
        if status == "running":
            cur_task_id = task_id
            is_already_running = False
            try:
                sess_info = await rpc_call(sock_path, "get_session", {"session_id": session_id})
                if sess_info.get("ok"):
                    sess = sess_info["result"]["session"]
                    if sess.get("status") == "running":
                        is_already_running = True
                        if not cur_task_id and sess.get("current_task_id"):
                            cur_task_id = sess.get("current_task_id")
            except Exception:
                pass

            if not is_already_running:
                await rpc_call(sock_path, "ingest_event", {
                    "event_id": f"evt-session-{session_id}-{ms_now}",
                    "session_id": session_id,
                    "kind": "session.started",
                    "payload": {
                        "title": title,
                        "project_root": cwd,
                        "provider": agent.lower(),
                        "terminal_app": app_id,
                        "terminal_pid": host_pid,
                        "terminal_pane": pane_id,
                        "cli_pid": host_pid,
                    },
                    "ts": ts,
                })
                active_task_id = cur_task_id or task_id or f"task-{session_id}-{ms_now}"
                await rpc_call(sock_path, "ingest_event", {
                    "event_id": f"evt-task-start-{active_task_id}-{ms_now}",
                    "session_id": session_id,
                    "task_id": active_task_id,
                    "kind": "task.started",
                    "payload": {
                        "task_id": active_task_id,
                        "prompt": safe_prompt,
                    },
                    "ts": ts,
                })
                if safe_prompt:
                    await rpc_call(sock_path, "ingest_event", {
                        "event_id": f"evt-prompt-{active_task_id}-{ms_now}",
                        "session_id": session_id,
                        "task_id": active_task_id,
                        "kind": "prompt.submitted",
                        "payload": {"prompt": safe_prompt},
                        "ts": ts,
                    })
            else:
                active_task_id = cur_task_id or f"task-{session_id}-{ms_now}"
                if safe_prompt:
                    await rpc_call(sock_path, "ingest_event", {
                        "event_id": f"evt-prompt-{session_id}-{ms_now}",
                        "session_id": session_id,
                        "task_id": active_task_id,
                        "kind": "prompt.submitted",
                        "payload": {"prompt": safe_prompt},
                        "ts": ts,
                    })

            res = await rpc_call(sock_path, "ingest_event", {
                "event_id": f"evt-task-prog-{active_task_id}-{ms_now}",
                "session_id": session_id,
                "task_id": active_task_id,
                "kind": "task.progress",
                "payload": {
                    "task_id": active_task_id,
                    "headline": safe_result or "思考与生成中...",
                },
                "ts": ts,
            })
            return bool(res.get("ok"))

        # 2.5 如果是 waiting_approval 状态，上报 session.started, task.started 与 interaction.approval.requested
        if status == "waiting_approval":
            await rpc_call(sock_path, "ingest_event", {
                "event_id": f"evt-session-{session_id}-{ms_now}",
                "session_id": session_id,
                "kind": "session.started",
                "payload": {
                    "title": title,
                    "project_root": cwd,
                    "provider": agent.lower(),
                    "terminal_app": app_id,
                    "terminal_pid": host_pid,
                    "terminal_pane": pane_id,
                    "cli_pid": host_pid,
                },
                "ts": ts,
            })
            active_task_id = task_id or f"task-{session_id}-{ms_now}"
            await rpc_call(sock_path, "ingest_event", {
                "event_id": f"evt-task-start-{active_task_id}-{ms_now}",
                "session_id": session_id,
                "task_id": active_task_id,
                "kind": "task.started",
                "payload": {
                    "task_id": active_task_id,
                    "prompt": safe_prompt,
                },
                "ts": ts,
            })
            itr_id = f"itr-{session_id}-{ms_now}"
            res = await rpc_call(sock_path, "ingest_event", {
                "event_id": f"evt-approval-{itr_id}-{ms_now}",
                "session_id": session_id,
                "task_id": active_task_id,
                "kind": "interaction.approval.requested",
                "payload": {
                    "interaction_id": itr_id,
                    "task_id": active_task_id,
                    "prompt_text": safe_prompt,
                },
                "ts": ts,
            })
            return bool(res.get("ok"))

        # 3. 如果是 completed 或 error 状态
        cur_task_id = task_id
        if not cur_task_id:
            try:
                sess_info = await rpc_call(sock_path, "get_session", {"session_id": session_id})
                if sess_info.get("ok"):
                    sess_obj = sess_info["result"]["session"]
                    cur_task_id = sess_obj.get("current_task_id")
                    if not cur_task_id:
                        for t in sess_info["result"].get("tasks", []):
                            if t.get("status") == "running":
                                cur_task_id = t.get("task_id")
                                break
                    if not cur_task_id and sess_obj.get("status") == "completed":
                        return True
            except Exception:
                pass

        if not cur_task_id:
            await rpc_call(sock_path, "ingest_event", {
                "event_id": f"evt-session-{session_id}-{ms_now}",
                "session_id": session_id,
                "kind": "session.started",
                "payload": {
                    "title": title,
                    "project_root": cwd,
                    "provider": agent.lower(),
                    "terminal_app": app_id,
                    "terminal_pid": host_pid,
                    "terminal_pane": pane_id,
                    "cli_pid": host_pid,
                },
                "ts": ts,
            })
            cur_task_id = f"task-{session_id}-{ms_now}"
            await rpc_call(sock_path, "ingest_event", {
                "event_id": f"evt-task-start-{cur_task_id}-{ms_now}",
                "session_id": session_id,
                "task_id": cur_task_id,
                "kind": "task.started",
                "payload": {
                    "task_id": cur_task_id,
                    "prompt": safe_prompt or title,
                },
                "ts": ts,
            })

        if status == "error":
            res = await rpc_call(sock_path, "ingest_event", {
                "event_id": f"evt-task-fail-{cur_task_id}-{ms_now}",
                "session_id": session_id,
                "task_id": cur_task_id,
                "kind": "task.failed",
                "payload": {
                    "task_id": cur_task_id,
                    "error_code": "ERROR",
                    "error_message": safe_result,
                },
                "ts": ts,
            })
            return bool(res.get("ok"))
        else:
            res = await rpc_call(sock_path, "ingest_event", {
                "event_id": f"evt-task-done-{cur_task_id}-{ms_now}",
                "session_id": session_id,
                "task_id": cur_task_id,
                "kind": "task.completed",
                "payload": {
                    "task_id": cur_task_id,
                    "summary": safe_result,
                },
                "ts": ts,
            })
            return bool(res.get("ok"))
    except Exception:
        return False


async def rpc_clear_sessions(scope: str = "", session_id: str = ""):
    sock_path = default_socket_path()
    if not os.path.exists(sock_path):
        print(f"Socket not found: {sock_path}")
        return
    params = {}
    if scope:
        params["scope"] = scope
    if session_id:
        params["session_id"] = session_id
    res = await rpc_call(sock_path, "clear_sessions", params)
    if res.get("ok"):
        cleared = res["result"].get("cleared_sessions", [])
        print(f"Cleared {len(cleared)} session(s): {cleared}")
    else:
        print("Clear failed:", res.get("error"))


async def rpc_prune_sessions():
    sock_path = default_socket_path()
    if not os.path.exists(sock_path):
        print(f"Socket not found: {sock_path}")
        return
    res = await rpc_call(sock_path, "prune_sessions", {})
    if res.get("ok"):
        cleared = res["result"].get("cleared_sessions", [])
        print(f"Pruned {len(cleared)} stale session(s): {cleared}")
    else:
        print("Prune failed:", res.get("error"))


async def rpc_list_sessions():
    sock_path = default_socket_path()
    if not os.path.exists(sock_path):
        print(f"Socket not found: {sock_path}")
        return
    res = await rpc_call(sock_path, "list_sessions", {})
    if res.get("ok"):
        sessions = [s for s in res["result"].get("sessions", []) if not s.get("ended_at")]
        print(f"Active sessions: {len(sessions)}")
        for s in sessions:
            print(f" - [{s['provider']}] ID: {s['session_id']}, Status: {s['status']}, Title: {s.get('title')}, PID: {s.get('terminal_pid')}")
    else:
        print("List failed:", res.get("error"))


def main():
    parser = argparse.ArgumentParser(description="Agent Sentinel Bridge")
    parser.add_argument("--agent", default="pi")
    parser.add_argument("--session-id", default="")
    parser.add_argument("--task-id", default="")
    parser.add_argument("--status", choices=["running", "completed", "error", "ended", "cancelled", "waiting_approval"], default="completed")
    parser.add_argument("--cwd", default="")
    parser.add_argument("--prompt", default="")
    parser.add_argument("--result", default="")

    parser.add_argument("--check", action="store_true", help="Check daemon socket health")
    parser.add_argument("--fallback-notify", action="store_true", help="Fallback to desktop notify when daemon is offline")
    parser.add_argument("--clear", action="store_true", help="Clear completed sessions")
    parser.add_argument("--clear-all", action="store_true", help="Clear all sessions")
    parser.add_argument("--prune", action="store_true", help="Prune stale or dead-window sessions")
    parser.add_argument("--list", action="store_true", help="List active sessions")
    parser.add_argument("--end", action="store_true", help="End session specified by --session-id")

    args = parser.parse_args()

    # 1. 存活探针模式
    if args.check:
        healthy = check_daemon_health()
        sys.exit(0 if healthy else 1)

    if args.clear:
        asyncio.run(rpc_clear_sessions(scope="completed"))
        return
    if args.clear_all:
        asyncio.run(rpc_clear_sessions(scope="all"))
        return
    if args.prune:
        asyncio.run(rpc_prune_sessions())
        return
    if args.list:
        asyncio.run(rpc_list_sessions())
        return
    if args.end:
        if not args.session_id:
            print("Error: --end requires --session-id")
            sys.exit(1)
        asyncio.run(rpc_clear_sessions(session_id=args.session_id))
        return

    stdin_raw = ""
    stdin_data = {}
    if not sys.stdin.isatty():
        try:
            stdin_raw = sys.stdin.read(524288)
            if stdin_raw.strip():
                stdin_data = json.loads(stdin_raw)
        except Exception:
            pass

    cid = stdin_data.get("conversationId") or stdin_data.get("conversation_id")
    if not cid:
        tpath = stdin_data.get("transcriptPath") or stdin_data.get("transcript_path")
        if tpath and isinstance(tpath, str):
            import re
            m = re.search(r"brain/([a-f0-9\-]+)/", tpath)
            if m:
                cid = m.group(1)

    host_pid, app_id = resolve_host_window()

    prompt, title = extract_prompt_and_title(args.prompt, stdin_data, cid=str(cid or ""))
    result = args.result or stdin_data.get("response") or stdin_data.get("summary") or stdin_data.get("lastAssistantMessage") or ""
    cwd = resolve_project_cwd(args.cwd, stdin_data, host_pid)
    if not cwd and cid:
        _, db_ws = lookup_agy_summary(str(cid))
        if db_ws:
            cwd = db_ws
    status = args.status
    if "terminationReason" in stdin_data:
        reason = str(stdin_data.get("terminationReason") or "").upper()
        if "ERROR" in reason or "FAIL" in reason:
            status = "error"
        elif any(k in reason for k in ("CANCEL", "ABORT", "INTERRUPT", "PAUSE", "STOP")):
            status = "cancelled"
        else:
            status = "completed"

    if args.session_id:
        session_id = args.session_id
    elif args.agent in ("agy", "antigravity") and cid:
        session_id = f"agy-{cid}"
    elif stdin_data.get("sessionId") or stdin_data.get("session_id"):
        session_id = stdin_data.get("sessionId") or stdin_data.get("session_id")
    elif cid:
        session_id = f"{args.agent}-{cid}"
    else:
        session_id = f"{args.agent}-{host_pid}"

    task_id = args.task_id or stdin_data.get("taskId") or stdin_data.get("task_id") or ""

    if status == "running" and not result:
        result = "思考与生成中..."

    if not is_agent_enabled_in_config(args.agent):
        if stdin_data:
            if "toolCall" in stdin_data or "decision" in stdin_data or "terminationReason" in stdin_data:
                print(json.dumps({"decision": "allow"}))
            else:
                print(json.dumps({}))
        sys.exit(0)

    success = asyncio.run(push_to_daemon(
        agent=args.agent,
        session_id=str(session_id),
        status=status,
        cwd=str(cwd),
        prompt=str(prompt),
        result=str(result),
        task_id=str(task_id),
        conv_title=str(title),
    ))

    # 边界保护 1: 若由 stdin 传入 (如 AGY Hook)，严格按 proto 规范输出 stdout
    if stdin_data:
        if not success:
            trigger_fallback_notify(args.agent, prompt, result, status, stdin_raw)
        if "toolCall" in stdin_data or "decision" in stdin_data or "terminationReason" in stdin_data:
            print(json.dumps({"decision": "allow"}))
        else:
            print(json.dumps({}))
        sys.exit(0)

    # 命令行直接调用场景
    if not success:
        if args.fallback_notify:
            trigger_fallback_notify(args.agent, prompt, result, status, stdin_raw)
            sys.exit(0)
        sys.exit(1)

    sys.exit(0)


if __name__ == "__main__":
    main()
