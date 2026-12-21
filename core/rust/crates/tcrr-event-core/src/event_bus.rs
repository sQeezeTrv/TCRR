//! Application-neutral in-process event bus.
//!
//! This module deliberately knows nothing about Twitch, TCRR settings, files,
//! GUI frameworks, or network transports. Producers publish structured events;
//! any number of independent consumers can subscribe to them.
use serde_json::Value;
use std::{
    sync::{mpsc, Arc, Mutex},
    time::{SystemTime, UNIX_EPOCH},
};

/// A transport-neutral event envelope shared between independent modules.
#[derive(Clone, Debug, PartialEq)]
pub struct AppEvent {
    /// Logical producer, for example "twitch.eventsub" or "recording".
    pub source: String,
    /// Producer-defined event name, for example "chat.message".
    pub event_type: String,
    /// Unix timestamp in milliseconds when the event was published.
    pub timestamp_ms: u128,
    /// Event-specific data. Consumers should validate fields they use.
    pub payload: Value,
}

impl AppEvent {
    /// Create an event and timestamp it at the point of construction.
    pub fn new(
        source: impl Into<String>,
        event_type: impl Into<String>,
        payload: Value,
    ) -> Self {
        let timestamp_ms = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_millis();
        Self {
            source: source.into(),
            event_type: event_type.into(),
            timestamp_ms,
            payload,
        }
    }
}

/// A small fan-out bus. Each subscriber receives its own copy of every event.
///
/// Delivery is in-process and non-blocking: a slow consumer does not block
/// producers. Each subscriber has an unbounded standard-library channel, so
/// applications should ensure consumers keep up with their event rate.
#[derive(Clone, Default)]
pub struct EventBus {
    subscribers: Arc<Mutex<Vec<mpsc::Sender<AppEvent>>>>,
}

impl EventBus {
    /// Create an empty event bus.
    pub fn new() -> Self {
        Self::default()
    }

    /// Subscribe to future events. The returned receiver belongs to the caller.
    pub fn subscribe(&self) -> mpsc::Receiver<AppEvent> {
        let (sender, receiver) = mpsc::channel();
        self.subscribers
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .push(sender);
        receiver
    }

    /// Publish an event to every active subscriber.
    ///
    /// Returns the number of subscribers to which delivery succeeded.
    pub fn publish(&self, event: AppEvent) -> usize {
        let mut subscribers = self
            .subscribers
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner());
        let mut delivered = 0;
        subscribers.retain(|subscriber| {
            if subscriber.send(event.clone()).is_ok() {
                delivered += 1;
                true
            } else {
                false
            }
        });
        delivered
    }

    /// Return the number of currently registered subscribers.
    pub fn subscriber_count(&self) -> usize {
        self.subscribers
            .lock()
            .unwrap_or_else(|poisoned| poisoned.into_inner())
            .len()
    }
}

#[cfg(test)]
mod tests {
    use super::{AppEvent, EventBus};
    use serde_json::json;

    #[test]
    fn event_is_delivered_to_multiple_independent_subscribers() {
        let bus = EventBus::new();
        let first = bus.subscribe();
        let second = bus.subscribe();
        let event = AppEvent::new("test", "message", json!({"text":"hello"}));

        assert_eq!(bus.publish(event.clone()), 2);
        assert_eq!(first.recv().unwrap(), event);
        assert_eq!(second.recv().unwrap(), event);
    }

    #[test]
    fn disconnected_subscribers_are_removed() {
        let bus = EventBus::new();
        let receiver = bus.subscribe();
        drop(receiver);

        assert_eq!(bus.subscriber_count(), 1);
        assert_eq!(bus.publish(AppEvent::new("test", "message", json!({}))), 0);
        assert_eq!(bus.subscriber_count(), 0);
    }

    #[test]
    fn cloned_bus_handles_share_subscribers() {
        let bus = EventBus::new();
        let clone = bus.clone();
        let receiver = clone.subscribe();

        assert_eq!(bus.subscriber_count(), 1);
        bus.publish(AppEvent::new("test", "message", json!({"ok":true})));
        assert_eq!(receiver.recv().unwrap().payload, json!({"ok":true}));
    }
}
