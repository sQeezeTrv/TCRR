# tcrr-event-core

Application-independent Rust building blocks for Twitch chat integrations.

This crate deliberately does not depend on TCRR, its settings, paths, database,
GUI, or runtime. It provides:

- `eventsub`: decode Twitch EventSub JSON messages into typed Rust values.
- `event_bus`: publish structured events to multiple in-process consumers.
- `chat_processor`: classify the built-in `!up` and `!rec` chat commands
  without performing I/O or taking application dependencies.

## Add as a dependency

From another Rust project, use a local path:

```toml
[dependencies]
tcrr-event-core = { path = "../path/to/TCRR/core/rust/crates/tcrr-event-core" }
serde_json = "1"
```

Or, after publishing the crate, depend on its registry version.

## Example

```rust
use serde_json::json;
use tcrr_event_core::event_bus::{AppEvent, EventBus};

let bus = EventBus::new();
let events = bus.subscribe();

bus.publish(AppEvent::new(
    "my-twitch-connector",
    "chat.message",
    json!({"user": "viewer", "text": "hello"}),
));

let event = events.recv().expect("event delivered");
assert_eq!(event.event_type, "chat.message");
```

The bus is an in-process fan-out primitive. Each subscriber receives its own
copy through an unbounded standard-library channel; applications should ensure
consumers keep up with their event rate.

## Scope

This crate does not open a WebSocket, obtain OAuth tokens, create Twitch
subscriptions, write recordings, or interact with a GUI. Those are host
application responsibilities and can be composed around these primitives.
