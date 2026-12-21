//! Twitch EventSub WebSocket message decoding.
use serde_json::Value;

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct ChatMessage {
    pub message_id: String,
    pub broadcaster_id: String,
    pub chatter_id: String,
    pub login: String,
    pub display_name: String,
    pub color: String,
    pub badges: Vec<Vec<String>>,
    pub text: String,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum ServerMessage {
    Welcome {
        session_id: String,
        keepalive_timeout_seconds: u64,
    },
    Keepalive,
    Chat(ChatMessage),
    Reconnect(String),
    Revocation(String),
    Other,
}

pub fn parse_server_message(value: &Value) -> Result<ServerMessage, String> {
    let kind = value["metadata"]["message_type"]
        .as_str()
        .ok_or("EventSub message_type is missing")?;
    match kind {
        "session_welcome" => {
            let session = &value["payload"]["session"];
            Ok(ServerMessage::Welcome {
                session_id: session["id"]
                    .as_str()
                    .filter(|id| !id.is_empty())
                    .ok_or("EventSub welcome has no session ID")?
                    .to_string(),
                keepalive_timeout_seconds: session["keepalive_timeout_seconds"]
                    .as_u64()
                    .unwrap_or(10),
            })
        }
        "session_keepalive" => Ok(ServerMessage::Keepalive),
        "session_reconnect" => {
            let url = value["payload"]["session"]["reconnect_url"]
                .as_str()
                .filter(|url| !url.is_empty())
                .ok_or("EventSub reconnect has no URL")?;
            Ok(ServerMessage::Reconnect(url.to_string()))
        }
        "revocation" => Ok(ServerMessage::Revocation(
            value["payload"]["subscription"]["status"]
                .as_str()
                .unwrap_or("unknown")
                .to_string(),
        )),
        "notification" => {
            if value["payload"]["subscription"]["type"].as_str() != Some("channel.chat.message") {
                return Ok(ServerMessage::Other);
            }
            let event = &value["payload"]["event"];
            let chatter_id = event["chatter_user_id"].as_str().unwrap_or("").to_string();
            let login = event["chatter_user_login"]
                .as_str()
                .unwrap_or("")
                .to_string();
            let display_name = event["chatter_user_name"]
                .as_str()
                .filter(|name| !name.trim().is_empty())
                .unwrap_or(&login)
                .replace(':', "")
                .replace(['\r', '\n'], " ");
            let badges = event["badges"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(|badge| {
                    let set = badge["set_id"].as_str()?;
                    let id = badge["id"].as_str()?;
                    let mut row = vec![set.to_string(), id.to_string()];
                    if let Some(info) = badge["info"].as_str().filter(|s| !s.is_empty()) {
                        row.push(info.to_string());
                    }
                    Some(row)
                })
                .collect();
            Ok(ServerMessage::Chat(ChatMessage {
                message_id: value["metadata"]["message_id"]
                    .as_str()
                    .unwrap_or("")
                    .to_string(),
                broadcaster_id: event["broadcaster_user_id"]
                    .as_str()
                    .unwrap_or("")
                    .to_string(),
                chatter_id,
                login,
                display_name,
                color: event["color"].as_str().unwrap_or("").to_string(),
                badges,
                text: event["message"]["text"]
                    .as_str()
                    .unwrap_or("")
                    .replace(['\r', '\n'], " "),
            }))
        }
        _ => Ok(ServerMessage::Other),
    }
}

#[cfg(test)]
mod tests {
    use super::{parse_server_message, ChatMessage, ServerMessage};
    use serde_json::json;

    #[test]
    fn decodes_chat_notification_fields() {
        let value = json!({
            "metadata": {"message_type": "notification"},
            "payload": {
                "subscription": {"type": "channel.chat.message"},
                "event": {
                    "broadcaster_user_id": "10",
                    "chatter_user_id": "20",
                    "chatter_user_login": "coolviewer",
                    "chatter_user_name": "Cool: Viewer",
                    "color": "#abcdef",
                    "badges": [{"set_id":"subscriber", "id":"12", "info":""}],
                    "message": {"text":"hello\nworld"}
                }
            }
        });
        assert_eq!(
            parse_server_message(&value).unwrap(),
            ServerMessage::Chat(ChatMessage {
                message_id: "".into(),
                broadcaster_id: "10".into(),
                chatter_id: "20".into(),
                login: "coolviewer".into(),
                display_name: "Cool Viewer".into(),
                color: "#abcdef".into(),
                badges: vec![vec!["subscriber".into(), "12".into()]],
                text: "hello world".into(),
            })
        );
    }

    #[test]
    fn decodes_session_welcome_and_reconnect() {
        assert_eq!(
            parse_server_message(&json!({"metadata":{"message_type":"session_welcome"},"payload":{"session":{"id":"abc","keepalive_timeout_seconds":20}}})).unwrap(),
            ServerMessage::Welcome { session_id: "abc".into(), keepalive_timeout_seconds: 20 }
        );
        assert_eq!(
            parse_server_message(&json!({"metadata":{"message_type":"session_reconnect"},"payload":{"session":{"reconnect_url":"wss://next"}}})).unwrap(),
            ServerMessage::Reconnect("wss://next".into())
        );
    }
}
