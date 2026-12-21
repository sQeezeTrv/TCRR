# tcrr-eventsub-transport

Low-level Twitch EventSub WebSocket transport, independent of the TCRR
application. The host supplies the WebSocket URL and decides how to handle
OAuth, subscriptions, reconnect policy, logging, and received events.

## API

- `connect(url)`: open a WebSocket connection.
- `read_welcome(stream)`: read frames until a valid EventSub welcome arrives.
- `DEFAULT_EVENTSUB_URL`: Twitch's standard EventSub WebSocket endpoint.

The crate depends on `tcrr-event-core` only for parsing the EventSub welcome
message. It does not depend on TCRR settings, database, paths, GUI, or recording
code.

## Add as a dependency

```toml
[dependencies]
tcrr-eventsub-transport = { path = "../path/to/TCRR/core/rust/crates/tcrr-eventsub-transport" }
```

After publishing the crate, use its registry version instead.
