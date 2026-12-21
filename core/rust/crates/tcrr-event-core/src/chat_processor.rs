//! Pure Twitch chat command classification.
//!
//! This module has no dependency on TCRR settings, storage, GUI, or network
//! code. Applications decide what actions the returned command should trigger.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum ChatCommand {
    Status,
    ToggleRecording { authorized: bool },
    None,
}

/// Classify the two built-in TCRR-compatible commands without performing I/O.
pub fn classify_command(
    text: &str,
    chatter_id: &str,
    broadcaster_id: &str,
    badges: &[Vec<String>],
) -> ChatCommand {
    let command = text.trim();
    if command == "!up" {
        return ChatCommand::Status;
    }
    if command != "!rec" {
        return ChatCommand::None;
    }

    let authorized = !broadcaster_id.is_empty() && chatter_id == broadcaster_id
        || badges.iter().any(|badge| {
            badge
                .first()
                .is_some_and(|role| role == "broadcaster" || role == "moderator")
        });
    ChatCommand::ToggleRecording { authorized }
}

#[cfg(test)]
mod tests {
    use super::{classify_command, ChatCommand};

    #[test]
    fn classifies_status_and_unknown_commands() {
        assert_eq!(classify_command(" !up ", "", "", &[]), ChatCommand::Status);
        assert_eq!(classify_command("hello", "", "", &[]), ChatCommand::None);
    }

    #[test]
    fn recording_command_requires_privilege() {
        assert_eq!(
            classify_command("!rec", "20", "10", &[]),
            ChatCommand::ToggleRecording { authorized: false }
        );
        assert_eq!(
            classify_command("!rec", "10", "10", &[]),
            ChatCommand::ToggleRecording { authorized: true }
        );
        assert_eq!(
            classify_command("!rec", "20", "10", &[vec!["moderator".into()]]),
            ChatCommand::ToggleRecording { authorized: true }
        );
    }
}
