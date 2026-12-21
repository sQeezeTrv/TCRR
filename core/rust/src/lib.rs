//! Rust implementation of the portable TCRR core.
//!
//! The crate contains the settings/storage, Twitch OAuth and Helix, recording,
//! chat runtime, process/service, and archive/statistics layers. The PySide6
//! application still uses the Python-facing process and logging adapters.
pub mod auth;
pub mod bootstrap;
pub mod config;
pub mod control;
pub mod database;
pub mod helix;
pub mod module_adapter;
pub mod oauth;
pub mod paths;
pub mod runner;
pub mod service;
pub mod setup;
pub mod stats;
pub mod twitch_chat;

pub use tcrr_chat_storage::{archive, recording};
pub use tcrr_event_core::{chat_processor, event_bus, eventsub};
pub use tcrr_eventsub_transport as eventsub_transport;
