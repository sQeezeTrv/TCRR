//! Application storage path selection, corresponding to `core/paths.py`.
use std::{
    env, fs, io,
    path::{Path, PathBuf},
};

pub const APP_ID: &str = "TwitchChatRecorder";
pub const APP_NAME: &str = "twitch-chat-recorder";

fn env_path(key: &str, fallback: PathBuf) -> PathBuf {
    env::var_os(key)
        .map(PathBuf::from)
        .map(|path| expand_home(path, &home_dir()))
        .unwrap_or(fallback)
}

fn home_dir() -> PathBuf {
    env::var_os(if cfg!(target_os = "windows") {
        "USERPROFILE"
    } else {
        "HOME"
    })
    .map(PathBuf::from)
    .unwrap_or_else(|| env::current_dir().unwrap_or_else(|_| PathBuf::from(".")))
}

fn expand_home(path: PathBuf, home: &Path) -> PathBuf {
    if path == Path::new("~") {
        return home.to_path_buf();
    }
    if let Ok(relative) = path.strip_prefix("~/") {
        return home.join(relative);
    }
    path
}

pub fn base_dir() -> PathBuf {
    if let Some(path) = env::var_os("TCRR_BASE_DIR") {
        return PathBuf::from(path);
    }
    let exe = env::current_exe().ok();
    if let Some(path) = exe {
        // Cargo development binaries live at <project>/core/rust/target/{debug,release}.
        if path
            .parent()
            .and_then(|p| p.file_name())
            .is_some_and(|n| n == "debug" || n == "release")
        {
            if let Some(project) = path
                .parent()
                .and_then(|p| p.parent())
                .and_then(|p| p.parent())
                .and_then(|p| p.parent())
                .and_then(|p| p.parent())
            {
                return project.to_path_buf();
            }
        }
        if let Some(parent) = path.parent() {
            return parent.to_path_buf();
        }
    }
    env::current_dir().unwrap_or_else(|_| PathBuf::from("."))
}

pub fn use_user_storage() -> bool {
    cfg!(target_os = "windows") || env::var_os("APPIMAGE").is_some()
}

pub fn storage_dirs() -> (PathBuf, PathBuf, PathBuf) {
    let base = base_dir();
    if !use_user_storage() {
        return (base.clone(), base.clone(), base);
    }
    let home = home_dir();
    if cfg!(target_os = "windows") {
        let roaming = env_path("APPDATA", home.join("AppData/Roaming"));
        let local = env_path("LOCALAPPDATA", home.join("AppData/Local"));
        (
            roaming.join(APP_ID),
            local.join(APP_ID),
            local.join(APP_ID).join("state"),
        )
    } else {
        (
            env_path("XDG_CONFIG_HOME", home.join(".config")).join(APP_ID.to_lowercase()),
            env_path("XDG_DATA_HOME", home.join(".local/share")).join(APP_ID.to_lowercase()),
            env_path("XDG_STATE_HOME", home.join(".local/state")).join(APP_ID.to_lowercase()),
        )
    }
}

pub fn env_file() -> PathBuf {
    storage_dirs().0.join(".env")
}
pub fn database_file() -> PathBuf {
    storage_dirs().1.join("tokens.db")
}
pub fn control_dir() -> PathBuf {
    storage_dirs().2.join("control")
}
pub fn auth_control_dir() -> PathBuf {
    storage_dirs().2.join("auth_control")
}

fn copy_tree(source: &Path, target: &Path) -> io::Result<()> {
    fs::create_dir_all(target)?;
    for entry in fs::read_dir(source)? {
        let entry = entry?;
        let from = entry.path();
        let to = target.join(entry.file_name());
        if from.is_dir() {
            if !to.exists() {
                copy_tree(&from, &to)?;
            }
        } else if from.is_file() && !to.exists() {
            fs::copy(from, to)?;
        }
    }
    Ok(())
}

/// Create writable directories and migrate portable data without overwriting
/// an existing per-user profile, matching the Python startup migration.
pub fn ensure_storage_dirs() -> io::Result<()> {
    let (config, data, state) = storage_dirs();
    for dir in [&config, &data, &state] {
        fs::create_dir_all(dir)?;
    }
    let control = state.join("control");
    let auth = state.join("auth_control");
    fs::create_dir_all(&control)?;
    fs::create_dir_all(&auth)?;
    if use_user_storage() {
        let legacy = env::var_os("APPIMAGE")
            .map(PathBuf::from)
            .and_then(|p| p.parent().map(Path::to_path_buf))
            .unwrap_or_else(base_dir);
        for (from, to) in [
            (legacy.join(".env"), config.join(".env")),
            (legacy.join("tokens.db"), data.join("tokens.db")),
            (legacy.join("bot.log"), state.join("bot.log")),
            (legacy.join("crash.log"), state.join("crash.log")),
            (
                legacy.join("stream_stats.json"),
                state.join("stream_stats.json"),
            ),
        ] {
            if from.is_file() && !to.exists() {
                if let Err(error) = fs::copy(&from, &to) {
                    eprintln!(
                        "Не удалось перенести {} в {}: {error}",
                        from.display(),
                        to.display()
                    );
                }
            }
        }
        let old = legacy.join("chat_logs");
        let new = data.join("chat_logs");
        if old.is_dir() && !new.exists() {
            let _ = copy_tree(&old, &new);
        }
    }
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        for file in [env_file(), database_file()] {
            if file.exists() {
                let _ = fs::set_permissions(file, fs::Permissions::from_mode(0o600));
            }
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::expand_home;
    use std::path::{Path, PathBuf};

    #[test]
    fn xdg_paths_expand_home_prefix() {
        let home = Path::new("/home/alice");
        assert_eq!(expand_home(PathBuf::from("~"), home), home);
        assert_eq!(
            expand_home(PathBuf::from("~/.config"), home),
            home.join(".config")
        );
        assert_eq!(
            expand_home(PathBuf::from("/srv/config"), home),
            PathBuf::from("/srv/config")
        );
    }
}
