"""Application entry point for the Twitch Chat Recorder GUI."""
from __future__ import annotations
import multiprocessing as mp
import sys
from ._common import *
from .theme import palette_is_dark
from .main_window import MainWindow

def main() -> int:
    mp.freeze_support()  # обязательно для PyInstaller: иначе spawn-процесс откроет ещё одно окно
    args = sys.argv[1:]

    if service is not None:
        service.prepare_process()
        if "--headless" in args:
            return service.run_headless()

    if sys.platform == "win32":
        try:  # своя иконка в панели задач, а не значок python.exe
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"{ORG_NAME}.gui")
        except Exception:
            pass

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(ORG_NAME)
    app.setQuitOnLastWindowClosed(False)
    system_dark = palette_is_dark(app.palette())  # запоминаем до того, как поставим свою палитру
    app.setStyle("Fusion")

    if core is None:
        QMessageBox.critical(
            None, "Не удалось загрузить core",
            f"{_CORE_IMPORT_ERROR}\n\nУстановите зависимости:\n"
            "pip install PySide6 twitchio asqlite aiohttp python-dotenv",
        )
        return 1

    # Один экземпляр на папку: второй запуск просто показывает окно первого.
    lock = service.InstanceLock()
    channel = service.InstanceChannel()
    if not lock.acquire():
        message = "show --start" if "--start" in args else "show"
        if not channel.send(message):
            QMessageBox.information(None, APP_NAME, "Программа уже запущена (значок в трее).")
        return 0

    service.install_excepthook(core.CRASH_PATH)

    window = MainWindow(system_dark_fallback=system_dark)
    channel.listen(window.on_instance_message)
    service.install_signal_handlers(lambda: QTimer.singleShot(0, window.request_quit))
    app.commitDataRequest.connect(window.on_session_end)
    app.aboutToQuit.connect(lambda: window.runner.shutdown(timeout=8.0))

    if "--minimized" in args or "--tray" in args:
        if window.tray is not None:
            pass  # окно не показываем вовсе - только значок в трее
        else:
            window._pending_hide = True
            window.showMinimized()
    else:
        window.show()

    if "--start" in args or window.act_autostart_bot.isChecked():
        QTimer.singleShot(800, lambda: window._on_start(interactive=False))

    code = app.exec()
    channel.close()
    lock.release()
    return code


