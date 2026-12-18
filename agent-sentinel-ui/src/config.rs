use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct AgentWatchConfig {
    pub enabled: bool,
    pub path: String,
    pub priority_mode: String,
}

impl Default for AgentWatchConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            path: String::new(),
            priority_mode: "desktop".to_string(),
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct AgentsConfig {
    pub agy: AgentWatchConfig,
    pub claude: AgentWatchConfig,
    pub codex: AgentWatchConfig,
    pub pi: AgentWatchConfig,
    pub opencode: AgentWatchConfig,
    pub github_actions: AgentWatchConfig,
    pub other_cli: bool,
}

fn expand_home(raw: &str) -> PathBuf {
    if let Some(rest) = raw.strip_prefix("~/") {
        if let Ok(home) = std::env::var("HOME") {
            if !home.trim().is_empty() {
                return PathBuf::from(home).join(rest);
            }
        }
    }
    PathBuf::from(raw)
}

fn detect_first_existing(candidates: &[&str], fallback: &str) -> String {
    for cand in candidates {
        let p = expand_home(cand);
        if p.exists() {
            return p.to_string_lossy().to_string();
        }
    }
    expand_home(fallback).to_string_lossy().to_string()
}

impl Default for AgentsConfig {
    fn default() -> Self {
        Self {
            agy: AgentWatchConfig {
                enabled: true,
                path: detect_first_existing(
                    &[
                        "~/.gemini/antigravity",
                        "~/.gemini/antigravity-ide",
                        "~/agents-cli/agy-IDE",
                    ],
                    "~/.gemini/antigravity",
                ),
                priority_mode: "desktop".to_string(),
            },
            claude: AgentWatchConfig {
                enabled: true,
                path: detect_first_existing(
                    &[
                        "~/.config/Claude",
                        "~/agents-cli/claude-desktop",
                        "~/.config/orca/claude-agent-view",
                        "~/agents-cli/claude-code-cli",
                        "~/.claude",
                    ],
                    "~/agents-cli/claude-desktop",
                ),
                priority_mode: "desktop".to_string(),
            },
            codex: AgentWatchConfig {
                enabled: true,
                path: detect_first_existing(
                    &[
                        "~/.config/orca/codex-runtime-home",
                        "~/agents-cli/codex-cli",
                        "~/.codex",
                    ],
                    "~/agents-cli/codex-cli",
                ),
                priority_mode: "desktop".to_string(),
            },
            pi: AgentWatchConfig {
                enabled: true,
                path: detect_first_existing(
                    &["~/.pi/agent", "~/agents-cli/PI-agent"],
                    "~/.pi/agent",
                ),
                priority_mode: "desktop".to_string(),
            },
            opencode: AgentWatchConfig {
                enabled: true,
                path: detect_first_existing(
                    &["~/.local/share/opencode"],
                    "~/.local/share/opencode",
                ),
                priority_mode: "desktop".to_string(),
            },
            github_actions: AgentWatchConfig {
                enabled: false,
                path: String::new(),
                priority_mode: "desktop".to_string(),
            },
            other_cli: true,
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct UiConfig {
    pub auto_hide_secs: u64,
    pub popup_on_complete: bool,
    pub popup_on_interrupt_unfocused: bool,
    pub show_output_summary: bool,
    pub sound_enabled: bool,
    pub theme_mode: String,
    pub agents: AgentsConfig,
}

impl Default for UiConfig {
    fn default() -> Self {
        Self {
            auto_hide_secs: 3,
            popup_on_complete: true,
            popup_on_interrupt_unfocused: true,
            show_output_summary: false,
            sound_enabled: true,
            theme_mode: "system".to_string(),
            agents: AgentsConfig::default(),
        }
    }
}

impl UiConfig {
    pub fn is_provider_enabled(&self, provider: &str) -> bool {
        match provider.trim().to_ascii_lowercase().as_str() {
            "agy" | "antigravity" => self.agents.agy.enabled,
            "claude" | "claude-code" | "claudecode" => self.agents.claude.enabled,
            "codex" | "openai" => self.agents.codex.enabled,
            "pi" => self.agents.pi.enabled,
            "opencode" => self.agents.opencode.enabled,
            "github-actions" | "github_actions" | "github" => self.agents.github_actions.enabled,
            _ => self.agents.other_cli,
        }
    }
}

pub fn config_file_path() -> PathBuf {
    if let Ok(cfg) = std::env::var("XDG_CONFIG_HOME") {
        if !cfg.trim().is_empty() {
            return PathBuf::from(cfg).join("agent-sentinel/config.json");
        }
    }
    if let Ok(home) = std::env::var("HOME") {
        if !home.trim().is_empty() {
            return PathBuf::from(home).join(".config/agent-sentinel/config.json");
        }
    }
    PathBuf::from("/tmp/agent-sentinel-config.json")
}

pub fn load_config() -> UiConfig {
    let path = config_file_path();
    let Ok(raw) = fs::read_to_string(&path) else {
        let cfg = UiConfig::default();
        save_config(&cfg);
        return cfg;
    };
    let cfg = serde_json::from_str::<UiConfig>(&raw).unwrap_or_default();
    if !raw.contains("\"agents\"") {
        save_config(&cfg);
    }
    cfg
}

pub fn save_config(cfg: &UiConfig) {
    let path = config_file_path();
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if let Ok(json) = serde_json::to_string_pretty(cfg) {
        let tmp = path.with_extension("json.tmp");
        if fs::write(&tmp, json.as_bytes()).is_ok() {
            let _ = fs::rename(&tmp, &path);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn default_config_matches_user_expectations() {
        let cfg = UiConfig::default();
        assert_eq!(cfg.auto_hide_secs, 3);
        assert!(cfg.popup_on_complete);
        assert!(cfg.popup_on_interrupt_unfocused);
        assert!(!cfg.show_output_summary);
        assert!(cfg.sound_enabled);
        assert_eq!(cfg.theme_mode, "system");
        assert_eq!(cfg.agents.agy.priority_mode, "desktop");
        assert_eq!(cfg.agents.claude.priority_mode, "desktop");
        assert_eq!(cfg.agents.codex.priority_mode, "desktop");
        assert!(cfg.is_provider_enabled("claude"));
        assert!(cfg.is_provider_enabled("gemini"));
        assert!(!cfg.agents.github_actions.enabled);
        assert!(!cfg.is_provider_enabled("github-actions"));
    }

    #[test]
    fn backward_compatible_deserialization_without_github_actions() {
        let raw = r#"{
            "auto_hide_secs": 3,
            "popup_on_complete": true,
            "popup_on_interrupt_unfocused": true,
            "show_output_summary": false,
            "sound_enabled": true,
            "theme_mode": "system",
            "agents": {
                "agy": { "enabled": true, "path": "/tmp/agy", "priority_mode": "desktop" },
                "claude": { "enabled": true, "path": "", "priority_mode": "desktop" },
                "codex": { "enabled": true, "path": "", "priority_mode": "desktop" },
                "pi": { "enabled": true, "path": "", "priority_mode": "desktop" },
                "opencode": { "enabled": true, "path": "", "priority_mode": "desktop" },
                "other_cli": true
            }
        }"#;
        let cfg: UiConfig = serde_json::from_str(raw).expect("deserialize legacy config");
        assert!(!cfg.agents.github_actions.enabled);
        assert!(cfg.agents.github_actions.path.is_empty());
        assert_eq!(cfg.agents.github_actions.priority_mode, "desktop");
        assert!(!cfg.is_provider_enabled("github-actions"));
        assert!(!cfg.is_provider_enabled("github_actions"));
        assert!(!cfg.is_provider_enabled("github"));
        assert!(cfg.is_provider_enabled("agy"));
    }
}
