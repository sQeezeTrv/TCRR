//! Single-instance lock and restart supervisor, replacing the portable core
//! of `core/service.py`.
use fs2::FileExt;
use sha1::{Digest, Sha1};
use std::{
    env,
    fs::{self, File, OpenOptions},
    io,
    path::PathBuf,
    process::Stdio,
    time::{Duration, Instant},
};

pub fn install_crash_hook() {
    let crash_file = crate::paths::storage_dirs().2.join("crash.log");
    let default_hook = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |panic| {
        default_hook(panic);
        if let Some(parent) = crash_file.parent() {
            let _ = fs::create_dir_all(parent);
        }
        let entry = format!(
            "\n=== {} ===\n{}\n{}\n",
            chrono::Local::now().format("%Y-%m-%d %H:%M:%S"),
            panic,
            std::backtrace::Backtrace::force_capture(),
        );
        if let Ok(mut file) = OpenOptions::new()
            .create(true)
            .append(true)
            .open(&crash_file)
        {
            use std::io::Write;
            let _ = file.write_all(entry.as_bytes());
        }
    }));
}

async fn stop_child_gracefully(child: &mut tokio::process::Child) {
    let graceful = tokio::time::timeout(Duration::from_secs(10), async {
        loop {
            crate::control::send_control_command("shutdown")?;
            tokio::select! {
                result = child.wait() => return result.map(|_| ()),
                _ = tokio::time::sleep(Duration::from_millis(400)) => {}
            }
        }
    })
    .await;
    if matches!(graceful, Ok(Ok(()))) {
        return;
    }
    let _ = child.kill().await;
    let _ = child.wait().await;
}

async fn supervisor_shutdown_signal() -> io::Result<()> {
    #[cfg(unix)]
    {
        let mut terminate =
            tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())?;
        let mut hangup = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::hangup())?;
        tokio::select! {
            signal = tokio::signal::ctrl_c() => signal,
            _ = terminate.recv() => Ok(()),
            _ = hangup.recv() => Ok(()),
        }
    }
    #[cfg(windows)]
    {
        tokio::signal::ctrl_c().await
    }
}

fn instance_key_for(user: &str, base: &str) -> String {
    let digest = Sha1::digest(format!("{user}|{base}").as_bytes());
    let hex = format!("{digest:x}");
    format!("tcr-{}", &hex[..16])
}

fn instance_key() -> String {
    let user = env::var("USERNAME")
        .or_else(|_| env::var("USER"))
        .unwrap_or_else(|_| "user".into());
    let base = env::var("APPIMAGE")
        .unwrap_or_else(|_| crate::paths::base_dir().to_string_lossy().to_string());
    #[cfg(windows)]
    let base = base.to_lowercase();
    instance_key_for(&user, &base)
}

/// Quote one Windows command-line argument using the same backslash rules as
/// `CommandLineToArgvW`/Python's `subprocess.list2cmdline`.
#[cfg(any(target_os = "windows", test))]
fn quote_windows_arg(arg: &str) -> String {
    if !arg.is_empty() && !arg.chars().any(|c| c == ' ' || c == '\t' || c == '"') {
        return arg.to_string();
    }
    let mut out = String::from("\"");
    let mut slashes = 0usize;
    for ch in arg.chars() {
        match ch {
            '\\' => slashes += 1,
            '"' => {
                out.push_str(&"\\".repeat(slashes * 2 + 1));
                out.push('"');
                slashes = 0;
            }
            other => {
                out.push_str(&"\\".repeat(slashes));
                out.push(other);
                slashes = 0;
            }
        }
    }
    out.push_str(&"\\".repeat(slashes * 2));
    out.push('"');
    out
}

pub struct InstanceLock {
    file: File,
    pub path: PathBuf,
}
impl InstanceLock {
    pub fn acquire() -> io::Result<Option<Self>> {
        let path = env::temp_dir().join(format!("{}.lock", instance_key()));
        let file = OpenOptions::new()
            .read(true)
            .write(true)
            .create(true)
            .truncate(false)
            .open(&path)?;
        match file.try_lock_exclusive() {
            Ok(()) => Ok(Some(Self { file, path })),
            Err(e) if e.kind() == io::ErrorKind::WouldBlock => Ok(None),
            Err(e) => Err(e),
        }
    }
}
impl Drop for InstanceLock {
    fn drop(&mut self) {
        let _ = self.file.unlock();
    }
}

pub struct BotSupervisor {
    executable: PathBuf,
    attempt: usize,
    restarts: u64,
}
impl BotSupervisor {
    pub fn new(executable: PathBuf) -> Self {
        Self {
            executable,
            attempt: 0,
            restarts: 0,
        }
    }
    pub async fn run(&mut self) -> io::Result<()> {
        let _lock = InstanceLock::acquire()?
            .ok_or_else(|| io::Error::new(io::ErrorKind::AlreadyExists, "TCRR уже запущен"))?;
        let shutdown = supervisor_shutdown_signal();
        tokio::pin!(shutdown);
        loop {
            let check = tokio::process::Command::new(&self.executable)
                .arg("config-check")
                .status()
                .await?;
            if !check.success() {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidInput,
                    "ошибка конфигурации; перезапуск не поможет",
                ));
            }
            let started = Instant::now();
            let mut child = tokio::process::Command::new(&self.executable)
                .arg("run-bot")
                .stdin(Stdio::piped())
                .stdout(Stdio::inherit())
                .stderr(Stdio::inherit())
                .spawn()?;
            // Keep the child's stdin open while the supervisor is alive; EOF
            // is reserved for an unexpected supervisor/GUI process exit.
            let _stdin_guard = child.stdin.take();
            let status = tokio::select! {
                result = child.wait() => result?,
                signal = &mut shutdown => {
                    signal?;
                    stop_child_gracefully(&mut child).await;
                    return Ok(());
                }
            };
            if status.code() == Some(2) {
                return Err(io::Error::new(
                    io::ErrorKind::InvalidInput,
                    "ошибка конфигурации; перезапуск не поможет",
                ));
            }
            if started.elapsed() >= Duration::from_secs(120) {
                self.attempt = 0;
            }
            let delays = [5u64, 15, 30, 60, 120, 300];
            let delay = delays[self.attempt.min(delays.len() - 1)];
            self.attempt += 1;
            eprintln!("Бот завершился с {status}; перезапуск через {delay} сек (попытка {}, всего перезапусков {})",self.attempt,self.restarts);
            tokio::select! {
                signal = &mut shutdown => {
                    signal?;
                    return Ok(());
                }
                _ = tokio::time::sleep(Duration::from_secs(delay)) => {}
            }
            self.restarts += 1;
        }
    }
}

pub struct Autostart {
    pub app_name: String,
    pub args: Vec<String>,
}
impl Autostart {
    pub fn new(app_name: impl Into<String>, args: Vec<String>) -> Self {
        Self {
            app_name: app_name.into(),
            args,
        }
    }
    #[cfg(target_os = "linux")]
    fn desktop_path() -> PathBuf {
        let home = env::var_os("HOME").map(PathBuf::from).unwrap_or_default();
        let cfg = env::var_os("XDG_CONFIG_HOME")
            .map(PathBuf::from)
            .unwrap_or_else(|| home.join(".config"));
        cfg.join("autostart").join("twitchchatrecorder.desktop")
    }
    fn command(&self) -> io::Result<(PathBuf, Vec<String>)> {
        // The mounted AppImage runtime path changes between launches. Keep the
        // original image path so duplicate starts and autostart both work.
        let executable = env::var_os("APPIMAGE")
            .map(PathBuf::from)
            .map(Ok)
            .unwrap_or_else(env::current_exe)?;
        Ok((executable, self.args.clone()))
    }

    #[cfg(target_os = "linux")]
    fn desktop_exec_arg(arg: &str) -> String {
        // Desktop Entry quoting applies string escaping and then command
        // escaping. Keep % doubling as the final step per the spec.
        let quoted = arg
            .replace('\\', "\\\\")
            .replace('"', "\\\"")
            .replace('`', "\\`")
            .replace('$', "\\$")
            .replace('\\', "\\\\")
            .replace('%', "%%");
        format!("\"{quoted}\"")
    }
    pub fn is_enabled(&self) -> bool {
        #[cfg(target_os = "linux")]
        {
            return Self::desktop_path().exists();
        }
        #[cfg(target_os = "windows")]
        {
            return std::process::Command::new("reg")
                .args([
                    "query",
                    r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run",
                    "/v",
                    "TwitchChatRecorder",
                ])
                .status()
                .is_ok_and(|s| s.success());
        }
        #[allow(unreachable_code)]
        false
    }
    pub fn set_enabled(&self, enabled: bool) -> io::Result<()> {
        #[cfg(any(target_os = "linux", target_os = "windows"))]
        if !enabled && !self.is_enabled() {
            return Ok(());
        }
        let (exe, args) = self.command()?;
        #[cfg(target_os = "linux")]
        {
            let path = Self::desktop_path();
            if enabled {
                if let Some(parent) = path.parent() {
                    std::fs::create_dir_all(parent)?;
                }
                let command = std::iter::once(exe.to_string_lossy().to_string())
                    .chain(args)
                    .map(|arg| Self::desktop_exec_arg(&arg))
                    .collect::<Vec<_>>()
                    .join(" ");
                let text=format!("[Desktop Entry]\nType=Application\nName={}\nComment=Twitch chat recorder bot\nExec={}\nTerminal=false\nX-GNOME-Autostart-enabled=true\nX-GNOME-Autostart-Delay=10\nX-KDE-autostart-after=panel\n",self.app_name,command);
                std::fs::write(path, text)
            } else {
                match std::fs::remove_file(path) {
                    Ok(()) => Ok(()),
                    Err(e) if e.kind() == io::ErrorKind::NotFound => Ok(()),
                    Err(e) => Err(e),
                }
            }
        }
        #[cfg(target_os = "windows")]
        {
            let value = std::iter::once(exe.to_string_lossy().to_string())
                .chain(args)
                .map(|s| quote_windows_arg(&s))
                .collect::<Vec<_>>()
                .join(" ");
            let mut c = std::process::Command::new("reg");
            if enabled {
                c.args([
                    "add",
                    r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run",
                    "/v",
                    "TwitchChatRecorder",
                    "/t",
                    "REG_SZ",
                    "/d",
                    &value,
                    "/f",
                ]);
            } else {
                c.args([
                    "delete",
                    r"HKCU\Software\Microsoft\Windows\CurrentVersion\Run",
                    "/v",
                    "TwitchChatRecorder",
                    "/f",
                ]);
            }
            let status = c.status()?;
            if status.success() {
                Ok(())
            } else {
                Err(io::Error::other("не удалось изменить автозапуск"))
            }
        }
        #[cfg(not(any(target_os = "linux", target_os = "windows")))]
        {
            let _ = (exe, args, enabled);
            Err(io::Error::other(
                "автозапуск поддерживается только в Windows и Linux",
            ))
        }
    }

    pub fn refresh(&self) -> io::Result<()> {
        if self.is_enabled() {
            self.set_enabled(true)?;
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::{instance_key_for, quote_windows_arg};

    #[test]
    fn instance_lock_key_matches_python_sha1_contract() {
        assert_eq!(
            instance_key_for("alice", "/opt/TCRR"),
            "tcr-4928b198c8549d6b"
        );
        assert_ne!(
            instance_key_for("alice", "/opt/TCRR"),
            instance_key_for("alice", "/opt/other")
        );
    }

    #[test]
    fn windows_command_line_quoting_preserves_spaces_quotes_and_trailing_slashes() {
        assert_eq!(quote_windows_arg("plain"), "plain");
        assert_eq!(
            quote_windows_arg("C:\\Program Files\\TCRR\\"),
            "\"C:\\Program Files\\TCRR\\\\\""
        );
        assert_eq!(quote_windows_arg("a\"b"), "\"a\\\"b\"");
    }
}
