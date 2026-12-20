//! SQLite token persistence corresponding to the portable part of
//! `core/database.py`. TwitchIO EventSub subscription objects are deliberately
//! not represented here; the Rust crate has no TwitchIO compatibility layer.
use rusqlite::{Connection, Result};
use std::{fs, path::Path};

#[derive(Clone, Debug, PartialEq, Eq)]
pub struct Token {
    pub user_id: String,
    pub token: String,
    pub refresh: String,
}

pub fn open_database(path: impl AsRef<Path>) -> Result<Connection> {
    let path = path.as_ref();
    if let Some(parent) = path.parent() {
        let _ = fs::create_dir_all(parent);
    }
    let connection = Connection::open(path)?;
    connection.execute_batch(
        "CREATE TABLE IF NOT EXISTS tokens (
            user_id TEXT PRIMARY KEY,
            token TEXT NOT NULL,
            refresh TEXT NOT NULL
        );",
    )?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(path, fs::Permissions::from_mode(0o600));
    }
    Ok(connection)
}

pub fn load_tokens(connection: &Connection) -> Result<Vec<Token>> {
    let mut statement = connection.prepare("SELECT user_id, token, refresh FROM tokens")?;
    let rows = statement.query_map([], |row| {
        Ok(Token {
            user_id: row.get::<_, String>(0)?,
            token: row.get::<_, String>(1)?,
            refresh: row.get::<_, String>(2)?,
        })
    })?;
    rows.collect()
}

pub fn save_token(connection: &Connection, token: &Token) -> Result<()> {
    connection.execute(
        "INSERT INTO tokens (user_id, token, refresh) VALUES (?1, ?2, ?3)
         ON CONFLICT(user_id) DO UPDATE SET token=excluded.token, refresh=excluded.refresh",
        (&token.user_id, &token.token, &token.refresh),
    )?;
    Ok(())
}

pub fn token_for_user(connection: &Connection, user_id: &str) -> Result<Option<Token>> {
    connection
        .query_row(
            "SELECT user_id, token, refresh FROM tokens WHERE user_id = ?1",
            [user_id],
            |row| {
                Ok(Token {
                    user_id: row.get(0)?,
                    token: row.get(1)?,
                    refresh: row.get(2)?,
                })
            },
        )
        .optional()
}

use rusqlite::OptionalExtension;
