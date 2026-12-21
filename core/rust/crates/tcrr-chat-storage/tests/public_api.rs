use std::io::Cursor;
use tcrr_chat_storage::archive;

#[test]
fn host_can_parse_messages_from_its_own_reader() {
    let input = Cursor::new(b"[2026-12-21 12:00:00] viewer: hello\n".to_vec());
    let mut messages = Vec::new();

    archive::visit_reader(input, |message| {
        messages.push(message);
        true
    })
    .unwrap();

    assert_eq!(messages.len(), 1);
    assert_eq!(messages[0].user, "viewer");
    assert_eq!(messages[0].text, "hello");
}
