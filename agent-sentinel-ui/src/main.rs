mod config;
mod control;
mod daemon;
mod protocol;
mod sound;
mod ui;

use crate::control::send_control_command;
use crate::protocol::{default_control_socket_path, default_daemon_socket_path};
use crate::sound::{play_sound_sync, SoundKind};
use std::process;

const VERSION: &str = env!("CARGO_PKG_VERSION");

fn print_help() {
    println!(
        "agent-sentinel-ui {VERSION} - Agent Sentinel standalone Wayland overlay\n\n\
         USAGE:\n\
         \tagent-sentinel-ui run [--show]             Start resident GTK4 layer-shell overlay service\n\
         \tagent-sentinel-ui toggle                   Toggle centered overlay visibility\n\
         \tagent-sentinel-ui show                     Show centered overlay\n\
         \tagent-sentinel-ui hide                     Hide centered overlay\n\
         \tagent-sentinel-ui status [--format waybar] Query live daemon/overlay status JSON\n\
         \tagent-sentinel-ui sound-test [kind]        Play exclusive chime (complete|attention|error)\n\
         \tagent-sentinel-ui --version                Show version"
    );
}

fn format_waybar_status(raw: &str) -> String {
    let val: serde_json::Value = serde_json::from_str(raw).unwrap_or_default();
    let connected = val
        .get("connected")
        .and_then(|v| v.as_bool())
        .unwrap_or(false);
    let running = val.get("running").and_then(|v| v.as_u64()).unwrap_or(0);
    let waiting = val.get("waiting").and_then(|v| v.as_u64()).unwrap_or(0);
    let completed = val.get("completed").and_then(|v| v.as_u64()).unwrap_or(0);
    let total = val.get("sessions").and_then(|v| v.as_u64()).unwrap_or(0);

    let (text, class_name) = if !connected {
        ("● Sentinel 离线".to_string(), "disconnected")
    } else if waiting > 0 {
        (format!("● 待审批 {waiting}"), "waiting")
    } else if running > 0 {
        (format!("● 进行中 {running}"), "running")
    } else if completed > 0 {
        (format!("● 完成 {completed}"), "completed")
    } else {
        ("● AI".to_string(), "idle")
    };

    let tooltip = format!(
        "Agent Sentinel v{VERSION}\n连接: {}\n总会话: {total} · 进行中: {running} · 待审批: {waiting} · 已完成: {completed}",
        if connected { "已连接" } else { "离线" }
    );

    serde_json::json!({
        "text": text,
        "alt": class_name,
        "tooltip": tooltip,
        "class": class_name,
    })
    .to_string()
}

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    let daemon_sock = default_daemon_socket_path();
    let control_sock = default_control_socket_path();

    match args.first().map(String::as_str) {
        None => ui::run_ui(daemon_sock, control_sock, false),
        Some("run") => {
            let show = args.iter().any(|a| a == "--show");
            ui::run_ui(daemon_sock, control_sock, show);
        }
        Some("--version" | "-V" | "version") => {
            println!("agent-sentinel-ui {VERSION}");
        }
        Some("--help" | "-h" | "help") => {
            print_help();
        }
        Some("sound-test") => {
            let kind_arg = args.get(1).map(String::as_str).unwrap_or("complete");
            let Some(kind) = SoundKind::from_cli_arg(kind_arg) else {
                eprintln!("未知提示音类型: {kind_arg}（可选: complete | attention | error）");
                process::exit(2);
            };
            match play_sound_sync(kind) {
                Ok(path) => println!("Played: {}", path.display()),
                Err(err) => {
                    eprintln!("播放提示音失败: {err}");
                    process::exit(1);
                }
            }
        }
        Some("status") => {
            let waybar = args
                .windows(2)
                .any(|w| w[0] == "--format" && w[1] == "waybar")
                || args.iter().any(|a| a == "--format=waybar");
            match send_control_command(&control_sock, "status") {
                Ok(resp) => {
                    if waybar {
                        println!("{}", format_waybar_status(&resp));
                    } else if !resp.is_empty() {
                        println!("{resp}");
                    }
                }
                Err(err) => {
                    if waybar {
                        println!("{}", format_waybar_status("{}"));
                    } else {
                        eprintln!("{err}");
                        process::exit(1);
                    }
                }
            }
        }
        Some(cmd @ ("toggle" | "show" | "hide")) => {
            match send_control_command(&control_sock, cmd) {
                Ok(resp) => {
                    if !resp.is_empty() {
                        println!("{resp}");
                    }
                }
                Err(err) => {
                    eprintln!("{err}");
                    process::exit(1);
                }
            }
        }
        Some(other) => {
            eprintln!("Unknown command: {other}");
            print_help();
            process::exit(2);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::format_waybar_status;

    #[test]
    fn formats_waybar_status_priority_and_offline() {
        let offline: serde_json::Value = serde_json::from_str(&format_waybar_status("{}")).unwrap();
        assert_eq!(offline["class"], "disconnected");

        let waiting: serde_json::Value = serde_json::from_str(&format_waybar_status(
            r#"{"connected":true,"sessions":3,"running":1,"waiting":2,"completed":0}"#,
        ))
        .unwrap();
        assert_eq!(waiting["class"], "waiting");
        assert_eq!(waiting["text"], "● 待审批 2");

        let done: serde_json::Value = serde_json::from_str(&format_waybar_status(
            r#"{"connected":true,"sessions":1,"running":0,"waiting":0,"completed":1}"#,
        ))
        .unwrap();
        assert_eq!(done["class"], "completed");
        assert_eq!(done["text"], "● 完成 1");
    }
}
