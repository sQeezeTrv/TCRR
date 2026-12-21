# tcrr-chat-storage

Independent Rust modules for reading chat archives and creating chat recordings.
The crate has no dependency on TCRR runtime, settings, GUI, OAuth, Twitch
networking, or application paths.

## Modules

- `archive`: parse the existing timestamped chat-line format, stream messages
  from any `BufRead`, scan participants, and search archive directories.
- `recording`: create recording files, format chat lines, hash files, clean up
  old recordings, and write metadata to either a file or a caller-owned sink.

## Add as a dependency

```toml
[dependencies]
tcrr-chat-storage = { path = "../path/to/TCRR/core/rust/crates/tcrr-chat-storage" }
```

After publishing, use the crate's registry version instead.

## Example

```rust
use std::io::Cursor;
use tcrr_chat_storage::archive;

let input = Cursor::new("[2026-01-01 12:00:00] viewer: hello\n");
let mut count = 0;
archive::visit_reader(input, |_message| {
    count += 1;
    true
})?;
assert_eq!(count, 1);
# Ok::<(), std::io::Error>(())
```

The archive parser currently understands the timestamped line format used by
TCRR. The reader API accepts caller-owned input, so applications can provide
files, buffers, decompression streams, or other `BufRead` sources.
