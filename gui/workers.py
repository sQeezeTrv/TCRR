from ._common import *
import aiohttp

# ==========================================
# ФОНОВЫЕ ЗАДАЧИ (хэши, поиск ID)
# ==========================================

class _WorkerSignals(QObject):
    done = Signal(object)
    failed = Signal(str)


class Worker(QRunnable):
    def __init__(self, fn, *args):
        super().__init__()
        self.setAutoDelete(False)  # временем жизни управляет Python (см. _ACTIVE_WORKERS)
        self.fn, self.args = fn, args
        self.signals = _WorkerSignals()

    def run(self):
        try:
            result = self.fn(*self.args)
        except Exception as exc:
            self.signals.failed.emit(f"{type(exc).__name__}: {exc}")
        else:
            self.signals.done.emit(result)


_ACTIVE_WORKERS: set = set()


def run_in_thread(fn, *args, on_done=None, on_fail=None) -> None:
    worker = Worker(fn, *args)
    _ACTIVE_WORKERS.add(worker)
    if on_done:
        worker.signals.done.connect(on_done)
    if on_fail:
        worker.signals.failed.connect(on_fail)
    worker.signals.done.connect(lambda *_: _ACTIVE_WORKERS.discard(worker))
    worker.signals.failed.connect(lambda *_: _ACTIVE_WORKERS.discard(worker))
    QThreadPool.globalInstance().start(worker)


async def _resolve_logins_async(client_id: str, client_secret: str, logins: list,
                               owner_id: str = "") -> dict:
    if client_secret:
        return await core.resolve_logins_to_ids(client_id, client_secret, logins)
    if not owner_id:
        raise RuntimeError("Для общего приложения сначала авторизуй владельца канала.")
    token = await core.get_saved_access_token(client_id, owner_id)
    client = core.HelixClient(client_id, "", access_token=token)
    try:
        return await client.resolve_logins(logins)
    finally:
        await client.close()


def lookup_logins(client_id: str, client_secret: str, logins: list,
                  owner_id: str = "") -> dict:
    return asyncio.run(_resolve_logins_async(client_id, client_secret, logins, owner_id))


async def _fetch_stream_info_async(client_id: str, client_secret: str, user_id: str) -> dict | None:
    token = None
    if not client_secret:
        token = await core.get_saved_access_token(client_id, user_id)
    return await core.fetch_stream_info(client_id, client_secret, user_id, access_token=token)


def fetch_stream_info(client_id: str, client_secret: str, user_id: str) -> dict | None:
    return asyncio.run(_fetch_stream_info_async(client_id, client_secret, user_id))


async def _fetch_profile_async(client_id: str, client_secret: str, login: str,
                               owner_id: str = "") -> dict | None:
    token = None
    if not client_secret:
        if not owner_id:
            raise RuntimeError("Для общего приложения сначала авторизуй владельца канала.")
        token = await core.get_saved_access_token(client_id, owner_id)
    client = core.HelixClient(client_id, client_secret, access_token=token)
    try:
        profile = await client.user_profile(login)
    finally:
        await client.close()
    if profile and profile.get("profile_image_url"):
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
                async with session.get(profile["profile_image_url"]) as response:
                    if response.status == 200:
                        profile["avatar_bytes"] = await response.read()
        except (aiohttp.ClientError, asyncio.TimeoutError):
            pass
    return profile


def fetch_user_profile(client_id: str, client_secret: str, login: str,
                       owner_id: str = "") -> dict | None:
    return asyncio.run(_fetch_profile_async(client_id, client_secret, login, owner_id))


def search_recorded_user_messages(recordings_dir: str, login: str, limit: int = 0) -> list:
    """Ищет точные совпадения логина только в локальных TXT-записях."""
    target = core.normalize_login(login)
    folder = Path(recordings_dir)
    if not target or not folder.is_dir():
        return []
    found = []
    try:
        files = sorted(folder.glob("*.txt"), key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    for path in files:
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    match = CHAT_LINE_RE.match(line.rstrip("\r\n"))
                    if not match:
                        continue
                    date, clock, nick, message = match.groups()
                    login_match = NICK_LOGIN_RE.match(nick)
                    actual = (login_match.group(1) if login_match else nick).lower()
                    if actual == target:
                        found.append((f"{date} {clock}", path.name, message))
                        if limit and len(found) >= limit:
                            return found
        except OSError:
            continue
    return found


def scan_chat_statistics(path: str, offset: int = 0) -> tuple[int, int, list[str]]:
    """Инкрементально считает новые строки, не перечитывая большой файл целиком."""
    messages = 0
    users = set()
    try:
        source = Path(path)
        size = source.stat().st_size
        if size < max(0, int(offset)):
            offset = 0
        with source.open("rb") as handle:
            handle.seek(max(0, int(offset)))
            data = handle.read()
    except OSError:
        return max(0, int(offset)), 0, []
    cut = data.rfind(b"\n")
    if cut < 0:
        return max(0, int(offset)), 0, []
    complete = data[:cut + 1].decode("utf-8", errors="replace")
    new_offset = max(0, int(offset)) + cut + 1
    for line in complete.splitlines():
        match = CHAT_LINE_RE.match(line)
        if not match:
            continue
        messages += 1
        nick = match.group(3)
        login_match = NICK_LOGIN_RE.match(nick)
        users.add((login_match.group(1) if login_match else nick).lower())
    return new_offset, messages, sorted(users)


def fetch_follower_info(client_id: str, owner_id: str, viewer_id: str) -> dict:
    """Проверяет подписку на канал через сохранённый OAuth-токен владельца."""
    import sqlite3
    if not core.DB_PATH.exists():
        raise RuntimeError("Токен владельца не найден. Сначала авторизуй аккаунт канала.")
    try:
        uri = core.DB_PATH.as_uri() + "?mode=ro"
        with sqlite3.connect(uri, uri=True, timeout=1.0) as connection:
            row = connection.execute(
                "SELECT token FROM tokens WHERE user_id = ?", (str(owner_id),)
            ).fetchone()
    except sqlite3.Error as exc:
        raise RuntimeError(f"Не удалось прочитать токен владельца: {exc}") from exc
    if not row or not row[0]:
        raise RuntimeError("Нет токена владельца. Авторизуй аккаунт канала.")
    access_token = asyncio.run(core.get_saved_access_token(client_id, owner_id))
    async def request():
        headers = {
            "Client-Id": client_id,
            "Authorization": f"Bearer {access_token}",
        }
        params = {"broadcaster_id": str(owner_id)}
        if viewer_id:
            params["user_id"] = str(viewer_id)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
            async with session.get(
                "https://api.twitch.tv/helix/channels/followers",
                headers=headers, params=params,
            ) as response:
                if response.status in (401, 403):
                    raise RuntimeError(
                        "Twitch не разрешил проверку. Повторно авторизуй владельца "
                        "с разрешением moderator:read:followers."
                    )
                if response.status != 200:
                    raise RuntimeError(f"Twitch API: HTTP {response.status}")
                payload = await response.json()
                rows = payload.get("data") or []
                return {
                    "is_following": bool(rows) if viewer_id else None,
                    "followed_at": str(rows[0].get("followed_at") or "") if rows else "",
                    "total_followers": int(payload.get("total") or 0),
                }
    return asyncio.run(request())
