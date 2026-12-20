use std::{collections::BTreeMap, fs, io::Write};
use tcrr_core::runner::{BotRunner, RunnerState};
use tcrr_core::{
    archive, auth,
    config::{parse_bool, parse_env, Settings},
    control,
    database::{open_database, save_token, token_for_user, Token},
    recording,
    stats::StreamStats,
};

#[test]
fn dotenv_and_settings_match_expected_values() {
    let env=parse_env("\u{feff}export TWITCH_BOT_LOGIN='  MyBot  '\nTWITCH_AUTO_RECORD=yes\nTWITCH_STREAM_POLL_SEC=2\nTWITCH_APP_MODE=shared\n");
    assert_eq!(env["TWITCH_BOT_LOGIN"], "  MyBot  ");
    assert!(parse_bool(&env["TWITCH_AUTO_RECORD"], false));
    let settings = Settings::from_values(&env);
    assert_eq!(settings.bot_login, "mybot");
    assert_eq!(settings.stream_poll_sec, 10);
    assert_eq!(settings.client_id, tcrr_core::config::PUBLIC_CLIENT_ID);
}

#[test]
fn dotenv_parser_preserves_unknown_and_trailing_escapes() {
    let env = parse_env("VALUE=\"keep\\q and slash\\\\\"\n");
    assert_eq!(env["VALUE"], "keep\\q and slash\\");
}

#[test]
fn dotenv_parser_handles_escaped_quotes_and_comments() {
    let env = parse_env("DOUBLE=\"a \\\"quoted\\\" value\" # comment\nSINGLE='it\\'s literal'\n");
    assert_eq!(env["DOUBLE"], "a \"quoted\" value");
    assert_eq!(env["SINGLE"], "it\\'s literal");
}

#[test]
fn dotenv_parser_strips_comments_after_tabs_and_spaces() {
    let env = parse_env("SPACE=value   # comment\nTAB=value\t# comment\nHASH=value#literal\n");
    assert_eq!(env["SPACE"], "value");
    assert_eq!(env["TAB"], "value");
    assert_eq!(env["HASH"], "value#literal");
}

#[test]
fn recording_files_round_trip_hash_and_metadata() {
    let dir = tempfile::tempdir().unwrap();
    let (mut file, path) = recording::create_recording(dir.path(), "channel name", "100").unwrap();
    file.write_all(b"[2026-01-02 03:04:05] Display (login): hello\n")
        .unwrap();
    drop(file);
    assert!(path
        .file_name()
        .unwrap()
        .to_string_lossy()
        .starts_with("channel_name_"));
    let (sha, md5) = recording::file_hashes(&path).unwrap();
    assert_eq!(sha.len(), 64);
    assert_eq!(md5.len(), 32);
    let mut meta = recording::ChatMetaWriter::open(recording::meta_path_for(&path)).unwrap();
    meta.user("Display (login)", "login", "#fff", vec![])
        .unwrap();
    drop(meta);
    assert_eq!(
        fs::read_to_string(recording::meta_path_for(path))
            .unwrap()
            .lines()
            .count(),
        1
    );
}

#[test]
fn cleanup_removes_only_expired_recording_files_and_sidecars() {
    use std::time::SystemTime;

    let dir = tempfile::tempdir().unwrap();
    let old = dir.path().join("channel_2020-01-02_03-04-05.txt");
    fs::write(&old, "old chat").unwrap();
    let file = fs::OpenOptions::new()
        .write(true)
        .open(&old)
        .unwrap();
    file.set_times(fs::FileTimes::new().set_modified(SystemTime::UNIX_EPOCH))
        .unwrap();
    let sidecar = recording::meta_path_for(&old);
    fs::write(&sidecar, "{}\n").unwrap();
    let unrelated = dir.path().join("notes.txt");
    fs::write(&unrelated, "keep").unwrap();

    let removed = recording::cleanup_old_logs(dir.path(), 1, &Default::default()).unwrap();
    assert_eq!(removed, 1);
    assert!(!old.exists());
    assert!(!sidecar.exists());
    assert!(unrelated.exists());
}

#[test]
fn archive_scan_uses_exact_login_from_display_name() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("a.txt");
    fs::write(
        &path,
        "[2026-01-02 03:04:05] Display Name (login): first\n[2026-01-02 03:05:05] someone: other\n",
    )
    .unwrap();
    let profiles = archive::scan_participants(dir.path()).unwrap();
    assert_eq!(profiles["display name (login)"].messages, 1);
    let found = archive::search_user(dir.path(), "login", "first", 10).unwrap();
    assert_eq!(found.len(), 1);
    assert_eq!(found[0].1.text, "first");
}

#[test]
fn archive_reader_stops_early_and_honors_zero_limit() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("large.txt");
    fs::write(
        &path,
        "[2026-01-02 03:04:05] a: first\n[2026-01-02 03:05:05] b: second\n",
    )
    .unwrap();
    assert!(archive::read_messages(&path, Some(0)).unwrap().is_empty());
    assert_eq!(archive::read_messages(&path, Some(1)).unwrap().len(), 1);
    let mut visited = Vec::new();
    archive::visit_messages(&path, |message| {
        visited.push(message.text);
        false
    })
    .unwrap();
    assert_eq!(visited, ["first"]);
}

#[test]
fn sqlite_token_schema_preserves_existing_contract() {
    let dir = tempfile::tempdir().unwrap();
    let db = open_database(dir.path().join("tokens.db")).unwrap();
    let token = Token {
        user_id: "42".into(),
        token: "access".into(),
        refresh: "refresh".into(),
    };
    save_token(&db, &token).unwrap();
    assert_eq!(token_for_user(&db, "42").unwrap(), Some(token));
    let rotated = Token {
        user_id: "42".into(),
        token: "new-access".into(),
        refresh: "new-refresh".into(),
    };
    save_token(&db, &rotated).unwrap();
    assert_eq!(token_for_user(&db, "42").unwrap(), Some(rotated));
}

#[test]
fn env_defaults_are_applied_when_map_is_sparse() {
    let settings = Settings::from_values(&BTreeMap::new());
    assert_eq!(settings.stream_poll_sec, 30);
    assert_eq!(settings.auth_base, "http://localhost:4343/oauth");
}

#[test]
fn run_bot_reports_invalid_configuration_with_service_exit_code() {
    let dir = tempfile::tempdir().unwrap();
    let output = std::process::Command::new(env!("CARGO_BIN_EXE_tcrr"))
        .arg("run-bot")
        .env("TCRR_BASE_DIR", dir.path())
        .output()
        .unwrap();
    assert_eq!(output.status.code(), Some(2));
    assert!(String::from_utf8_lossy(&output.stderr).contains("Ошибка конфигурации"));
}

#[tokio::test]
async fn runner_reports_stopped_and_surfaces_spawn_failure() {
    let runner = BotRunner::new(std::path::PathBuf::from(
        "/path/that/does/not/exist/tcrr-child",
    ));
    assert_eq!(runner.state().await, RunnerState::Stopped);
    assert!(runner.start().await.is_err());
    assert_eq!(runner.state().await, RunnerState::Stopped);
}

#[cfg(unix)]
#[tokio::test]
async fn runner_shutdown_command_exits_child_gracefully() {
    use std::{os::unix::fs::PermissionsExt, time::Duration};

    let dir = tempfile::tempdir().unwrap();
    let executable = dir.path().join("fake-tcrr");
    let control_dir = dir.path().join("state/control");
    fs::write(
        &executable,
        format!(
            "#!/bin/sh\nwhile :; do\n  for request in '{}'/*_shutdown.cmd; do\n    if [ -f \"$request\" ]; then exit 0; fi\n  done\n  sleep 0.02\ndone\n",
            control_dir.display()
        ),
    )
    .unwrap();
    fs::set_permissions(&executable, fs::Permissions::from_mode(0o755)).unwrap();

    let runner = BotRunner::with_control_dir(executable, Some(control_dir));
    assert!(runner.start().await.unwrap());
    runner.stop(Duration::from_secs(2)).await.unwrap();
    assert_eq!(runner.state().await, RunnerState::Stopped);
}

#[test]
fn file_control_protocol_filters_stale_and_invalid_requests() {
    let root = tempfile::tempdir().unwrap();
    let dir = root.path().join("control");
    fs::create_dir_all(&dir).unwrap();
    fs::write(dir.join("1_start.cmd"), "start").unwrap();
    fs::write(dir.join("200_stop.cmd"), "stop").unwrap();
    fs::write(dir.join("200_shutdown.cmd"), "shutdown").unwrap();
    fs::write(dir.join("201_restart.cmd"), "restart").unwrap();
    assert_eq!(
        control::drain_commands_in(&dir, 100).unwrap(),
        vec!["shutdown", "stop"]
    );
    let auth_dir = root.path().join("auth");
    let auth = control::send_auth_request_in(&auth_dir, "owner").unwrap();
    assert_eq!(fs::read_to_string(auth).unwrap(), "owner");
    assert_eq!(
        control::drain_auth_requests_in(&auth_dir).unwrap(),
        vec!["owner"]
    );
}

#[test]
fn auth_status_reports_missing_roles_and_builds_scope_url() {
    let mut values = BTreeMap::new();
    values.insert("TWITCH_APP_MODE".into(), "custom".into());
    values.insert("TWITCH_CLIENT_ID".into(), "client".into());
    values.insert("TWITCH_CLIENT_SECRET".into(), "secret".into());
    values.insert("TWITCH_BOT_ID".into(), "1".into());
    values.insert("TWITCH_OWNER_ID".into(), "2".into());
    let settings = Settings::from_values(&values);
    let issues = auth::auth_issues(&settings, &["1".into()]);
    assert_eq!(issues.len(), 1);
    assert_eq!(issues[0].role, "owner");
    assert!(issues[0]
        .authorization_url
        .as_ref()
        .unwrap()
        .contains("moderator:read:followers"));
}

#[test]
fn stream_stats_tracks_samples_game_and_session_finish() {
    let mut stats = StreamStats::default();
    stats.update_stream("s1", "2026-01-01T00:00:00Z", "title", 20, "Game A", 100);
    stats.update_stream("s1", "2026-01-01T00:00:00Z", "title", 30, "Game B", 140);
    stats.update_followers(50);
    stats.update_chat(8, 3);
    assert_eq!(stats.current().unwrap().samples.len(), 2);
    assert_eq!(stats.current().unwrap().followers_current, Some(50));
    stats.finish(180);
    assert!(stats.current().is_none());
    assert_eq!(stats.sessions[0].messages, Some(8));
    assert_eq!(stats.sessions[0].games.len(), 2);
}

#[test]
fn runtime_logger_writes_to_configured_sink() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("bot.log");
    tcrr_core::setup::configure_file_log(Some(&path)).unwrap();
    tcrr_core::setup::info("contract log message");
    tcrr_core::setup::configure_file_log(None).unwrap();
    let logged = fs::read_to_string(path).unwrap();
    assert!(logged.contains("[INFO] ChatRecorder: contract log message"));
}

#[test]
fn rotating_log_keeps_previous_generation() {
    let dir = tempfile::tempdir().unwrap();
    let path = dir.path().join("rotate.log");
    let mut log = tcrr_core::setup::RotatingLog::open(&path, 30, 2).unwrap();
    log.write("INFO", "test", "first generation is long")
        .unwrap();
    log.write("INFO", "test", "second generation is long")
        .unwrap();
    drop(log);
    let backup = dir.path().join("rotate.log.1");
    assert!(fs::read_to_string(backup)
        .unwrap()
        .contains("first generation"));
    assert!(fs::read_to_string(path)
        .unwrap()
        .contains("second generation"));
}
