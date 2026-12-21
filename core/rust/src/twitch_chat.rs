//! Twitch EventSub chat runtime replacing the TwitchIO chat path.
use crate::{
    chat_processor::{classify_command, ChatCommand},
    config::Settings,
    control,
    event_bus::{AppEvent, EventBus},
    eventsub::{parse_server_message, ServerMessage},
    helix::HelixClient,
    module_adapter,
    oauth::TwitchOAuth,
    stats::StreamStats,
};
use futures_util::{SinkExt, Stream, StreamExt};
use serde_json::{json, Value};
use std::fmt::Display;
use std::{
    collections::{HashSet, VecDeque},
    io::Write,
    path::PathBuf,
    sync::Arc,
    time::{Duration, Instant, SystemTime, UNIX_EPOCH},
};
use tokio::{
    sync::{mpsc, Mutex},
    time::interval,
};
use tokio_tungstenite::{connect_async, tungstenite::Message};

const EVENTSUB_URL: &str = "wss://eventsub.wss.twitch.tv/ws";

macro_rules! runtime_info {
    ($($arg:tt)*) => { crate::setup::info(format!($($arg)*)) };
}
macro_rules! runtime_error {
    ($($arg:tt)*) => { crate::setup::error(format!($($arg)*)) };
}

async fn stdin_closed() -> Result<(), String> {
    use tokio::io::AsyncReadExt;
    let mut input = tokio::io::stdin();
    let mut buffer = [0u8; 256];
    loop {
        match input.read(&mut buffer).await {
            Ok(0) => return Ok(()),
            Ok(_) => {}
            Err(error) => return Err(error.to_string()),
        }
    }
}

async fn shutdown_signal() -> Result<(), String> {
    #[cfg(unix)]
    {
        let mut terminate =
            tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
                .map_err(|e| e.to_string())?;
        let mut hangup = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::hangup())
            .map_err(|e| e.to_string())?;
        tokio::select! {
            result = tokio::signal::ctrl_c() => result.map_err(|e| e.to_string()),
            _ = terminate.recv() => Ok(()),
            _ = hangup.recv() => Ok(()),
            result = stdin_closed() => result,
        }
    }
    #[cfg(windows)]
    {
        tokio::select! {
            result = tokio::signal::ctrl_c() => result.map_err(|e| e.to_string()),
            result = stdin_closed() => result,
        }
    }
}

struct ActiveRecording {
    file: std::fs::File,
    path: std::path::PathBuf,
    meta: module_adapter::ModuleMetadataWriter,
}
type RecordingState = Arc<Mutex<Option<ActiveRecording>>>;

enum PollEvent {
    Stream(Result<Option<Value>, String>),
    Followers(Result<u64, String>),
}

fn chat_name(display: &str, login: &str) -> String {
    let display = if display.trim().is_empty() {
        login
    } else {
        display
    };
    if !login.is_empty() && display.to_lowercase() != login.to_lowercase() {
        format!("{display} ({login})")
    } else {
        display.to_string()
    }
}

async fn read_eventsub_welcome<S, E>(read: &mut S) -> Result<(String, u64), String>
where
    S: Stream<Item = Result<Message, E>> + Unpin,
    E: Display,
{
    loop {
        let frame = read
            .next()
            .await
            .ok_or("EventSub closed before welcome")?
            .map_err(|error| error.to_string())?;
        if let Message::Text(text) = frame {
            let value: Value = serde_json::from_str(&text).map_err(|e| e.to_string())?;
            if let ServerMessage::Welcome {
                session_id,
                keepalive_timeout_seconds,
            } = parse_server_message(&value)?
            {
                return Ok((session_id, keepalive_timeout_seconds));
            }
        }
    }
}

async fn begin_recording(
    settings: &Settings,
    channel: &str,
    token: &str,
    state: &RecordingState,
) -> Result<String, String> {
    let active: HashSet<PathBuf> = state
        .lock()
        .await
        .as_ref()
        .map(|r| [r.path.clone()].into_iter().collect())
        .unwrap_or_default();
    module_adapter::cleanup_old_recordings(
        &settings.recordings_dir,
        settings.max_log_age_days,
        &active,
    )
    .map_err(|e| e.to_string())?;
    let recording =
        module_adapter::create_recording(&settings.recordings_dir, channel, &settings.owner_id)
            .map_err(|e| e.to_string())?;
    let module_adapter::ModuleRecording { file, path } = recording;
    let meta =
        match module_adapter::ModuleMetadataWriter::open(module_adapter::metadata_path(&path)) {
            Ok(m) => m,
            Err(e) => {
                drop(file);
                let _ = std::fs::remove_file(&path);
                return Err(e.to_string());
            }
        };
    let filename = path
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .to_string();
    *state.lock().await = Some(ActiveRecording {
        file,
        path: path.clone(),
        meta,
    });
    crate::setup::sync_recording_count(1);
    crate::setup::recording_started(&filename);

    // Badge requests can take several seconds. Start the recording first so
    // chat messages continue to be written while metadata is fetched.
    let state = Arc::clone(state);
    let client_id = settings.client_id.clone();
    let client_secret = settings.client_secret.clone();
    let owner_id = settings.owner_id.clone();
    let token = token.to_string();
    tokio::spawn(async move {
        let helix = HelixClient::new(client_id, client_secret, Some(token));
        let global = helix.chat_badges(None).await;
        let local = helix.chat_badges(Some(&owner_id)).await;
        let sets = match (global, local) {
            (Ok(mut global), Ok(local)) => {
                if let (Some(global_sets), Some(local_sets)) =
                    (global.as_object_mut(), local.as_object())
                {
                    for (key, value) in local_sets {
                        global_sets.insert(key.clone(), value.clone());
                    }
                }
                global
            }
            (Ok(global), Err(_)) => global,
            (Err(_), Ok(local)) => local,
            (Err(_), Err(_)) => json!({}),
        };
        if let Some(active) = state.lock().await.as_mut() {
            if active.path == path {
                let _ = active.meta.write_record(&json!({"t":"badges","sets":sets}));
            }
        }
    });
    Ok(format!("Запись начата: {filename}"))
}

async fn end_recording(state: &RecordingState) -> Option<String> {
    let active = state.lock().await.take()?;
    crate::setup::sync_recording_count(0);
    let ActiveRecording { file, path, meta } = active;
    let filename = path
        .file_name()
        .unwrap_or_default()
        .to_string_lossy()
        .to_string();
    crate::setup::recording_stopped(&filename);
    drop(meta);
    drop(file);
    // Hashing a long recording must not block chat/control event processing.
    let hash_path = path.clone();
    let hashes = tokio::task::spawn_blocking(move || module_adapter::file_hashes(hash_path))
        .await
        .map_err(|error| error.to_string())
        .and_then(|result| result.map_err(|error| error.to_string()));
    Some(match hashes {
        Ok(hashes) => format!(
            "Запись остановлена: {filename} | SHA256: {} | MD5: {}",
            hashes.sha256, hashes.md5
        ),
        Err(e) => format!("Запись остановлена: {filename} | ошибка хэша: {e}"),
    })
}

fn claim_auth_request(pending: &mut HashSet<String>, role: &str) -> bool {
    matches!(role, "bot" | "owner") && pending.insert(role.to_string())
}

async fn authorize_role(role: String, settings: Settings) {
    let scopes = match role.as_str() {
        "bot" => crate::auth::BOT_SCOPES,
        "owner" => crate::auth::OWNER_SCOPES,
        _ => {
            runtime_error!("OAuth: неизвестная роль «{role}»");
            return;
        }
    };
    let result = match TwitchOAuth::new()
        .with_logger(|message| crate::setup::info(message))
        .device_code_login(&settings.client_id, scopes)
        .await
    {
        Ok(result) => result,
        Err(e) => {
            runtime_error!("OAuth {role}: {e}");
            return;
        }
    };
    let (expected_id, expected_login) = if role == "bot" {
        (&settings.bot_id, &settings.bot_login)
    } else {
        (&settings.owner_id, &settings.owner_login)
    };
    let (user_id, login) =
        match crate::auth::validate_identity(&role, expected_id, expected_login, &result) {
            Ok(identity) => identity,
            Err(error) => {
                runtime_error!("{error}. Токен не сохранён.");
                return;
            }
        };
    let (Some(access), Some(refresh)) = (
        result["access_token"].as_str(),
        result["refresh_token"].as_str(),
    ) else {
        runtime_error!("OAuth {role}: Twitch не вернул полную пару токенов");
        return;
    };
    let token = crate::database::Token {
        user_id: user_id.clone(),
        token: access.into(),
        refresh: refresh.into(),
    };
    let saved = crate::database::open_database(crate::paths::database_file())
        .and_then(|db| crate::database::save_token(&db, &token));
    if let Err(e) = saved {
        runtime_error!("OAuth {role}: save token: {e}");
        return;
    }

    if settings.auto_save_ids {
        match crate::config::load_env_values(false) {
            Ok(mut values) => {
                let (id_key, login_key) = if role == "bot" {
                    ("TWITCH_BOT_ID", "TWITCH_BOT_LOGIN")
                } else {
                    ("TWITCH_OWNER_ID", "TWITCH_OWNER_LOGIN")
                };
                values.insert(id_key.into(), user_id.clone());
                if !login.is_empty() {
                    values.insert(login_key.into(), login.clone());
                }
                if let Err(error) = crate::config::save_env_values(&values) {
                    runtime_error!(
                        "OAuth {role}: токен сохранён, но настройки не обновлены: {error}"
                    );
                    return;
                }
            }
            Err(error) => {
                runtime_error!("OAuth {role}: токен сохранён, но настройки не прочитаны: {error}");
                return;
            }
        }
    }
    runtime_info!("OAuth {role}: токен сохранён для ID {user_id}");
}

async fn process_control_commands(
    settings: &Settings,
    channel: &str,
    token: &str,
    state: &RecordingState,
    process_start: u128,
    auto_started: &mut bool,
) -> bool {
    let commands = match control::drain_commands(process_start) {
        Ok(commands) => commands,
        Err(error) => {
            runtime_error!("Не удалось прочитать команды управления: {error}");
            return true;
        }
    };
    for command in commands {
        match command {
            "start" if state.lock().await.is_none() => {
                match begin_recording(settings, channel, token, state).await {
                    Ok(message) => runtime_info!("{message}"),
                    Err(error) => runtime_error!("{error}"),
                }
            }
            "stop" => {
                *auto_started = false;
                if let Some(message) = end_recording(state).await {
                    runtime_info!("{message}");
                }
            }
            "shutdown" => {
                if let Some(message) = end_recording(state).await {
                    runtime_info!("{message}");
                }
                return false;
            }
            _ => {}
        }
    }
    true
}

/// Backwards-compatible TCRR entry point. Events are ignored unless a caller
/// explicitly supplies an EventBus through `run_with_event_bus`.
pub async fn run(settings: Settings) -> Result<(), String> {
    run_with_event_bus(settings, EventBus::new()).await
}

/// Run the existing TCRR runtime while publishing transport-neutral events.
///
/// External applications can subscribe to the supplied bus before calling
/// this function. The legacy `run` API remains unchanged.
pub async fn run_with_event_bus(settings: Settings, event_bus: EventBus) -> Result<(), String> {
    if let Err(e) = crate::setup::configure_file_log(settings.log_file.as_deref()) {
        runtime_error!("Не удалось открыть файл лога: {e}");
    }
    if settings.bot_id.is_empty() {
        return Err("TWITCH_BOT_ID не задан".into());
    }
    let mut token = TwitchOAuth::new()
        .saved_access_token(&settings.client_id, &settings.bot_id)
        .await
        .map_err(|e| e.to_string())?;
    let helix = HelixClient::new(
        settings.client_id.clone(),
        settings.client_secret.clone(),
        Some(token.clone()),
    );
    let owner_id = if !settings.owner_id.is_empty() {
        settings.owner_id.clone()
    } else if !settings.owner_login.is_empty() {
        helix
            .resolve_logins(std::slice::from_ref(&settings.owner_login))
            .await
            .map_err(|e| e.to_string())?
            .remove(&settings.owner_login)
            .ok_or("Не удалось разрешить TWITCH_OWNER_LOGIN в ID")?
    } else {
        return Err("TWITCH_OWNER_ID/LOGIN не задан".into());
    };
    let channel = if !settings.owner_login.is_empty() {
        settings.owner_login.clone()
    } else {
        helix
            .resolve_ids(std::slice::from_ref(&owner_id))
            .await
            .map_err(|e| e.to_string())?
            .remove(&owner_id)
            .ok_or("Не удалось разрешить TWITCH_OWNER_ID в логин")?
    };
    let state = Arc::new(Mutex::new(None));
    let started = Instant::now();
    let process_start = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_nanos();
    let mut stats = StreamStats::load();
    let mut message_count = 0u64;
    let mut chatters = HashSet::new();
    let stream_helix = Arc::new(HelixClient::new(
        settings.client_id.clone(),
        settings.client_secret.clone(),
        Some(token.clone()),
    ));
    // The owner client is shared with the poller so OAuth completed while the
    // runtime is active can enable follower statistics without restarting it.
    let follower_helix: Arc<Mutex<Option<Arc<HelixClient>>>> = Arc::new(Mutex::new(None));
    let (poll_tx, mut poll_rx) = mpsc::unbounded_channel();
    // Prevent repeated GUI clicks/poll cycles from opening many Device Code
    // browser windows for the same account role.
    let auth_in_flight = Arc::new(Mutex::new(HashSet::<String>::new()));
    let poll_owner_id = owner_id.clone();
    let poll_bot_id = settings.bot_id.clone();
    let poll_client_id = settings.client_id.clone();
    let poll_client_secret = settings.client_secret.clone();
    let stream_interval = Duration::from_secs(settings.stream_poll_sec);
    let poll_stream_helix = Arc::clone(&stream_helix);
    let poll_follower_helix = Arc::clone(&follower_helix);
    tokio::spawn(async move {
        let mut stream_tick = interval(stream_interval);
        let mut follower_tick = interval(Duration::from_secs(300));
        // Do not let the first follower tick race the initial owner-token check.
        follower_tick.tick().await;
        let mut owner_token_tick = interval(Duration::from_secs(5));
        let stream_oauth = TwitchOAuth::new();
        let follower_oauth = TwitchOAuth::new();
        let mut known_owner_token: Option<String> = None;
        loop {
            tokio::select! {
                _ = owner_token_tick.tick() => {
                    let stored = crate::database::open_database(crate::paths::database_file())
                        .and_then(|db| crate::database::token_for_user(&db, &poll_owner_id));
                    match stored {
                        Ok(Some(saved)) if known_owner_token.as_deref() != Some(saved.token.as_str()) => {
                            match follower_oauth
                                .saved_access_token(&poll_client_id, &poll_owner_id)
                                .await
                            {
                                Ok(access) => {
                                    let client = Arc::new(HelixClient::new(
                                        poll_client_id.clone(),
                                        poll_client_secret.clone(),
                                        Some(access.clone()),
                                    ));
                                    *poll_follower_helix.lock().await = Some(Arc::clone(&client));
                                    // saved_access_token may rotate an expired token and
                                    // persist a new access token while returning it.
                                    known_owner_token = Some(access);
                                    runtime_info!("Авторизация владельца обнаружена: сбор статистики фолловеров включён.");
                                    let initial_count = client
                                        .follower_count(&poll_owner_id)
                                        .await
                                        .map_err(|error| error.to_string());
                                    if poll_tx.send(PollEvent::Followers(initial_count)).is_err() {
                                        return;
                                    }
                                }
                                Err(error) => {
                                    runtime_error!("Не удалось активировать статистику фолловеров: {error}");
                                }
                            }
                        }
                        Ok(None) => {
                            let was_enabled = poll_follower_helix.lock().await.take().is_some();
                            known_owner_token = None;
                            if was_enabled {
                                runtime_info!("Токен владельца отсутствует: сбор статистики фолловеров приостановлен.");
                            }
                        }
                        Ok(Some(_)) => {}
                        Err(error) => {
                            runtime_error!("Не удалось проверить токен владельца: {error}");
                        }
                    }
                }
                _ = stream_tick.tick() => {
                    let mut result = poll_stream_helix
                        .stream_info(&poll_owner_id)
                        .await
                        .map_err(|error| error.to_string());
                    if result.is_err() {
                        if let Ok(token) = stream_oauth
                            .saved_access_token(&poll_client_id, &poll_bot_id)
                            .await
                        {
                            poll_stream_helix.set_access_token(token).await;
                            result = poll_stream_helix
                                .stream_info(&poll_owner_id)
                                .await
                                .map_err(|error| error.to_string());
                        }
                    }
                    if poll_tx.send(PollEvent::Stream(result)).is_err() {
                        return;
                    }
                }
                _ = follower_tick.tick() => {
                    let client = poll_follower_helix.lock().await.clone();
                    if let Some(client) = client {
                        let mut result = client
                            .follower_count(&poll_owner_id)
                            .await
                            .map_err(|error| error.to_string());
                        if result.is_err() {
                            if let Ok(token) = follower_oauth
                                .saved_access_token(&poll_client_id, &poll_owner_id)
                                .await
                            {
                                client.set_access_token(token).await;
                                result = client
                                    .follower_count(&poll_owner_id)
                                    .await
                                    .map_err(|error| error.to_string());
                            }
                        }
                        if poll_tx.send(PollEvent::Followers(result)).is_err() {
                            return;
                        }
                    }
                }
            }
        }
    });
    let mut was_live = false;
    let mut auto_started = false;
    // Retry automatic recording on later successful live polls if startup fails.
    let mut auto_record_pending = false;
    let mut offline_polls = 0;
    let mut up_last = Instant::now() - Duration::from_secs(5);
    let mut ticker = interval(Duration::from_millis(500));
    let shutdown = shutdown_signal();
    tokio::pin!(shutdown);
    let bot_helix = HelixClient::new(
        settings.client_id.clone(),
        settings.client_secret.clone(),
        Some(token.clone()),
    );
    let mut next_url: Option<String> = None;
    let mut needs_subscription = true;
    let mut seen_message_ids = HashSet::new();
    let mut message_order = VecDeque::new();
    loop {
        match TwitchOAuth::new()
            .saved_access_token(&settings.client_id, &settings.bot_id)
            .await
        {
            Ok(refreshed) => {
                token = refreshed;
                bot_helix.set_access_token(token.clone()).await;
                stream_helix.set_access_token(token.clone()).await;
            }
            Err(error) => {
                runtime_error!("Токен бота недоступен: {error}");
                tokio::select! {
                    signal = &mut shutdown => {
                        signal?;
                        if let Some(message) = end_recording(&state).await {
                            runtime_info!("{message}");
                        }
                        return Ok(());
                    }
                    _ = tokio::time::sleep(Duration::from_secs(5)) => {}
                }
                continue;
            }
        }
        let websocket_url = next_url.take().unwrap_or_else(|| EVENTSUB_URL.to_string());
        crate::setup::runtime_status("connecting");
        runtime_info!("Подключение к Twitch EventSub для #{channel}...");
        let (stream, _) = match connect_async(&websocket_url).await {
            Ok(connection) => connection,
            Err(e) => {
                crate::setup::runtime_status("reconnecting");
                runtime_error!("Подключение не удалось: {e}");
                needs_subscription = true;
                tokio::select! {
                    signal = &mut shutdown => {
                        signal?;
                        if let Some(message) = end_recording(&state).await {
                            runtime_info!("{message}");
                        }
                        return Ok(());
                    }
                    _ = tokio::time::sleep(Duration::from_secs(5)) => {}
                }
                if !process_control_commands(
                    &settings,
                    &channel,
                    &token,
                    &state,
                    process_start,
                    &mut auto_started,
                )
                .await
                {
                    return Ok(());
                }
                continue;
            }
        };
        let (mut write, mut read) = stream.split();
        let welcome =
            match tokio::time::timeout(Duration::from_secs(10), read_eventsub_welcome(&mut read))
                .await
            {
                Ok(Ok(welcome)) => welcome,
                Ok(Err(error)) => {
                    crate::setup::runtime_status("reconnecting");
                    runtime_error!("EventSub welcome не получен: {error}; переподключаюсь.");
                    needs_subscription = true;
                    tokio::select! {
                        signal = &mut shutdown => {
                            signal?;
                            if let Some(message) = end_recording(&state).await {
                                runtime_info!("{message}");
                            }
                            return Ok(());
                        }
                        _ = tokio::time::sleep(Duration::from_secs(5)) => {}
                    }
                    if !process_control_commands(
                        &settings,
                        &channel,
                        &token,
                        &state,
                        process_start,
                        &mut auto_started,
                    )
                    .await
                    {
                        return Ok(());
                    }
                    continue;
                }
                Err(_) => {
                    crate::setup::runtime_status("reconnecting");
                    runtime_error!("Время ожидания EventSub welcome истекло; переподключаюсь.");
                    needs_subscription = true;
                    tokio::select! {
                        signal = &mut shutdown => {
                            signal?;
                            if let Some(message) = end_recording(&state).await {
                                runtime_info!("{message}");
                            }
                            return Ok(());
                        }
                        _ = tokio::time::sleep(Duration::from_secs(5)) => {}
                    }
                    if !process_control_commands(
                        &settings,
                        &channel,
                        &token,
                        &state,
                        process_start,
                        &mut auto_started,
                    )
                    .await
                    {
                        return Ok(());
                    }
                    continue;
                }
            };
        let (session_id, keepalive_timeout_seconds) = welcome;
        if needs_subscription {
            if let Err(error) = bot_helix
                .subscribe_chat_message(&owner_id, &settings.bot_id, &session_id)
                .await
            {
                crate::setup::runtime_status("reconnecting");
                runtime_error!("Не удалось подписаться на Twitch EventSub: {error}");
                needs_subscription = true;
                tokio::select! {
                    signal = &mut shutdown => {
                        signal?;
                        if let Some(message) = end_recording(&state).await {
                            runtime_info!("{message}");
                        }
                        return Ok(());
                    }
                    _ = tokio::time::sleep(Duration::from_secs(5)) => {}
                }
                if !process_control_commands(
                    &settings,
                    &channel,
                    &token,
                    &state,
                    process_start,
                    &mut auto_started,
                )
                .await
                {
                    return Ok(());
                }
                continue;
            }
            needs_subscription = false;
            runtime_info!("Подписка EventSub на чат #{channel} оформлена.");
        }
        crate::setup::runtime_status("connected");
        event_bus.publish(AppEvent::new(
            "twitch.eventsub",
            "connection.connected",
            json!({
                "channel": channel,
                "owner_id": owner_id,
                "session_id": session_id,
            }),
        ));
        let mut keepalive_timeout = Duration::from_secs(keepalive_timeout_seconds.max(10));
        let mut last_event = Instant::now();
        let mut reconnecting = false;
        let mut token_refresh = tokio::time::interval(Duration::from_secs(300));
        token_refresh.tick().await;
        loop {
            tokio::select! {
                signal = &mut shutdown => {
                    signal?;
                    if let Some(message) = end_recording(&state).await {
                        runtime_info!("{message}");
                    }
                    return Ok(());
                }
                _ = token_refresh.tick() => {
                    match TwitchOAuth::new()
                        .saved_access_token(&settings.client_id, &settings.bot_id)
                        .await
                    {
                        Ok(refreshed) => {
                            if refreshed != token {
                                token = refreshed;
                                bot_helix.set_access_token(token.clone()).await;
                                stream_helix.set_access_token(token.clone()).await;
                                runtime_info!("Токен бота обновлён; клиенты Helix синхронизированы.");
                            }
                        }
                        Err(error) => {
                            runtime_error!("Не удалось проверить/обновить токен бота: {error}");
                        }
                    }
                }
                _ = ticker.tick() => {
                    if let Ok(roles) = control::drain_auth_requests() {
                        for role in roles {
                            let mut pending = auth_in_flight.lock().await;
                            if !claim_auth_request(&mut pending, &role) {
                                continue;
                            }
                            drop(pending);
                            let pending_roles = Arc::clone(&auth_in_flight);
                            let auth_settings = settings.clone();
                            tokio::spawn(async move {
                                authorize_role(role.clone(), auth_settings).await;
                                pending_roles.lock().await.remove(&role);
                            });
                        }
                    }
                    if !process_control_commands(
                        &settings,
                        &channel,
                        &token,
                        &state,
                        process_start,
                        &mut auto_started,
                    )
                    .await
                    {
                        return Ok(());
                    }
                }
                poll_event = poll_rx.recv() => {
                    let Some(poll_event) = poll_event else {
                        return Err("Helix poller остановился".into());
                    };
                    match poll_event {
                        PollEvent::Stream(result) => match result {
                            Ok(Some(info)) => {
                                let stream_id = info["stream_id"].as_str().unwrap_or("");
                                // A new stream can begin between polls without an
                                // observed offline response. Do not carry chat totals
                                // from the previous stream into the new session.
                                if stats
                                    .current()
                                    .is_some_and(|current| current.stream_id != stream_id)
                                {
                                    message_count = 0;
                                    chatters.clear();
                                }
                                let now = StreamStats::now();
                                stats.update_stream(
                                    stream_id,
                                    info["started_at"].as_str().unwrap_or(""),
                                    info["title"].as_str().unwrap_or(""),
                                    info["viewer_count"].as_u64().unwrap_or(0),
                                    info["game_name"].as_str().unwrap_or(""),
                                    now,
                                );
                                let became_live = !was_live;
                                was_live = true;
                                offline_polls = 0;
                                if became_live {
                                    auto_record_pending = settings.auto_record
                                        && state.lock().await.is_none();
                                }
                                if auto_record_pending && !auto_started {
                                    if state.lock().await.is_some() {
                                        // A manual recording already owns the recorder.
                                        auto_record_pending = false;
                                    } else {
                                        match begin_recording(
                                            &settings, &channel, &token, &state,
                                        ).await {
                                            Ok(message) => {
                                                auto_started = true;
                                                auto_record_pending = false;
                                                runtime_info!("Автозапись: {message}");
                                            }
                                            Err(error) => {
                                                runtime_error!(
                                                    "Не удалось запустить автозапись: {error}. Повторю попытку при следующей проверке эфира."
                                                );
                                            }
                                        }
                                    }
                                }
                            }
                            Ok(None) => {
                                // Require two successful offline responses before
                                // closing analytics or the automatic recording.
                                // A transient API error does not end the session.
                                if was_live || stats.current().is_some() {
                                    offline_polls += 1;
                                    if offline_polls >= 2 {
                                        was_live = false;
                                        auto_record_pending = false;
                                        offline_polls = 0;
                                        if stats.current().is_some() {
                                            stats.finish(StreamStats::now());
                                            message_count = 0;
                                            chatters.clear();
                                        }
                                        if auto_started {
                                            auto_started = false;
                                            if let Some(message) = end_recording(&state).await {
                                                runtime_info!("Автозапись: {message}");
                                            }
                                        }
                                    }
                                }
                            }
                            Err(error) => runtime_error!("Проверка эфира не удалась: {error}"),
                        },
                        PollEvent::Followers(result) => match result {
                            Ok(total) => stats.update_followers(total),
                            Err(error) => runtime_error!("Число фолловеров недоступно: {error}"),
                        },
                    }
                }
                _ = tokio::time::sleep_until((last_event + keepalive_timeout).into()) => {
                    runtime_error!("EventSub keepalive истёк; переподключаюсь.");
                    break;
                }
                event = read.next() => {
                    let Some(event) = event else { break; };
                    let frame = match event {
                        Ok(message) => message,
                        Err(error) => {
                            runtime_error!("EventSub WebSocket error: {error}");
                            break;
                        }
                    };
                    let value = match frame {
                        Message::Text(text) => {
                            last_event = Instant::now();
                            match serde_json::from_str::<Value>(&text) {
                                Ok(value) => value,
                                Err(error) => {
                                    runtime_error!("Некорректное EventSub сообщение: {error}");
                                    continue;
                                }
                            }
                        }
                        Message::Ping(payload) => {
                            if write.send(Message::Pong(payload)).await.is_err() {
                                break;
                            }
                            continue;
                        }
                        Message::Close(_) => break,
                        _ => continue,
                    };
                    // Forward the complete decoded EventSub payload before applying
                    // TCRR-specific filtering or command/recording behavior.
                    event_bus.publish(AppEvent::new(
                        "twitch.eventsub",
                        "eventsub.message",
                        value.clone(),
                    ));
                    match parse_server_message(&value) {
                        Ok(ServerMessage::Keepalive | ServerMessage::Welcome { .. } | ServerMessage::Other) => {}
                        Ok(ServerMessage::Reconnect(url)) => {
                            runtime_info!("Twitch EventSub запросил reconnect.");
                            match connect_async(&url).await {
                                Ok((new_stream, _)) => {
                                    let (new_write, mut new_read) = new_stream.split();
                                    match tokio::time::timeout(
                                        Duration::from_secs(10),
                                        read_eventsub_welcome(&mut new_read),
                                    )
                                    .await
                                    {
                                        Ok(Ok((_session_id, seconds))) => {
                                            // Keep the old session alive until the new
                                            // connection has welcomed us; Twitch transfers
                                            // the existing subscription to this session.
                                            let _ = write.send(Message::Close(None)).await;
                                            write = new_write;
                                            read = new_read;
                                            last_event = Instant::now();
                                            keepalive_timeout = Duration::from_secs(seconds.max(10));
                                            continue;
                                        }
                                        Ok(Err(error)) => {
                                            runtime_error!("EventSub reconnect failed: {error}");
                                        }
                                        Err(_) => runtime_error!("EventSub reconnect welcome timeout"),
                                    }
                                }
                                Err(error) => runtime_error!("EventSub reconnect failed: {error}"),
                            }
                            next_url = Some(url);
                            reconnecting = true;
                            break;
                        }
                        Ok(ServerMessage::Revocation(reason)) => {
                            runtime_error!("Подписка EventSub отозвана ({reason}); оформлю заново.");
                            break;
                        }
                        Err(error) => runtime_error!("Не удалось разобрать EventSub: {error}"),
                        Ok(ServerMessage::Chat(message)) => {
                            if message.broadcaster_id != owner_id {
                                continue;
                            }
                            if !message.message_id.is_empty()
                                && !seen_message_ids.insert(message.message_id.clone())
                            {
                                continue;
                            }
                            if !message.message_id.is_empty() {
                                message_order.push_back(message.message_id);
                                if message_order.len() > 4096 {
                                    if let Some(old) = message_order.pop_front() {
                                        seen_message_ids.remove(&old);
                                    }
                                }
                            }
                            if stats.current().is_some() {
                                message_count += 1;
                                if !message.chatter_id.is_empty() {
                                    chatters.insert(message.chatter_id.clone());
                                }
                                stats.update_chat(message_count, chatters.len() as u64);
                            }
                            let nick = chat_name(&message.display_name, &message.login);
                            let stamp = chrono::Local::now().format("%Y-%m-%d %H:%M:%S").to_string();
                            let write_failed = {
                                let mut active = state.lock().await;
                                if let Some(recording) = active.as_mut() {
                                    if let Err(error) = recording.meta.write_user(
                                        &nick,
                                        &message.login,
                                        &message.color,
                                        message.badges.iter().map(|badge| json!(badge)).collect(),
                                    ) {
                                        runtime_error!("Не удалось записать метаданные чата: {error}");
                                    }
                                    let line = module_adapter::format_chat_line(&stamp, &nick, &message.text);
                                    if let Err(error) = recording.file.write_all(line.as_bytes())
                                        .and_then(|_| recording.file.flush())
                                    {
                                        runtime_error!("Ошибка записи чата; останавливаю запись: {error}");
                                        true
                                    } else {
                                        false
                                    }
                                } else {
                                    false
                                }
                            };
                            if write_failed {
                                if let Some(message) = end_recording(&state).await {
                                    runtime_info!("{message}");
                                }
                            }
                            event_bus.publish(AppEvent::new(
                                "twitch.eventsub",
                                "chat.message",
                                json!({
                                    "message_id": message.message_id,
                                    "broadcaster_id": message.broadcaster_id,
                                    "chatter_id": message.chatter_id,
                                    "login": message.login,
                                    "display_name": message.display_name,
                                    "color": message.color,
                                    "badges": message.badges,
                                    "text": message.text,
                                }),
                            ));

                            let command = classify_command(
                                &message.text,
                                &message.chatter_id,
                                &owner_id,
                                &message.badges,
                            );
                            let reply = match command {
                                ChatCommand::Status if up_last.elapsed() >= Duration::from_secs(5) => {
                                    up_last = Instant::now();
                                    let elapsed = started.elapsed().as_secs();
                                    let recording_status = if state.lock().await.is_some() { " | REC ON" } else { "" };
                                    Some(format!(
                                        "BOT UP {}H {}M {}S{}",
                                        elapsed / 3600,
                                        (elapsed % 3600) / 60,
                                        elapsed % 60,
                                        recording_status,
                                    ))
                                }
                                ChatCommand::ToggleRecording { authorized: true } => {
                                    if state.lock().await.is_some() {
                                        auto_started = false;
                                        let result = end_recording(&state).await;
                                        if let Some(message) = result.as_deref() {
                                            // Keep the GUI's recording state in sync when the
                                            // recording is stopped from Twitch chat.
                                            runtime_info!("{message}");
                                        }
                                        result
                                    } else {
                                        match begin_recording(&settings, &channel, &token, &state).await {
                                            Ok(message) => {
                                                // The Python adapter tracks lifecycle events from stdout.
                                                runtime_info!("{message}");
                                                Some(message)
                                            }
                                            Err(error) => Some(format!(
                                                "Не удалось начать запись: {error}"
                                            )),
                                        }
                                    }
                                }
                                ChatCommand::Status
                                | ChatCommand::ToggleRecording { authorized: false }
                                | ChatCommand::None => None,
                            };
                            if let Some(reply) = reply {
                                if let Err(error) = bot_helix
                                    .send_chat_message(&owner_id, &settings.bot_id, &reply)
                                    .await
                                {
                                    match TwitchOAuth::new()
                                        .saved_access_token(&settings.client_id, &settings.bot_id)
                                        .await
                                    {
                                        Ok(refreshed) => {
                                            token = refreshed;
                                            bot_helix.set_access_token(token.clone()).await;
                                            if let Err(retry_error) = bot_helix
                                                .send_chat_message(&owner_id, &settings.bot_id, &reply)
                                                .await
                                            {
                                                runtime_error!("Не удалось ответить в чате: {retry_error}");
                                            }
                                        }
                                        Err(_) => runtime_error!("Не удалось ответить в чате: {error}"),
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
        event_bus.publish(AppEvent::new(
            "twitch.eventsub",
            "connection.disconnected",
            json!({ "channel": channel, "reconnecting": true }),
        ));
        crate::setup::runtime_status("reconnecting");
        if !reconnecting {
            needs_subscription = true;
        }
        if !reconnecting {
            tokio::select! {
                signal = &mut shutdown => {
                    signal?;
                    if let Some(message) = end_recording(&state).await {
                        runtime_info!("{message}");
                    }
                    return Ok(());
                }
                _ = tokio::time::sleep(Duration::from_secs(5)) => {}
            }
        }
        if !process_control_commands(
            &settings,
            &channel,
            &token,
            &state,
            process_start,
            &mut auto_started,
        )
        .await
        {
            return Ok(());
        }
    }
}

#[cfg(test)]
mod tests {
    use super::{chat_name, claim_auth_request};
    use crate::auth::validate_identity as validate_authorization_identity;
    use serde_json::json;

    #[test]
    fn auth_request_deduplication_allows_only_one_active_flow_per_role() {
        let mut pending = std::collections::HashSet::new();
        assert!(claim_auth_request(&mut pending, "bot"));
        assert!(!claim_auth_request(&mut pending, "bot"));
        assert!(claim_auth_request(&mut pending, "owner"));
        pending.remove("bot");
        assert!(claim_auth_request(&mut pending, "bot"));
        assert!(!claim_auth_request(&mut pending, "unknown"));
    }

    #[test]
    fn chat_name_preserves_display_name_and_login() {
        assert_eq!(
            chat_name("Cool Viewer", "coolviewer"),
            "Cool Viewer (coolviewer)"
        );
        assert_eq!(chat_name("coolviewer", "coolviewer"), "coolviewer");
    }

    #[test]
    fn bot_authorization_checks_configured_login_case_insensitively() {
        let identity = json!({"user_id": "123", "login": "mybot"});
        assert_eq!(
            validate_authorization_identity("bot", "", "@MyBot", &identity).unwrap(),
            ("123".into(), "mybot".into())
        );
    }

    #[test]
    fn bot_authorization_rejects_wrong_login_before_token_is_saved() {
        let identity = json!({"user_id": "123", "login": "otherbot"});
        let error =
            validate_authorization_identity("bot", "", "expectedbot", &identity).unwrap_err();
        assert!(error.contains("expectedbot"));
        assert!(error.contains("otherbot"));
    }

    #[test]
    fn owner_authorization_checks_configured_id_and_login() {
        let identity = json!({"user_id": "456", "login": "ownername"});
        assert_eq!(
            validate_authorization_identity("owner", "456", "OwnerName", &identity).unwrap(),
            ("456".into(), "ownername".into())
        );
    }

    #[test]
    fn authorization_rejects_missing_account_id_and_unknown_role() {
        assert!(validate_authorization_identity("bot", "", "", &json!({"login":"bot"})).is_err());
        assert!(validate_authorization_identity("admin", "", "", &json!({"user_id":"1"})).is_err());
    }
}
