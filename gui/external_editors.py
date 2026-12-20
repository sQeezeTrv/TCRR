"""Platform-specific discovery and launching of text editors."""
from ._common import *


# Программы для просмотра/редактирования текста: (название, [шаблоны путей], [имена в PATH]).
_WIN_EDITORS = (
    ("Блокнот", [r"%SystemRoot%\System32\notepad.exe"], ["notepad.exe"]),
    ("Notepad++", [r"%ProgramFiles%\Notepad++\notepad++.exe", r"%ProgramFiles(x86)%\Notepad++\notepad++.exe",
                   r"%LOCALAPPDATA%\Programs\Notepad++\notepad++.exe"], ["notepad++.exe"]),
    ("Visual Studio Code", [r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe",
                            r"%ProgramFiles%\Microsoft VS Code\Code.exe"], ["code"]),
    ("VSCodium", [r"%LOCALAPPDATA%\Programs\VSCodium\VSCodium.exe", r"%ProgramFiles%\VSCodium\VSCodium.exe"],
     ["codium"]),
    ("Sublime Text", [r"%ProgramFiles%\Sublime Text\sublime_text.exe",
                      r"%ProgramFiles%\Sublime Text 3\sublime_text.exe"], ["subl"]),
    ("Notepad3", [r"%ProgramFiles%\Notepad3\Notepad3.exe", r"%ProgramFiles(x86)%\Notepad3\Notepad3.exe"], []),
    ("EmEditor", [r"%ProgramFiles%\EmEditor\EmEditor.exe"], []),
    ("Geany", [r"%ProgramFiles%\Geany\bin\geany.exe", r"%ProgramFiles(x86)%\Geany\bin\geany.exe"], ["geany"]),
    ("WordPad", [r"%ProgramFiles%\Windows NT\Accessories\wordpad.exe"], ["wordpad.exe"]),
)

_MAC_EDITORS = (
    "TextEdit", "Visual Studio Code", "VSCodium", "Sublime Text", "BBEdit", "CotEditor", "Nova",
    "TextMate", "MacVim", "Atom",
)

# Запасной список для Linux, если нет .desktop-файлов (минимальные системы, WM без меню).
_LINUX_EDITORS = (
    ("gedit", "gedit"), ("Текстовый редактор GNOME", "gnome-text-editor"), ("Kate", "kate"),
    ("KWrite", "kwrite"), ("Mousepad", "mousepad"), ("Pluma", "pluma"), ("Xed", "xed"),
    ("FeatherPad", "featherpad"), ("Leafpad", "leafpad"), ("Geany", "geany"),
    ("Visual Studio Code", "code"), ("VSCodium", "codium"), ("Sublime Text", "subl"),
)


def _desktop_entry(path: Path) -> dict:
    """Минимальный разбор секции [Desktop Entry] (ключи без перевода: Name=, а не Name[ru]=)."""
    data: dict = {}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return data
    inside = False
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("["):
            inside = line == "[Desktop Entry]"
            continue
        if inside and "=" in line and not line.startswith("#"):
            key, _, value = line.partition("=")
            data.setdefault(key.strip(), value.strip())
    return data


def _desktop_argv(exec_line: str, path: Path) -> list | None:
    """Строка Exec= из .desktop → argv; поля %f/%F/%u/%U заменяются путём к файлу."""
    try:
        parts = shlex.split(exec_line)
    except ValueError:
        return None
    used = False

    def sub(m):
        nonlocal used
        code = m.group(1)
        if code in "fFuU":
            used = True
            return str(path)
        return "%" if code == "%" else ""

    argv = []
    for part in parts:
        if part in ("@@", "@@u"):  # служебные маркеры flatpak
            continue
        out = re.sub(r"%([a-zA-Z%])", sub, part)
        if out or not part.startswith("%"):
            argv.append(out)
    if not argv:
        return None
    if not used:
        argv.append(str(path))
    return argv


def _linux_text_editors() -> list:
    home = Path.home()
    dirs = [
        home / ".local/share/applications", Path("/usr/local/share/applications"),
        Path("/usr/share/applications"), Path("/var/lib/flatpak/exports/share/applications"),
        home / ".local/share/flatpak/exports/share/applications", Path("/var/lib/snapd/desktop/applications"),
    ]
    found: dict = {}
    for folder in dirs:
        if not folder.is_dir():
            continue
        for file in sorted(folder.glob("*.desktop")):
            e = _desktop_entry(file)
            name, exec_line = e.get("Name", ""), e.get("Exec", "")
            if (not name or not exec_line or e.get("Type", "Application") != "Application"
                    or e.get("NoDisplay", "").lower() == "true" or e.get("Hidden", "").lower() == "true"
                    or e.get("Terminal", "").lower() == "true"):
                continue
            cats = {c for c in e.get("Categories", "").split(";") if c}
            mimes = {m for m in e.get("MimeType", "").split(";") if m}
            is_editor = "TextEditor" in cats or (
                "text/plain" in mimes and bool(cats & {"Utility", "Development"}) and "WebBrowser" not in cats)
            if is_editor and name.lower() not in found:
                found[name.lower()] = (name, lambda p, line=exec_line: _desktop_argv(line, p))
    if not found:
        for name, binary in _LINUX_EDITORS:
            exe = shutil.which(binary)
            if exe and name.lower() not in found:
                found[name.lower()] = (name, lambda p, exe=exe: [exe, str(p)])
    return sorted(found.values(), key=lambda it: it[0].lower())


def text_editors() -> list:
    """Найденные на этом компьютере программы для просмотра/правки текста: [(название, argv(path))]."""
    result: list = []
    if sys.platform == "win32":
        for name, templates, binaries in _WIN_EDITORS:
            exe = next((os.path.expandvars(t) for t in templates if os.path.isfile(os.path.expandvars(t))), None)
            if exe is None:
                exe = next((w for w in (shutil.which(b) for b in binaries) if w), None)
            if exe:
                result.append((name, lambda p, exe=exe: [exe, str(p)]))
        return result
    if sys.platform == "darwin":
        roots = (Path("/System/Applications"), Path("/Applications"), Path.home() / "Applications")
        for name in _MAC_EDITORS:
            app = next((r / f"{name}.app" for r in roots if (r / f"{name}.app").is_dir()), None)
            if app:
                result.append((name, lambda p, app=app: ["open", "-a", str(app), str(p)]))
        return result
    return _linux_text_editors()


def open_with_dialog(parent: QWidget, path: Path) -> None:
    """«Открыть с помощью…»: меню только из программ для просмотра/редактирования текста."""
    editors = text_editors()
    if not editors:
        QMessageBox.information(parent, "Открыть с помощью…",
                                "Не найдено ни одной программы для просмотра или редактирования текста.")
        return

    def launcher(name, build):
        def run():
            try:
                argv = build(path)
                if not argv:
                    raise OSError("не удалось собрать команду запуска")
                subprocess.Popen(argv, start_new_session=sys.platform != "win32")
            except OSError as exc:
                QMessageBox.critical(parent, "Ошибка", f"Не удалось открыть файл в «{name}»:\n{exc}")
        return run

    menu = QMenu(parent)
    for name, build in editors:
        menu.addAction(name, launcher(name, build))
    menu.exec(QCursor.pos())
    menu.deleteLater()
