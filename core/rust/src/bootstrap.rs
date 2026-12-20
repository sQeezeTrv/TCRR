//! Runtime account resolution and shared-app login bootstrap from `runner.py`.
use crate::{
    auth::BOT_SCOPES,
    config::{self, Settings},
    database::{self, Token},
    oauth::TwitchOAuth,
    paths,
};
use std::collections::BTreeMap;

/// Resolve settings and ensure the shared public application has a saved bot
/// token before the chat runtime starts.
pub async fn prepare_runtime_settings(mut settings: Settings) -> Result<Settings, String> {
    if settings.app_mode != "shared" {
        return crate::helix::ensure_resolved_settings(settings)
            .await
            .map_err(|e| e.to_string());
    }

    let oauth = TwitchOAuth::new();
    let db = database::open_database(paths::database_file()).map_err(|e| e.to_string())?;
    let tokens = database::load_tokens(&db).map_err(|e| e.to_string())?;
    let configured_id = settings.bot_id.trim().to_string();
    let configured_login = if settings.bot_login.is_empty()
        && !configured_id.is_empty()
        && !configured_id.chars().all(|c| c.is_ascii_digit())
    {
        configured_id.clone()
    } else {
        settings.bot_login.clone()
    };

    // Match Python startup behavior: reuse a valid token for the configured
    // numeric bot account; otherwise request Device Code authorization.
    let existing = if configured_id.chars().all(|c| c.is_ascii_digit()) && !configured_id.is_empty()
    {
        tokens.into_iter().find(|t| t.user_id == configured_id)
    } else {
        None
    };
    let (identity, token_pair, needs_save) = if let Some(saved) = existing {
        match oauth.validate(&settings.client_id, &saved.token).await {
            Ok(identity) if identity["user_id"].as_str() == Some(saved.user_id.as_str()) => {
                (identity, (saved.token, saved.refresh), false)
            }
            _ => {
                let identity = oauth
                    .device_code_login(&settings.client_id, BOT_SCOPES)
                    .await
                    .map_err(|e| e.to_string())?;
                let pair = token_pair(&identity)?;
                (identity, pair, true)
            }
        }
    } else {
        let identity = oauth
            .device_code_login(&settings.client_id, BOT_SCOPES)
            .await
            .map_err(|e| e.to_string())?;
        let pair = token_pair(&identity)?;
        (identity, pair, true)
    };

    let (bot_id, actual_login) =
        validate_bot_identity(&identity, &configured_id, &configured_login)?;

    if needs_save {
        database::save_token(
            &db,
            &Token {
                user_id: bot_id.clone(),
                token: token_pair.0.clone(),
                refresh: token_pair.1.clone(),
            },
        )
        .map_err(|e| e.to_string())?;
    }

    let owner_login = if !settings.owner_login.is_empty() {
        settings.owner_login.clone()
    } else if !settings.owner_id.trim().is_empty()
        && !settings.owner_id.chars().all(|c| c.is_ascii_digit())
    {
        settings
            .owner_id
            .trim()
            .trim_start_matches('@')
            .to_lowercase()
    } else {
        settings.owner_login.clone()
    };
    let owner_id = if settings.owner_id.chars().all(|c| c.is_ascii_digit())
        && !settings.owner_id.trim().is_empty()
    {
        settings.owner_id.trim().to_string()
    } else if !owner_login.is_empty() {
        oauth
            .resolve_user_id(&settings.client_id, &token_pair.0, &owner_login)
            .await
            .map_err(|e| e.to_string())?
            .ok_or_else(|| format!("Не удалось найти канал Twitch «{owner_login}»."))?
    } else {
        String::new()
    };

    if settings.auto_save_ids {
        let mut values: BTreeMap<String, String> =
            config::load_env_values(false).map_err(|e| e.to_string())?;
        values.insert("TWITCH_BOT_ID".into(), bot_id.clone());
        values.insert(
            "TWITCH_BOT_LOGIN".into(),
            if actual_login.is_empty() {
                settings.bot_login.clone()
            } else {
                actual_login.clone()
            },
        );
        values.insert("TWITCH_OWNER_ID".into(), owner_id.clone());
        values.insert("TWITCH_OWNER_LOGIN".into(), owner_login.clone());
        config::save_env_values(&values).map_err(|e| e.to_string())?;
    }
    settings.bot_id = bot_id;
    settings.bot_login = if actual_login.is_empty() {
        configured_login
    } else {
        actual_login
    };
    settings.owner_id = owner_id;
    settings.owner_login = owner_login;

    let missing = settings.missing();
    if !missing.is_empty() {
        return Err(format!(
            "CONFIG: Недостающие настройки: {}",
            missing.join(", ")
        ));
    }
    Ok(settings)
}

fn token_pair(identity: &serde_json::Value) -> Result<(String, String), String> {
    let access = identity["access_token"]
        .as_str()
        .filter(|value| !value.is_empty())
        .ok_or("В ответе Twitch отсутствует access_token")?;
    let refresh = identity["refresh_token"]
        .as_str()
        .filter(|value| !value.is_empty())
        .ok_or("В ответе Twitch отсутствует refresh_token")?;
    Ok((access.to_string(), refresh.to_string()))
}


/// Check the identity returned by Twitch against the configured bot account.
fn validate_bot_identity(
    identity: &serde_json::Value,
    configured_id: &str,
    configured_login: &str,
) -> Result<(String, String), String> {
    let bot_id = identity["user_id"]
        .as_str()
        .filter(|id| !id.is_empty())
        .ok_or("Twitch не вернул ID авторизованного аккаунта бота")?
        .to_string();

    if !configured_id.is_empty()
        && configured_id.chars().all(|c| c.is_ascii_digit())
        && configured_id != bot_id
    {
        return Err(format!(
            "Авторизован другой аккаунт бота: ожидался ID {configured_id}, получен {bot_id}."
        ));
    }

    let actual_login = identity["login"].as_str().unwrap_or("").to_lowercase();
    let expected_login = configured_login
        .trim()
        .trim_start_matches('@')
        .to_lowercase();
    if !expected_login.is_empty() && actual_login != expected_login {
        let shown_login = if actual_login.is_empty() {
            "не указан"
        } else {
            actual_login.as_str()
        };
        return Err(format!(
            "Авторизован не тот аккаунт бота: ожидался логин «{expected_login}», получен «{shown_login}»."
        ));
    }

    Ok((bot_id, actual_login))
}

#[cfg(test)]
mod tests {
    use super::validate_bot_identity;
    use serde_json::json;

    #[test]
    fn accepts_configured_bot_login_case_insensitively() {
        let identity = json!({"user_id": "12345", "login": "MyBot"});
        let (id, login) = validate_bot_identity(&identity, "", "@mybot").unwrap();
        assert_eq!(id, "12345");
        assert_eq!(login, "mybot");
    }

    #[test]
    fn rejects_a_different_configured_bot_login_with_both_names() {
        let identity = json!({"user_id": "12345", "login": "otherbot"});
        let error = validate_bot_identity(&identity, "", "mybot").unwrap_err();
        assert!(error.contains("mybot"));
        assert!(error.contains("otherbot"));
    }

    #[test]
    fn rejects_a_different_numeric_bot_id() {
        let identity = json!({"user_id": "12345", "login": "mybot"});
        let error = validate_bot_identity(&identity, "67890", "mybot").unwrap_err();
        assert!(error.contains("67890"));
        assert!(error.contains("12345"));
    }

    #[test]
    fn rejects_identity_without_user_id() {
        let identity = json!({"login": "mybot"});
        assert!(validate_bot_identity(&identity, "", "mybot").is_err());
    }
}
