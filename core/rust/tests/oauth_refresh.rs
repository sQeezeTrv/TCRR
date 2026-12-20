use std::{
    io::{Read, Write},
    net::{TcpListener, TcpStream},
    thread,
};
use tcrr_core::{
    database::{open_database, save_token, token_for_user, Token},
    oauth::TwitchOAuth,
};
use tempfile::tempdir;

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

fn seed_database(path: &std::path::Path) {
    let db = open_database(path).unwrap();
    save_token(
        &db,
        &Token {
            user_id: "user-7".into(),
            token: "old-access".into(),
            refresh: "old-refresh".into(),
        },
    )
    .unwrap();
}

#[tokio::test]
async fn expired_access_token_is_refreshed_and_rotated_pair_is_persisted() {
    let dir = tempdir().unwrap();
    let path = dir.path().join("tokens.db");
    seed_database(&path);
    let base = sequence_server(vec![
        response("401 Unauthorized", r#"{"message":"expired"}"#),
        response(
            "200 OK",
            r#"{"access_token":"new-access","refresh_token":"new-refresh"}"#,
        ),
        response(
            "200 OK",
            r#"{"client_id":"client-1","user_id":"user-7","login":"viewer"}"#,
        ),
    ]);

    let access = TwitchOAuth::new()
        .with_api_base(base)
        .saved_access_token_at("client-1", "user-7", &path)
        .await
        .unwrap();

    assert_eq!(access, "new-access");
    let db = open_database(&path).unwrap();
    let saved = token_for_user(&db, "user-7").unwrap().unwrap();
    assert_eq!(saved.token, "new-access");
    assert_eq!(saved.refresh, "new-refresh");
}

#[tokio::test]
async fn failed_refresh_does_not_overwrite_saved_tokens() {
    let dir = tempdir().unwrap();
    let path = dir.path().join("tokens.db");
    seed_database(&path);
    let base = sequence_server(vec![
        response("401 Unauthorized", r#"{"message":"expired"}"#),
        response("400 Bad Request", r#"{"error":"invalid_grant"}"#),
    ]);

    let error = TwitchOAuth::new()
        .with_api_base(base)
        .saved_access_token_at("client-1", "user-7", &path)
        .await
        .unwrap_err();
    assert!(error.to_string().contains("invalid_grant"));

    let db = open_database(&path).unwrap();
    let saved = token_for_user(&db, "user-7").unwrap().unwrap();
    assert_eq!(saved.token, "old-access");
    assert_eq!(saved.refresh, "old-refresh");
}

#[tokio::test]
async fn non_auth_validation_failure_does_not_consume_refresh_token() {
    let dir = tempdir().unwrap();
    let path = dir.path().join("tokens.db");
    seed_database(&path);
    let base = sequence_server(vec![response(
        "503 Service Unavailable",
        r#"{"message":"temporary outage"}"#,
    )]);

    let error = TwitchOAuth::new()
        .with_api_base(base)
        .saved_access_token_at("client-1", "user-7", &path)
        .await
        .unwrap_err();
    assert!(error.to_string().contains("503"));
    let db = open_database(&path).unwrap();
    let saved = token_for_user(&db, "user-7").unwrap().unwrap();
    assert_eq!(saved.token, "old-access");
    assert_eq!(saved.refresh, "old-refresh");
}

#[tokio::test]
async fn refreshed_token_for_another_account_is_rejected() {
    let dir = tempdir().unwrap();
    let path = dir.path().join("tokens.db");
    seed_database(&path);
    let base = sequence_server(vec![
        response("401 Unauthorized", r#"{"message":"expired"}"#),
        response(
            "200 OK",
            r#"{"access_token":"new-access","refresh_token":"new-refresh"}"#,
        ),
        response(
            "200 OK",
            r#"{"client_id":"client-1","user_id":"someone-else"}"#,
        ),
    ]);

    let error = TwitchOAuth::new()
        .with_api_base(base)
        .saved_access_token_at("client-1", "user-7", &path)
        .await
        .unwrap_err();
    assert!(error.to_string().contains("другому Twitch-аккаунту"));
}
