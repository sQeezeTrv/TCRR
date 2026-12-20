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

#[cfg(test)]
mod tests {
    use super::{drain_auth_requests_in, drain_commands_in, send_auth_request_in};
    use std::{
        fs,
        time::{SystemTime, UNIX_EPOCH},
    };

    fn now_ns() -> u128 {
        SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    }

    #[test]
    fn consumes_python_compatible_start_and_stop_command_files() {
        let dir = tempfile::tempdir().unwrap();
        let started = now_ns();
        // Match core/control.py: <time.time_ns()>_<command>.cmd, containing the command.
        for command in ["start", "stop"] {
            fs::write(
                dir.path().join(format!("{}_{}.cmd", started + 1, command)),
                command,
            )
            .unwrap();
        }
        assert_eq!(
            drain_commands_in(dir.path(), started).unwrap(),
            vec!["start", "stop"]
        );
        assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 0);
    }

    #[test]
    fn discards_stale_python_compatible_commands() {
        let dir = tempfile::tempdir().unwrap();
        let started = now_ns();
        fs::write(
            dir.path().join(format!("{}_start.cmd", started - 1)),
            "start",
        )
        .unwrap();
        assert!(drain_commands_in(dir.path(), started).unwrap().is_empty());
        assert_eq!(fs::read_dir(dir.path()).unwrap().count(), 0);
    }

    #[test]
    fn auth_request_file_matches_python_contract() {
        let dir = tempfile::tempdir().unwrap();
        let path = send_auth_request_in(dir.path(), "owner").unwrap();
        assert_eq!(path.extension().unwrap(), "auth");
        assert_eq!(fs::read_to_string(path).unwrap(), "owner");
        assert_eq!(drain_auth_requests_in(dir.path()).unwrap(), vec!["owner"]);
    }
}
