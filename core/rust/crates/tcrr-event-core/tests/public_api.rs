use serde_json::json;
use tcrr_event_core::{
    chat_processor::{classify_command, ChatCommand},
    event_bus::{AppEvent, EventBus},
    eventsub::{parse_server_message, ServerMessage},
};

#[test]
fn host_can_publish_and_receive_events() {
    let bus = EventBus::new();
    let receiver = bus.subscribe();

    assert_eq!(
        bus.publish(AppEvent::new(
            "host",
            "chat.message",
            json!({"text": "hello"}),
        )),
        1
    );

    let event = receiver.recv().unwrap();
    assert_eq!(event.source, "host");
    assert_eq!(event.event_type, "chat.message");
    assert_eq!(event.payload["text"], "hello");
}

#[test]
fn host_can_parse_eventsub_without_a_tcrr_runtime() {
    let message = parse_server_message(&json!({
        "metadata": {"message_type": "session_keepalive"}
    }))
    .unwrap();

    assert_eq!(message, ServerMessage::Keepalive);
}

#[test]
fn host_can_use_pure_command_classification() {
    assert_eq!(
        classify_command("!rec", "owner", "owner", &[]),
        ChatCommand::ToggleRecording { authorized: true }
    );
}
