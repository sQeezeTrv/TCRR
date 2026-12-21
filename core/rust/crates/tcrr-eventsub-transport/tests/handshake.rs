use futures_util::stream;
use tcrr_eventsub_transport::read_welcome;
use tokio_tungstenite::tungstenite::Message;

#[tokio::test]
async fn reads_a_welcome_frame_from_a_caller_owned_stream() {
    let frame = Message::Text(
        r#"{"metadata":{"message_type":"session_welcome"},"payload":{"session":{"id":"session-1","keepalive_timeout_seconds":20}}}"#
            .into(),
    );
    let mut frames = stream::iter(vec![Ok::<_, std::io::Error>(frame)]);

    assert_eq!(
        read_welcome(&mut frames).await.unwrap(),
        ("session-1".into(), 20)
    );
}
