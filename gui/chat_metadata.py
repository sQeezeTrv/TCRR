"""Metadata sidecar reader for recorded Twitch chat files."""
from ._common import *


class ChatMeta:
    """Читает файл-спутник записи (<запись>.meta.jsonl): цвета, значки, отображаемые имена.
    Дочитывает новые строки, как и сам просмотр чата."""

    def __init__(self):
        self.reset(None)

    def reset(self, txt_path) -> None:
        self.txt_path = txt_path
        self.path = core.meta_path_for(txt_path) if txt_path is not None else None
        self._offset = 0
        self._partial = b""
        self.users: dict[str, dict] = {}
        self.sets: dict[str, dict] = {}

    def poll(self) -> bool:
        """True, если пришло что-то новое."""
        if self.path is None:
            return False
        try:
            size = self.path.stat().st_size
        except OSError:
            return False
        if size < self._offset:
            self.reset(self.txt_path)  # файл перезаписан - читаем заново
        if size == self._offset:
            return False
        try:
            with open(self.path, "rb") as f:
                f.seek(self._offset)
                data = f.read(size - self._offset)
        except OSError:
            return False
        self._offset += len(data)
        data = self._partial + data
        cut = data.rfind(b"\n")
        if cut < 0:
            self._partial = data
            return False
        self._partial = data[cut + 1:]
        for raw in data[:cut].splitlines():
            try:
                obj = json.loads(raw)
            except ValueError:
                continue
            if obj.get("t") == "user" and obj.get("nick"):
                self.users[str(obj["nick"]).lower()] = obj
            elif obj.get("t") == "badges" and isinstance(obj.get("sets"), dict):
                for set_id, versions in obj["sets"].items():
                    if isinstance(versions, dict):
                        self.sets.setdefault(set_id, {}).update(versions)
        return True
