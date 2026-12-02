use crate::protocol::{find_assets_dir, Snapshot};
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SoundKind {
    Complete,
    Attention,
    Error,
}

impl SoundKind {
    pub fn from_cli_arg(arg: &str) -> Option<Self> {
        match arg.trim().to_ascii_lowercase().as_str() {
            "complete" | "completed" | "done" => Some(Self::Complete),
            "attention" | "approval" | "waiting" | "question" => Some(Self::Attention),
            "error" | "fail" | "failed" => Some(Self::Error),
            _ => None,
        }
    }

    fn override_stem(self) -> &'static str {
        match self {
            Self::Complete => "complete",
            Self::Attention => "attention",
            Self::Error => "error",
        }
    }

    fn bundled_filename(self) -> &'static str {
        match self {
            Self::Complete => "agent-sentinel-complete.wav",
            Self::Attention => "agent-sentinel-attention.wav",
            Self::Error => "agent-sentinel-error.wav",
        }
    }
}

fn user_override_dir() -> Option<PathBuf> {
    if let Ok(cfg) = std::env::var("XDG_CONFIG_HOME") {
        if !cfg.trim().is_empty() {
            return Some(PathBuf::from(cfg).join("agent-sentinel/sounds"));
        }
    }
    if let Ok(home) = std::env::var("HOME") {
        if !home.trim().is_empty() {
            return Some(PathBuf::from(home).join(".config/agent-sentinel/sounds"));
        }
    }
    None
}

pub fn resolve_sound_path(kind: SoundKind) -> Option<PathBuf> {
    if let Some(override_dir) = user_override_dir() {
        let stem = kind.override_stem();
        for ext in ["wav", "oga", "ogg"] {
            let cand = override_dir.join(format!("{stem}.{ext}"));
            if cand.is_file() {
                return Some(cand);
            }
        }
    }

    if let Some(assets_dir) = find_assets_dir() {
        let bundled = assets_dir.join("sounds").join(kind.bundled_filename());
        if bundled.is_file() {
            return Some(bundled);
        }
    }
    let system_sound = Path::new("/usr/share/agent-sentinel/sounds").join(kind.bundled_filename());
    if system_sound.is_file() {
        return Some(system_sound);
    }
    None
}

pub fn play_sound_sync(kind: SoundKind) -> Result<PathBuf, String> {
    if std::env::var("AGENT_SENTINEL_MUTE").is_ok_and(|v| v.trim() == "1") {
        return Err("AGENT_SENTINEL_MUTE=1 已启用，跳过播放".to_string());
    }
    let path = resolve_sound_path(kind)
        .ok_or_else(|| format!("未找到提示音文件: {}", kind.bundled_filename()))?;

    let pw_status = Command::new("/usr/bin/pw-play")
        .args(["--media-role", "Notification", "--volume", "0.72"])
        .arg(&path)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::piped())
        .output();

    match pw_status {
        Ok(out) if out.status.success() => Ok(path),
        Ok(out) => {
            let stderr = String::from_utf8_lossy(&out.stderr).trim().to_string();
            // Fallback to paplay if pw-play failed
            if let Ok(pa_out) = Command::new("/usr/bin/paplay")
                .arg(&path)
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status()
            {
                if pa_out.success() {
                    return Ok(path);
                }
            }
            Err(format!("pw-play exited with {}: {stderr}", out.status))
        }
        Err(_) => {
            let pa_status = Command::new("/usr/bin/paplay")
                .arg(&path)
                .stdin(Stdio::null())
                .stdout(Stdio::null())
                .stderr(Stdio::piped())
                .output()
                .map_err(|e| format!("无法启动 pw-play 或 paplay: {e}"))?;
            if pa_status.status.success() {
                return Ok(path);
            }
            let stderr = String::from_utf8_lossy(&pa_status.stderr)
                .trim()
                .to_string();
            Err(format!("paplay exited with {}: {stderr}", pa_status.status))
        }
    }
}

pub fn play_sound_async(kind: SoundKind) {
    if std::env::var("AGENT_SENTINEL_MUTE").is_ok_and(|v| v.trim() == "1") {
        return;
    }
    std::thread::Builder::new()
        .name("sentinel-sound".to_string())
        .spawn(move || {
            if let Err(err) = play_sound_sync(kind) {
                eprintln!("[agent-sentinel-ui] sound playback warning: {err}");
            }
        })
        .ok();
}

pub fn detect_transition_sound(
    prev: &HashMap<String, String>,
    snapshot: &Snapshot,
    initial_loaded: bool,
) -> (Option<SoundKind>, HashMap<String, String>) {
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

    let mut current_map: HashMap<String, String> = HashMap::new();
    let mut has_attention = false;
    let mut has_error = false;
    let mut has_complete = false;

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

        current_map.insert(session.session_id.clone(), effective.to_string());

        if !initial_loaded {
            continue;
        }

        let prev_status = prev.get(&session.session_id).map(String::as_str);
        match effective {
            "waiting_approval" | "waiting_answer" => {
                if prev_status != Some("waiting_approval") && prev_status != Some("waiting_answer")
                {
                    has_attention = true;
                }
            }
            "failed" | "error" => {
                if matches!(
                    prev_status,
                    Some("running" | "waiting_approval" | "waiting_answer")
                ) {
                    has_error = true;
                }
            }
            "completed" => {
                if matches!(
                    prev_status,
                    Some("running" | "waiting_approval" | "waiting_answer")
                ) {
                    has_complete = true;
                }
            }
            _ => {}
        }
    }

    if !initial_loaded {
        return (None, current_map);
    }

    let sound = if has_attention {
        Some(SoundKind::Attention)
    } else if has_error {
        Some(SoundKind::Error)
    } else if has_complete {
        Some(SoundKind::Complete)
    } else {
        None
    };

    (sound, current_map)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::protocol::{DerivedSessionState, Interaction, Session};

    fn make_snap(status: &str, open_approval: bool) -> Snapshot {
        Snapshot {
            sessions: vec![Session {
                session_id: "s-1".into(),
                provider: "agy".into(),
                status: status.into(),
                ..Default::default()
            }],
            session_states: vec![DerivedSessionState {
                session_id: "s-1".into(),
                effective_status: status.into(),
                ..Default::default()
            }],
            interactions: if open_approval {
                vec![Interaction {
                    interaction_id: "int-1".into(),
                    session_id: "s-1".into(),
                    kind: "approval".into(),
                    state: "open".into(),
                    ..Default::default()
                }]
            } else {
                vec![]
            },
            ..Default::default()
        }
    }

    #[test]
    fn suppresses_initial_and_emits_on_state_transitions() {
        let empty = HashMap::new();
        let snap_run = make_snap("running", false);

        // Initial load never plays sound
        let (snd0, map0) = detect_transition_sound(&empty, &snap_run, false);
        assert_eq!(snd0, None);
        assert_eq!(map0.get("s-1").map(String::as_str), Some("running"));

        // running -> waiting_approval emits Attention
        let snap_wait = make_snap("waiting_approval", true);
        let (snd1, map1) = detect_transition_sound(&map0, &snap_wait, true);
        assert_eq!(snd1, Some(SoundKind::Attention));

        // waiting_approval -> completed emits Complete
        let snap_done = make_snap("completed", false);
        let (snd2, map2) = detect_transition_sound(&map1, &snap_done, true);
        assert_eq!(snd2, Some(SoundKind::Complete));

        // Repeated completed patch does not re-trigger sound
        let (snd3, _) = detect_transition_sound(&map2, &snap_done, true);
        assert_eq!(snd3, None);

        // running -> failed emits Error
        let snap_err = make_snap("failed", false);
        let (snd4, _) = detect_transition_sound(&map0, &snap_err, true);
        assert_eq!(snd4, Some(SoundKind::Error));
    }

    #[test]
    fn resolves_all_three_bundled_sound_files() {
        assert!(resolve_sound_path(SoundKind::Complete).is_some());
        assert!(resolve_sound_path(SoundKind::Attention).is_some());
        assert!(resolve_sound_path(SoundKind::Error).is_some());
    }
}
