use crate::protocol::{DaemonEnvelope, Snapshot};
use std::io::{BufRead, BufReader, Write};
use std::os::unix::net::UnixStream;
use std::path::PathBuf;
use std::time::Duration;

#[derive(Debug, Clone)]
pub enum DaemonUpdate {
    Connected(bool),
    Snapshot(Box<Snapshot>),
}

pub fn spawn_subscriber(socket_path: PathBuf, tx: async_channel::Sender<DaemonUpdate>) {
    if let Err(err) = std::thread::Builder::new()
        .name("sentinel-daemon-sub".to_string())
        .spawn(move || {
            let mut backoff_ms: u64 = 500;
            loop {
                match UnixStream::connect(&socket_path) {
                    Ok(mut stream) => {
                        backoff_ms = 500;
                        let sub_req =
                            "{\"id\":\"sub-sentinel\",\"method\":\"subscribe\",\"params\":{\"topics\":[\"sessions\",\"interactions\"]}}\n";
                        if let Err(err) = stream.write_all(sub_req.as_bytes()).and_then(|_| stream.flush()) {
                            eprintln!("[agent-sentinel-ui] failed to send subscribe: {err}");
                            let _ = tx.send_blocking(DaemonUpdate::Connected(false));
                            std::thread::sleep(Duration::from_millis(backoff_ms));
                            continue;
                        }

                        let _ = tx.send_blocking(DaemonUpdate::Connected(true));
                        let reader = BufReader::new(stream);
                        for line in reader.lines() {
                            match line {
                                Ok(raw) => {
                                    let trimmed = raw.trim();
                                    if trimmed.is_empty() {
                                        continue;
                                    }
                                    match serde_json::from_str::<DaemonEnvelope>(trimmed) {
                                        Ok(env)
                                            if env.kind == "snapshot.full"
                                                || env.kind == "snapshot.patch" =>
                                        {
                                            match serde_json::from_value::<Snapshot>(env.payload) {
                                                Ok(snapshot) => {
                                                    let _ = tx.send_blocking(DaemonUpdate::Snapshot(
                                                        Box::new(snapshot),
                                                    ));
                                                }
                                                Err(err) => {
                                                    eprintln!(
                                                        "[agent-sentinel-ui] snapshot parse error: {err}"
                                                    );
                                                }
                                            }
                                        }
                                        Ok(_) => {}
                                        Err(err) => {
                                            eprintln!("[agent-sentinel-ui] envelope parse error: {err}");
                                        }
                                    }
                                }
                                Err(err) => {
                                    eprintln!("[agent-sentinel-ui] daemon read error: {err}");
                                    break;
                                }
                            }
                        }

                        let _ = tx.send_blocking(DaemonUpdate::Connected(false));
                    }
                    Err(_) => {
                        let _ = tx.send_blocking(DaemonUpdate::Connected(false));
                    }
                }

                std::thread::sleep(Duration::from_millis(backoff_ms));
                backoff_ms = (backoff_ms * 2).min(3000);
            }
        })
    {
        eprintln!("[agent-sentinel-ui] failed to spawn daemon subscriber thread: {err}");
    }
}

pub fn send_rpc_async(socket_path: PathBuf, method: &'static str, params: serde_json::Value) {
    std::thread::Builder::new()
        .name(format!("sentinel-rpc-{method}"))
        .spawn(move || {
            let result = (|| -> Result<(), String> {
                let mut stream = UnixStream::connect(&socket_path)
                    .map_err(|e| format!("connect {}: {e}", socket_path.display()))?;
                let timeout = Some(Duration::from_millis(1500));
                let _ = stream.set_read_timeout(timeout);
                let _ = stream.set_write_timeout(timeout);

                let req = serde_json::json!({
                    "id": format!("ui-{method}"),
                    "method": method,
                    "params": params,
                });
                let mut line = serde_json::to_string(&req).map_err(|e| e.to_string())?;
                line.push('\n');
                stream
                    .write_all(line.as_bytes())
                    .and_then(|_| stream.flush())
                    .map_err(|e| format!("write error: {e}"))?;

                let mut reader = BufReader::new(stream);
                let mut resp_line = String::new();
                reader
                    .read_line(&mut resp_line)
                    .map_err(|e| format!("read error: {e}"))?;
                if !resp_line.trim().is_empty() {
                    if let Ok(val) = serde_json::from_str::<serde_json::Value>(resp_line.trim()) {
                        if val.get("ok") == Some(&serde_json::Value::Bool(false)) {
                            return Err(format!("rpc error: {}", val["error"]));
                        }
                    }
                }
                Ok(())
            })();

            if let Err(err) = result {
                eprintln!("[agent-sentinel-ui] rpc {method} failed: {err}");
            }
        })
        .ok();
}
