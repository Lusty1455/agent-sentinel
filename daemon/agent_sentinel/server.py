from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import socket
import sqlite3
import stat
import struct
import subprocess
import sys
import time
import re
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from .activation import SessionActivator
from .claude_adapter import ClaudeSessionAdapter
from .codex_adapter import CodexSessionAdapter
from .github_actions import GitHubActionsAdapter, parse_github_actions_config
from .protocol import EventEnvelope, build_snapshot, default_socket_path, from_json_line, now_iso, to_json_line
from .store import ContractError, InMemoryDaemonStore


MAX_REQUEST_BYTES = 65_536
DEFAULT_COMPLETED_TTL = int(os.environ.get("AGENT_SENTINEL_SESSION_TTL", "600"))
MONITOR_INTERVAL = float(os.environ.get("AGENT_SENTINEL_MONITOR_INTERVAL", "5.0"))
AGY_IDLE_TIMEOUT = float(os.environ.get("AGENT_SENTINEL_AGY_IDLE_TIMEOUT", "45"))


class Phase0Daemon:
    def __init__(self, socket_path: str) -> None:
        self.socket_path = socket_path
        self.store = InMemoryDaemonStore()
        self.activator = SessionActivator()
        self.subscribers: set[asyncio.StreamWriter] = set()
        self.server: asyncio.AbstractServer | None = None
        self._monitor_task: asyncio.Task[None] | None = None
        self._watcher_task: asyncio.Task[None] | None = None
        self._agents_watcher_task: asyncio.Task[None] | None = None
        self._gha_adapter = GitHubActionsAdapter()
        self._gha_watcher_task: asyncio.Task[None] | None = None
        self._v3_cfg_cache: tuple[float, int, dict[str, Any]] | None = None

    async def start(self) -> None:
        socket_file = Path(self.socket_path)
        socket_file.parent.mkdir(parents=True, exist_ok=True)
        os.chmod(socket_file.parent, 0o700)
        if socket_file.exists() or socket_file.is_symlink():
            self._safe_remove_socket_path(socket_file)
        self.server = await asyncio.start_unix_server(self._handle_client, path=self.socket_path)
        os.chmod(self.socket_path, 0o600)
        self._monitor_task = asyncio.create_task(self._lifecycle_monitor_loop())
        self._watcher_task = asyncio.create_task(self._antigravity_watcher_loop())
        self._agents_watcher_task = asyncio.create_task(self._other_agents_watcher_loop())
        self._gha_watcher_task = asyncio.create_task(self._github_actions_watcher_loop())

    async def serve_forever(self) -> None:
        if self.server is None:
            raise RuntimeError("server not started")
        async with self.server:
            await self.server.serve_forever()

    async def shutdown(self) -> None:
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._monitor_task
            self._monitor_task = None
        if self._watcher_task is not None:
            self._watcher_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._watcher_task
            self._watcher_task = None
        if self._agents_watcher_task is not None:
            self._agents_watcher_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._agents_watcher_task
            self._agents_watcher_task = None
        if self._gha_watcher_task is not None:
            self._gha_watcher_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._gha_watcher_task
            self._gha_watcher_task = None
        for writer in list(self.subscribers):
            writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await writer.wait_closed()
        if self.server is not None:
            self.server.close()
            await self.server.wait_closed()
        socket_file = Path(self.socket_path)
        if socket_file.exists():
            self._safe_remove_socket_path(socket_file)

    def _find_antigravity_pid(self) -> int | None:
        try:
            for w in self.activator._niri_windows():
                if str(w.get("app_id") or "").lower() == "antigravity" and w.get("pid"):
                    return int(w["pid"])
        except Exception:
            pass
        return None

    @staticmethod
    def _lookup_agy_summary(cid: str) -> tuple[str, str]:
        """从 Antigravity conversation_summaries.db 只读查询会话窗口标题与工程路径"""
        db_path = Path(os.path.expanduser("~/.gemini/antigravity/conversation_summaries.db"))
        if not cid or not db_path.is_file():
            return "", ""
        try:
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

    def _load_v3_agents_config(self) -> dict[str, Any]:
        cfg_dir = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        cfg_path = Path(cfg_dir) / "agent-sentinel" / "config.json"
        if not cfg_path.is_file():
            return {}
        try:
            st = cfg_path.stat()
            if (
                self._v3_cfg_cache is not None
                and self._v3_cfg_cache[0] == st.st_mtime
                and self._v3_cfg_cache[1] == st.st_size
            ):
                return self._v3_cfg_cache[2]
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            agents = data.get("agents") if isinstance(data, dict) else {}
            if not isinstance(agents, dict):
                agents = {}
            self._v3_cfg_cache = (st.st_mtime, st.st_size, agents)
            return agents
        except Exception:
            return {}

    def _find_desktop_window(self, provider: str) -> tuple[str | None, int | None]:
        """优先匹配桌面端窗口的 (app_id, pid)"""
        patterns = {
            "agy": ("antigravity",),
            "claude": ("claude-desktop", "claude", "orca"),
            "codex": ("codex-desktop", "codex", "orca"),
        }.get(provider, (provider,))
        try:
            windows = self.activator._niri_windows()
            for pat in patterns:
                for w in windows:
                    app_id = str(w.get("app_id") or "").lower()
                    title = str(w.get("title") or "").lower()
                    if pat in app_id or (pat in title and "firefox" not in app_id and "chrome" not in app_id):
                        pid = w.get("pid")
                        return (str(w.get("app_id") or pat), int(pid) if isinstance(pid, int) else None)
        except Exception:
            pass
        return None, None

    @staticmethod
    def _scan_recent_jsonl(root_paths: list[Path], *, max_age_secs: float = 120.0, max_depth: int = 4) -> list[Path]:
        now = time.time()
        found: list[Path] = []
        seen: set[Path] = set()
        for root in root_paths:
            if not root.exists():
                continue
            if root.is_file() and root.suffix == ".jsonl":
                try:
                    if now - root.stat().st_mtime <= max_age_secs and root not in seen:
                        seen.add(root)
                        found.append(root)
                except OSError:
                    pass
                continue
            if not root.is_dir():
                continue
            stack: list[tuple[Path, int]] = [(root, 0)]
            while stack:
                cur, depth = stack.pop()
                try:
                    entries = list(cur.iterdir())
                except OSError:
                    continue
                for entry in entries:
                    if entry.name.startswith(".") and entry.name not in {".system_generated"}:
                        continue
                    try:
                        if entry.is_dir():
                            if depth < max_depth:
                                stack.append((entry, depth + 1))
                        elif entry.is_file() and entry.suffix == ".jsonl":
                            if now - entry.stat().st_mtime <= max_age_secs and entry not in seen:
                                seen.add(entry)
                                found.append(entry)
                    except OSError:
                        continue
        return sorted(found)

    async def _other_agents_watcher_loop(self) -> None:
        """动态监听用户配置的 Claude / Codex 桌面端路径，实时同步状态"""
        claude_adapter = ClaudeSessionAdapter()
        codex_adapter = CodexSessionAdapter()
        file_cursors: dict[Path, tuple[int, int]] = {}  # path -> (byte_offset, next_line_no)

        def _read_incremental(path: Path) -> list[tuple[int, str]]:
            try:
                st = path.stat()
            except OSError:
                return []
            prev_offset, next_line = file_cursors.get(path, (0, 1))
            if prev_offset == 0 and st.st_size > 131_072:
                # 首次接入大文件仅读取尾部 128KB，定位到完整行边界
                start_at = st.st_size - 131_072
            elif st.st_size < prev_offset:
                start_at = 0
                next_line = 1
            else:
                start_at = prev_offset
            if st.st_size == prev_offset:
                return []
            try:
                with open(path, "rb") as f:
                    f.seek(start_at)
                    if start_at > 0 and prev_offset == 0:
                        f.readline()  # discard partial first line
                    data = f.read()
                    new_offset = f.tell()
            except OSError:
                return []
            if not data:
                return []
            lines = data.decode("utf-8", errors="replace").splitlines()
            entries: list[tuple[int, str]] = []
            cur_line = next_line
            for ln in lines:
                if ln.strip():
                    entries.append((cur_line, ln))
                cur_line += 1
            file_cursors[path] = (new_offset, cur_line)
            return entries

        def _apply_adapter_events(events: list[EventEnvelope], provider: str, priority_mode: str) -> list[dict[str, Any]]:
            all_patches: list[dict[str, Any]] = []
            desktop_app, desktop_pid = (None, None)
            if priority_mode != "cli":
                desktop_app, desktop_pid = self._find_desktop_window(provider)
            for ev in events:
                if ev.kind == "session.started" and priority_mode != "cli" and desktop_app:
                    ev.payload.setdefault("terminal_app", desktop_app)
                    if not ev.payload.get("terminal_app"):
                        ev.payload["terminal_app"] = desktop_app
                    if desktop_pid and not ev.payload.get("terminal_pid"):
                        ev.payload["terminal_pid"] = desktop_pid
                try:
                    all_patches.extend(self.store.apply_event(ev))
                except ContractError:
                    continue
            return all_patches

        while True:
            try:
                await asyncio.sleep(2.0)
                agents_cfg = self._load_v3_agents_config()

                # 1. Claude (桌面端优先)
                claude_cfg = agents_cfg.get("claude", {}) if isinstance(agents_cfg.get("claude"), dict) else {}
                if claude_cfg.get("enabled", True):
                    raw_path = str(claude_cfg.get("path") or "").strip()
                    if raw_path:
                        base = Path(os.path.expanduser(raw_path))
                        roots = [
                            base / "projects",
                            base / "transcripts",
                            base / "local-agent-mode-sessions",
                            base / "claude-code-sessions",
                            base,
                        ]
                        prio = str(claude_cfg.get("priority_mode") or "desktop")
                        for jpath in self._scan_recent_jsonl(roots, max_age_secs=120.0):
                            entries = _read_incremental(jpath)
                            if not entries:
                                continue
                            events = claude_adapter.translate_line_entries(entries, path=jpath)
                            patches = _apply_adapter_events(events, "claude", prio)
                            if patches:
                                await self._broadcast(patches)

                # 2. Codex (桌面端优先)
                codex_cfg = agents_cfg.get("codex", {}) if isinstance(agents_cfg.get("codex"), dict) else {}
                if codex_cfg.get("enabled", True):
                    raw_path = str(codex_cfg.get("path") or "").strip()
                    if raw_path:
                        base = Path(os.path.expanduser(raw_path))
                        roots = [base / "sessions", base]
                        prio = str(codex_cfg.get("priority_mode") or "desktop")
                        for jpath in self._scan_recent_jsonl(roots, max_age_secs=120.0):
                            entries = _read_incremental(jpath)
                            if not entries:
                                continue
                            events = codex_adapter.translate_line_entries(entries, path=jpath)
                            patches = _apply_adapter_events(events, "codex", prio)
                            if patches:
                                await self._broadcast(patches)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                sys.stderr.write(f"[agent-sentineld] _other_agents_watcher_loop error: {exc}\n")

    async def _github_actions_watcher_loop(self) -> None:
        """热加载配置并轮询 GitHub Actions workflow runs 状态"""
        last_poll_ts = 0.0
        while True:
            try:
                await asyncio.sleep(5.0)
                agents_cfg = self._load_v3_agents_config()
                cfg = parse_github_actions_config(agents_cfg)
                if not cfg.enabled or not cfg.repos:
                    continue
                now = time.time()
                if last_poll_ts and (now - last_poll_ts) < cfg.poll_interval_secs:
                    continue
                last_poll_ts = now
                events = await asyncio.to_thread(self._gha_adapter.poll_once, cfg, now)
                if not events:
                    continue
                patches: list[dict[str, Any]] = []
                for ev in events:
                    try:
                        patches.extend(self.store.apply_event(ev))
                    except ContractError:
                        continue
                if patches:
                    await self._broadcast(patches)
            except asyncio.CancelledError:
                break
            except Exception as exc:
                sys.stderr.write(f"[agent-sentineld] _github_actions_watcher_loop error: {exc}\n")

    async def _antigravity_watcher_loop(self) -> None:
        """后台轮询 Antigravity 会话 transcript 日志，实现思考中 (running) 零延迟自动捕获"""
        default_brain_dirs = [
            Path(os.path.expanduser("~/.gemini/antigravity/brain")),
            Path(os.path.expanduser("~/.gemini/antigravity-ide/brain")),
        ]
        conv_cache: dict[str, dict[str, Any]] = {}

        while True:
            try:
                await asyncio.sleep(1.5)
                agents_cfg = self._load_v3_agents_config()
                agy_cfg = agents_cfg.get("agy", {}) if isinstance(agents_cfg.get("agy"), dict) else {}
                if not agy_cfg.get("enabled", True):
                    continue
                brain_dirs = list(default_brain_dirs)
                custom_agy = str(agy_cfg.get("path") or "").strip()
                if custom_agy:
                    p = Path(os.path.expanduser(custom_agy))
                    cand = p / "brain" if (p / "brain").is_dir() else p
                    if cand.is_dir() and cand not in brain_dirs:
                        brain_dirs.insert(0, cand)
                now = time.time()

                for b_dir in brain_dirs:
                    if not b_dir.is_dir():
                        continue

                    try:
                        conv_dirs = list(b_dir.iterdir())
                    except OSError:
                        continue

                    for conv_dir in conv_dirs:
                        if not conv_dir.is_dir():
                            continue
                        cid = conv_dir.name
                        if cid.startswith(".") or cid == "tempmediaStorage":
                            continue

                        tpath = conv_dir / ".system_generated" / "logs" / "transcript.jsonl"
                        if not tpath.is_file():
                            continue

                        try:
                            st = tpath.stat()
                        except OSError:
                            continue

                        session_id = f"agy-{cid}"
                        sess = self.store.sessions.get(session_id)
                        cached = conv_cache.get(cid)
                        if cached is None:
                            cached = {
                                "mtime": 0.0,
                                "size": 0,
                                "latest_user_step_index": -1,
                                "completed_user_step_index": -1,
                                "last_step_type": "",
                                "has_pending_tool_calls": False,
                                "is_final_assistant_response": False,
                                "is_running": False,
                            }
                            conv_cache[cid] = cached

                        # 同步外部状态：如果已被 Stop hook 或外部指令置为终态，确保标记并记录 completed_user_step_index
                        if sess and sess.status in {"completed", "failed", "cancelled"}:
                            cached["is_running"] = False
                            cached["completed_user_step_index"] = max(
                                cached.get("completed_user_step_index", -1),
                                cached.get("latest_user_step_index", -1)
                            )

                        # 超时清理：修改时间超过 AGY_IDLE_TIMEOUT 秒的会话，若仍在 running 则退出进行中状态
                        if now - st.st_mtime > AGY_IDLE_TIMEOUT:
                            if sess and sess.status == "running":
                                cached["is_running"] = False
                                cached["completed_user_step_index"] = max(
                                    cached.get("completed_user_step_index", -1),
                                    cached.get("latest_user_step_index", -1)
                                )
                                if cached.get("is_final_assistant_response", False):
                                    cur_task_id = sess.current_task_id or f"task-{session_id}"
                                    ts = now_iso()
                                    patches = self.store.apply_event(EventEnvelope(
                                        event_id=f"evt-task-done-{cur_task_id}-{int(now * 1000)}",
                                        session_id=session_id,
                                        task_id=cur_task_id,
                                        kind="task.completed",
                                        payload={"task_id": cur_task_id, "summary": "任务已完成 (超时兜底)"},
                                        ts=ts,
                                    ))
                                    await self._broadcast(patches)
                                else:
                                    active_task_id = sess.current_task_id
                                    if not active_task_id or active_task_id not in self.store.tasks:
                                        for t in self.store.tasks.values():
                                            if t.session_id == session_id and t.status in {"queued", "running", "blocked"}:
                                                active_task_id = t.task_id
                                                break
                                    if active_task_id and active_task_id in self.store.tasks and self.store.tasks[active_task_id].status in {"queued", "running", "blocked"}:
                                        patches = self.store.cancel_task(active_task_id)
                                        await self._broadcast(patches)
                                    else:
                                        sess.status = "cancelled"
                                        sess.updated_at = now_iso()
                                        self.store._refresh_session_state(session_id)
                                        await self._broadcast([self.store._snapshot_patch(seq=self.store._next_sequence())])
                            continue

                        # 如果文件大小与 mtime 完全未变动
                        if cached.get("mtime") == st.st_mtime and cached.get("size") == st.st_size:
                            if cached.get("is_final_assistant_response", False) and sess and sess.status == "running":
                                cached["is_running"] = False
                                cached["completed_user_step_index"] = max(
                                    cached.get("completed_user_step_index", -1),
                                    cached.get("latest_user_step_index", -1)
                                )
                                cur_task_id = sess.current_task_id or f"task-{session_id}"
                                ts = now_iso()
                                patches = self.store.apply_event(EventEnvelope(
                                    event_id=f"evt-task-done-{cur_task_id}-{int(now * 1000)}",
                                    session_id=session_id,
                                    task_id=cur_task_id,
                                    kind="task.completed",
                                    payload={"task_id": cur_task_id, "summary": "任务已完成"},
                                    ts=ts,
                                ))
                                await self._broadcast(patches)
                            continue

                        # 读取 transcript 末尾数据进行秒级分析 (最多 1MB)
                        try:
                            with open(tpath, "rb") as f:
                                chunk_size = min(st.st_size, 1048576)
                                f.seek(st.st_size - chunk_size)
                                chunk = f.read(chunk_size)
                        except OSError:
                            continue

                        latest_user_prompt = ""
                        latest_user_step_index = -1
                        last_step_type = ""
                        last_step_source = ""
                        last_step_status = ""
                        has_pending_tool_calls = False

                        # 解析最后一条有效步骤
                        lines = [ln.strip() for ln in chunk.split(b"\n") if ln.strip()]
                        if lines:
                            for raw_ln in reversed(lines):
                                try:
                                    step = json.loads(raw_ln.decode("utf-8", "ignore"))
                                    last_step_type = step.get("type", "")
                                    last_step_source = step.get("source", "")
                                    last_step_status = step.get("status", "")
                                    tools = step.get("tool_calls")
                                    has_pending_tool_calls = bool(tools and len(tools) > 0)
                                    break
                                except Exception:
                                    continue

                        # 反向检索最新的 USER_INPUT
                        if lines:
                            for raw_ln in reversed(lines):
                                if b"\"USER_INPUT\"" in raw_ln:
                                    try:
                                        u_step = json.loads(raw_ln.decode("utf-8", "ignore"))
                                        if u_step.get("type") == "USER_INPUT":
                                            latest_user_step_index = u_step.get("step_index", -1)
                                            cnt = u_step.get("content", "")
                                            if "<USER_REQUEST>" in cnt:
                                                cnt = cnt.split("<USER_REQUEST>", 1)[1]
                                                if "</USER_REQUEST>" in cnt:
                                                    cnt = cnt.split("</USER_REQUEST>", 1)[0]
                                            latest_user_prompt = cnt.strip().replace("\n", " ")
                                            break
                                    except Exception:
                                        pass

                        is_final_assistant_response = (
                            last_step_source == "MODEL"
                            and last_step_type == "PLANNER_RESPONSE"
                            and not has_pending_tool_calls
                            and last_step_status == "DONE"
                        )

                        # 更新缓存
                        cached["mtime"] = st.st_mtime
                        cached["size"] = st.st_size
                        cached["latest_user_step_index"] = latest_user_step_index
                        cached["last_step_type"] = last_step_type
                        cached["has_pending_tool_calls"] = has_pending_tool_calls
                        cached["is_final_assistant_response"] = is_final_assistant_response

                        # 严格单调约束：比较最新 user step index 与已完成 step index
                        completed_step = cached.get("completed_user_step_index", -1)
                        is_new_user_input = (latest_user_step_index > completed_step and latest_user_step_index != -1)

                        # 如果当前 turn 已经语义完成
                        if is_final_assistant_response:
                            cached["is_running"] = False
                            cached["completed_user_step_index"] = max(completed_step, latest_user_step_index)
                            if sess and sess.status == "running":
                                cur_task_id = sess.current_task_id or f"task-{session_id}"
                                ts = now_iso()
                                patches = self.store.apply_event(EventEnvelope(
                                    event_id=f"evt-task-done-{cur_task_id}-{int(now * 1000)}",
                                    session_id=session_id,
                                    task_id=cur_task_id,
                                    kind="task.completed",
                                    payload={"task_id": cur_task_id, "summary": "任务已完成"},
                                    ts=ts,
                                ))
                                await self._broadcast(patches)
                            continue

                        # 防止已结束的旧 turn 被重新拉起为 running，但不主动覆盖外部推入的 running 状态
                        if not is_new_user_input:
                            cached["is_running"] = False
                            continue

                        # 只有在新输入且明确活跃（正在工具调用、刚提交输入或 15 秒内有写入）时才拉起 running
                        is_tool_active = has_pending_tool_calls or (last_step_type == "GENERIC" and (now - st.st_mtime <= 15))
                        is_user_input_active = (last_step_type == "USER_INPUT")
                        is_actively_running = is_new_user_input and (is_user_input_active or is_tool_active or (now - st.st_mtime <= 15))

                        if is_actively_running:
                            conv_title, db_project_root = self._lookup_agy_summary(cid)
                            # 提取项目工程路径
                            project_root = (sess.project_root if sess and sess.project_root else "") or db_project_root
                            if not project_root:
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
                                        project_root = cands[0]
                                except Exception:
                                    pass

                            safe_prompt = latest_user_prompt[:200] if latest_user_prompt else ""
                            title = conv_title or (latest_user_prompt[:60] if latest_user_prompt else "等待下一步指令")
                            if sess:
                                if conv_title and sess.title != conv_title:
                                    sess.title = conv_title
                                elif (sess.title == "等待下一步指令" or not sess.title) and title != "等待下一步指令":
                                    sess.title = title
                                if not sess.project_root and project_root:
                                    sess.project_root = project_root

                            ts = now_iso()
                            ms_now = int(now * 1000)

                            if not sess or sess.status != "running":
                                host_pid = self._find_antigravity_pid()
                                active_task_id = f"task-{session_id}-{ms_now}"
                                patches1 = self.store.apply_event(EventEnvelope(
                                    event_id=f"evt-session-{session_id}-{ms_now}",
                                    session_id=session_id,
                                    kind="session.started",
                                    payload={
                                        "title": title,
                                        "project_root": project_root,
                                        "provider": "agy",
                                        "terminal_app": "antigravity",
                                        "terminal_pid": host_pid,
                                        "cli_pid": host_pid,
                                    },
                                    ts=ts,
                                ))
                                patches2 = self.store.apply_event(EventEnvelope(
                                    event_id=f"evt-task-start-{active_task_id}-{ms_now}",
                                    session_id=session_id,
                                    task_id=active_task_id,
                                    kind="task.started",
                                    payload={
                                        "task_id": active_task_id,
                                        "prompt": safe_prompt or title,
                                    },
                                    ts=ts,
                                ))
                                extra_patches: list[dict[str, Any]] = []
                                if safe_prompt:
                                    extra_patches = self.store.apply_event(EventEnvelope(
                                        event_id=f"evt-prompt-{active_task_id}-{ms_now}",
                                        session_id=session_id,
                                        task_id=active_task_id,
                                        kind="prompt.submitted",
                                        payload={"prompt": safe_prompt},
                                        ts=ts,
                                    ))
                                patches3 = self.store.apply_event(EventEnvelope(
                                    event_id=f"evt-task-prog-{active_task_id}-{ms_now}",
                                    session_id=session_id,
                                    task_id=active_task_id,
                                    kind="task.progress",
                                    payload={
                                        "task_id": active_task_id,
                                        "headline": "思考与生成中...",
                                    },
                                    ts=ts,
                                ))
                                await self._broadcast(patches1 + patches2 + extra_patches + patches3)
                            elif safe_prompt:
                                cur_state = self.store.session_states.get(session_id)
                                if cur_state is None or cur_state.last_user_prompt != safe_prompt:
                                    patches_p = self.store.apply_event(EventEnvelope(
                                        event_id=f"evt-prompt-{session_id}-{ms_now}",
                                        session_id=session_id,
                                        task_id=sess.current_task_id,
                                        kind="prompt.submitted",
                                        payload={"prompt": safe_prompt},
                                        ts=ts,
                                    ))
                                    await self._broadcast(patches_p)

                            cached["is_running"] = True
                        else:
                            cached["is_running"] = False
            except asyncio.CancelledError:
                break
            except Exception:
                pass

    async def _lifecycle_monitor_loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(MONITOR_INTERVAL)
                await self.prune_stale_sessions()
            except asyncio.CancelledError:
                break
            except Exception:
                pass

    async def _fetch_kitty_active_panes(self, terminal_pid: int | None = None) -> set[int] | None:
        cmd = ["kitty", "@"]
        sock_candidate = f"/tmp/kitty-{terminal_pid}" if terminal_pid else ""
        if sock_candidate and os.path.exists(sock_candidate):
            cmd.extend(["--to", f"unix:{sock_candidate}"])
        elif not os.environ.get("KITTY_LISTEN_ON"):
            # 无可用远程控制 Socket 时直接跳过，避免 systemd 环境下每 5 秒报错刷屏
            return None
        cmd.append("ls")

        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=0.8)
            if proc.returncode != 0:
                if stderr:
                    sys.stderr.write(f"[agent-sentineld] kitty @ ls returned {proc.returncode}: {stderr.decode('utf-8', errors='ignore').strip()}\n")
                return None
            data = json.loads(stdout.decode("utf-8", errors="ignore"))
            if not isinstance(data, list):
                return None
            active_panes: set[int] = set()
            for os_win in data:
                for tab in os_win.get("tabs", []):
                    for win in tab.get("windows", []):
                        wid = win.get("id")
                        if isinstance(wid, int):
                            active_panes.add(wid)
            return active_panes
        except TimeoutError:
            if proc:
                with contextlib.suppress(Exception):
                    proc.kill()
                    await proc.wait()
            sys.stderr.write("[agent-sentineld] kitty @ ls timed out (killed)\n")
            return None
        except Exception as exc:
            if proc:
                with contextlib.suppress(Exception):
                    proc.kill()
            sys.stderr.write(f"[agent-sentineld] _fetch_kitty_active_panes error: {exc}\n")
            return None

    async def _is_kitty_tab_alive(self, pane_id: str, terminal_pid: int | None = None) -> bool | None:
        try:
            target_id = int(pane_id)
        except ValueError:
            return None
        panes = await self._fetch_kitty_active_panes(terminal_pid)
        if panes is None:
            return None
        return target_id in panes

    async def prune_stale_sessions(self, *, force_scope: str | None = None, target_session_id: str | None = None) -> list[str]:
        windows = await self.activator._niri_windows_async()
        active_window_pids = {w.get("pid") for w in windows if isinstance(w.get("pid"), int)}
        ended_sessions: list[str] = []
        now = datetime.now(UTC)
        kitty_panes_by_pid: dict[int | None, set[int] | None] = {}

        for sid, session in list(self.store.sessions.items()):
            if session.ended_at is not None:
                # 内存保护：已结束且超过 1 小时的会话从内存池淘汰
                try:
                    ended_dt = datetime.fromisoformat(session.ended_at.replace("Z", "+00:00"))
                    if ended_dt.tzinfo is None:
                        ended_dt = ended_dt.replace(tzinfo=UTC)
                    if (now - ended_dt).total_seconds() >= 3600:
                        del self.store.sessions[sid]
                        self.store.session_states.pop(sid, None)
                        # 同步清理该会话关联的所有任务、交互审批与活动记录
                        for tid in [k for k, v in self.store.tasks.items() if getattr(v, "session_id", None) == sid]:
                            del self.store.tasks[tid]
                        for iid in [k for k, v in self.store.interactions.items() if getattr(v, "session_id", None) == sid]:
                            del self.store.interactions[iid]
                        self.store.activities = [
                            act for act in self.store.activities if getattr(act, "session_id", None) != sid
                        ]
                except Exception as exc:
                    sys.stderr.write(f"[agent-sentineld] evict session {sid} error: {exc}\n")
                continue
            if target_session_id and sid != target_session_id:
                continue

            should_end = False
            reason = ""

            if target_session_id and sid == target_session_id:
                should_end = True
                reason = "target_session_cleared"
            elif force_scope == "all":
                should_end = True
                reason = "user_clear_all"
            elif force_scope == "completed":
                if session.status in {"completed", "error", "failed", "cancelled"}:
                    should_end = True
                    reason = "user_clear_completed"
            else:
                # 1. 窗口与进程消亡检测
                if session.terminal_pid is not None:
                    pid_alive = True
                    try:
                        os.kill(session.terminal_pid, 0)
                    except ProcessLookupError:
                        pid_alive = False
                    except PermissionError:
                        pid_alive = True

                    # 仅在会话仍处于运行中（running）时，进程消亡才代表会话异常退出
                    # 避免对已完成（completed）的命令/CLI会话因短暂命令退出而误杀，保护 10 分钟 TTL
                    if not pid_alive and session.status == "running":
                        should_end = True
                        reason = "running_process_exited"
                    elif session.terminal_app and any(t in (session.terminal_app or "").lower() for t in ("kitty", "ghostty", "alacritty", "foot", "wezterm", "terminal", "desktop", "code")):
                        # 如果有关联 GUI 窗口，当且仅当宿主窗口在 Niri 中彻底关闭且 PID 不存在于活动窗口集合中
                        matching = self.activator._match_window_in_list(session, windows)
                        if matching is None and session.terminal_pid not in active_window_pids:
                            should_end = True
                            reason = "window_closed"

                # 1.5 Kitty 多 Tab 存活感知：同 Kitty 窗口按 PID 聚合单次查询，避免 N+1 IPC 浪费
                if not should_end and session.terminal_app and "kitty" in session.terminal_app.lower() and session.terminal_pane:
                    pid_key = session.terminal_pid
                    if pid_key not in kitty_panes_by_pid:
                        kitty_panes_by_pid[pid_key] = await self._fetch_kitty_active_panes(pid_key)
                    active_panes = kitty_panes_by_pid[pid_key]
                    if active_panes is not None:
                        try:
                            target_id = int(session.terminal_pane)
                            if target_id not in active_panes:
                                should_end = True
                                reason = "kitty_tab_closed"
                        except ValueError:
                            pass

                # 2. 超时归档 (TTL)
                if not should_end and session.status in {"completed", "error", "failed", "cancelled"}:
                    try:
                        dt_str = (session.updated_at or session.last_event_at or session.created_at).replace("Z", "+00:00")
                        updated_dt = datetime.fromisoformat(dt_str)
                        if updated_dt.tzinfo is None:
                            updated_dt = updated_dt.replace(tzinfo=UTC)
                        if (now - updated_dt).total_seconds() >= DEFAULT_COMPLETED_TTL:
                            should_end = True
                            reason = "ttl_expired"
                    except Exception:
                        pass

            if should_end:
                evt = EventEnvelope(
                    event_id=f"evt-end-{sid}-{int(time.time() * 1000)}",
                    session_id=sid,
                    kind="session.ended",
                    payload={"reason": reason or "pruned"},
                    ts=now_iso(),
                )
                patches = self.store.apply_event(evt)
                await self._broadcast(patches)
                ended_sessions.append(sid)

        return ended_sessions

    async def _handle_client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            while True:
                line = await reader.readline()
                if not line:
                    break
                if len(line) > MAX_REQUEST_BYTES:
                    await self._write_rpc_error(writer, None, "invalid_request", "request exceeds maximum size")
                    break
                try:
                    request = from_json_line(line)
                except (UnicodeDecodeError, ValueError, TypeError):
                    await self._write_rpc_error(writer, None, "invalid_request", "request must be a JSON object line")
                    continue
                if not isinstance(request, dict):
                    await self._write_rpc_error(writer, None, "invalid_request", "request must decode to an object")
                    continue
                await self._dispatch_request(request, writer)
        except (ConnectionError, OSError):
            pass
        finally:
            self.subscribers.discard(writer)
            writer.close()
            with contextlib.suppress(ConnectionError, OSError):
                await writer.wait_closed()

    async def _dispatch_request(self, request: dict[str, Any], writer: asyncio.StreamWriter) -> None:
        request_id: str | None = None
        try:
            request_id = self._optional_string(request.get("id"), field_name="id")
            method = request.get("method")
            params = request.get("params") or {}
            self._require_same_user(writer)
            if not isinstance(method, str) or not method:
                raise ContractError("invalid_request", "method must be a non-empty string")
            if not isinstance(params, dict):
                raise ContractError("invalid_request", "params must be an object when provided")
            if method == "ping":
                result = {
                    "socket_path": self.socket_path,
                    "capabilities": [
                        "ping",
                        "subscribe",
                        "list_sessions",
                        "get_session",
                        "focus_session",
                        "create_task",
                        "cancel_task",
                        "retry_task",
                        "interaction_respond",
                        "ingest_event",
                        "clear_sessions",
                        "prune_sessions",
                    ],
                }
                await self._write_rpc_result(writer, request_id, result)
            elif method == "subscribe":
                self.subscribers.add(writer)
                await self._write_event(writer, build_snapshot(
                    sessions=self.store.sessions,
                    tasks=self.store.tasks,
                    interactions=self.store.interactions,
                    activities=self.store.activities,
                    session_states=self.store.session_states,
                    next_seq=self.store.next_seq,
                ))
            elif method == "list_sessions":
                provider = params.get("provider")
                status = params.get("status")
                items = [asdict(item) for item in self.store.sessions.values() if (provider is None or item.provider == provider) and (status is None or item.status == status)]
                await self._write_rpc_result(writer, request_id, {"sessions": items})
            elif method == "get_session":
                session_id = self._required_string(params.get("session_id"), field_name="session_id")
                session = self.store.sessions.get(session_id)
                if session is None:
                    raise ContractError("unknown_session", f"unknown session: {session_id}")
                related_tasks = [asdict(item) for item in self.store.tasks.values() if item.session_id == session_id]
                related_interactions = [asdict(item) for item in self.store.interactions.values() if item.session_id == session_id]
                related_activities = [asdict(item) for item in self.store.activities if item.session_id == session_id]
                session_state = self.store.session_states.get(session_id)
                await self._write_rpc_result(writer, request_id, {
                    "session": asdict(session),
                    "tasks": related_tasks,
                    "interactions": related_interactions,
                    "activities": related_activities,
                    "session_state": asdict(session_state) if session_state is not None else None,
                })
            elif method == "focus_session":
                session_id = self._required_string(params.get("session_id"), field_name="session_id")
                session = self.store.sessions.get(session_id)
                if session is None:
                    raise ContractError("unknown_session", f"unknown session: {session_id}")
                await self._write_rpc_result(writer, request_id, self.activator.focus(session))
            elif method == "create_task":
                session_id = self._required_string(params.get("session_id"), field_name="session_id")
                prompt = self._optional_string(params.get("prompt"), field_name="prompt")
                task_id, patches = self.store.create_task(session_id=session_id, prompt=prompt)
                await self._write_rpc_result(writer, request_id, {"accepted": True, "task_id": task_id})
                await self._broadcast(patches)
            elif method == "cancel_task":
                task_id = self._required_string(params.get("task_id"), field_name="task_id")
                patches = self.store.cancel_task(task_id)
                await self._write_rpc_result(writer, request_id, {"accepted": True, "task_id": task_id})
                await self._broadcast(patches)
            elif method == "retry_task":
                task_id = self._required_string(params.get("task_id"), field_name="task_id")
                patches = self.store.retry_task(task_id)
                await self._write_rpc_result(writer, request_id, {"accepted": True, "task_id": task_id})
                await self._broadcast(patches)
            elif method == "interaction_respond":
                patches = self.store.respond_to_interaction(
                    interaction_id=self._required_string(params.get("interaction_id"), field_name="interaction_id"),
                    action=self._required_string(params.get("action"), field_name="action"),
                    answer=self._optional_string(params.get("answer"), field_name="answer"),
                )
                await self._write_rpc_result(writer, request_id, {"accepted": True})
                await self._broadcast(patches)
            elif method == "ingest_event":
                event = self._parse_event(params)
                patches = self.store.apply_event(event)
                await self._write_rpc_result(writer, request_id, {"accepted": True, "seq": event.seq})
                await self._broadcast(patches)
            elif method in {"clear_sessions", "prune_sessions"}:
                scope = self._optional_string(params.get("scope"), field_name="scope")
                session_id = self._optional_string(params.get("session_id"), field_name="session_id")
                if method == "prune_sessions":
                    cleared = await self.prune_stale_sessions(target_session_id=session_id)
                else:
                    force_scope = scope if scope else (None if session_id else "completed")
                    cleared = await self.prune_stale_sessions(force_scope=force_scope, target_session_id=session_id)
                await self._write_rpc_result(writer, request_id, {"accepted": True, "cleared_sessions": cleared})
            else:
                raise ContractError("invalid_request", f"unknown method: {method}")
        except ContractError as exc:
            await self._write_rpc_error(writer, request_id, exc.code, exc.message)

    @staticmethod
    async def _write_event(writer: asyncio.StreamWriter, payload: dict[str, Any]) -> None:
        writer.write(to_json_line(payload))
        await writer.drain()

    async def _broadcast(self, payloads: list[dict[str, Any]]) -> None:
        if not self.subscribers:
            return
        dead_writers: list[asyncio.StreamWriter] = []
        for writer in list(self.subscribers):
            try:
                for payload in payloads:
                    writer.write(to_json_line(payload))
                await writer.drain()
            except (ConnectionResetError, BrokenPipeError, OSError):
                dead_writers.append(writer)
        for writer in dead_writers:
            self.subscribers.discard(writer)

    async def _write_rpc_result(self, writer: asyncio.StreamWriter, request_id: str | None, result: dict[str, Any]) -> None:
        await self._write_event(writer, {"id": request_id, "ok": True, "result": result})

    async def _write_rpc_error(self, writer: asyncio.StreamWriter, request_id: str | None, code: str, message: str) -> None:
        await self._write_event(writer, {"id": request_id, "ok": False, "error": {"code": code, "message": message}})

    @staticmethod
    def _required_string(value: Any, *, field_name: str) -> str:
        if not isinstance(value, str) or not value:
            raise ContractError("invalid_request", f"{field_name} must be a non-empty string")
        return value

    @staticmethod
    def _optional_string(value: Any, *, field_name: str) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ContractError("invalid_request", f"{field_name} must be a string when provided")
        return value

    def _parse_event(self, params: dict[str, Any]) -> EventEnvelope:
        if not isinstance(params, dict):
            raise ContractError("invalid_request", "event params must be an object")
        event_id = self._required_string(params.get("event_id"), field_name="event_id")
        session_id = self._required_string(params.get("session_id"), field_name="session_id")
        kind = self._required_string(params.get("kind"), field_name="kind")
        payload = params.get("payload") or {}
        if not isinstance(payload, dict):
            raise ContractError("invalid_request", "payload must be an object")
        ts = self._optional_string(params.get("ts"), field_name="ts")
        task_id = self._optional_string(params.get("task_id"), field_name="task_id")
        return EventEnvelope(
            event_id=event_id,
            session_id=session_id,
            kind=kind,
            payload=payload,
            ts=ts or EventEnvelope.__dataclass_fields__["ts"].default_factory(),
            task_id=task_id,
        )

    @staticmethod
    def _safe_remove_socket_path(socket_file: Path) -> None:
        try:
            stat_result = socket_file.lstat()
        except FileNotFoundError:
            return
        if not stat.S_ISSOCK(stat_result.st_mode):
            raise RuntimeError(f"refusing to remove non-socket path: {socket_file}")
        if stat_result.st_uid != os.getuid():
            raise RuntimeError(f"refusing to remove socket not owned by current user: {socket_file}")
        socket_file.unlink()

    @staticmethod
    def _require_same_user(writer: asyncio.StreamWriter) -> None:
        sock = writer.get_extra_info("socket")
        if sock is None:
            raise ContractError("permission_denied", "missing peer socket information")
        peer = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        pid, uid, _gid = struct.unpack("3i", peer)
        if pid <= 0 or uid != os.getuid():
            raise ContractError("permission_denied", "connection is not authorized for this daemon")


async def _main_async(socket_path: str) -> None:
    daemon = Phase0Daemon(socket_path)
    await daemon.start()
    try:
        await daemon.serve_forever()
    finally:
        await daemon.shutdown()


def main() -> None:
    parser = argparse.ArgumentParser(description="Agent Sentinel Linux session daemon")
    parser.add_argument("--socket-path", default=default_socket_path())
    args = parser.parse_args()
    asyncio.run(_main_async(args.socket_path))


if __name__ == "__main__":
    main()
