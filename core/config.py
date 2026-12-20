"""Настройки бота: dataclass Settings, разбор и запись .env, константы."""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .paths import BASE_DIR, DATA_DIR, ENV_PATH

try:
    from dotenv import dotenv_values
except ImportError:
    dotenv_values = None

LOGGER = logging.getLogger("ChatRecorder")

PUBLIC_CLIENT_ID = "o9mw0s6dcuf2t50fgqkbj51cgv7lm3"

# Сколько секунд ждём мягкой остановки бота, прежде чем завершить процесс силой.
STOP_GRACE_SEC = 10.0

# Порядок важен: так ключи пишутся в .env.
ENV_DEFAULTS = {
    "TWITCH_APP_MODE": "custom",
    "TWITCH_CLIENT_ID": "",
    # Preserve the personal ID while the shared mode uses the project public ID.
    "TWITCH_CUSTOM_CLIENT_ID": "",
    "TWITCH_CLIENT_SECRET": "",
    "TWITCH_BOT_ID": "",
    "TWITCH_OWNER_ID": "",
    "TWITCH_BOT_LOGIN": "",
    "TWITCH_OWNER_LOGIN": "",
    "TWITCH_AUTO_SAVE_IDS": "true",
    "TWITCH_AUTO_RECORD": "false",
    "TWITCH_STREAM_POLL_SEC": "30",
    "TWITCH_MAX_LOG_AGE_DAYS": "0",
    "TWITCH_RECORDINGS_DIR": "chat_logs",
    "TWITCH_AUTH_BASE": "http://localhost:4343/oauth",
    "TWITCH_LOG_FILE": "bot.log",
}
_LOG_FILE_OFF = ("off", "none", "false", "0", "-")


class ConfigError(RuntimeError):
    """Ошибка настроек (чего-то не хватает или значение неверное)."""


def parse_bool(val: str, default: bool = False) -> bool:
    s = (val or "").strip().lower()
    if s in ("1", "true", "yes", "on", "y", "да"):
        return True
    if s in ("0", "false", "no", "off", "n", "нет"):
        return False
    return default


def _parse_int(val: str, default: int, min_val: int = 0) -> int:
    try:
        parsed = int((val or "").strip())
        return max(min_val, parsed)
    except (ValueError, TypeError):
        return default


def normalize_login(value: str) -> str:
    return (value or "").strip().lstrip("@").lower()


# --- разбор .env без python-dotenv ---

_ESCAPES = {"n": "\n", "r": "\r", "t": "\t", "a": "\a", "b": "\b",
            "f": "\f", "v": "\v", "\\": "\\", '"': '"', "'": "'"}
_ESCAPE_RE = re.compile(r"\\([nrtabfv\\\"'])")
_QUOTED_RE = re.compile(r'^(["\'])((?:\\.|(?!\1).)*)\1\s*(?:#.*)?$')


def _unescape(text: str) -> str:
    return _ESCAPE_RE.sub(lambda m: _ESCAPES[m.group(1)], text)


def _parse_env_fallback(path: Path) -> dict:
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, _, val = line.partition("=")
        val = val.strip()
        match = _QUOTED_RE.match(val)
        if match:
            val = match.group(2)
            if match.group(1) == '"':
                val = _unescape(val)
        else:
            val = re.split(r"\s+#", val, maxsplit=1)[0].strip()
        values[key.strip()] = val
    return values


def load_env_values(include_environ: bool = True) -> dict:
    """Читает .env (если есть); затем переменные окружения; затем умолчания."""
    file_values = {}
    if ENV_PATH.exists():
        try:
            if dotenv_values is not None:
                file_values = dict(
                    dotenv_values(ENV_PATH, encoding="utf-8-sig", interpolate=False)
                )
            else:
                file_values = _parse_env_fallback(ENV_PATH)
        except Exception:
            LOGGER.exception("Не удалось прочитать %s", ENV_PATH)

    result = {}
    for key, default in ENV_DEFAULTS.items():
        value = file_values.get(key) or (os.environ.get(key) if include_environ else None) or default
        result[key] = value.strip()
    return result


def _quote(value: str) -> str:
    value = value.replace("\r", "").strip()
    if any(c in value for c in " #'\"\\$\n"):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
        return f'"{escaped}"'
    return value


def _atomic_write_private(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def save_env_values(values: dict) -> None:
    lines = ["# Настройки Twitch-бота. Не публикуйте этот файл!"]
    for key in ENV_DEFAULTS:
        raw = values.get(key)
        lines.append(f"{key}={_quote(str(raw if raw is not None else '').strip())}")
    _atomic_write_private(ENV_PATH, "\n".join(lines) + "\n")


def _resolve_path(text: str) -> Path:
    path = Path(text).expanduser()
    return path if path.is_absolute() else DATA_DIR / path


@dataclass(frozen=True)
class Settings:
    client_id: str
    client_secret: str
    bot_id: str
    owner_id: str
    bot_login: str
    owner_login: str
    auto_save_ids: bool
    auto_record: bool
    stream_poll_sec: int
    max_log_age_days: int
    recordings_dir: Path
    auth_base: str
    app_mode: str = "custom"
    log_file: Path | None = None

    @classmethod
    def from_values(cls, values: dict) -> "Settings":
        def get(key):
            return str(values.get(key) or ENV_DEFAULTS[key]).strip()

        raw_log = get("TWITCH_LOG_FILE")
        log_file = None if raw_log.lower() in _LOG_FILE_OFF else _resolve_path(raw_log)

        app_mode = get("TWITCH_APP_MODE").lower()
        if app_mode not in {"shared", "custom"}:
            app_mode = "custom"
        return cls(
            client_id=PUBLIC_CLIENT_ID if app_mode == "shared" else get("TWITCH_CLIENT_ID"),
            client_secret="" if app_mode == "shared" else get("TWITCH_CLIENT_SECRET"),
            bot_id=get("TWITCH_BOT_ID"),
            owner_id=get("TWITCH_OWNER_ID"),
            bot_login=normalize_login(get("TWITCH_BOT_LOGIN")),
            owner_login=normalize_login(get("TWITCH_OWNER_LOGIN")),
            auto_save_ids=parse_bool(get("TWITCH_AUTO_SAVE_IDS"), default=True),
            auto_record=parse_bool(get("TWITCH_AUTO_RECORD"), default=False),
            stream_poll_sec=_parse_int(get("TWITCH_STREAM_POLL_SEC"), default=30, min_val=10),
            max_log_age_days=_parse_int(get("TWITCH_MAX_LOG_AGE_DAYS"), default=0, min_val=0),
            recordings_dir=_resolve_path(get("TWITCH_RECORDINGS_DIR")),
            auth_base=get("TWITCH_AUTH_BASE").rstrip("/"),
            app_mode=app_mode,
            log_file=log_file,
        )

    def missing(self) -> list:
        missing_fields = []
        if not self.client_id:
            missing_fields.append("TWITCH_CLIENT_ID")
        if self.app_mode == "custom":
            if not self.client_secret:
                missing_fields.append("TWITCH_CLIENT_SECRET")
            can_resolve = bool(self.client_id and self.client_secret)
            if not self.bot_id and not (can_resolve and self.bot_login):
                missing_fields.append("TWITCH_BOT_ID (или TWITCH_BOT_LOGIN + CLIENT_SECRET)")
            if not self.owner_id and not (can_resolve and self.owner_login):
                missing_fields.append("TWITCH_OWNER_ID (или TWITCH_OWNER_LOGIN + CLIENT_SECRET)")
        elif not self.owner_id and not self.owner_login:
            missing_fields.append("TWITCH_OWNER_ID или TWITCH_OWNER_LOGIN")
        return missing_fields