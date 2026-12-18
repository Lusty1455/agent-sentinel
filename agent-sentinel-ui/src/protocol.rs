use serde::Deserialize;
use std::collections::HashMap;
use std::os::unix::fs::MetadataExt;
use std::path::{Path, PathBuf};
use std::time::{SystemTime, UNIX_EPOCH};

pub fn find_assets_dir() -> Option<PathBuf> {
    if let Ok(val) = std::env::var("AGENT_SENTINEL_ASSETS_DIR") {
        let p = PathBuf::from(val.trim());
        if !val.trim().is_empty() && p.is_dir() {
            return Some(p);
        }
    }

    if let Ok(exe) = std::env::current_exe() {
        if let Some(bin_dir) = exe.parent() {
            for rel in [
                "../share/agent-sentinel/assets",
                "../../assets",
                "../../../assets",
            ] {
                let p = bin_dir.join(rel);
                if p.is_dir() {
                    return Some(p);
                }
            }
        }
    }

    if let Ok(xdg_data) = std::env::var("XDG_DATA_HOME") {
        if !xdg_data.trim().is_empty() {
            let p = PathBuf::from(&xdg_data).join("agent-sentinel/assets");
            if p.is_dir() {
                return Some(p);
            }
        }
    }

    if let Ok(home) = std::env::var("HOME") {
        if !home.trim().is_empty() {
            let p = PathBuf::from(&home).join(".local/share/agent-sentinel/assets");
            if p.is_dir() {
                return Some(p);
            }
        }
    }

    let sys_dir = Path::new("/usr/share/agent-sentinel/assets");
    if sys_dir.is_dir() {
        return Some(sys_dir.to_path_buf());
    }

    let dev_assets = Path::new(concat!(env!("CARGO_MANIFEST_DIR"), "/../assets"));
    if dev_assets.is_dir() {
        return Some(dev_assets.to_path_buf());
    }

    None
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(default)]
pub struct Session {
    pub session_id: String,
    pub provider: String,
    pub project_root: Option<String>,
    pub title: String,
    pub status: String,
    pub current_task_id: Option<String>,
    pub workspace_hint: Option<String>,
    pub terminal_app: Option<String>,
    pub terminal_pid: Option<i64>,
    pub terminal_pane: Option<String>,
    pub terminal_socket: Option<String>,
    pub cli_pid: Option<i64>,
    pub created_at: String,
    pub updated_at: String,
    pub last_event_at: String,
    pub ended_at: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(default)]
pub struct Task {
    pub task_id: String,
    pub session_id: String,
    pub prompt: Option<String>,
    pub status: String,
    pub started_at: Option<String>,
    pub ended_at: Option<String>,
    pub error_code: Option<String>,
    pub error_message: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(default)]
pub struct Interaction {
    pub interaction_id: String,
    pub session_id: String,
    pub task_id: Option<String>,
    #[serde(rename = "type")]
    pub kind: String,
    pub prompt_text: String,
    pub options: Option<Vec<String>>,
    pub state: String,
    pub asked_at: String,
    pub answered_at: Option<String>,
    pub answer_payload: Option<serde_json::Value>,
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(default)]
pub struct ActivityEvent {
    pub event_id: String,
    pub session_id: String,
    pub kind: String,
    pub payload: serde_json::Value,
    pub ts: String,
    pub task_id: Option<String>,
    pub seq: Option<i64>,
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(default)]
pub struct DerivedSessionState {
    pub session_id: String,
    pub effective_status: String,
    pub current_task_id: Option<String>,
    pub pending_interaction_id: Option<String>,
    pub pending_interaction_kind: Option<String>,
    pub active_tool_name: Option<String>,
    pub active_tool_status: Option<String>,
    pub last_user_prompt: Option<String>,
    pub last_assistant_message: Option<String>,
    pub last_activity_kind: Option<String>,
    pub last_activity_at: Option<String>,
    pub completion_pending: bool,
    pub completion_enqueued_at: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(default)]
pub struct IslandSurfaceState {
    pub surface: String,
    pub active_session_id: Option<String>,
    pub active_task_id: Option<String>,
    pub active_interaction_id: Option<String>,
    pub status: String,
    pub auto_reveal: bool,
    pub approval_queue: Vec<String>,
    pub question_queue: Vec<String>,
    pub completion_queue: Vec<String>,
    pub rotation_queue: Vec<String>,
    pub updated_at: Option<String>,
}

#[derive(Debug, Clone, Deserialize, Default)]
#[serde(default)]
pub struct Snapshot {
    pub sessions: Vec<Session>,
    pub tasks: Vec<Task>,
    pub interactions: Vec<Interaction>,
    pub activities: Vec<ActivityEvent>,
    pub session_states: Vec<DerivedSessionState>,
    pub island_state: Option<IslandSurfaceState>,
    pub next_seq: Option<i64>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct DaemonEnvelope {
    pub kind: String,
    #[serde(default)]
    pub payload: serde_json::Value,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FilterTab {
    All,
    Running,
    Waiting,
    Completed,
}

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct TabCounts {
    pub all: usize,
    pub running: usize,
    pub waiting: usize,
    pub completed: usize,
}

#[derive(Debug, Clone)]
pub struct SessionCardView {
    pub session_id: String,
    pub provider_key: String,
    pub provider_label: String,
    pub project_name: String,
    pub title: String,
    pub user_input: String,
    pub effective_status: String,
    pub summary_text: String,
    pub updated_at: String,
    pub terminal_app: Option<String>,
    pub terminal_pid: Option<i64>,
    pub elapsed_label: String,
    pub open_interaction: Option<Interaction>,
    pub can_acknowledge_clear: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum PopupTrigger {
    None,
    InteractiveApproval { interaction_id: String },
    Toast { session_ids: Vec<String> },
}

fn current_uid() -> u32 {
    std::fs::metadata("/proc/self")
        .map(|m| m.uid())
        .unwrap_or(1000)
}

fn runtime_dir() -> PathBuf {
    if let Ok(dir) = std::env::var("XDG_RUNTIME_DIR") {
        if !dir.is_empty() {
            return PathBuf::from(dir);
        }
    }
    PathBuf::from(format!("/tmp/agent-sentinel-{}", current_uid()))
}

pub fn default_daemon_socket_path() -> PathBuf {
    runtime_dir().join("agent-sentineld.sock")
}

pub fn default_control_socket_path() -> PathBuf {
    runtime_dir().join("agent-sentinel-ui.sock")
}

pub fn default_status_file_path() -> PathBuf {
    runtime_dir().join("agent-sentinel-status.json")
}

pub fn provider_display_name(provider: &str, terminal_app: Option<&str>) -> String {
    let p = provider.trim().to_ascii_lowercase();
    match p.as_str() {
        "agy" | "antigravity" => "Antigravity".to_string(),
        "claude" | "claude-code" => "Claude".to_string(),
        "codex" => "Codex".to_string(),
        "opencode" => "OpenCode".to_string(),
        "pi" => "Pi".to_string(),
        "gemini" => "Gemini".to_string(),
        "cursor" => "Cursor".to_string(),
        "agents-spy" => "Agents Spy".to_string(),
        "github-actions" | "github_actions" => "GitHub Actions".to_string(),
        "" => terminal_app
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .unwrap_or("Agent")
            .to_string(),
        _ => provider.trim().to_string(),
    }
}

pub fn icon_path_for_provider(provider_key: &str, terminal_app: Option<&str>) -> Option<PathBuf> {
    let assets_dir = find_assets_dir()?;
    let key = provider_key.trim().to_ascii_lowercase();
    let mut candidates: Vec<PathBuf> = Vec::new();
    let provider_dir = assets_dir.join("provider-icons");
    let icons_dir = assets_dir.join("icons");

    match key.as_str() {
        "agy" | "antigravity" => {
            candidates.push(provider_dir.join("antigravity.svg"));
            candidates.push(icons_dir.join("antigravity.svg"));
            candidates.push(provider_dir.join("agy.svg"));
        }
        "claude" => {
            candidates.push(provider_dir.join("claude.svg"));
            candidates.push(provider_dir.join("claudecode.svg"));
        }
        "claude-code" | "claudecode" => {
            candidates.push(provider_dir.join("claudecode.svg"));
            candidates.push(provider_dir.join("claude.svg"));
        }
        "codex" | "openai" => {
            candidates.push(provider_dir.join("openai.svg"));
            candidates.push(provider_dir.join("codex.svg"));
        }
        "opencode" => {
            candidates.push(provider_dir.join("opencode.svg"));
        }
        "pi" => {
            candidates.push(provider_dir.join("pi.png"));
            candidates.push(provider_dir.join("pi-agent-desktop.png"));
        }
        "gemini" => {
            candidates.push(provider_dir.join("gemini.svg"));
        }
        "cursor" => {
            candidates.push(provider_dir.join("cursor.svg"));
        }
        "agents-spy" => {
            candidates.push(provider_dir.join("agents-spy.svg"));
        }
        "github-actions" | "github_actions" | "github" => {
            candidates.push(provider_dir.join("github.svg"));
        }
        _ => {}
    }

    if let Some(term) = terminal_app.map(str::trim) {
        if term.to_ascii_lowercase().contains("kitty") {
            candidates.push(provider_dir.join("kitty.svg"));
        }
    }
    candidates.push(provider_dir.join("terminal.svg"));
    candidates.push(provider_dir.join("other.svg"));

    candidates.into_iter().find(|p| p.is_file())
}

fn days_from_civil(year: i64, month: i64, day: i64) -> i64 {
    let y = if month <= 2 { year - 1 } else { year };
    let era = if y >= 0 { y } else { y - 399 } / 400;
    let yoe = y - era * 400;
    let m = month + if month > 2 { -3 } else { 9 };
    let doy = (153 * m + 2) / 5 + day - 1;
    let doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    era * 146_097 + doe - 719_468
}

pub fn parse_iso_utc_epoch_secs(iso: &str) -> Option<i64> {
    let s = iso.trim();
    if s.len() < 19 {
        return None;
    }
    let bytes = s.as_bytes();
    if bytes[4] != b'-' || bytes[7] != b'-' || (bytes[10] != b'T' && bytes[10] != b' ') {
        return None;
    }
    let year: i64 = s[0..4].parse().ok()?;
    let month: i64 = s[5..7].parse().ok()?;
    let day: i64 = s[8..10].parse().ok()?;
    let hour: i64 = s[11..13].parse().ok()?;
    let min: i64 = s[14..16].parse().ok()?;
    let sec: i64 = s[17..19].parse().ok()?;

    if !(1..=12).contains(&month) || !(1..=31).contains(&day) || hour > 23 || min > 59 || sec > 60 {
        return None;
    }

    let mut tz_offset_secs: i64 = 0;
    let rest = &s[19..];
    if let Some(pos) = rest.find(['+', '-']) {
        let sign = if &rest[pos..=pos] == "+" { 1 } else { -1 };
        let tz = &rest[pos + 1..];
        let parts: Vec<&str> = tz.split(':').collect();
        if let Some(h_str) = parts.first() {
            if let Ok(th) = h_str.get(0..2).unwrap_or(h_str).parse::<i64>() {
                let tm = parts
                    .get(1)
                    .and_then(|m| m.get(0..2).unwrap_or(m).parse::<i64>().ok())
                    .unwrap_or(0);
                tz_offset_secs = sign * (th * 3600 + tm * 60);
            }
        }
    }

    let days = days_from_civil(year, month, day);
    Some(days * 86_400 + hour * 3600 + min * 60 + sec - tz_offset_secs)
}

pub fn format_elapsed_label(updated_at: &str, now_epoch_secs: i64) -> String {
    let Some(ts_secs) = parse_iso_utc_epoch_secs(updated_at) else {
        return String::new();
    };
    let diff = (now_epoch_secs - ts_secs).max(0);
    if diff < 60 {
        "<1m".to_string()
    } else if diff < 3600 {
        format!("{}m", diff / 60)
    } else if diff < 86_400 {
        format!("{}h", diff / 3600)
    } else {
        format!("{}d", diff / 86_400)
    }
}

pub fn status_priority(status: &str) -> u8 {
    match status {
        "waiting_approval" => 0,
        "waiting_answer" => 1,
        "running" => 2,
        "failed" | "error" => 3,
        "completed" => 4,
        "cancelled" => 5,
        "idle" => 6,
        _ => 9,
    }
}

fn non_empty(value: Option<&str>) -> Option<String> {
    value
        .map(str::trim)
        .filter(|s| !s.is_empty())
        .map(ToOwned::to_owned)
}

fn latest_task_for_session<'a>(session: &Session, tasks: &'a [Task]) -> Option<&'a Task> {
    if let Some(current_id) = session.current_task_id.as_deref() {
        if let Some(found) = tasks.iter().find(|t| t.task_id == current_id) {
            return Some(found);
        }
    }
    tasks
        .iter()
        .filter(|t| t.session_id == session.session_id)
        .max_by(|a, b| a.started_at.cmp(&b.started_at))
}

fn latest_activity_for_session<'a>(
    session_id: &str,
    activities: &'a [ActivityEvent],
) -> Option<&'a ActivityEvent> {
    activities
        .iter()
        .rev()
        .find(|act| act.session_id == session_id)
}

fn resolve_summary_text(
    effective_status: &str,
    open_interaction: Option<&Interaction>,
    state: Option<&DerivedSessionState>,
    task: Option<&Task>,
    activity: Option<&ActivityEvent>,
) -> String {
    if let Some(inter) = open_interaction {
        if let Some(prompt) = non_empty(Some(inter.prompt_text.as_str())) {
            return prompt;
        }
        return if inter.kind == "question" {
            "等待你的回答以继续执行".to_string()
        } else {
            "需要审批以继续执行".to_string()
        };
    }

    if matches!(effective_status, "failed" | "error") {
        if let Some(msg) = task.and_then(|t| non_empty(t.error_message.as_deref())) {
            return msg;
        }
        if let Some(msg) = activity.and_then(|a| {
            a.payload
                .get("error_message")
                .and_then(|v| v.as_str())
                .and_then(|s| non_empty(Some(s)))
        }) {
            return msg;
        }
        return "任务执行失败".to_string();
    }

    if effective_status == "running" {
        if let Some(tool) = state.and_then(|s| non_empty(s.active_tool_name.as_deref())) {
            return format!("正在调用 {tool}...");
        }
        if let Some(headline) = activity.and_then(|a| {
            a.payload
                .get("headline")
                .and_then(|v| v.as_str())
                .and_then(|s| non_empty(Some(s)))
        }) {
            return headline;
        }
        return "思考与生成中...".to_string();
    }

    if let Some(msg) = state.and_then(|s| non_empty(s.last_assistant_message.as_deref())) {
        return msg;
    }

    if let Some(msg) = task.and_then(|t| non_empty(t.prompt.as_deref())) {
        return msg;
    }

    match effective_status {
        "completed" => "任务就绪".to_string(),
        "cancelled" => "已暂停，等待继续".to_string(),
        _ => "等待下一步指令".to_string(),
    }
}

pub fn project_cards(snapshot: &Snapshot, tab: FilterTab) -> (Vec<SessionCardView>, TabCounts) {
    let now_secs = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs() as i64)
        .unwrap_or(0);

    let state_by_id: HashMap<&str, &DerivedSessionState> = snapshot
        .session_states
        .iter()
        .map(|s| (s.session_id.as_str(), s))
        .collect();

    let mut open_interactions_by_session: HashMap<&str, &Interaction> = HashMap::new();
    for interaction in &snapshot.interactions {
        if interaction.state == "open" {
            open_interactions_by_session
                .entry(interaction.session_id.as_str())
                .and_modify(|existing| {
                    if interaction.asked_at > existing.asked_at {
                        *existing = interaction;
                    }
                })
                .or_insert(interaction);
        }
    }

    let mut counts = TabCounts::default();
    let mut cards = Vec::new();

    for session in &snapshot.sessions {
        if session
            .ended_at
            .as_deref()
            .is_some_and(|s| !s.trim().is_empty())
        {
            continue;
        }

        let state = state_by_id.get(session.session_id.as_str()).copied();
        let open_interaction = open_interactions_by_session
            .get(session.session_id.as_str())
            .copied();

        let effective_status = if let Some(inter) = open_interaction {
            if inter.kind == "question" {
                "waiting_answer".to_string()
            } else {
                "waiting_approval".to_string()
            }
        } else if let Some(st) = state.and_then(|s| non_empty(Some(s.effective_status.as_str()))) {
            st
        } else if !session.status.trim().is_empty() {
            session.status.trim().to_string()
        } else {
            "idle".to_string()
        };

        counts.all += 1;
        match effective_status.as_str() {
            "running" => counts.running += 1,
            "waiting_approval" | "waiting_answer" => counts.waiting += 1,
            "completed" | "failed" | "error" | "cancelled" => counts.completed += 1,
            _ => {}
        }

        let matches_tab = match tab {
            FilterTab::All => true,
            FilterTab::Running => effective_status == "running",
            FilterTab::Waiting => {
                matches!(
                    effective_status.as_str(),
                    "waiting_approval" | "waiting_answer"
                )
            }
            FilterTab::Completed => matches!(
                effective_status.as_str(),
                "completed" | "failed" | "error" | "cancelled"
            ),
        };
        if !matches_tab {
            continue;
        }

        let provider_key = session.provider.trim().to_ascii_lowercase();
        let provider_label =
            provider_display_name(&session.provider, session.terminal_app.as_deref());
        let project_name = session
            .project_root
            .as_deref()
            .and_then(|p| Path::new(p).file_name())
            .and_then(|n| n.to_str())
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(ToOwned::to_owned)
            .unwrap_or_else(|| provider_label.clone());

        let task = latest_task_for_session(session, &snapshot.tasks);
        let activity = latest_activity_for_session(&session.session_id, &snapshot.activities);
        let summary_text =
            resolve_summary_text(&effective_status, open_interaction, state, task, activity);

        let title = if session.title.trim().is_empty() {
            "等待下一步指令".to_string()
        } else {
            session.title.trim().to_string()
        };

        let user_input = state
            .and_then(|s| non_empty(s.last_user_prompt.as_deref()))
            .or_else(|| task.and_then(|t| non_empty(t.prompt.as_deref())))
            .unwrap_or_else(|| title.clone());

        let updated_at = if !session.updated_at.trim().is_empty() {
            session.updated_at.clone()
        } else {
            session.last_event_at.clone()
        };

        let elapsed_label = format_elapsed_label(&updated_at, now_secs);

        let can_acknowledge_clear = matches!(
            effective_status.as_str(),
            "completed" | "failed" | "error" | "cancelled"
        );

        cards.push(SessionCardView {
            session_id: session.session_id.clone(),
            provider_key,
            provider_label,
            project_name,
            title,
            user_input,
            effective_status,
            summary_text,
            updated_at,
            terminal_app: session.terminal_app.clone(),
            terminal_pid: session.terminal_pid,
            elapsed_label,
            open_interaction: open_interaction.cloned(),
            can_acknowledge_clear,
        });
    }

    cards.sort_by(|a, b| {
        status_priority(&a.effective_status)
            .cmp(&status_priority(&b.effective_status))
            .then_with(|| b.updated_at.cmp(&a.updated_at))
            .then_with(|| a.session_id.cmp(&b.session_id))
    });

    (cards, counts)
}

pub fn first_open_approval(snapshot: &Snapshot) -> Option<Interaction> {
    let active_sessions: std::collections::HashSet<&str> = snapshot
        .sessions
        .iter()
        .filter(|s| s.ended_at.as_deref().is_none_or(|e| e.trim().is_empty()))
        .map(|s| s.session_id.as_str())
        .collect();

    snapshot
        .interactions
        .iter()
        .filter(|i| {
            i.state == "open"
                && i.kind == "approval"
                && active_sessions.contains(i.session_id.as_str())
        })
        .min_by(|a, b| {
            a.asked_at
                .cmp(&b.asked_at)
                .then_with(|| a.interaction_id.cmp(&b.interaction_id))
        })
        .cloned()
}

pub fn first_auto_reveal_interaction(snapshot: &Snapshot) -> Option<Interaction> {
    let active_sessions: std::collections::HashSet<&str> = snapshot
        .sessions
        .iter()
        .filter(|s| s.ended_at.as_deref().is_none_or(|e| e.trim().is_empty()))
        .map(|s| s.session_id.as_str())
        .collect();

    snapshot
        .interactions
        .iter()
        .filter(|i| {
            i.state == "open"
                && matches!(i.kind.as_str(), "approval" | "question")
                && active_sessions.contains(i.session_id.as_str())
        })
        .min_by(|a, b| {
            a.asked_at
                .cmp(&b.asked_at)
                .then_with(|| a.interaction_id.cmp(&b.interaction_id))
        })
        .cloned()
}

pub fn find_niri_socket_path() -> Option<PathBuf> {
    if let Ok(sock) = std::env::var("NIRI_SOCKET") {
        let p = PathBuf::from(&sock);
        if !sock.trim().is_empty() && p.exists() {
            return Some(p);
        }
    }
    let dir = runtime_dir();
    let entries = std::fs::read_dir(&dir).ok()?;
    entries
        .filter_map(|e| e.ok())
        .map(|e| e.path())
        .filter(|p| {
            p.file_name()
                .and_then(|n| n.to_str())
                .is_some_and(|n| n.starts_with("niri.") && n.ends_with(".sock"))
        })
        .max_by_key(|p| {
            p.metadata()
                .and_then(|m| m.modified())
                .unwrap_or(SystemTime::UNIX_EPOCH)
        })
}

pub fn is_focused_on_agent_window(session: &Session) -> bool {
    let mut cmd = std::process::Command::new("niri");
    cmd.args(["msg", "-j", "focused-window"]);
    if let Some(sock) = find_niri_socket_path() {
        cmd.env("NIRI_SOCKET", sock);
    }
    let Ok(output) = cmd.output() else {
        return false;
    };
    if !output.status.success() {
        return false;
    }
    let Ok(val) = serde_json::from_slice::<serde_json::Value>(&output.stdout) else {
        return false;
    };
    let focused_pid = val.get("pid").and_then(|v| v.as_i64());
    let focused_app = val
        .get("app_id")
        .and_then(|v| v.as_str())
        .unwrap_or("")
        .to_ascii_lowercase();

    if let (Some(spid), Some(fpid)) = (session.terminal_pid, focused_pid) {
        if spid == fpid {
            return true;
        }
    }
    if let Some(tapp) = session
        .terminal_app
        .as_deref()
        .map(str::trim)
        .filter(|s| !s.is_empty())
    {
        let tapp_l = tapp.to_ascii_lowercase();
        if !focused_app.is_empty()
            && (focused_app.contains(&tapp_l) || tapp_l.contains(&focused_app))
        {
            return true;
        }
    }
    false
}

pub fn detect_popup_trigger<F>(
    prev_statuses: &HashMap<String, String>,
    snapshot: &Snapshot,
    initial_loaded: bool,
    last_revealed_interaction_id: Option<&str>,
    popup_on_complete: bool,
    popup_on_interrupt_unfocused: bool,
    mut is_agent_focused_fn: F,
) -> PopupTrigger
where
    F: FnMut(&Session) -> bool,
{
    if let Some(inter) = first_auto_reveal_interaction(snapshot) {
        if last_revealed_interaction_id != Some(inter.interaction_id.as_str()) {
            return PopupTrigger::InteractiveApproval {
                interaction_id: inter.interaction_id,
            };
        }
    }

    if !initial_loaded {
        return PopupTrigger::None;
    }

    let state_by_id: HashMap<&str, &str> = snapshot
        .session_states
        .iter()
        .map(|s| (s.session_id.as_str(), s.effective_status.as_str()))
        .collect();

    let mut open_interactions_by_session: HashMap<&str, &str> = HashMap::new();
    for interaction in &snapshot.interactions {
        if interaction.state == "open" {
            open_interactions_by_session
                .insert(interaction.session_id.as_str(), interaction.kind.as_str());
        }
    }

    let mut toast_sessions: Vec<String> = Vec::new();
    for session in &snapshot.sessions {
        if session
            .ended_at
            .as_deref()
            .is_some_and(|e| !e.trim().is_empty())
        {
            continue;
        }

        let effective =
            if let Some(kind) = open_interactions_by_session.get(session.session_id.as_str()) {
                if *kind == "question" {
                    "waiting_answer"
                } else {
                    "waiting_approval"
                }
            } else if let Some(st) = state_by_id
                .get(session.session_id.as_str())
                .copied()
                .filter(|s| !s.trim().is_empty())
            {
                st.trim()
            } else if !session.status.trim().is_empty() {
                session.status.trim()
            } else {
                "idle"
            };

        let prev = prev_statuses.get(&session.session_id).map(String::as_str);
        match effective {
            "completed" => {
                if popup_on_complete
                    && matches!(
                        prev,
                        None | Some("running" | "waiting_approval" | "waiting_answer")
                    )
                {
                    toast_sessions.push(session.session_id.clone());
                }
            }
            "failed" | "error" | "cancelled"
                if popup_on_interrupt_unfocused
                    && matches!(
                        prev,
                        Some("running" | "waiting_approval" | "waiting_answer")
                    )
                    && !is_agent_focused_fn(session) =>
            {
                toast_sessions.push(session.session_id.clone());
            }
            _ => {}
        }
    }

    if toast_sessions.is_empty() {
        PopupTrigger::None
    } else {
        PopupTrigger::Toast {
            session_ids: toast_sessions,
        }
    }
}

pub fn filter_snapshot_for_notifications<F>(snapshot: &Snapshot, mut is_enabled: F) -> Snapshot
where
    F: FnMut(&str) -> bool,
{
    let allowed_sessions: std::collections::HashSet<&str> = snapshot
        .sessions
        .iter()
        .filter(|s| is_enabled(&s.provider))
        .map(|s| s.session_id.as_str())
        .collect();

    Snapshot {
        sessions: snapshot
            .sessions
            .iter()
            .filter(|s| allowed_sessions.contains(s.session_id.as_str()))
            .cloned()
            .collect(),
        tasks: snapshot
            .tasks
            .iter()
            .filter(|t| allowed_sessions.contains(t.session_id.as_str()))
            .cloned()
            .collect(),
        interactions: snapshot
            .interactions
            .iter()
            .filter(|i| allowed_sessions.contains(i.session_id.as_str()))
            .cloned()
            .collect(),
        activities: snapshot
            .activities
            .iter()
            .filter(|a| allowed_sessions.contains(a.session_id.as_str()))
            .cloned()
            .collect(),
        session_states: snapshot
            .session_states
            .iter()
            .filter(|st| allowed_sessions.contains(st.session_id.as_str()))
            .cloned()
            .collect(),
        island_state: snapshot.island_state.clone(),
        next_seq: snapshot.next_seq,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample_snapshot() -> Snapshot {
        Snapshot {
            sessions: vec![
                Session {
                    session_id: "s-ended".into(),
                    provider: "pi".into(),
                    status: "completed".into(),
                    ended_at: Some("2026-12-01T00:00:00Z".into()),
                    ..Default::default()
                },
                Session {
                    session_id: "s-run".into(),
                    provider: "agy".into(),
                    project_root: Some("/tmp/projects/agent-sentinel".into()),
                    title: "Fix watcher".into(),
                    status: "running".into(),
                    terminal_app: Some("antigravity".into()),
                    terminal_pid: Some(3049),
                    updated_at: "2026-12-01T01:00:00Z".into(),
                    ..Default::default()
                },
                Session {
                    session_id: "s-wait".into(),
                    provider: "claude".into(),
                    project_root: Some("/tmp/projects/alpha".into()),
                    title: "Run cargo test".into(),
                    status: "waiting_approval".into(),
                    updated_at: "2026-12-01T00:59:00Z".into(),
                    ..Default::default()
                },
                Session {
                    session_id: "s-done".into(),
                    provider: "codex".into(),
                    project_root: Some("/tmp/projects/beta".into()),
                    title: "Refactor UI".into(),
                    status: "completed".into(),
                    updated_at: "2026-12-01T00:50:00Z".into(),
                    ..Default::default()
                },
            ],
            tasks: vec![],
            interactions: vec![Interaction {
                interaction_id: "int-1".into(),
                session_id: "s-wait".into(),
                kind: "approval".into(),
                prompt_text: "Allow bash command?".into(),
                state: "open".into(),
                asked_at: "2026-12-01T00:59:00Z".into(),
                ..Default::default()
            }],
            activities: vec![],
            session_states: vec![
                DerivedSessionState {
                    session_id: "s-run".into(),
                    effective_status: "running".into(),
                    active_tool_name: Some("read_file".into()),
                    ..Default::default()
                },
                DerivedSessionState {
                    session_id: "s-done".into(),
                    effective_status: "completed".into(),
                    last_assistant_message: Some("All checks passed.".into()),
                    ..Default::default()
                },
            ],
            island_state: None,
            next_seq: Some(12),
        }
    }

    #[test]
    fn projects_and_sorts_cards_with_tab_counts() {
        let snap = sample_snapshot();
        let (cards, counts) = project_cards(&snap, FilterTab::All);

        assert_eq!(counts.all, 3);
        assert_eq!(counts.running, 1);
        assert_eq!(counts.waiting, 1);
        assert_eq!(counts.completed, 1);

        assert_eq!(cards.len(), 3);
        assert_eq!(cards[0].session_id, "s-wait");
        assert_eq!(cards[0].summary_text, "Allow bash command?");
        assert_eq!(cards[1].session_id, "s-run");
        assert_eq!(cards[1].provider_label, "Antigravity");
        assert_eq!(cards[1].terminal_pid, Some(3049));
        assert_eq!(cards[1].project_name, "agent-sentinel");
        assert_eq!(cards[1].summary_text, "正在调用 read_file...");
        assert_eq!(cards[2].session_id, "s-done");
        assert_eq!(cards[2].summary_text, "All checks passed.");
        assert!(cards[2].can_acknowledge_clear);

        let (waiting_only, _) = project_cards(&snap, FilterTab::Waiting);
        assert_eq!(waiting_only.len(), 1);
        assert_eq!(waiting_only[0].session_id, "s-wait");
    }

    #[test]
    fn formats_elapsed_label_and_resolves_icons() {
        let base = parse_iso_utc_epoch_secs("2026-12-01T02:00:00Z").unwrap();
        assert_eq!(format_elapsed_label("2026-12-01T01:59:40Z", base), "<1m");
        assert_eq!(format_elapsed_label("2026-12-01T01:55:00Z", base), "5m");
        assert_eq!(format_elapsed_label("2026-12-01T00:00:00Z", base), "2h");
        assert_eq!(format_elapsed_label("2026-11-30T01:00:00Z", base), "1d");

        let agy_icon = icon_path_for_provider("agy", Some("antigravity")).unwrap();
        assert!(agy_icon.ends_with("antigravity.svg"));
        let claude_icon = icon_path_for_provider("claude", None).unwrap();
        assert!(claude_icon.ends_with("claude.svg"));
        let cc_icon = icon_path_for_provider("claude-code", None).unwrap();
        assert!(cc_icon.ends_with("claudecode.svg"));
        let codex_icon = icon_path_for_provider("codex", None).unwrap();
        assert!(codex_icon.ends_with("openai.svg"));
        let gemini_icon = icon_path_for_provider("gemini", None).unwrap();
        assert!(gemini_icon.ends_with("gemini.svg"));
    }

    #[test]
    fn popup_trigger_rules_for_complete_and_unfocused_interrupt() {
        let mut prev = HashMap::new();
        prev.insert("s1".into(), "running".into());

        // 1. Completion pops regardless of agent focus
        let snap_done = Snapshot {
            sessions: vec![Session {
                session_id: "s1".into(),
                provider: "agy".into(),
                status: "completed".into(),
                ..Default::default()
            }],
            ..Default::default()
        };
        let res_done = detect_popup_trigger(&prev, &snap_done, true, None, true, true, |_| true);
        assert_eq!(
            res_done,
            PopupTrigger::Toast {
                session_ids: vec!["s1".into()]
            }
        );

        // 2. Interruption pops when focused on non-agent window (is_focused = false)
        let snap_fail = Snapshot {
            sessions: vec![Session {
                session_id: "s1".into(),
                provider: "agy".into(),
                status: "cancelled".into(),
                ..Default::default()
            }],
            ..Default::default()
        };
        let res_unfocused =
            detect_popup_trigger(&prev, &snap_fail, true, None, true, true, |_| false);
        assert_eq!(
            res_unfocused,
            PopupTrigger::Toast {
                session_ids: vec!["s1".into()]
            }
        );

        // 3. Interruption does NOT pop when already focused on agent window
        let res_focused = detect_popup_trigger(&prev, &snap_fail, true, None, true, true, |_| true);
        assert_eq!(res_focused, PopupTrigger::None);
    }

    #[test]
    fn filters_disabled_providers_from_notification_snapshot() {
        let snap = Snapshot {
            sessions: vec![
                Session {
                    session_id: "s-agy".into(),
                    provider: "agy".into(),
                    status: "completed".into(),
                    ..Default::default()
                },
                Session {
                    session_id: "s-cli".into(),
                    provider: "gemini".into(),
                    status: "completed".into(),
                    ..Default::default()
                },
            ],
            ..Default::default()
        };
        let filtered = filter_snapshot_for_notifications(&snap, |p| p == "agy");
        assert_eq!(filtered.sessions.len(), 1);
        assert_eq!(filtered.sessions[0].session_id, "s-agy");
    }

    #[test]
    fn github_actions_display_name_and_icon_resolution() {
        assert_eq!(
            provider_display_name("github-actions", None),
            "GitHub Actions"
        );
        assert_eq!(
            provider_display_name("github_actions", None),
            "GitHub Actions"
        );
        let icon = icon_path_for_provider("github-actions", None)
            .expect("github-actions icon should resolve");
        assert_eq!(
            icon,
            icon_path_for_provider("github_actions", None).unwrap()
        );
        assert_eq!(icon, icon_path_for_provider("github", None).unwrap());
        let assets = find_assets_dir().expect("assets dir");
        if assets.join("provider-icons/github.svg").is_file() {
            assert!(icon.ends_with("provider-icons/github.svg"), "got {icon:?}");
        } else {
            // Installed asset copies without github.svg fall back to terminal.svg.
            assert!(
                icon.ends_with("provider-icons/terminal.svg"),
                "got {icon:?}"
            );
        }
    }

    #[test]
    fn filters_github_actions_when_disabled() {
        let snap = Snapshot {
            sessions: vec![
                Session {
                    session_id: "s-gha".into(),
                    provider: "github-actions".into(),
                    status: "completed".into(),
                    ..Default::default()
                },
                Session {
                    session_id: "s-agy".into(),
                    provider: "agy".into(),
                    status: "completed".into(),
                    ..Default::default()
                },
            ],
            ..Default::default()
        };
        let disabled = filter_snapshot_for_notifications(&snap, |p| p != "github-actions");
        assert_eq!(disabled.sessions.len(), 1);
        assert_eq!(disabled.sessions[0].session_id, "s-agy");

        let enabled = filter_snapshot_for_notifications(&snap, |_| true);
        assert_eq!(enabled.sessions.len(), 2);
    }
}
