use std::{
    io::{Read, Write},
    net::{TcpListener, TcpStream},
    thread,
    time::Duration,
};
use tcrr_core::oauth::TwitchOAuth;

fn response(status: &str, body: &str) -> String {
    format!(
        "HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: {}\r\nConnection: close\r\n\r\n{body}",
        body.len()
    )
}

fn read_request(stream: &mut TcpStream) {
    let mut data = Vec::new();
    let mut chunk = [0u8; 2048];
    let mut expected = None;
    loop {
        let count = stream.read(&mut chunk).unwrap();
        if count == 0 {
            break;
        }
        data.extend_from_slice(&chunk[..count]);
        if expected.is_none() {
            if let Some(end) = data.windows(4).position(|w| w == b"\r\n\r\n") {
                let headers = String::from_utf8_lossy(&data[..end]);
                let length = headers
                    .lines()
                    .find_map(|line| {
                        let (name, value) = line.split_once(':')?;
                        if name.eq_ignore_ascii_case("content-length") {
                            value.trim().parse::<usize>().ok()
                        } else {
                            None
                        }
                    })
                    .unwrap_or(0);
                expected = Some(end + 4 + length);
            }
        }
        if expected.is_some_and(|length| data.len() >= length) {
            break;
        }
    }
}

fn sequence_server(responses: Vec<String>) -> String {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = listener.local_addr().unwrap();
    thread::spawn(move || {
        for response in responses {
            let (mut stream, _) = listener.accept().unwrap();
            read_request(&mut stream);
            stream.write_all(response.as_bytes()).unwrap();
            stream.flush().unwrap();
        }
    });
    format!("http://{address}")
}

fn device_response() -> String {
    response(
        "200 OK",
        r#"{"device_code":"device-1","user_code":"ABCD-EFGH","verification_uri":"https://example.test/activate","interval":1,"expires_in":60}"#,
    )
}

fn token_response() -> String {
    response(
        "200 OK",
        r#"{"access_token":"access-1","refresh_token":"refresh-1"}"#,
    )
}

fn validate_response() -> String {
    response(
        "200 OK",
        r#"{"client_id":"client-1","user_id":"user-7","login":"viewer"}"#,
    )
}

fn oauth(base: String) -> TwitchOAuth {
    TwitchOAuth::new()
        .with_api_base(base)
        .with_device_poll_timing(
            Duration::from_millis(1),
            Duration::from_millis(1),
            Duration::from_secs(2),
        )
        .without_browser()
}

#[tokio::test]
async fn device_flow_waits_for_authorization_pending_then_returns_validated_tokens() {
    let base = sequence_server(vec![
        device_response(),
        response("400 Bad Request", r#"{"error":"authorization_pending"}"#),
        token_response(),
        validate_response(),
    ]);
    let result = oauth(base)
        .device_code_login("client-1", "chat:read")
        .await
        .unwrap();

    assert_eq!(result["access_token"], "access-1");
    assert_eq!(result["refresh_token"], "refresh-1");
    assert_eq!(result["user_id"], "user-7");
}

#[tokio::test]
async fn device_flow_applies_slow_down_and_continues_polling() {
    let base = sequence_server(vec![
        device_response(),
        response("400 Bad Request", r#"{"error":"slow_down"}"#),
        token_response(),
        validate_response(),
    ]);
    let result = oauth(base)
        .device_code_login("client-1", "chat:read")
        .await
        .unwrap();

    assert_eq!(result["user_id"], "user-7");
}

#[tokio::test]
async fn device_flow_stops_when_user_denies_authorization() {
    let base = sequence_server(vec![
        device_response(),
        response("400 Bad Request", r#"{"error":"access_denied"}"#),
    ]);
    let error = oauth(base)
        .device_code_login("client-1", "chat:read")
        .await
        .unwrap_err();

    assert!(error.to_string().contains("access_denied"));
}

#[tokio::test]
async fn device_flow_reports_expired_device_code() {
    let base = sequence_server(vec![
        device_response(),
        response("400 Bad Request", r#"{"error":"expired_token"}"#),
    ]);
    let error = oauth(base)
        .device_code_login("client-1", "chat:read")
        .await
        .unwrap_err();

    assert!(error.to_string().contains("expired_token"));
}

#[tokio::test]
async fn device_flow_retries_temporary_server_failure() {
    let base = sequence_server(vec![
        device_response(),
        response(
            "503 Service Unavailable",
            r#"{"message":"temporary outage"}"#,
        ),
        token_response(),
        validate_response(),
    ]);
    let result = oauth(base)
        .device_code_login("client-1", "chat:read")
        .await
        .unwrap();

    assert_eq!(result["access_token"], "access-1");
}

#[tokio::test]
async fn device_flow_retries_malformed_poll_response() {
    let base = sequence_server(vec![
        device_response(),
        response("200 OK", "{not-json"),
        token_response(),
        validate_response(),
    ]);
    let result = oauth(base)
        .device_code_login("client-1", "chat:read")
        .await
        .unwrap();

    assert_eq!(result["user_id"], "user-7");
}
