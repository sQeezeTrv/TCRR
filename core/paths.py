"""Application paths for source, AppImage and Windows builds."""

from __future__ import annotations

import os
import sys
import shutil
from pathlib import Path

FROZEN = bool(getattr(sys, "frozen", False))
IS_WINDOWS = sys.platform == "win32"
IS_APPIMAGE = bool(os.environ.get("APPIMAGE"))

# BASE_DIR is the code/executable location. It is not necessarily writable.
if FROZEN:
    BASE_DIR = Path(sys.executable).resolve().parent
else:
    BASE_DIR = Path(__file__).resolve().parent.parent

APP_ID = "TwitchChatRecorder"
APP_NAME = "twitch-chat-recorder"


def _xdg_path(variable: str, fallback: Path) -> Path:
    value = os.environ.get(variable)
    return Path(value).expanduser() if value else fallback


def _user_storage_roots() -> tuple[Path, Path, Path]:
    home = Path.home()
    if IS_WINDOWS:
        roaming = Path(os.environ.get("APPDATA", home / "AppData/Roaming"))
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData/Local"))
        return (
            roaming / APP_ID,
            local / APP_ID,
            local / APP_ID / "state",
        )
    config = _xdg_path("XDG_CONFIG_HOME", home / ".config") / APP_ID.lower()
    data = _xdg_path("XDG_DATA_HOME", home / ".local/share") / APP_ID.lower()
    state = _xdg_path("XDG_STATE_HOME", home / ".local/state") / APP_ID.lower()
    return config, data, state


# Source/ordinary ELF runs remain self-contained beside the project.
# AppImage and Windows EXE builds use per-user writable storage.
USE_USER_STORAGE = (IS_WINDOWS and FROZEN) or IS_APPIMAGE
if USE_USER_STORAGE:
    CONFIG_DIR, DATA_DIR, STATE_DIR = _user_storage_roots()
else:
    CONFIG_DIR = DATA_DIR = STATE_DIR = BASE_DIR

ENV_PATH = CONFIG_DIR / ".env"
DB_PATH = DATA_DIR / "tokens.db"
CONTROL_DIR = STATE_DIR / "control"
AUTH_CONTROL_DIR = STATE_DIR / "auth_control"
CRASH_PATH = STATE_DIR / "crash.log"
LEGACY_BASE_DIR = (
    Path(os.environ["APPIMAGE"]).resolve().parent
    if IS_APPIMAGE and os.environ.get("APPIMAGE")
    else BASE_DIR
)
LEGACY_ENV_PATH = LEGACY_BASE_DIR / ".env"
LEGACY_DB_PATH = LEGACY_BASE_DIR / "tokens.db"


def ensure_storage_dirs() -> None:
    for directory in (CONFIG_DIR, DATA_DIR, STATE_DIR, CONTROL_DIR, AUTH_CONTROL_DIR):
        directory.mkdir(parents=True, exist_ok=True)

    # One-time, non-destructive migration from older portable builds.
    # Never overwrite an existing user profile or modify the original files.
    if not USE_USER_STORAGE:
        return
    for source, target in (
        (LEGACY_ENV_PATH, ENV_PATH),
        (LEGACY_DB_PATH, DB_PATH),
        (LEGACY_BASE_DIR / "bot.log", STATE_DIR / "bot.log"),
        (LEGACY_BASE_DIR / "crash.log", CRASH_PATH),
    ):
        if source.is_file() and not target.exists():
            try:
                shutil.copy2(source, target)
            except OSError:
                pass
    old_recordings = LEGACY_BASE_DIR / "chat_logs"
    new_recordings = DATA_DIR / "chat_logs"
    if old_recordings.is_dir() and not new_recordings.exists():
        try:
            shutil.copytree(old_recordings, new_recordings)
        except OSError:
            pass
    if not IS_WINDOWS:
        for private_file in (ENV_PATH, DB_PATH):
            if private_file.exists():
                try:
                    private_file.chmod(0o600)
                except OSError:
                    pass


def ensure_std_streams() -> None:
    """PyInstaller --windowed may set stdout/stderr to None."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            try:
                setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))
            except OSError:
                pass


ensure_storage_dirs()
ensure_std_streams()
