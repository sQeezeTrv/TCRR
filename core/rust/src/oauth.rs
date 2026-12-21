//! Twitch public-app OAuth primitives. Browser launching and GUI prompts are
//! left to the application layer; this module performs the HTTP flow.
use reqwest::{Client, StatusCode};
use serde_json::Value;
use std::{
    collections::HashMap,
    sync::{Arc, Mutex as StdMutex, OnceLock},
    time::{Duration, Instant},
};
use tokio::sync::{Mutex, OwnedMutexGuard};
use tokio::time::sleep;

const INVALID_TOKEN_MESSAGE: &str = "Twitch access token is invalid or expired.";

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum OAuthErrorKind {
    InvalidToken,
    Other,
}

#[derive(Debug)]
pub struct OAuthError(pub String);

impl OAuthError {
    /// Classify the failure without relying on a loose substring match.
    pub fn kind(&self) -> OAuthErrorKind {
        if self.0 == INVALID_TOKEN_MESSAGE {
            OAuthErrorKind::InvalidToken
        } else {
            OAuthErrorKind::Other
        }
    }
}

impl std::fmt::Display for OAuthError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.0)
    }
}
impl std::error::Error for OAuthError {}
impl From<reqwest::Error> for OAuthError {
    fn from(e: reqwest::Error) -> Self {
        Self(e.to_string())
    }
}

pub struct TwitchOAuth {
    http: Client,
    base_url: String,
    device_poll_interval: Option<Duration>,
    device_slow_down: Duration,
    device_expiry: Option<Duration>,
    open_browser: bool,
    logger: std::sync::Arc<dyn Fn(&str) + Send + Sync>,
}
impl Default for TwitchOAuth {
    fn default() -> Self {
        Self::new()
    }
}
impl TwitchOAuth {
    pub fn new() -> Self {
        Self {
            http: Client::builder()
                .timeout(Duration::from_secs(15))
                .build()
                .expect("reqwest client"),
            base_url: "https://id.twitch.tv".into(),
            device_poll_interval: None,
            device_slow_down: Duration::from_secs(5),
            device_expiry: None,
            open_browser: true,
            logger: std::sync::Arc::new(|_| {}),
        }
    }

    /// Override Twitch API origin for deterministic local integration tests.
    pub fn with_api_base(mut self, base: impl Into<String>) -> Self {
        self.base_url = base.into().trim_end_matches('/').to_string();
        self
    }

    /// Configure short, deterministic timings for Device Code integration tests.
    /// Production defaults remain Twitch-provided intervals and expiry values.
    pub fn with_device_poll_timing(
        mut self,
        poll_interval: Duration,
        slow_down_increment: Duration,
        expiry: Duration,
    ) -> Self {
        self.device_poll_interval = Some(poll_interval);
        self.device_slow_down = slow_down_increment;
        self.device_expiry = Some(expiry);
        self
    }

    /// Route informational messages to an application-owned logger.
    pub fn with_logger(mut self, logger: impl Fn(&str) + Send + Sync + 'static) -> Self {
        self.logger = std::sync::Arc::new(logger);
        self
    }

    fn log(&self, message: impl AsRef<str>) {
        (self.logger)(message.as_ref());
    }

    /// Disable launching an external browser (for headless integration tests).
    pub fn without_browser(mut self) -> Self {
        self.open_browser = false;
        self
    }

    pub async fn validate(&self, client_id: &str, token: &str) -> Result<Value, OAuthError> {
        let response = self
            .http
            .get(format!("{}{}", self.base_url, "/oauth2/validate"))
            .header("Authorization", format!("OAuth {token}"))
            .send()
            .await?;
        if response.status() == StatusCode::UNAUTHORIZED {
            return Err(OAuthError(INVALID_TOKEN_MESSAGE.into()));
        }
        if response.status() != StatusCode::OK {
            return Err(OAuthError(format!(
                "Twitch token validation failed (HTTP {}).",
                response.status()
            )));
        }
        let data: Value = response.json().await?;
        if data["client_id"].as_str() != Some(client_id)
            || data["user_id"].as_str().unwrap_or("").is_empty()
        {
            return Err(OAuthError(
                "Saved token belongs to another Twitch application or has no account ID.".into(),
            ));
        }
        Ok(data)
    }

    /// Device flow returns the token response plus validated account identity.
    /// Caller should display `verification_uri` and `user_code` to the user.
    pub async fn device_code_login(
        &self,
        client_id: &str,
        scopes: &str,
    ) -> Result<Value, OAuthError> {
        if client_id.is_empty() {
            return Err(OAuthError("Client ID is empty.".into()));
        }
        let response = self
            .http
            .post(format!("{}{}", self.base_url, "/oauth2/device"))
            .form(&[
                ("client_id", client_id),
                (
                    "scopes",
                    scopes
                        .split_whitespace()
                        .collect::<Vec<_>>()
                        .join(" ")
                        .as_str(),
                ),
            ])
            .send()
            .await?;
        let status = response.status();
        let payload: Value = response.json().await?;
        if status != StatusCode::OK {
            return Err(OAuthError(format!(
                "Could not start Twitch authorization (HTTP {status})."
            )));
        }
        let device = payload["device_code"].as_str().unwrap_or("");
        if device.is_empty()
            || payload["user_code"].as_str().unwrap_or("").is_empty()
            || payload["verification_uri"]
                .as_str()
                .unwrap_or("")
                .is_empty()
        {
            return Err(OAuthError(
                "Twitch returned an incomplete Device Code response.".into(),
            ));
        }
        self.log(format!(
            "Авторизация Twitch: откройте {} и введите код {}",
            payload["verification_uri"].as_str().unwrap_or(""),
            payload["user_code"].as_str().unwrap_or("")
        ));
        if self.open_browser {
            open_verification_page(payload["verification_uri"].as_str().unwrap_or(""));
        }
        let mut interval = self.device_poll_interval.unwrap_or_else(|| {
            Duration::from_secs(payload["interval"].as_u64().unwrap_or(5).max(1))
        });
        let expiry = self.device_expiry.unwrap_or_else(|| {
            Duration::from_secs(payload["expires_in"].as_u64().unwrap_or(600).max(30))
        });
        let deadline = Instant::now() + expiry;
        while Instant::now() < deadline {
            sleep(interval).await;
            let response = self
                .http
                .post(format!("{}{}", self.base_url, "/oauth2/token"))
                .form(&[
                    ("client_id", client_id),
                    ("device_code", device),
                    ("grant_type", "urn:ietf:params:oauth:grant-type:device_code"),
                ])
                .send()
                .await;
            let response = match response {
                Ok(response) => response,
                Err(error) => {
                    self.log(format!(
                        "Временная ошибка сети при ожидании авторизации Twitch: {error}"
                    ));
                    continue;
                }
            };
            let status = response.status();
            let mut result: Value = match response.json().await {
                Ok(result) => result,
                Err(error) => {
                    self.log(format!(
                        "Twitch вернул временно нечитаемый ответ авторизации: {error}"
                    ));
                    continue;
                }
            };
            if status == StatusCode::TOO_MANY_REQUESTS || status.is_server_error() {
                self.log(format!(
                    "Twitch временно недоступен при авторизации (HTTP {status}); повторяю."
                ));
                continue;
            }
            if status == StatusCode::OK {
                if result["access_token"].as_str().unwrap_or("").is_empty()
                    || result["refresh_token"].as_str().unwrap_or("").is_empty()
                {
                    return Err(OAuthError(
                        "Twitch returned an incomplete token response.".into(),
                    ));
                }
                let identity = self
                    .validate(client_id, result["access_token"].as_str().unwrap())
                    .await?;
                if let (Some(dst), Some(src)) = (result.as_object_mut(), identity.as_object()) {
                    for (k, v) in src {
                        dst.insert(k.clone(), v.clone());
                    }
                }
                return Ok(result);
            }
            let error = result["message"]
                .as_str()
                .or(result["error"].as_str())
                .unwrap_or("")
                .to_lowercase();
            match error.as_str() {
                "authorization_pending" => {}
                "slow_down" => interval += self.device_slow_down,
                "expired_token" | "access_denied" | "unsupported_grant_type" => {
                    return Err(OAuthError(format!(
                        "Twitch Device Code authorization failed: {error}."
                    )))
                }
                _ => {
                    return Err(OAuthError(format!(
                        "Twitch Device Code authorization failed (HTTP {status})."
                    )))
                }
            }
        }
        Err(OAuthError(
            "Время ожидания авторизации Twitch истекло.".into(),
        ))
    }

    pub async fn resolve_user_id(
        &self,
        client_id: &str,
        token: &str,
        login: &str,
    ) -> Result<Option<String>, OAuthError> {
        let name = login.trim().trim_start_matches('@').to_lowercase();
        if name.is_empty() {
            return Ok(None);
        }
        let response = self
            .http
            .get("https://api.twitch.tv/helix/users")
            .query(&[("login", name)])
            .header("Client-Id", client_id)
            .bearer_auth(token)
            .send()
            .await?;
        if response.status() != StatusCode::OK {
            return Err(OAuthError(format!(
                "Twitch user lookup failed (HTTP {}).",
                response.status()
            )));
        }
        let data: Value = response.json().await?;
        Ok(data["data"]
            .as_array()
            .and_then(|a| a.first())
            .and_then(|u| u["id"].as_str())
            .map(str::to_string))
    }

    async fn refresh(
        &self,
        client_id: &str,
        refresh: &str,
    ) -> Result<(String, String), OAuthError> {
        let response = self
            .http
            .post(format!("{}{}", self.base_url, "/oauth2/token"))
            .form(&[
                ("client_id", client_id),
                ("grant_type", "refresh_token"),
                ("refresh_token", refresh),
            ])
            .send()
            .await?;
        let status = response.status();
        let data: Value = response.json().await?;
        if status != StatusCode::OK {
            return Err(OAuthError(format!(
                "Не удалось обновить Twitch-токен: {}",
                data["message"]
                    .as_str()
                    .or(data["error"].as_str())
                    .unwrap_or("HTTP error")
            )));
        }
        let access = data["access_token"].as_str().unwrap_or("").to_string();
        let rotated = data["refresh_token"].as_str().unwrap_or("").to_string();
        if access.is_empty() || rotated.is_empty() {
            return Err(OAuthError(
                "Twitch не вернул полную пару новых access/refresh токенов.".into(),
            ));
        }
        Ok((access, rotated))
    }

    /// Load, validate and, if needed, rotate one locally stored user token.
    /// A process-wide per-database/account lock serializes refresh-token use.
    pub async fn saved_access_token(
        &self,
        client_id: &str,
        user_id: &str,
    ) -> Result<String, OAuthError> {
        self.saved_access_token_at(client_id, user_id, crate::paths::database_file())
            .await
    }

    /// Same token lifecycle with an explicit database path for isolated tests.
    pub async fn saved_access_token_at(
        &self,
        client_id: &str,
        user_id: &str,
        database_path: impl AsRef<std::path::Path>,
    ) -> Result<String, OAuthError> {
        static LOCKS: OnceLock<StdMutex<HashMap<String, Arc<Mutex<()>>>>> = OnceLock::new();
        let path = database_path.as_ref().to_path_buf();
        let uid = user_id.trim();
        if uid.is_empty() {
            return Err(OAuthError(
                "Локальный токен Twitch не найден. Сначала авторизуй аккаунт.".into(),
            ));
        }
        let key = format!("{}|{}|{}", path.display(), client_id, uid);
        let lock = LOCKS
            .get_or_init(|| StdMutex::new(HashMap::new()))
            .lock()
            .map_err(|_| OAuthError("token lock poisoned".into()))?
            .entry(key)
            .or_insert_with(|| Arc::new(Mutex::new(())))
            .clone();
        let _guard: OwnedMutexGuard<()> = lock.lock_owned().await;
        let db = crate::database::open_database(&path).map_err(|e| OAuthError(e.to_string()))?;
        let saved = crate::database::token_for_user(&db, uid)
            .map_err(|e| OAuthError(e.to_string()))?
            .ok_or_else(|| {
                OAuthError("Нет токена владельца. Авторизуй его в настройках.".into())
            })?;
        let access = match self.validate(client_id, &saved.token).await {
            Ok(identity) => {
                if identity["user_id"].as_str() != Some(uid) {
                    return Err(OAuthError(
                        "Сохранённый токен принадлежит другому Twitch-аккаунту.".into(),
                    ));
                }
                return Ok(saved.token);
            }
            Err(e) if e.kind() == OAuthErrorKind::InvalidToken => {
                let (new_access, new_refresh) = self.refresh(client_id, &saved.refresh).await?;
                // Persist a rotated refresh token before validation; Twitch may have invalidated the old one already.
                crate::database::save_token(
                    &db,
                    &crate::database::Token {
                        user_id: uid.into(),
                        token: new_access.clone(),
                        refresh: new_refresh,
                    },
                )
                .map_err(|e| OAuthError(e.to_string()))?;
                new_access
            }
            Err(e) => return Err(e),
        };
        let identity = self.validate(client_id, &access).await?;
        if identity["user_id"].as_str() != Some(uid) {
            return Err(OAuthError(
                "Обновлённый токен принадлежит другому Twitch-аккаунту.".into(),
            ));
        }
        Ok(access)
    }
}

#[cfg(target_os = "linux")]
fn open_verification_page(url: &str) {
    if url.is_empty() {
        return;
    }
    // Match Python's best-effort webbrowser.open behavior. Keep the URL/code
    // in the log above so authentication remains possible in headless setups.
    let _ = std::process::Command::new("xdg-open")
        .arg(url)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn();
}

#[cfg(target_os = "windows")]
fn open_verification_page(url: &str) {
    if url.is_empty() {
        return;
    }
    let _ = std::process::Command::new("cmd")
        .args(["/C", "start", "", url])
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn();
}

#[cfg(target_os = "macos")]
fn open_verification_page(url: &str) {
    if url.is_empty() {
        return;
    }
    let _ = std::process::Command::new("open")
        .arg(url)
        .stdin(std::process::Stdio::null())
        .stdout(std::process::Stdio::null())
        .stderr(std::process::Stdio::null())
        .spawn();
}

#[cfg(not(any(target_os = "linux", target_os = "windows", target_os = "macos")))]
fn open_verification_page(_url: &str) {}

#[cfg(test)]
mod tests {
    use super::{OAuthError, OAuthErrorKind, INVALID_TOKEN_MESSAGE};

    #[test]
    fn only_explicit_invalid_token_error_is_refreshable() {
        assert_eq!(
            OAuthError(INVALID_TOKEN_MESSAGE.into()).kind(),
            OAuthErrorKind::InvalidToken
        );
        assert_eq!(
            OAuthError("Twitch token validation failed (HTTP 503).".into()).kind(),
            OAuthErrorKind::Other
        );
        assert_eq!(
            OAuthError("network error: invalid or expired connection".into()).kind(),
            OAuthErrorKind::Other
        );
    }
}
