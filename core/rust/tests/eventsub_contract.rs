use serde_json::json;
use tcrr_core::eventsub::{parse_server_message, ChatMessage, ServerMessage};

#[test]
fn welcome_requires_nonempty_session_id_and_uses_protocol_default_timeout() {
    let message = json!({
        "metadata": {"message_type": "session_welcome"},
        "payload": {"session": {"id": "session-abc"}}
    });
    assert_eq!(
        parse_server_message(&message).unwrap(),
        ServerMessage::Welcome {
            session_id: "session-abc".into(),
            keepalive_timeout_seconds: 10
        }
    );

    let missing_id = json!({
        "metadata": {"message_type": "session_welcome"},
        "payload": {"session": {"id": ""}}
    });
    assert!(parse_server_message(&missing_id)
        .unwrap_err()
        .contains("no session ID"));
}

#[test]
fn keepalive_is_recognized_without_payload() {
    assert_eq!(
        parse_server_message(&json!({
            "metadata": {"message_type": "session_keepalive"}
        }))
        .unwrap(),
        ServerMessage::Keepalive
    );
}

#[test]
fn reconnect_requires_a_nonempty_url() {
    let valid = json!({
        "metadata": {"message_type": "session_reconnect"},
        "payload": {"session": {"reconnect_url": "wss://eventsub.example/reconnect"}}
    });
    assert_eq!(
        parse_server_message(&valid).unwrap(),
        ServerMessage::Reconnect("wss://eventsub.example/reconnect".into())
    );

    for invalid in [
        json!({"metadata":{"message_type":"session_reconnect"},"payload":{"session":{"reconnect_url":""}}}),
        json!({"metadata":{"message_type":"session_reconnect"},"payload":{"session":{}}}),
    ] {
        assert!(parse_server_message(&invalid).is_err());
    }
}

#[test]
fn revocation_without_status_is_reported_as_unknown() {
    let message = json!({
        "metadata": {"message_type": "revocation"},
        "payload": {"subscription": {}}
    });
    assert_eq!(
        parse_server_message(&message).unwrap(),
        ServerMessage::Revocation("unknown".into())
    );
}

#[test]
fn non_chat_notifications_are_ignored() {
    let message = json!({
        "metadata": {"message_type": "notification"},
        "payload": {
            "subscription": {"type": "channel.follow"},
            "event": {"user_name": "someone"}
        }
    });
    assert_eq!(
            parse_server_message(&message).unwrap(),
            ServerMessage::Other
        );
}

#[test]
fn chat_notification_sanitizes_display_name_and_message_newlines() {
    let message = json!({
        "metadata": {"message_type": "notification", "message_id": "msg-42"},
        "payload": {
            "subscription": {"type": "channel.chat.message"},
            "event": {
                "broadcaster_user_id": "100",
                "chatter_user_id": "200",
                "chatter_user_login": "viewer_login",
                "chatter_user_name": "Viewer:\r\nName",
                "color": "#123456",
                "badges": [
                    {"set_id": "subscriber", "id": "12", "info": "6"},
                    {"set_id": "moderator", "id": "1", "info": ""},
                    {"set_id": 7, "id": "invalid"},
                    {"set_id": "missing-id"}
                ],
                "message": {"text": "first\r\nsecond\nthird"}
            }
        }
    });

    assert_eq!(
        parse_server_message(&message).unwrap(),
        ServerMessage::Chat(ChatMessage {
            message_id: "msg-42".into(),
            broadcaster_id: "100".into(),
            chatter_id: "200".into(),
            login: "viewer_login".into(),
            display_name: "Viewer  Name".into(),
            color: "#123456".into(),
            badges: vec![
                vec!["subscriber".into(), "12".into(), "6".into()],
                vec!["moderator".into(), "1".into()]
            ],
            text: "first  second third".into()
        })
    );
}

#[test]
fn malformed_or_unknown_envelopes_fail_safely() {
    assert!(parse_server_message(&json!({})).is_err());
    assert!(parse_server_message(&json!({"metadata": {}})).is_err());
    assert_eq!(
        parse_server_message(&json!({"metadata":{"message_type":"future_event"}})).unwrap(),
        ServerMessage::Other
    );
}
