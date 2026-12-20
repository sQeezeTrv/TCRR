//! Authorization status and scope constants corresponding to `core/auth.py`.
use crate::config::Settings;

pub const BOT_SCOPES: &str = "user:read:chat user:write:chat user:bot";
pub const OWNER_SCOPES: &str = "channel:bot moderator:read:followers";

#[derive(Clone, Debug)]
pub struct AuthIssue {
    pub role: &'static str,
    pub message: String,
    pub authorization_url: Option<String>,
}

pub fn auth_issues(settings: &Settings, accepted_ids: &[String]) -> Vec<AuthIssue> {
    let has_bot = accepted_ids.iter().any(|id| id == &settings.bot_id);
    let has_owner = accepted_ids.iter().any(|id| id == &settings.owner_id);
    let mut out = Vec::new();
    if !has_bot {
        out.push(AuthIssue {
            role: "bot",
            message: "Нет рабочего токена бота.".into(),
            authorization_url: None,
        });
    }
    if !settings.owner_id.is_empty() && !has_owner {
        out.push(AuthIssue {
            role: "owner",
            message: "Нет рабочего токена владельца.".into(),
            authorization_url: None,
        });
    }
    if settings.app_mode != "shared" && !settings.client_secret.is_empty() {
        for issue in &mut out {
            let scopes = if issue.role == "bot" {
                BOT_SCOPES
            } else {
                OWNER_SCOPES
            };
            issue.authorization_url = Some(format!(
                "{}?scopes={}&force_verify=true",
                settings.auth_base,
                scopes.replace(' ', "%20")
            ));
        }
    }
    if settings.app_mode != "shared" && settings.client_secret.is_empty() {
        out.push(AuthIssue {
            role: "config",
            message: "CLIENT_SECRET пустой: обновление токенов и app-only Helix недоступны.".into(),
            authorization_url: None,
        });
    }
    out
}

/// Validate the Twitch account returned by Device Code OAuth before persisting its token.
pub fn validate_identity(
    role: &str,
    expected_id: &str,
    expected_login: &str,
    identity: &serde_json::Value,
) -> Result<(String, String), String> {
    if !matches!(role, "bot" | "owner") {
        return Err(format!("Неизвестная роль OAuth: {role}"));
    }
    let user_id = identity["user_id"]
        .as_str()
        .filter(|value| !value.is_empty())
        .ok_or("Twitch не вернул ID авторизованного аккаунта")?
        .to_string();
    let expected_id = expected_id.trim();
    if !expected_id.is_empty()
        && expected_id.chars().all(|c| c.is_ascii_digit())
        && user_id != expected_id
    {
        return Err(format!(
            "OAuth {role}: ожидался ID {expected_id}, получен {user_id}"
        ));
    }
    let login = identity["login"]
        .as_str()
        .unwrap_or("")
        .trim()
        .trim_start_matches('@')
        .to_lowercase();
    let configured_login = expected_login.trim();
    let expected_login = if configured_login.is_empty()
        && !expected_id.is_empty()
        && !expected_id.chars().all(|c| c.is_ascii_digit())
    {
        expected_id.trim().trim_start_matches('@').to_lowercase()
    } else {
        configured_login.trim_start_matches('@').to_lowercase()
    };
    if !expected_login.is_empty() && login != expected_login {
        return Err(format!(
            "OAuth {role}: ожидался логин «{expected_login}», получен «{}»",
            if login.is_empty() {
                "не указан"
            } else {
                &login
            }
        ));
    }
    Ok((user_id, login))
}

#[cfg(test)]
mod identity_tests {
    use super::validate_identity;
    use serde_json::json;

    #[test]
    fn validates_login_case_insensitively_and_normalizes_at_prefix() {
        let identity = json!({"user_id":"123", "login":"MyBot"});
        assert_eq!(
            validate_identity("bot", "", "@mybot", &identity).unwrap(),
            ("123".into(), "mybot".into())
        );
    }

    #[test]
    fn rejects_wrong_numeric_id_and_wrong_login() {
        let identity = json!({"user_id":"123", "login":"other"});
        assert!(validate_identity("owner", "456", "", &identity)
            .unwrap_err()
            .contains("456"));
        assert!(validate_identity("bot", "", "expected", &identity)
            .unwrap_err()
            .contains("expected"));
    }

    #[test]
    fn treats_non_numeric_configured_id_as_login_when_login_is_missing() {
        let identity = json!({"user_id":"123", "login":"mybot"});
        assert!(validate_identity("bot", "@mybot", "", &identity).is_ok());
        assert!(validate_identity("bot", "wrongbot", "", &identity).is_err());
    }

    #[test]
    fn rejects_missing_user_id_and_unknown_role() {
        assert!(validate_identity("bot", "", "", &json!({"login":"bot"})).is_err());
        assert!(validate_identity("admin", "", "", &json!({"user_id":"1"})).is_err());
    }
}
