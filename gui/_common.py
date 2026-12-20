"""Окно управления Twitch-ботом на PySide6.  Запуск: python gui.py

Окно работает с ядром (core.py) через service.BotService (тот же интерфейс,
что у BotRunner, плюс автоперезапуск), очередь логов core.log_queue и .env.
Закрытие окна не останавливает бота: программа уходит в трей (или в панель задач,
если трея нет). Полный выход - «Файл → Выход» или «Выход» в меню значка.

Ключи запуска:
    --minimized   стартовать скрытым в трее (так запускает автозапуск с системой)
    --start       сразу запустить бота
    --headless    без окна: только бот с автоперезапуском (логи в консоль и bot.log)
"""

from __future__ import annotations

import os
import re
import sys
import html
import time
import queue
import asyncio
import logging
import shlex
import shutil
import subprocess
import tempfile
import ssl
import json
import hashlib
import urllib.request
from urllib.parse import urlsplit
import multiprocessing as mp
from collections import deque
from pathlib import Path
from string import Template
from urllib.parse import quote

try:  # свои корневые сертификаты - для скачивания значков из ELF на любом дистрибутиве
    import certifi
except ImportError:
    certifi = None

try:
    from PySide6.QtCore import (
        QEvent, QObject, QPoint, QPointF, QRectF, QRunnable, QSize, QSettings, QThreadPool, QTimer, QUrl, QPropertyAnimation, QParallelAnimationGroup, QEasingCurve, QVariantAnimation,
        QFileSystemWatcher, Qt, Signal,
    )
    from PySide6.QtGui import (
        QAction, QActionGroup, QColor, QCursor, QDesktopServices, QGuiApplication, QIcon, QImage,
        QKeySequence, QTextDocument, QPainter, QPalette, QPen, QPixmap, QPolygonF, QTextBlockFormat,
        QTextCharFormat, QTextCursor,
    )
    from PySide6.QtWidgets import (
        QApplication, QBoxLayout, QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame,
        QHBoxLayout, QHeaderView, QLabel, QLayout, QLineEdit, QMainWindow, QMenu, QMessageBox,
        QPushButton, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QStackedWidget, QSystemTrayIcon, QTabWidget,
        QTextBrowser, QToolButton, QToolTip, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget, QGraphicsOpacityEffect, QGraphicsScene, QGraphicsView, QGridLayout,
    )
except ImportError:
    sys.exit("Не найден PySide6. Установите: pip install PySide6")

try:
    import core
    from core import service
    _CORE_IMPORT_ERROR = None
except ImportError as _exc:  # не хватает библиотек - покажем понятное окно в main()
    core = None
    service = None
    _CORE_IMPORT_ERROR = _exc


APP_NAME = "Twitch Chat Recorder"
ORG_NAME = "TwitchChatRecorder"
MAX_LOG_LINES = 5000
URL_RE = re.compile(r"https?://\S+")
TIME_PREFIX_RE = re.compile(r"^(\d{2}:\d{2}:\d{2} )")
# Строки лога ядра, по которым окно узнаёт об активных файлах и их хэшах.
REC_START_RE = re.compile(r"Запись начата: (.+?)\s*$")
REC_DONE_RE = re.compile(
    r"(?:Запись остановлена|Автостоп записи \(эфир завершён\)|Запись закрыта при остановке): "
    r"(.+?) \| SHA256: ([0-9a-f]{64}) \| MD5: ([0-9a-f]{32})"
)

STATE_TEXT = {"running": "● Запущен", "stopping": "● Останавливается…", "stopped": "● Остановлен"}

# Константы формата и буферизации просмотрщика чата.
CHAT_LINE_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2}) (\d{2}:\d{2}:\d{2})\] ([^:]+?): ?(.*)$")
CHAT_TOKEN_RE = re.compile(r"(https?://\S+)|(@\w+)")
READER_MAX_LINES = 20000  # ограничиваем память при чтении больших записей
READER_POLL_MS = 700

# Цвета Twitch для пользователей без собственного цвета и старых записей.
TWITCH_DEFAULT_COLORS = (
    "#FF0000", "#0000FF", "#008000", "#B22222", "#FF7F50", "#9ACD32", "#FF4500", "#2E8B57",
    "#DAA520", "#D2691E", "#5F9EA0", "#1E90FF", "#FF69B4", "#8A2BE2", "#00FF7F",
)
NICK_LOGIN_RE = re.compile(r"^.*\(([A-Za-z0-9_]+)\)$")  # «отображаемое имя (login)»




# Shared imports and constants for GUI modules.
__all__ = [name for name in globals() if not name.startswith('__')]
