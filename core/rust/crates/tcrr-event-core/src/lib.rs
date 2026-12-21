//! Reusable Twitch event primitives with no dependency on a host application.
//!
//! This crate can be used independently by Rust applications. It contains
//! EventSub decoding, a transport-neutral event bus, and pure chat command
//! classification. Network connection management and application side effects
//! intentionally remain outside this crate.

pub mod chat_processor;
pub mod event_bus;
pub mod eventsub;
