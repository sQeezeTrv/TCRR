//! Reusable low-level Twitch EventSub WebSocket transport.
//!
//! This crate owns only the WebSocket connection and welcome handshake. OAuth,
//! subscription creation, reconnection policy, logging, and event processing
//! remain responsibilities of the embedding application.

use futures_util::{Stream, StreamExt};
use serde_json::Value;
use std::fmt::Display;
use tokio::net::TcpStream;
use tokio_tungstenite::{
    connect_async,
    tungstenite::Message,
    MaybeTlsStream,
    WebSocketStream,
};

pub const DEFAULT_EVENTSUB_URL: &str = "wss://eventsub.wss.twitch.tv/ws";

pub type EventSubSocket = WebSocketStream<MaybeTlsStream<TcpStream>>;

/// Open an EventSub WebSocket at a caller-selected URL.
pub async fn connect(url: &str) -> Result<EventSubSocket, String> {
    let (socket, _) = connect_async(url)
        .await
        .map_err(|error| error.to_string())?;
    Ok(socket)
}

/// Read frames until Twitch sends a valid EventSub welcome message.
pub async fn read_welcome<S, E>(read: &mut S) -> Result<(String, u64), String>
where
    S: Stream<Item = Result<Message, E>> + Unpin,
    E: Display,
{
    loop {
        let frame = read
            .next()
            .await
            .ok_or("EventSub closed before welcome")?
            .map_err(|error| error.to_string())?;
        if let Message::Text(text) = frame {
            let value: Value = serde_json::from_str(&text).map_err(|error| error.to_string())?;
            if let tcrr_event_core::eventsub::ServerMessage::Welcome {
                session_id,
                keepalive_timeout_seconds,
            } = tcrr_event_core::eventsub::parse_server_message(&value)?
            {
                return Ok((session_id, keepalive_timeout_seconds));
            }
        }
    }
}
