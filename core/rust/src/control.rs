//! Atomic file-based bot control commands, corresponding to `core/control.py`.
use std::{
    fs, io,
    path::PathBuf,
    time::{SystemTime, UNIX_EPOCH},
};

pub const CONTROL_POLL_SEC: f64 = 0.5;
pub const CONTROL_COMMANDS: [&str; 3] = ["start", "stop", "shutdown"];

pub fn send_control_command(command: &str) -> io::Result<PathBuf> {
    send_control_command_in(&crate::paths::control_dir(), command)
}

pub fn send_control_command_in(dir: &std::path::Path, command: &str) -> io::Result<PathBuf> {
    if !CONTROL_COMMANDS.contains(&command) {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            format!("неизвестная команда: {command}"),
        ));
    }
    fs::create_dir_all(dir)?;
    let ns = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let stem = format!("{ns}_{command}");
    let tmp = dir.join(format!("{stem}.tmp"));
    let target = dir.join(format!("{stem}.cmd"));
    fs::write(&tmp, command)?;
    fs::rename(&tmp, &target)?;
    Ok(target)
}

/// Remove and return commands addressed to this process, in timestamp order.
/// Stale commands created before process startup are discarded just like the
/// Python polling loop. Invalid/malformed files are removed and ignored.
pub fn drain_commands(process_start_ns: u128) -> io::Result<Vec<&'static str>> {
    drain_commands_in(&crate::paths::control_dir(), process_start_ns)
}

pub fn drain_commands_in(
    dir: &std::path::Path,
    process_start_ns: u128,
) -> io::Result<Vec<&'static str>> {
    if !dir.exists() {
        return Ok(Vec::new());
    }
    let mut entries = fs::read_dir(dir)?
        .filter_map(Result::ok)
        .map(|e| e.path())
        .filter(|p| p.extension().is_some_and(|x| x == "cmd"))
        .collect::<Vec<_>>();
    entries.sort();
    let mut commands = Vec::new();
    for path in entries {
        let stem = path.file_stem().unwrap_or_default().to_string_lossy();
        let mut parts = stem.splitn(2, '_');
        let stamp = parts.next().and_then(|s| s.parse::<u128>().ok());
        let command = parts.next().unwrap_or("");
        if fs::remove_file(&path).is_err() {
            continue;
        }
        if stamp.is_some_and(|n| n >= process_start_ns) {
            match command {
                "start" => commands.push("start"),
                "stop" => commands.push("stop"),
                "shutdown" => commands.push("shutdown"),
                _ => {}
            }
        }
    }
    Ok(commands)
}

pub fn send_auth_request(role: &str) -> io::Result<PathBuf> {
    send_auth_request_in(&crate::paths::auth_control_dir(), role)
}

pub fn send_auth_request_in(dir: &std::path::Path, role: &str) -> io::Result<PathBuf> {
    if role != "bot" && role != "owner" {
        return Err(io::Error::new(
            io::ErrorKind::InvalidInput,
            "неизвестная роль авторизации",
        ));
    }
    fs::create_dir_all(dir)?;
    let ns = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let path = dir.join(format!("{ns}_{role}.auth"));
    fs::write(&path, role)?;
    Ok(path)
}

pub fn drain_auth_requests() -> io::Result<Vec<String>> {
    drain_auth_requests_in(&crate::paths::auth_control_dir())
}

pub fn drain_auth_requests_in(dir: &std::path::Path) -> io::Result<Vec<String>> {
    if !dir.exists() {
        return Ok(Vec::new());
    }
    let mut entries = fs::read_dir(dir)?
        .filter_map(Result::ok)
        .map(|e| e.path())
        .filter(|p| p.extension().is_some_and(|x| x == "auth"))
        .collect::<Vec<_>>();
    entries.sort();
    let mut out = Vec::new();
    for path in entries {
        let role = fs::read_to_string(&path).ok();
        if fs::remove_file(path).is_ok() {
            if let Some(role) = role {
                let role = role.trim();
                if role == "bot" || role == "owner" {
                    out.push(role.to_string());
                }
            }
        }
    }
    Ok(out)
}
