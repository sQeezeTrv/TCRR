//! Async Twitch Helix client covering the query operations in `core/helix.py`.
use reqwest::{Client, StatusCode};
use serde_json::{json, Value};
use std::{
    collections::{HashMap, HashSet},
    time::{Duration, Instant},
};
use tokio::sync::{Mutex, RwLock};

const API: &str = "https://api.twitch.tv/helix";
const TOKEN_URL: &str = "https://id.twitch.tv/oauth2/token";

#[derive(Debug)]
pub struct HelixError(pub String);
impl std::fmt::Display for HelixError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}
impl std::error::Error for HelixError {}
impl From<reqwest::Error> for HelixError {
    fn from(e: reqwest::Error) -> Self {
        Self(e.to_string())
    }
}

pub struct HelixClient {
    client_id: String,
    client_secret: String,
    access_token: RwLock<Option<String>>,
    http: Client,
    api_base: String,
    cached_token: Mutex<Option<(String, Instant)>>,
}

impl HelixClient {
    pub fn new(
        client_id: impl Into<String>,
        client_secret: impl Into<String>,
        access_token: Option<String>,
    ) -> Self {
        Self {
            client_id: client_id.into(),
            client_secret: client_secret.into(),
            access_token: RwLock::new(access_token),
            http: Client::builder()
                .timeout(Duration::from_secs(10))
                .build()
                .expect("reqwest client"),
            api_base: API.to_string(),
            cached_token: Mutex::new(None),
        }
    }

    /// Override the Helix API origin. Intended for deterministic integration tests.
    pub fn with_api_base(mut self, base: impl Into<String>) -> Self {
        self.api_base = base.into().trim_end_matches('/').to_string();
        self
    }

    /// Replace the user token after the OAuth layer rotates it in SQLite.
    pub async fn set_access_token(&self, token: String) {
        *self.access_token.write().await = Some(token);
    }

    async fn token(&self, force: bool) -> Result<String, HelixError> {
        if self.client_id.is_empty() {
            return Err(HelixError("не задан CLIENT_ID".into()));
        }
        if let Some(token) = self.access_token.read().await.clone() {
            return Ok(token);
        }
        if self.client_secret.is_empty() {
            return Err(HelixError(
                "не заданы CLIENT_ID / CLIENT_SECRET и пользовательский токен".into(),
            ));
        }
        let mut cache = self.cached_token.lock().await;
        if !force {
            if let Some((token, expires)) = cache.as_ref() {
                if Instant::now() < *expires {
                    return Ok(token.clone());
                }
            }
        }
        let response = self
            .http
            .post(TOKEN_URL)
            .form(&[
                ("client_id", self.client_id.as_str()),
                ("client_secret", self.client_secret.as_str()),
                ("grant_type", "client_credentials"),
            ])
            .send()
            .await?;
        let status = response.status();
        if status != StatusCode::OK {
            let body = response.text().await.unwrap_or_default();
            return Err(HelixError(format!(
                "app token: HTTP {status} {}",
                body.chars().take(200).collect::<String>()
            )));
        }
        let data: Value = response.json().await?;
        let token = data["access_token"]
            .as_str()
            .filter(|s| !s.is_empty())
            .ok_or_else(|| HelixError("app token: в ответе нет access_token".into()))?
            .to_string();
        let seconds = data["expires_in"]
            .as_u64()
            .unwrap_or(3600)
            .saturating_sub(300)
            .max(60);
        *cache = Some((token.clone(), Instant::now() + Duration::from_secs(seconds)));
        Ok(token)
    }

    async fn get(&self, path: &str, params: &[(String, String)]) -> Result<Value, HelixError> {
        for attempt in 0..2 {
            let token = self.token(attempt == 1).await?;
            let response = self
                .http
                .get(format!("{}{path}", self.api_base))
                .header("Client-Id", &self.client_id)
                .bearer_auth(token)
                .query(params)
                .send()
                .await?;
            if response.status() == StatusCode::UNAUTHORIZED && attempt == 0 {
                // A supplied user token cannot be refreshed by the app-token
                // endpoint. Retrying it unchanged only repeats the same 401;
                // its owner must refresh it through the OAuth/database layer.
                if self.access_token.read().await.is_some() {
                    return Err(HelixError(format!(
                        "{path}: HTTP 401 — пользовательский токен отклонён; требуется OAuth refresh"
                    )));
                }
                continue;
            }
            if !response.status().is_success() {
                return Err(HelixError(format!("{path}: HTTP {}", response.status())));
            }
            return Ok(response.json().await?);
        }
        Err(HelixError(format!("{path}: токен отклонён (HTTP 401)")))
    }

    pub async fn resolve_logins(
        &self,
        logins: &[String],
    ) -> Result<HashMap<String, String>, HelixError> {
        let mut seen = HashSet::new();
        let names: Vec<_> = logins
            .iter()
            .map(|s| normalize_login(s))
            .filter(|s| {
                !s.is_empty() && !s.chars().all(|c| c.is_ascii_digit()) && seen.insert(s.clone())
            })
            .collect();
        let mut out = HashMap::new();
        for batch in names.chunks(100) {
            let params: Vec<_> = batch.iter().map(|s| ("login".into(), s.clone())).collect();
            let data = self.get("/users", &params).await?;
            for user in data["data"].as_array().into_iter().flatten() {
                let login = user["login"].as_str().unwrap_or("").to_lowercase();
                let id = user["id"].as_str().unwrap_or("");
                if !login.is_empty() && !id.is_empty() {
                    out.insert(login, id.to_string());
                }
            }
        }
        Ok(out)
    }

    pub async fn resolve_ids(&self, ids: &[String]) -> Result<HashMap<String, String>, HelixError> {
        let mut seen = HashSet::new();
        let ids: Vec<_> = ids
            .iter()
            .map(|s| s.trim().to_string())
            .filter(|s| {
                !s.is_empty() && s.chars().all(|c| c.is_ascii_digit()) && seen.insert(s.clone())
            })
            .collect();
        let mut out = HashMap::new();
        for batch in ids.chunks(100) {
            let params: Vec<_> = batch.iter().map(|s| ("id".into(), s.clone())).collect();
            let data = self.get("/users", &params).await?;
            for u in data["data"].as_array().into_iter().flatten() {
                let id = u["id"].as_str().unwrap_or("");
                let login = u["login"].as_str().unwrap_or("").to_lowercase();
                if !id.is_empty() && !login.is_empty() {
                    out.insert(id.to_string(), login);
                }
            }
        }
        Ok(out)
    }

    pub async fn stream_info(&self, user: &str) -> Result<Option<Value>, HelixError> {
        let id = user.trim();
        if id.is_empty() {
            return Err(HelixError("не указан ID или логин канала".into()));
        }
        let key = if id.chars().all(|c| c.is_ascii_digit()) {
            "user_id"
        } else {
            "user_login"
        };
        let data = self
            .get("/streams", &[(key.into(), id.to_lowercase())])
            .await?;
        Ok(data["data"].as_array().and_then(|a|a.first()).map(|s|json!({"stream_id":s["id"].as_str().unwrap_or(""),"started_at":s["started_at"].as_str().unwrap_or(""),"viewer_count":s["viewer_count"].as_i64().unwrap_or(0).max(0),"title":s["title"].as_str().unwrap_or(""),"game_id":s["game_id"].as_str().unwrap_or(""),"game_name":s["game_name"].as_str().unwrap_or("")})))
    }

    pub async fn user_profile(&self, login: &str) -> Result<Option<Value>, HelixError> {
        let name = normalize_login(login);
        if name.is_empty() {
            return Err(HelixError("не указан логин зрителя".into()));
        }
        let data = self
            .get("/users", &[("login".into(), name.clone())])
            .await?;
        Ok(data["data"].as_array().and_then(|a|a.first()).map(|u|json!({"id":u["id"].as_str().unwrap_or(""),"login":u["login"].as_str().unwrap_or(&name),"display_name":u["display_name"].as_str().unwrap_or(&name),"description":u["description"].as_str().unwrap_or(""),"profile_image_url":u["profile_image_url"].as_str().unwrap_or(""),"created_at":u["created_at"].as_str().unwrap_or(""),"broadcaster_type":u["broadcaster_type"].as_str().unwrap_or("")})))
    }

    pub async fn chat_badges(&self, broadcaster_id: Option<&str>) -> Result<Value, HelixError> {
        let (path, params) = if let Some(id) = broadcaster_id {
            ("/chat/badges", vec![("broadcaster_id".into(), id.into())])
        } else {
            ("/chat/badges/global", Vec::new())
        };
        let payload = self.get(path, &params).await?;
        let mut sets = serde_json::Map::new();
        for set in payload["data"].as_array().into_iter().flatten() {
            let id = set["set_id"].as_str().unwrap_or("");
            if id.is_empty() {
                continue;
            }
            let mut versions = serde_json::Map::new();
            for version in set["versions"].as_array().into_iter().flatten() {
                let version_id = version["id"].as_str().unwrap_or("");
                let url = version["image_url_2x"]
                    .as_str()
                    .or(version["image_url_1x"].as_str())
                    .or(version["image_url_4x"].as_str())
                    .unwrap_or("");
                if !version_id.is_empty() && !url.is_empty() {
                    versions.insert(
                        version_id.into(),
                        json!({"url":url,"title":version["title"].as_str().unwrap_or(id)}),
                    );
                }
            }
            sets.insert(id.into(), Value::Object(versions));
        }
        Ok(Value::Object(sets))
    }

    pub async fn live_user_ids(&self, ids: &[String]) -> Result<HashSet<String>, HelixError> {
        let mut live = HashSet::new();
        for batch in ids.chunks(100) {
            let params: Vec<_> = batch
                .iter()
                .map(|id| ("user_id".into(), id.trim().to_string()))
                .collect();
            let data = self.get("/streams", &params).await?;
            for stream in data["data"].as_array().into_iter().flatten() {
                if stream["type"].as_str().unwrap_or("live") == "live" {
                    if let Some(id) = stream["user_id"].as_str() {
                        live.insert(id.into());
                    }
                }
            }
        }
        Ok(live)
    }

    pub async fn follower_count(&self, broadcaster_id: &str) -> Result<u64, HelixError> {
        let data = self
            .get(
                "/channels/followers",
                &[("broadcaster_id".into(), broadcaster_id.into())],
            )
            .await?;
        data["total"]
            .as_u64()
            .ok_or_else(|| HelixError("Twitch did not return follower total".into()))
    }

    /// Subscribe the authenticated bot user to chat notifications for one
    /// broadcaster on an established EventSub WebSocket session.
    pub async fn subscribe_chat_message(
        &self,
        broadcaster_id: &str,
        bot_id: &str,
        session_id: &str,
    ) -> Result<(), HelixError> {
        let token = self.token(false).await?;
        let response = self
            .http
            .post(format!("{}/eventsub/subscriptions", self.api_base))
            .header("Client-Id", &self.client_id)
            .bearer_auth(token)
            .json(&json!({
                "type": "channel.chat.message",
                "version": "1",
                "condition": {
                    "broadcaster_user_id": broadcaster_id,
                    "user_id": bot_id,
                },
                "transport": {
                    "method": "websocket",
                    "session_id": session_id,
                },
            }))
            .send()
            .await?;
        let status = response.status();
        if status != StatusCode::ACCEPTED && !status.is_success() {
            let body = response.text().await.unwrap_or_default();
            return Err(HelixError(format!(
                "EventSub chat subscription: HTTP {status} {}",
                body.chars().take(300).collect::<String>()
            )));
        }
        Ok(())
    }

    /// Send one message as the authenticated bot user.
    pub async fn send_chat_message(
        &self,
        broadcaster_id: &str,
        sender_id: &str,
        message: &str,
    ) -> Result<(), HelixError> {
        let token = self.token(false).await?;
        let response = self
            .http
            .post(format!("{}/chat/messages", self.api_base))
            .header("Client-Id", &self.client_id)
            .bearer_auth(token)
            .json(&json!({
                "broadcaster_id": broadcaster_id,
                "sender_id": sender_id,
                "message": message,
            }))
            .send()
            .await?;
        let status = response.status();
        if !status.is_success() {
            let body = response.text().await.unwrap_or_default();
            return Err(HelixError(format!(
                "Sending Twitch chat message: HTTP {status} {}",
                body.chars().take(300).collect::<String>()
            )));
        }
        Ok(())
    }

    pub async fn follower_info(
        &self,
        broadcaster_id: &str,
        viewer_id: &str,
    ) -> Result<(Option<bool>, Option<String>, u64), HelixError> {
        let mut params = vec![("broadcaster_id".into(), broadcaster_id.into())];
        let viewer_id = viewer_id.trim();
        if !viewer_id.is_empty() {
            params.push(("user_id".into(), viewer_id.to_string()));
        }
        let data = self.get("/channels/followers", &params).await?;
        let rows = data["data"].as_array();
        let first = rows.and_then(|r| r.first());
        let following = if viewer_id.is_empty() {
            None
        } else {
            Some(first.is_some())
        };
        Ok((
            following,
            first
                .and_then(|r| r["followed_at"].as_str())
                .map(str::to_string),
            data["total"].as_u64().unwrap_or(0),
        ))
    }
}

pub fn normalize_login(value: &str) -> String {
    value.trim().trim_start_matches('@').to_lowercase()
}

pub async fn resolve_logins_to_ids(
    client_id: &str,
    client_secret: &str,
    logins: &[String],
) -> Result<HashMap<String, String>, HelixError> {
    HelixClient::new(client_id, client_secret, None)
        .resolve_logins(logins)
        .await
}

/// Normalize account IDs/logins and persist resolved values when auto-save is enabled.
pub async fn ensure_resolved_settings(
    mut settings: crate::config::Settings,
) -> Result<crate::config::Settings, HelixError> {
    let original_bot_id = settings.bot_id.clone();
    let original_owner_id = settings.owner_id.clone();
    let mut bot_id = settings.bot_id.trim().to_string();
    let mut owner_id = settings.owner_id.trim().to_string();
    let mut bot_login = normalize_login(&settings.bot_login);
    let mut owner_login = normalize_login(&settings.owner_login);
    if !bot_id.is_empty() && !bot_id.chars().all(|c| c.is_ascii_digit()) {
        if bot_login.is_empty() {
            bot_login = normalize_login(&bot_id);
        }
        bot_id.clear();
    }
    if !owner_id.is_empty() && !owner_id.chars().all(|c| c.is_ascii_digit()) {
        if owner_login.is_empty() {
            owner_login = normalize_login(&owner_id);
        }
        owner_id.clear();
    }
    let names: Vec<String> = [
        (!bot_id.is_empty(), bot_login.clone()),
        (!owner_id.is_empty(), owner_login.clone()),
    ]
    .into_iter()
    .filter_map(|(has_id, name)| {
        if !has_id && !name.is_empty() {
            Some(name)
        } else {
            None
        }
    })
    .collect();
    let mut resolved = HashMap::new();
    if !names.is_empty() && !settings.client_id.is_empty() && !settings.client_secret.is_empty() {
        resolved =
            resolve_logins_to_ids(&settings.client_id, &settings.client_secret, &names).await?;
    }
    let mut did_resolve = false;
    if bot_id.is_empty() {
        if let Some(id) = resolved.get(&bot_login) {
            bot_id = id.clone();
            did_resolve = true;
        }
    }
    if owner_id.is_empty() {
        if let Some(id) = resolved.get(&owner_login) {
            owner_id = id.clone();
            did_resolve = true;
        }
    }
    if settings.auto_save_ids
        && did_resolve
        && (bot_id != original_bot_id || owner_id != original_owner_id)
    {
        let mut values =
            crate::config::load_env_values(false).map_err(|e| HelixError(e.to_string()))?;
        values.insert("TWITCH_BOT_ID".into(), bot_id.clone());
        values.insert("TWITCH_OWNER_ID".into(), owner_id.clone());
        values.insert("TWITCH_BOT_LOGIN".into(), bot_login.clone());
        values.insert("TWITCH_OWNER_LOGIN".into(), owner_login.clone());
        crate::config::save_env_values(&values).map_err(|e| HelixError(e.to_string()))?;
    }
    settings.bot_id = bot_id;
    settings.owner_id = owner_id;
    settings.bot_login = bot_login;
    settings.owner_login = owner_login;
    Ok(settings)
}
