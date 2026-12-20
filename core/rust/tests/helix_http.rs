use tcrr_core::helix::HelixClient;
use tokio::{
    io::{AsyncReadExt, AsyncWriteExt},
    net::TcpListener,
    task::JoinHandle,
};

async fn mock_once(status: &str, body: &str) -> (String, JoinHandle<String>) {
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let address = listener.local_addr().unwrap();
    let status = status.to_string();
    let body = body.to_string();
    let task = tokio::spawn(async move {
        let (mut socket, _) = listener.accept().await.unwrap();
        let mut request = Vec::new();
        let mut chunk = [0u8; 4096];
        let header_end;
        loop {
            let read = socket.read(&mut chunk).await.unwrap();
            assert!(read > 0, "client closed before sending HTTP headers");
            request.extend_from_slice(&chunk[..read]);
            if let Some(position) = request.windows(4).position(|w| w == b"\r\n\r\n") {
                header_end = position + 4;
                break;
            }
            assert!(request.len() < 64 * 1024, "HTTP headers too large");
        }

        let headers = String::from_utf8_lossy(&request[..header_end]).to_ascii_lowercase();
        let content_length = headers
            .lines()
            .find_map(|line| line.strip_prefix("content-length:"))
            .and_then(|value| value.trim().parse::<usize>().ok())
            .unwrap_or(0);
        while request.len() < header_end + content_length {
            let read = socket.read(&mut chunk).await.unwrap();
            assert!(read > 0, "client closed before sending HTTP body");
            request.extend_from_slice(&chunk[..read]);
        }

        let response = format!(
            "HTTP/1.1 {status}\r\ncontent-type: application/json\r\ncontent-length: {}\r\nconnection: close\r\n\r\n{body}",
            body.len()
        );
        socket.write_all(response.as_bytes()).await.unwrap();
        String::from_utf8_lossy(&request).into_owned()
    });
    (format!("http://{address}"), task)
}

fn client(base: &str) -> HelixClient {
    HelixClient::new("test-client", "test-secret", Some("user-token".into())).with_api_base(base)
}

#[tokio::test]
async fn helix_stream_info_uses_mock_server_and_parses_real_response() {
    let payload = r#"{"data":[{"id":"stream-7","started_at":"2026-12-20T10:00:00Z","viewer_count":123,"title":"Test stream","game_id":"42","game_name":"Test game"}]}"#;
    let (base, server) = mock_once("200 OK", payload).await;

    let result = client(&base).stream_info("Example_Channel").await.unwrap();
    let request = server.await.unwrap();

    assert!(request.starts_with("GET /streams?user_login=example_channel "));
    assert!(request
        .to_ascii_lowercase()
        .contains("authorization: bearer user-token"));
    assert_eq!(result.unwrap()["stream_id"], "stream-7");
}

#[tokio::test]
async fn helix_user_token_401_is_not_retried_with_the_same_token() {
    let (base, server) = mock_once("401 Unauthorized", r#"{"message":"invalid token"}"#).await;

    let error = client(&base).stream_info("channel").await.unwrap_err();
    let request = server.await.unwrap();

    assert!(error.to_string().contains("HTTP 401"));
    assert!(error.to_string().contains("OAuth refresh"));
    assert_eq!(request.matches("GET /streams").count(), 1);
}

#[tokio::test]
async fn helix_rate_limit_error_preserves_http_status() {
    let (base, server) = mock_once("429 Too Many Requests", r#"{"message":"slow down"}"#).await;

    let error = client(&base).follower_count("123").await.unwrap_err();
    let request = server.await.unwrap();

    assert!(error.to_string().contains("HTTP 429"));
    assert!(request.starts_with("GET /channels/followers?"));
}

#[tokio::test]
async fn helix_eventsub_subscription_sends_expected_payload() {
    let (base, server) = mock_once("202 Accepted", "{}").await;

    client(&base)
        .subscribe_chat_message("broadcaster-1", "bot-2", "session-3")
        .await
        .unwrap();
    let request = server.await.unwrap();

    assert!(request.starts_with("POST /eventsub/subscriptions "));
    assert!(request
        .to_ascii_lowercase()
        .contains("authorization: bearer user-token"));
    assert!(request.contains(r#""broadcaster_user_id":"broadcaster-1""#));
    assert!(request.contains(r#""user_id":"bot-2""#));
    assert!(request.contains(r#""session_id":"session-3""#));
}

#[tokio::test]
async fn helix_chat_send_sends_message_and_reports_server_failure() {
    let (base, server) = mock_once("403 Forbidden", r#"{"message":"missing scope"}"#).await;

    let error = client(&base)
        .send_chat_message("broadcaster-1", "bot-2", "hello from test")
        .await
        .unwrap_err();
    let request = server.await.unwrap();

    assert!(request.starts_with("POST /chat/messages "));
    assert!(request.contains(r#""message":"hello from test""#));
    assert!(error.to_string().contains("HTTP 403"));
}
