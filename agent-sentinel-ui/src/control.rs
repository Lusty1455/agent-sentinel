use std::fs;
use std::io::{BufRead, BufReader, Write};
use std::os::unix::fs::PermissionsExt;
use std::os::unix::net::{UnixListener, UnixStream};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ControlCmd {
    Toggle,
    Show,
    Hide,
}

pub fn spawn_control_server(
    socket_path: PathBuf,
    tx: async_channel::Sender<ControlCmd>,
    status_fn: Arc<dyn Fn() -> String + Send + Sync>,
) {
    if let Some(parent) = socket_path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    if socket_path.exists() {
        let _ = fs::remove_file(&socket_path);
    }

    let listener = match UnixListener::bind(&socket_path) {
        Ok(l) => l,
        Err(err) => {
            eprintln!(
                "[agent-sentinel-ui] failed to bind control socket {}: {err}",
                socket_path.display()
            );
            return;
        }
    };
    let _ = fs::set_permissions(&socket_path, fs::Permissions::from_mode(0o600));

    if let Err(err) = std::thread::Builder::new()
        .name("agent-sentinel-ctrl".to_string())
        .spawn(move || {
            for incoming in listener.incoming() {
                let Ok(mut stream) = incoming else {
                    continue;
                };
                let _ = stream.set_read_timeout(Some(Duration::from_millis(500)));
                let _ = stream.set_write_timeout(Some(Duration::from_millis(500)));

                let mut line = String::new();
                let mut reader = BufReader::new(&stream);
                if reader.read_line(&mut line).is_err() {
                    continue;
                }
                let cmd = line.trim().to_ascii_lowercase();
                let reply = match cmd.as_str() {
                    "toggle" => {
                        let _ = tx.send_blocking(ControlCmd::Toggle);
                        "ok\n".to_string()
                    }
                    "show" => {
                        let _ = tx.send_blocking(ControlCmd::Show);
                        "ok\n".to_string()
                    }
                    "hide" => {
                        let _ = tx.send_blocking(ControlCmd::Hide);
                        "ok\n".to_string()
                    }
                    "status" => {
                        let mut s = status_fn();
                        if !s.ends_with('\n') {
                            s.push('\n');
                        }
                        s
                    }
                    _ => "{\"error\":\"unknown_command\"}\n".to_string(),
                };
                let _ = stream.write_all(reply.as_bytes());
                let _ = stream.flush();
            }
        })
    {
        eprintln!("[agent-sentinel-ui] failed to spawn control server thread: {err}");
    }
}

pub fn send_control_command(socket_path: &Path, cmd: &str) -> Result<String, String> {
    let mut stream = UnixStream::connect(socket_path).map_err(|err| {
        format!(
            "无法连接到 {} ({err})，请确认 agent-sentinel-ui.service 是否已启动",
            socket_path.display()
        )
    })?;
    let timeout = Some(Duration::from_millis(1500));
    let _ = stream.set_read_timeout(timeout);
    let _ = stream.set_write_timeout(timeout);

    let payload = format!("{}\n", cmd.trim());
    stream
        .write_all(payload.as_bytes())
        .and_then(|_| stream.flush())
        .map_err(|err| format!("发送命令失败: {err}"))?;

    let mut reader = BufReader::new(stream);
    let mut response = String::new();
    reader
        .read_line(&mut response)
        .map_err(|err| format!("读取响应失败: {err}"))?;
    Ok(response.trim().to_string())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn control_server_round_trip_status_and_toggle() {
        let unique = format!(
            "agent-sentinel-ui-test-{}-{}.sock",
            std::process::id(),
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        );
        let sock_path = std::env::temp_dir().join(unique);
        let (tx, rx) = async_channel::unbounded();
        let status_fn = Arc::new(|| "{\"connected\":true,\"sessions\":2}".to_string());

        spawn_control_server(sock_path.clone(), tx, status_fn);

        let status = send_control_command(&sock_path, "status").unwrap();
        assert_eq!(status, "{\"connected\":true,\"sessions\":2}");

        let toggle_res = send_control_command(&sock_path, "toggle").unwrap();
        assert_eq!(toggle_res, "ok");
        assert_eq!(rx.recv_blocking().unwrap(), ControlCmd::Toggle);

        let _ = fs::remove_file(&sock_path);
    }
}
