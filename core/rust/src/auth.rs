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
