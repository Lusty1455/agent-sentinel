from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping

from .protocol import EventEnvelope, now_iso

GITHUB_REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
DEFAULT_API_BASE = "https://api.github.com"
USER_AGENT = "Agent-Sentinel/0.1.0-beta"
API_VERSION = "2022-11-28"
MAX_PROMPT_CHARS = 240
MIN_POLL_INTERVAL_SECS = 15
MAX_POLL_INTERVAL_SECS = 3600
MIN_PER_PAGE = 1
MAX_PER_PAGE = 20
REQUEST_TIMEOUT_SECS = 10

RUNNING_STATUSES = {"queued", "in_progress", "waiting", "requested", "pending"}
COMPLETED_SUCCESS_CONCLUSIONS = {"success", "neutral", "skipped"}
COMPLETED_CANCELLED_CONCLUSIONS = {"cancelled", "stale"}
TERMINAL_EVENT_KINDS = {
    "completed": "task.completed",
    "failed": "task.failed",
}
TERMINAL_MAPPED_STATES = {"completed", "failed", "cancelled"}
_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


@dataclass(slots=True)
class GitHubActionsConfig:
    enabled: bool = False
    repos: list[str] = field(default_factory=list)
    poll_interval_secs: int = 60
    per_page: int = 5
    api_base: str = DEFAULT_API_BASE
    token: str = ""


def _clean_repo(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    repo = value.strip()
    if not repo or not GITHUB_REPO_RE.match(repo):
        return None
    return repo


def _parse_repo_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        items = raw
    elif isinstance(raw, str):
        items = raw.split(",")
    else:
        return []
    repos: list[str] = []
    for item in items:
        cleaned = _clean_repo(item)
        if cleaned and cleaned not in repos:
            repos.append(cleaned)
    return repos


def _clamp_int(raw: Any, *, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(raw)
    except (TypeError, ValueError):
        return default
    if value < minimum:
        return minimum
    if value > maximum:
        return maximum
    return value


def _validate_api_base(raw: Any) -> str:
    if not isinstance(raw, str):
        return DEFAULT_API_BASE
    candidate = raw.strip().rstrip("/")
    if not candidate:
        return DEFAULT_API_BASE
    parsed = urllib.parse.urlparse(candidate)
    if parsed.username or parsed.password:
        return DEFAULT_API_BASE
    host = (parsed.hostname or "").lower()
    if not host:
        return DEFAULT_API_BASE
    if parsed.scheme == "https":
        return candidate
    if parsed.scheme == "http" and host in _LOOPBACK_HOSTS:
        return candidate
    return DEFAULT_API_BASE


def parse_github_actions_config(
    agents_cfg: dict[str, Any],
    environ: Mapping[str, str] | None = None,
) -> GitHubActionsConfig:
    env = os.environ if environ is None else environ
    raw_cfg = agents_cfg.get("github_actions") if isinstance(agents_cfg, dict) else None
    cfg: dict[str, Any] = raw_cfg if isinstance(raw_cfg, dict) else {}

    explicit_disabled = "enabled" in cfg and not bool(cfg.get("enabled"))
    enabled = bool(cfg.get("enabled", False))

    repos = _parse_repo_list(cfg.get("repos"))
    for key in ("path", "repo"):
        if not repos:
            repos = _parse_repo_list(cfg.get(key))
            if repos:
                break

    env_repos = _parse_repo_list(env.get("AGENT_SENTINEL_GITHUB_REPOS", ""))
    if env_repos:
        for repo in env_repos:
            if repo not in repos:
                repos.append(repo)
        if not explicit_disabled:
            enabled = True

    token = ""
    for key in ("token",):
        raw_token = cfg.get(key)
        if isinstance(raw_token, str) and raw_token.strip():
            token = raw_token.strip()
            break
    if not token:
        for env_key in ("GITHUB_TOKEN", "GH_TOKEN"):
            raw_token = env.get(env_key, "")
            if isinstance(raw_token, str) and raw_token.strip():
                token = raw_token.strip()
                break

    return GitHubActionsConfig(
        enabled=enabled,
        repos=repos,
        poll_interval_secs=_clamp_int(
            cfg.get("poll_interval_secs"),
            default=60,
            minimum=MIN_POLL_INTERVAL_SECS,
            maximum=MAX_POLL_INTERVAL_SECS,
        ),
        per_page=_clamp_int(
            cfg.get("per_page"),
            default=5,
            minimum=MIN_PER_PAGE,
            maximum=MAX_PER_PAGE,
        ),
        api_base=_validate_api_base(cfg.get("api_base")),
        token=token,
    )


def _map_conclusion(conclusion: str | None) -> str:
    normalized = (conclusion or "").strip().lower()
    if normalized in COMPLETED_SUCCESS_CONCLUSIONS:
        return "completed"
    if normalized in COMPLETED_CANCELLED_CONCLUSIONS:
        return "cancelled"
    return "failed"


def map_run_status(status: str | None, conclusion: str | None) -> str:
    normalized_status = (status or "").strip().lower()
    if normalized_status in RUNNING_STATUSES:
        return "running"
    if normalized_status == "completed":
        return _map_conclusion(conclusion)
    if not normalized_status and conclusion:
        return _map_conclusion(conclusion)
    return "running"


def is_valid_github_url(url: str) -> bool:
    if not isinstance(url, str) or not url:
        return False
    if any(ch.isspace() for ch in url):
        return False
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https":
        return False
    if parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").lower()
    if host not in {"github.com", "www.github.com"}:
        return False
    if parsed.port is not None:
        return False
    return parsed.path.startswith("/") and len(parsed.path) > 1


class GitHubActionsClient:
    def __init__(
        self,
        cfg: GitHubActionsConfig,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.cfg = cfg
        self._clock = clock
        self._etags: dict[str, str] = {}
        self._rate_limited_until: float = 0.0

    def _headers(self, etag: str | None) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": API_VERSION,
            "User-Agent": USER_AGENT,
        }
        if self.cfg.token:
            headers["Authorization"] = f"Bearer {self.cfg.token}"
        if etag:
            headers["If-None-Match"] = etag
        return headers

    def _runs_url(self, repo: str, per_page: int) -> str:
        owner, _, name = repo.partition("/")
        encoded = f"{urllib.parse.quote(owner, safe='')}/{urllib.parse.quote(name, safe='')}"
        page = _clamp_int(per_page, default=self.cfg.per_page, minimum=MIN_PER_PAGE, maximum=MAX_PER_PAGE)
        return f"{self.cfg.api_base}/repos/{encoded}/actions/runs?per_page={page}"

    def _register_rate_limit(self, headers: Any, now: float) -> None:
        remaining = str(headers.get("X-RateLimit-Remaining") or "").strip()
        retry_after = str(headers.get("Retry-After") or "").strip()
        reset = str(headers.get("X-RateLimit-Reset") or "").strip()
        until = 0.0
        if retry_after:
            try:
                until = max(until, now + max(float(retry_after), 1.0))
            except ValueError:
                pass
        if remaining == "0" and reset:
            try:
                until = max(until, float(reset))
            except ValueError:
                pass
        if until <= now:
            until = now + 60.0
        self._rate_limited_until = max(self._rate_limited_until, until)

    def fetch_workflow_runs(self, repo: str, per_page: int | None = None) -> list[dict[str, Any]] | None:
        if not _clean_repo(repo):
            return None
        now = self._clock()
        if now < self._rate_limited_until:
            return None
        page = self.cfg.per_page if per_page is None else per_page
        url = self._runs_url(repo, page)
        cache_key = f"{repo}?per_page={page}"
        request = urllib.request.Request(url, headers=self._headers(self._etags.get(cache_key)), method="GET")
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECS) as response:
                raw = response.read()
                etag = response.headers.get("ETag")
                if etag:
                    self._etags[cache_key] = etag
                payload = json.loads(raw.decode("utf-8"))
        except urllib.error.HTTPError as exc:
            code = exc.code
            try:
                if code == 304:
                    return None
                if code in (403, 429):
                    self._register_rate_limit(exc.headers or {}, self._clock())
                return None
            finally:
                exc.close()
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, json.JSONDecodeError):
            return None

        runs = payload.get("workflow_runs") if isinstance(payload, dict) else None
        if not isinstance(runs, list):
            return []
        return [run for run in runs if isinstance(run, dict)]


def _truncate(text: str, limit: int = MAX_PROMPT_CHARS) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 1].rstrip() + "…"


class GitHubActionsAdapter:
    provider = "github-actions"

    def __init__(
        self,
        client: GitHubActionsClient | None = None,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._clock = clock
        self._injected_client = client
        self._client: GitHubActionsClient | None = client
        self._client_signature: tuple[str, str] | None = None
        self._seeded_repos: set[str] = set()
        self._run_states: dict[str, str] = {}

    def _client_for(self, cfg: GitHubActionsConfig) -> GitHubActionsClient:
        if self._injected_client is not None:
            self._injected_client.cfg = cfg
            return self._injected_client
        signature = (cfg.api_base, cfg.token)
        if self._client is None or self._client_signature != signature:
            self._client = GitHubActionsClient(cfg, clock=self._clock)
            self._client_signature = signature
        return self._client

    @staticmethod
    def _run_key(repo: str, run: dict[str, Any]) -> str:
        return f"{repo}#{run.get('id')}"

    def _build_prompt(self, run: dict[str, Any], fallback_name: str) -> str:
        head_branch = str(run.get("head_branch") or "unknown")
        event = str(run.get("event") or "workflow_dispatch")
        display_title = str(run.get("display_title") or run.get("name") or fallback_name)
        return _truncate(f"{head_branch} · {event} · {display_title}")

    def _build_events(
        self,
        repo: str,
        run: dict[str, Any],
        mapped: str,
        *,
        include_start: bool,
    ) -> list[EventEnvelope]:
        run_id = run.get("id")
        if run_id is None:
            return []
        session_id = f"gha-{repo.replace('/', '-')}-{run_id}"
        task_id = f"{session_id}-task"
        workflow_name = str(run.get("name") or run.get("display_title") or "workflow")
        run_number = run.get("run_number") or run_id
        title = f"{workflow_name} #{run_number}"
        html_url = run.get("html_url")
        workspace_hint = html_url if is_valid_github_url(html_url) else None
        prompt = self._build_prompt(run, workflow_name)
        ts = now_iso()
        events: list[EventEnvelope] = []

        if include_start:
            events.append(
                EventEnvelope(
                    event_id=f"gha:{session_id}:session.started",
                    session_id=session_id,
                    kind="session.started",
                    payload={
                        "provider": self.provider,
                        "source": self.provider,
                        "title": title,
                        "project_root": repo,
                        "workspace_hint": workspace_hint,
                        "terminal_app": "GitHub",
                    },
                    ts=ts,
                )
            )
            events.append(
                EventEnvelope(
                    event_id=f"gha:{session_id}:task.started",
                    session_id=session_id,
                    kind="task.started",
                    payload={"task_id": task_id, "prompt": prompt},
                    ts=ts,
                    task_id=task_id,
                )
            )

        attempt = run.get("run_attempt") or 1
        if mapped == "cancelled":
            # The daemon store has no task.cancelled handler; session.ended
            # transitions the tracked session/task to a cancelled terminal state.
            events.append(
                EventEnvelope(
                    event_id=f"gha:{session_id}:session.ended:cancelled:{attempt}",
                    session_id=session_id,
                    kind="session.ended",
                    payload={"reason": "cancelled"},
                    ts=ts,
                )
            )
            return events

        terminal_kind = TERMINAL_EVENT_KINDS.get(mapped)
        if terminal_kind:
            conclusion = str(run.get("conclusion") or mapped)
            if terminal_kind == "task.completed":
                terminal_payload: dict[str, Any] = {"task_id": task_id, "summary": prompt}
            else:
                terminal_payload = {
                    "task_id": task_id,
                    "error_code": conclusion,
                    "error_message": prompt,
                }
            events.append(
                EventEnvelope(
                    event_id=f"gha:{session_id}:{terminal_kind}:{mapped}:{attempt}",
                    session_id=session_id,
                    kind=terminal_kind,
                    payload=terminal_payload,
                    ts=ts,
                    task_id=task_id,
                )
            )
        return events

    def poll_once(self, cfg: GitHubActionsConfig, now_ts: float | None = None) -> list[EventEnvelope]:
        if not cfg.enabled or not cfg.repos:
            return []
        client = self._client_for(cfg)
        events: list[EventEnvelope] = []

        for repo in cfg.repos:
            runs = client.fetch_workflow_runs(repo, per_page=cfg.per_page)
            if runs is None:
                continue
            first_seed = repo not in self._seeded_repos
            if first_seed:
                self._seeded_repos.add(repo)
            for index, run in enumerate(runs):
                if run.get("id") is None:
                    continue
                mapped = map_run_status(run.get("status"), run.get("conclusion"))
                key = self._run_key(repo, run)
                previous = self._run_states.get(key)
                self._run_states[key] = mapped

                if first_seed:
                    if previous is not None:
                        continue
                    emit_start = mapped == "running" or index == 0
                    if not emit_start:
                        continue
                    events.extend(self._build_events(repo, run, mapped, include_start=True))
                    continue

                if previous is None:
                    events.extend(self._build_events(repo, run, mapped, include_start=True))
                    continue
                if mapped == previous:
                    continue
                if mapped in TERMINAL_MAPPED_STATES:
                    events.extend(self._build_events(repo, run, mapped, include_start=False))
        return events
