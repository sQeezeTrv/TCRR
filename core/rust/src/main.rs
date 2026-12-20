use std::{env, process::ExitCode};
use tcrr_core::{
    config::{load_env_values, Settings},
    control, recording,
};

fn usage() {
    eprintln!("TCRR Rust core\n\nUSAGE:\n  tcrr config-check\n  tcrr auth-status\n  tcrr authorize <bot|owner>\n  tcrr stream <id|login>\n  tcrr profile <login>\n  tcrr follower-check <viewer-id>\n  tcrr control <start|stop>\n  tcrr hash <recording.txt>\n  tcrr archive-scan <directory>\n  tcrr archive-search <directory> <user> [text]\n  tcrr run-bot\n  tcrr service | --headless");
}

async fn run() -> Result<(), String> {
    tcrr_core::paths::ensure_storage_dirs().map_err(|e| e.to_string())?;
    tcrr_core::service::install_crash_hook();
    let mut args = env::args().skip(1);
    match args.next().as_deref() {
        Some("config-check") => {
            let values = load_env_values(true).map_err(|e| e.to_string())?;
            let settings = Settings::from_values(&values);
            let missing = settings.missing();
            println!("Режим Twitch: {}", settings.app_mode);
            println!("Каталог записей: {}", settings.recordings_dir.display());
            if missing.is_empty() {
                println!("Обязательные настройки заполнены.");
                Ok(())
            } else {
                for item in missing {
                    eprintln!("Не задано: {item}");
                }
                Err("Проверьте настройки в .env".into())
            }
        }
        Some("auth-status") => {
            let settings =
                Settings::from_values(&load_env_values(true).map_err(|e| e.to_string())?);
            let db = tcrr_core::database::open_database(tcrr_core::paths::database_file())
                .map_err(|e| e.to_string())?;
            let ids = tcrr_core::database::load_tokens(&db)
                .map_err(|e| e.to_string())?
                .into_iter()
                .map(|t| t.user_id)
                .collect::<Vec<_>>();
            let issues = tcrr_core::auth::auth_issues(&settings, &ids);
            if issues.is_empty() {
                println!("Токены бота и владельца найдены.");
            } else {
                for issue in issues {
                    println!("{}: {}", issue.role, issue.message);
                    if let Some(url) = issue.authorization_url {
                        println!("  {url}");
                    }
                }
            }
            Ok(())
        }
        Some("control") => {
            let command = args.next().ok_or("Укажите start или stop")?;
            let path = control::send_control_command(&command).map_err(|e| e.to_string())?;
            println!("Команда отправлена: {}", path.display());
            Ok(())
        }
        Some("hash") => {
            let path = args.next().ok_or("Укажите путь к txt записи")?;
            let (sha, md5) = recording::file_hashes(path).map_err(|e| e.to_string())?;
            println!("SHA256 {sha}\nMD5    {md5}");
            Ok(())
        }
        Some("archive-scan") => {
            let directory = args.next().ok_or("Укажите каталог записей")?;
            let profiles =
                tcrr_core::archive::scan_participants(directory).map_err(|e| e.to_string())?;
            let total: u64 = profiles.values().map(|p| p.messages).sum();
            println!("Участников: {}\nСообщений: {total}", profiles.len());
            let mut rows: Vec<_> = profiles.values().collect();
            rows.sort_by_key(|p| std::cmp::Reverse(p.messages));
            for p in rows.into_iter().take(20) {
                println!("{}\t{}\t{} стримов", p.user, p.messages, p.streams.len());
            }
            Ok(())
        }
        Some("archive-search") => {
            let directory = args.next().ok_or("Укажите каталог записей")?;
            let user = args.next().ok_or("Укажите участника")?;
            let query = args.collect::<Vec<_>>().join(" ");
            for (file, message) in tcrr_core::archive::search_user(directory, &user, &query, 200)
                .map_err(|e| e.to_string())?
            {
                println!(
                    "{} [{}] {}: {}",
                    file, message.stamp, message.user, message.text
                );
            }
            Ok(())
        }
        Some("stream") => {
            let user = args.next().ok_or("Укажите Twitch ID или логин")?;
            let settings =
                Settings::from_values(&load_env_values(true).map_err(|e| e.to_string())?);
            let token_id = if !settings.owner_id.is_empty() {
                settings.owner_id.clone()
            } else {
                settings.bot_id.clone()
            };
            let token = tcrr_core::oauth::TwitchOAuth::new()
                .saved_access_token(&settings.client_id, &token_id)
                .await
                .map_err(|e| e.to_string())?;
            let client = tcrr_core::helix::HelixClient::new(
                settings.client_id,
                settings.client_secret,
                Some(token),
            );
            match client.stream_info(&user).await.map_err(|e| e.to_string())? {
                Some(info) => println!(
                    "{}",
                    serde_json::to_string_pretty(&info).unwrap_or_default()
                ),
                None => println!("Канал не в эфире."),
            };
            Ok(())
        }
        Some("profile") => {
            let login = args.next().ok_or("Укажите логин Twitch")?;
            let settings =
                Settings::from_values(&load_env_values(true).map_err(|e| e.to_string())?);
            let token_id = if !settings.owner_id.is_empty() {
                settings.owner_id.clone()
            } else {
                settings.bot_id.clone()
            };
            let token = tcrr_core::oauth::TwitchOAuth::new()
                .saved_access_token(&settings.client_id, &token_id)
                .await
                .map_err(|e| e.to_string())?;
            let client = tcrr_core::helix::HelixClient::new(
                settings.client_id,
                settings.client_secret,
                Some(token),
            );
            match client
                .user_profile(&login)
                .await
                .map_err(|e| e.to_string())?
            {
                Some(info) => println!(
                    "{}",
                    serde_json::to_string_pretty(&info).unwrap_or_default()
                ),
                None => println!("Пользователь не найден."),
            };
            Ok(())
        }
        Some("follower-check") => {
            let viewer = args.next().ok_or("Укажите viewer ID")?;
            let settings =
                Settings::from_values(&load_env_values(true).map_err(|e| e.to_string())?);
            if settings.owner_id.is_empty() {
                return Err("TWITCH_OWNER_ID не задан".into());
            }
            let token = tcrr_core::oauth::TwitchOAuth::new()
                .saved_access_token(&settings.client_id, &settings.owner_id)
                .await
                .map_err(|e| e.to_string())?;
            let client = tcrr_core::helix::HelixClient::new(
                settings.client_id,
                settings.client_secret,
                Some(token),
            );
            let (following, at, total) = client
                .follower_info(&settings.owner_id, &viewer)
                .await
                .map_err(|e| e.to_string())?;
            println!(
                "Всего фолловеров: {total}\nПодписан: {}\nДата подписки: {}",
                following
                    .map(|v| if v { "да" } else { "нет" })
                    .unwrap_or("не проверено"),
                at.unwrap_or_else(|| "—".into())
            );
            Ok(())
        }
        Some("run-bot") => {
            let settings =
                Settings::from_values(&load_env_values(true).map_err(|e| e.to_string())?);
            if let Err(e) = tcrr_core::setup::configure_file_log(settings.log_file.as_deref()) {
                eprintln!("Не удалось открыть файл лога: {e}");
            }
            let settings = tcrr_core::bootstrap::prepare_runtime_settings(settings)
                .await
                .map_err(|e| e.to_string())?;
            let mut missing = settings.missing();
            if settings.bot_id.is_empty() {
                missing.push("TWITCH_BOT_ID");
            }
            if !missing.is_empty() {
                return Err(format!(
                    "CONFIG: Недостающие настройки: {}",
                    missing.join(", ")
                ));
            }
            tcrr_core::twitch_chat::run(settings).await
        }
        Some("service") | Some("--headless") => {
            let executable = env::current_exe().map_err(|e| e.to_string())?;
            tcrr_core::service::BotSupervisor::new(executable)
                .run()
                .await
                .map_err(|e| e.to_string())
        }
        Some("authorize") => {
            let role = args.next().ok_or("Укажите bot или owner")?;
            let (id_key, login_key, expected_id, configured_login, scopes) = match role.as_str() {
                "bot" => (
                    "TWITCH_BOT_ID",
                    "TWITCH_BOT_LOGIN",
                    "TWITCH_BOT_ID",
                    "TWITCH_BOT_LOGIN",
                    tcrr_core::auth::BOT_SCOPES,
                ),
                "owner" => (
                    "TWITCH_OWNER_ID",
                    "TWITCH_OWNER_LOGIN",
                    "TWITCH_OWNER_ID",
                    "TWITCH_OWNER_LOGIN",
                    tcrr_core::auth::OWNER_SCOPES,
                ),
                _ => return Err("Роль должна быть bot или owner".into()),
            };
            let settings =
                Settings::from_values(&load_env_values(true).map_err(|e| e.to_string())?);
            let (configured_id, configured_login) = if role == "bot" {
                (settings.bot_id.as_str(), settings.bot_login.as_str())
            } else {
                (settings.owner_id.as_str(), settings.owner_login.as_str())
            };
            let fallback_login = if configured_login.trim().is_empty()
                && !configured_id.trim().is_empty()
                && !configured_id.trim().chars().all(|c| c.is_ascii_digit())
            {
                configured_id.trim().trim_start_matches('@').to_lowercase()
            } else {
                configured_login.to_string()
            };
            let result = tcrr_core::oauth::TwitchOAuth::new()
                .device_code_login(&settings.client_id, scopes)
                .await
                .map_err(|e| e.to_string())?;
            let (uid, login) = tcrr_core::auth::validate_identity(
                &role,
                configured_id,
                &fallback_login,
                &result,
            )?;
            let access = result["access_token"]
                .as_str()
                .filter(|value| !value.is_empty())
                .ok_or("В ответе Twitch отсутствует access_token")?
                .to_string();
            let refresh = result["refresh_token"]
                .as_str()
                .filter(|value| !value.is_empty())
                .ok_or("В ответе Twitch отсутствует refresh_token")?
                .to_string();
            let db = tcrr_core::database::open_database(tcrr_core::paths::database_file())
                .map_err(|e| e.to_string())?;
            tcrr_core::database::save_token(
                &db,
                &tcrr_core::database::Token {
                    user_id: uid.clone(),
                    token: access,
                    refresh,
                },
            )
            .map_err(|e| e.to_string())?;
            let mut values = load_env_values(false).map_err(|e| e.to_string())?;
            values.insert(id_key.into(), uid);
            values.insert(login_key.into(), login);
            tcrr_core::config::save_env_values(&values).map_err(|e| e.to_string())?;
            let _ = (expected_id, configured_login);
            println!("Аккаунт авторизован и сохранён в локальной базе.");
            Ok(())
        }
        Some("--help") | Some("-h") | Some("help") => {
            usage();
            Ok(())
        }
        _ => {
            usage();
            Err("Неизвестная команда".into())
        }
    }
}

#[tokio::main]
async fn main() -> ExitCode {
    match run().await {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            if let Some(message) = e.strip_prefix("CONFIG:") {
                eprintln!("Ошибка конфигурации:{message}");
                ExitCode::from(2)
            } else {
                eprintln!("Ошибка: {e}");
                ExitCode::FAILURE
            }
        }
    }
}
