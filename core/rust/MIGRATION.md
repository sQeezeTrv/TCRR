# Rust core migration

The Rust crate is in `core/rust`. It builds the `tcrr` executable and keeps the
existing file, SQLite, and environment formats so it can work with TCRR data.
The Python package remains in place because the PySide6 application still
imports it; this crate does not yet replace the GUI's process and logging IPC.

## Module coverage

| Python core | Rust implementation | Coverage and remaining differences |
|---|---|---|
| `__init__.py` | `src/lib.rs` | Rust crate module exports; Python star-import compatibility is not needed by the CLI and remains in the GUI-facing Python package. |
| `paths.py` | `src/paths.rs` | Storage paths, directory creation, and legacy paths. Frozen-build and full platform packaging behavior still need validation. |
| `config.py` | `src/config.rs` | Settings, dotenv loading, defaults, and private atomic saves. Parser parity across unusual dotenv syntax is not exhaustive. |
| `control.py` | `src/control.rs` | Atomic recording start/stop commands, runtime shutdown, and auth requests. |
| `database.py` | `src/database.rs` | Existing SQLite token table, load/upsert, and Unix permissions. TwitchIO EventSub objects are not part of the Rust runtime. |
| `helix.py` | `src/helix.rs` | App and user token requests, 401 retry, ID/login resolution, stream/profile/follower queries, badges, and EventSub subscription/chat-send API calls. The OAuth callback and Python settings-object integration differ. |
| `public_auth.py` | `src/oauth.rs` | Device Code, validation, refresh rotation, saved-token access, and account resolution. Browser callback flow is not ported. |
| `runner.py` startup | `src/bootstrap.rs` | Custom ID resolution and shared-app bot login/token persistence, plus owner lookup. Device Code reports the URL/code in the process log and attempts to open the verification page with the platform browser launcher on Linux. |
| `rec.py` | `src/recording.rs`, `src/twitch_chat.rs` | Recording files, cleanup, hashes, metadata, EventSub chat messages, commands, and auto-record transitions. EventSub reconnect and at-least-once message deduplication are implemented; live Twitch verification remains outstanding. |
| `bot.py` | `src/twitch_chat.rs`, `src/eventsub.rs` | EventSub WebSocket connection, chat subscription, message handling, reconnect, recording controls, periodic stream/follower checks, file logging, and graceful shutdown. Tokens use the existing SQLite schema; GUI-specific TwitchIO token callbacks are not ported. Live Twitch verification remains outstanding. |
| `runner.py` | `src/runner.rs` | Child process start/stop and state. Stop sends the separate `shutdown` command and waits for recording finalization. It does not provide the Python multiprocessing queue contract to the current GUI. |
| `service.py` | `src/service.rs` | Single-instance lock, restart supervisor, panic crash log, and Linux/Windows autostart. Qt local-instance channel and complete OS-specific behavior are not integrated. |
| `auth.py` | `src/auth.rs` | Scope constants and missing-token diagnostics. |
| `setup.py` | `src/setup.rs` | Bounded log queue, rotating file sink (wired to Rust runtime), and recording counter primitives. Python GUI handler/queue wiring is not connected. |
| archive/statistics data paths | `src/archive.rs`, `src/stats.rs` | Archive listing, streamed message parsing, participant/search operations, and stream statistics persistence. Qt pages and charts remain Python. |
| `__main__.py` | `src/main.rs` | CLI entry points for config/auth, OAuth, stream/profile/follower queries, control, archive, runtime, and service. |

## Runtime hardening follow-up

The EventSub recording path now reports metadata-sidecar write errors instead
of silently discarding them. If writing the primary chat transcript fails, the
runtime logs the failure and closes the active recording so it cannot present
an incomplete file as an ongoing recording. The service supervisor's restart
backoff is also interruptible by its shutdown signal.

These changes are covered by the Rust CI checks; live Twitch and forced
filesystem-failure scenarios still require dedicated integration testing.

## Check

From this directory run `cargo test` and `cargo clippy --all-targets -- -D warnings`.
The current contract tests cover config parsing, SQLite compatibility, recording
files, archive parsing/control, auth status, graceful runner shutdown, rotating
logs, and stream statistics. They do not exercise Twitch network calls or the
PySide6 integration.

The Rust runtime emits structured `TCRR_EVENT:` JSON records for recording
start/stop and Twitch connection states (`starting`, `connecting`, `connected`,
`reconnecting`). `RustBotRunner` consumes these events, exposes recording count
and `runtime_status`, and keeps human-readable logs separate with a legacy text
parser as a fallback. The PySide6 controller and dashboard now display the
connection state; the status returns to `stopped` when the child exits. OAuth requests from the GUI are deduplicated while a role is already being authorized, and both bot and owner account IDs/logins are checked before a token is persisted. When `TWITCH_AUTO_SAVE_IDS` is enabled, the resolved role ID and login are written back to `.env`.

This is the first working Rust-process-to-GUI event bridge, not full parity with
the former Python runner. The GUI still uses Python for settings, configuration
editing, local control-file creation, log presentation, and application-level
supervision. The Rust process handles Twitch runtime, recording, token storage,
and its own control polling. Keep the Python implementation as the default and
use `TCRR_USE_RUST=1` for experimental Rust runs until live Twitch behavior,
shutdown/restart edge cases, and cross-platform packaging have been verified.
