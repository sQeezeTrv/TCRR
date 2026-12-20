use std::{
    io::{Read, Write},
    net::TcpListener,
    thread,
};
use tcrr_core::oauth::{OAuthErrorKind, TwitchOAuth};

fn mock_response(status: &str, body: &str) -> String {
    format!(
        "HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    )
}

fn one_shot_server(response: String) -> String {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = listener.local_addr().unwrap();
    thread::spawn(move || {
        let (mut stream, _) = listener.accept().unwrap();
        let mut request = [0u8; 8192];
        let _ = stream.read(&mut request);
        stream.write_all(response.as_bytes()).unwrap();
        stream.flush().unwrap();
    });
    format!("http://{address}")
}

#[tokio::test]
async fn validate_accepts_matching_application_and_account() {
    let body = r#"{"client_id":"client-1","user_id":"user-7","login":"viewer"}"#;
    let base = one_shot_server(mock_response("200 OK", body));
    let result = TwitchOAuth::new()
        .with_api_base(base)
        .validate("client-1", "access-token")
        .await
        .unwrap();
    assert_eq!(result["user_id"], "user-7");
}

#[tokio::test]
async fn validate_rejects_unauthorized_token() {
    let base = one_shot_server(mock_response(
        "401 Unauthorized",
        r#"{"message":"invalid"}"#,
    ));
    let error = TwitchOAuth::new()
        .with_api_base(base)
        .validate("client-1", "expired-token")
        .await
        .unwrap_err();
    assert_eq!(error.kind(), OAuthErrorKind::InvalidToken);
}

#[tokio::test]
async fn validate_rejects_token_for_another_application() {
    let body = r#"{"client_id":"different-client","user_id":"user-7"}"#;
    let base = one_shot_server(mock_response("200 OK", body));
    let error = TwitchOAuth::new()
        .with_api_base(base)
        .validate("client-1", "access-token")
        .await
        .unwrap_err();
    assert!(error.to_string().contains("another Twitch application"));
}

#[tokio::test]
async fn validate_preserves_server_failure_as_non_refreshable_error() {
    let base = one_shot_server(mock_response(
        "503 Service Unavailable",
        r#"{"message":"offline"}"#,
    ));
    let error = TwitchOAuth::new()
        .with_api_base(base)
        .validate("client-1", "access-token")
        .await
        .unwrap_err();
    assert_eq!(error.kind(), OAuthErrorKind::Other);
    assert!(error.to_string().contains("503"));
}

#[tokio::test]
async fn validate_rejects_missing_account_identity() {
    let body = r#"{"client_id":"client-1","user_id":""}"#;
    let base = one_shot_server(mock_response("200 OK", body));
    let error = TwitchOAuth::new()
        .with_api_base(base)
        .validate("client-1", "access-token")
        .await
        .unwrap_err();
    assert!(error.to_string().contains("no account ID"));
}
