//! Core settings parsing corresponding to `core/config.py`.
use std::{
    collections::BTreeMap,
    env,
    fs::{self, OpenOptions},
    io::{self, Write},
    path::PathBuf,
};

pub const PUBLIC_CLIENT_ID: &str = "o9mw0s6dcuf2t50fgqkbj51cgv7lm3";
pub const STOP_GRACE_SEC: f64 = 10.0;

const DEFAULTS: [(&str, &str); 15] = [
    ("TWITCH_APP_MODE", "custom"),
    ("TWITCH_CLIENT_ID", ""),
    ("TWITCH_CUSTOM_CLIENT_ID", ""),
    ("TWITCH_CLIENT_SECRET", ""),
    ("TWITCH_BOT_ID", ""),
    ("TWITCH_OWNER_ID", ""),
    ("TWITCH_BOT_LOGIN", ""),
    ("TWITCH_OWNER_LOGIN", ""),
    ("TWITCH_AUTO_SAVE_IDS", "true"),
    ("TWITCH_AUTO_RECORD", "false"),
    ("TWITCH_STREAM_POLL_SEC", "30"),
    ("TWITCH_MAX_LOG_AGE_DAYS", "0"),
    ("TWITCH_RECORDINGS_DIR", "chat_logs"),
    ("TWITCH_AUTH_BASE", "http://localhost:4343/oauth"),
    ("TWITCH_LOG_FILE", "bot.log"),
];

pub fn parse_bool(value: &str, default: bool) -> bool {
    match value.trim().to_lowercase().as_str() {
        "1" | "true" | "yes" | "on" | "y" | "да" => true,
        "0" | "false" | "no" | "off" | "n" | "нет" => false,
        _ => default,
    }
}

pub fn normalize_login(value: &str) -> String {
    value.trim().trim_start_matches('@').to_lowercase()
}

/// Reads simple dotenv assignments, including quoted values and `export`.
pub fn parse_env(text: &str) -> BTreeMap<String, String> {
    let mut out = BTreeMap::new();
    for raw in text.trim_start_matches('\u{feff}').lines() {
        let mut line = raw.trim();
        if line.is_empty() || line.starts_with('#') {
            continue;
        }
        if let Some(rest) = line.strip_prefix("export ") {
            line = rest.trim_start();
        }
        let Some((key, raw_value)) = line.split_once('=') else {
            continue;
        };
        let v = raw_value.trim();
        let value = if let Some((quote, inside)) = quoted_value(v) {
            if quote == '"' {
                unescape(inside)
            } else {
                inside.to_string()
            }
        } else {
            strip_inline_comment(v).trim_end().to_string()
        };
        out.insert(key.trim().to_string(), value);
    }
    out
}

fn strip_inline_comment(value: &str) -> &str {
    let mut previous_whitespace = false;
    for (index, ch) in value.char_indices() {
        if ch == '#' && previous_whitespace {
            return &value[..index];
        }
        previous_whitespace = ch.is_whitespace();
    }
    value
}

fn quoted_value(value: &str) -> Option<(char, &str)> {
    let quote = value.chars().next()?;
    if quote != '\'' && quote != '"' {
        return None;
    }
    let mut escaped = false;
    for (index, ch) in value.char_indices().skip(1) {
        if ch == quote && !escaped {
            let tail = value[index + ch.len_utf8()..].trim_start();
            if tail.is_empty() || tail.starts_with('#') {
                return Some((quote, &value[1..index]));
            }
            return None;
        }
        escaped = ch == '\\' && !escaped;
    }
    None
}

fn unescape(s: &str) -> String {
    let mut out = String::new();
    let mut chars = s.chars();
    while let Some(c) = chars.next() {
        if c == '\\' {
            if let Some(n) = chars.next() {
                match n {
                    'n' => out.push('\n'),
                    'r' => out.push('\r'),
                    't' => out.push('\t'),
                    'a' => out.push('\u{7}'),
                    'b' => out.push('\u{8}'),
                    'f' => out.push('\u{c}'),
                    'v' => out.push('\u{b}'),
                    '\\' | '"' | '\'' => out.push(n),
                    other => {
                        out.push('\\');
                        out.push(other);
                    }
                }
            } else {
                out.push('\\');
            }
        } else {
            out.push(c);
        }
    }
    out
}

pub fn load_env_values(include_environ: bool) -> io::Result<BTreeMap<String, String>> {
    let file = crate::paths::env_file();
    let from_file = fs::read_to_string(file)
        .map(|s| parse_env(&s))
        .unwrap_or_default();
    let mut out = BTreeMap::new();
    for (key, default) in DEFAULTS.iter().filter(|(k, _)| !k.is_empty()) {
        let value = from_file
            .get(*key)
            .filter(|v| !v.is_empty())
            .cloned()
            .or_else(|| {
                if include_environ {
                    env::var(key).ok().filter(|v| !v.is_empty())
                } else {
                    None
                }
            })
            .unwrap_or_else(|| (*default).to_string());
        out.insert((*key).to_string(), value.trim().to_string());
    }
    Ok(out)
}

pub fn save_env_values(values: &BTreeMap<String, String>) -> io::Result<()> {
    let path = crate::paths::env_file();
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let mut text = String::from("# Настройки Twitch-бота. Не публикуйте этот файл!\n");
    for (key, default) in DEFAULTS.iter().filter(|(k, _)| !k.is_empty()) {
        let value = values
            .get(*key)
            .map(String::as_str)
            .unwrap_or(default)
            .trim()
            .replace('\r', "");
        let rendered = if value.chars().any(|c| " #'\"\\$\n".contains(c)) {
            format!(
                "\"{}\"",
                value
                    .replace('\\', "\\\\")
                    .replace('"', "\\\"")
                    .replace('\n', "\\n")
            )
        } else {
            value
        };
        text.push_str(key);
        text.push('=');
        text.push_str(&rendered);
        text.push('\n');
    }
    let tmp = path.with_file_name(format!(
        "{}.tmp",
        path.file_name().unwrap_or_default().to_string_lossy()
    ));
    let mut options = OpenOptions::new();
    options.write(true).create(true).truncate(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let mut file = options.open(&tmp)?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        file.set_permissions(fs::Permissions::from_mode(0o600))?;
    }
    file.write_all(text.as_bytes())?;
    file.sync_all()?;
    drop(file);
    fs::rename(tmp, path)
}

fn resolve_path(value: &str) -> PathBuf {
    let path = PathBuf::from(value);
    if path.is_absolute() {
        path
    } else {
        crate::paths::storage_dirs().1.join(path)
    }
}

#[derive(Clone, Debug)]
pub struct Settings {
    pub client_id: String,
    pub client_secret: String,
    pub bot_id: String,
    pub owner_id: String,
    pub bot_login: String,
    pub owner_login: String,
    pub auto_save_ids: bool,
    pub auto_record: bool,
    pub stream_poll_sec: u64,
    pub max_log_age_days: u64,
    pub recordings_dir: PathBuf,
    pub auth_base: String,
    pub app_mode: String,
    pub log_file: Option<PathBuf>,
}

impl Settings {
    pub fn from_values(values: &BTreeMap<String, String>) -> Self {
        let get = |key: &str| {
            values
                .get(key)
                .cloned()
                .unwrap_or_else(|| {
                    DEFAULTS
                        .iter()
                        .find(|x| x.0 == key)
                        .map(|x| x.1)
                        .unwrap_or("")
                        .into()
                })
                .trim()
                .to_string()
        };
        let mode = get("TWITCH_APP_MODE").to_lowercase();
        let app_mode = if mode == "shared" { "shared" } else { "custom" }.to_string();
        let log = get("TWITCH_LOG_FILE");
        let parse_num = |key: &str, fallback: u64, min: u64| {
            get(key).parse::<u64>().unwrap_or(fallback).max(min)
        };
        Self {
            client_id: if app_mode == "shared" {
                PUBLIC_CLIENT_ID.into()
            } else {
                get("TWITCH_CLIENT_ID")
            },
            client_secret: if app_mode == "shared" {
                String::new()
            } else {
                get("TWITCH_CLIENT_SECRET")
            },
            bot_id: get("TWITCH_BOT_ID"),
            owner_id: get("TWITCH_OWNER_ID"),
            bot_login: normalize_login(&get("TWITCH_BOT_LOGIN")),
            owner_login: normalize_login(&get("TWITCH_OWNER_LOGIN")),
            auto_save_ids: parse_bool(&get("TWITCH_AUTO_SAVE_IDS"), true),
            auto_record: parse_bool(&get("TWITCH_AUTO_RECORD"), false),
            stream_poll_sec: parse_num("TWITCH_STREAM_POLL_SEC", 30, 10),
            max_log_age_days: parse_num("TWITCH_MAX_LOG_AGE_DAYS", 0, 0),
            recordings_dir: resolve_path(&get("TWITCH_RECORDINGS_DIR")),
            auth_base: get("TWITCH_AUTH_BASE").trim_end_matches('/').into(),
            app_mode,
            log_file: if ["off", "none", "false", "0", "-"].contains(&log.to_lowercase().as_str()) {
                None
            } else {
                Some(resolve_path(&log))
            },
        }
    }

    pub fn missing(&self) -> Vec<&'static str> {
        let mut missing = Vec::new();
        if self.client_id.is_empty() {
            missing.push("TWITCH_CLIENT_ID");
        }
        if self.app_mode == "custom" {
            if self.client_secret.is_empty() {
                missing.push("TWITCH_CLIENT_SECRET");
            }
            let can_resolve = !self.client_id.is_empty() && !self.client_secret.is_empty();
            if self.bot_id.is_empty() && !(can_resolve && !self.bot_login.is_empty()) {
                missing.push("TWITCH_BOT_ID (или TWITCH_BOT_LOGIN + CLIENT_SECRET)");
            }
            if self.owner_id.is_empty() && !(can_resolve && !self.owner_login.is_empty()) {
                missing.push("TWITCH_OWNER_ID (или TWITCH_OWNER_LOGIN + CLIENT_SECRET)");
            }
        } else if self.owner_id.is_empty() && self.owner_login.is_empty() {
            missing.push("TWITCH_OWNER_ID или TWITCH_OWNER_LOGIN");
        }
        missing
    }
}
