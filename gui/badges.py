from ._common import *
from .workers import run_in_thread

# Twitch badge CDN allowlist and rendered icon size.
# Badge URLs are supplied by Twitch metadata; never fetch arbitrary hosts.
BADGE_HOSTS = frozenset({
    "static-cdn.jtvnw.net",
    "static-cdn.twitch.tv",
})
BADGE_SIZE = 18


def nick_login(nick: str) -> str:
    m = NICK_LOGIN_RE.match(nick)
    return (m.group(1) if m else nick).lower()


def twitch_default_color(login: str) -> str:
    login = login or "?"
    return TWITCH_DEFAULT_COLORS[(ord(login[0]) + ord(login[-1])) % len(TWITCH_DEFAULT_COLORS)]


def _luminance(c: QColor) -> float:
    def ch(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c.redF()) + 0.7152 * ch(c.greenF()) + 0.0722 * ch(c.blueF())


_READABLE_CACHE: dict = {}


def readable_color(color: str, background: str, dark: bool) -> str:
    """Настоящий цвет ника, но чуть осветлённый/затемнённый, если он сливается с фоном
    (тёмно-синий на тёмной теме и т.п.) - так же делает сам Twitch."""
    key = (color, background)
    cached = _READABLE_CACHE.get(key)
    if cached:
        return cached
    c, bg = QColor(color), QColor(background)
    if not c.isValid():
        c = QColor(TWITCH_DEFAULT_COLORS[0])
    lb = _luminance(bg)
    h, s, l, _ = c.getHslF()
    h = max(h, 0.0)
    for _ in range(25):
        la = _luminance(c)
        if (max(la, lb) + 0.05) / (min(la, lb) + 0.05) >= 3.6:
            break
        l = min(1.0, l + 0.04) if dark else max(0.0, l - 0.04)
        c = QColor.fromHslF(h, s, l)
    _READABLE_CACHE[key] = result = c.name()
    return result


def _ssl_context():
    ctx = ssl.create_default_context()
    if certifi is not None:
        try:
            ctx.load_verify_locations(certifi.where())
        except OSError:
            pass
    return ctx


def download_badge(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": APP_NAME})
    try:
        with urllib.request.urlopen(req, timeout=15, context=_ssl_context()) as resp:
            return resp.read(2_000_000)
    except Exception as exc:
        if not (isinstance(exc, ssl.SSLError) or isinstance(getattr(exc, "reason", None), ssl.SSLError)):
            raise
        # Нет подходящих корневых сертификатов (редкие сборки Linux) - значки публичные,
        # CDN Twitch отдаёт их и по http.
        req = urllib.request.Request("http://" + url.split("://", 1)[1], headers={"User-Agent": APP_NAME})
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.read(2_000_000)


class BadgeStore(QObject):
    """Картинки значков: память -> диск (папка cache/badges рядом с программой) -> сеть."""

    changed = Signal()
    RETRY_SEC = 300

    def __init__(self):
        super().__init__()
        self.dir = core.BASE_DIR / "cache" / "badges"
        self._images: dict[str, QImage] = {}
        self._pending: set[str] = set()
        self._failed: dict[str, float] = {}
        self._changed_timer = QTimer(self, singleShot=True, interval=250)
        self._changed_timer.timeout.connect(self.changed.emit)

    @staticmethod
    def key(url: str) -> str:
        return hashlib.sha1(url.encode("utf-8")).hexdigest()

    def get(self, key: str) -> QImage | None:
        return self._images.get(key)

    def image(self, url: str) -> QImage | None:
        """Картинка, если уже есть; иначе None и фоновая загрузка (потом сигнал changed)."""
        key = self.key(url)
        img = self._images.get(key)
        if img is not None:
            return img
        if key in self._pending or time.monotonic() - self._failed.get(key, -1e9) < self.RETRY_SEC:
            return None
        file = self.dir / f"{key}.png"
        if file.exists():
            img = self._prepare(QImage(str(file)))
            if img is not None:
                self._images[key] = img
                return img
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or parts.hostname not in BADGE_HOSTS:
            self._failed[key] = time.monotonic()
            return None
        self._pending.add(key)
        run_in_thread(download_badge, url,
                      on_done=lambda data, k=key: self._loaded(k, data),
                      on_fail=lambda err, k=key: self._load_failed(k, err))
        return None

    @staticmethod
    def _prepare(img: QImage) -> QImage | None:
        if img.isNull():
            return None
        screen = QGuiApplication.primaryScreen()
        dpr = max(1.0, screen.devicePixelRatio() if screen else 1.0)
        side = round(BADGE_SIZE * dpr)
        img = img.scaled(side, side, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
        img.setDevicePixelRatio(dpr)
        return img

    def _loaded(self, key: str, data: bytes) -> None:
        self._pending.discard(key)
        raw = QImage.fromData(data)
        img = self._prepare(raw)
        if img is None:
            self._failed[key] = time.monotonic()
            return
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            tmp = self.dir / f"{key}.tmp"
            tmp.write_bytes(data)
            os.replace(tmp, self.dir / f"{key}.png")
        except OSError:
            pass  # без кэша на диске тоже работает
        self._images[key] = img
        self._changed_timer.start()

    def _load_failed(self, key: str, error: str) -> None:
        self._pending.discard(key)
        if not self._failed:
            core._gui_log(logging.WARNING, f"Не удалось скачать значок чата: {error}")
        self._failed[key] = time.monotonic()


_BADGES: BadgeStore | None = None


def badges() -> BadgeStore:
    global _BADGES
    if _BADGES is None:
        _BADGES = BadgeStore()
    return _BADGES


