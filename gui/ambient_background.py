"""Animated, theme-aware ambient background for the main Qt workspace."""
from __future__ import annotations

import math
import time

from PySide6.QtCore import Qt, QTimer, QPointF, QSize
from PySide6.QtGui import QColor, QPainter, QPalette, QRadialGradient, QPen, QPixmap
from PySide6.QtWidgets import QWidget


class AmbientBackground(QWidget):
    """Subtle moving light that adapts its palette and direction to the theme."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("AmbientBackground")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._phase = 0.0
        self._background_pixmap = QPixmap()
        self._scaled_background = QPixmap()
        self._scaled_background_size = QSize()
        self._background_path = ""
        self._background_opacity = 45
        self._last_tick = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setInterval(40)
        self._timer.timeout.connect(self._advance)
        self._motion_enabled = True
        self._resume_timer = QTimer(self)
        self._resume_timer.setSingleShot(True)
        self._resume_timer.setInterval(280)
        self._resume_timer.timeout.connect(self._resume_motion)

    def showEvent(self, event):
        super().showEvent(event)
        self._last_tick = time.monotonic()
        if self._motion_enabled:
            self._timer.start()

    def hideEvent(self, event):
        self._timer.stop()
        self._resume_timer.stop()
        super().hideEvent(event)

    def set_motion_enabled(self, enabled: bool) -> None:
        """Pause decorative painting while the user is actively resizing the window."""
        if enabled:
            self._motion_enabled = True
            if self.isVisible():
                self._last_tick = time.monotonic()
                self._timer.start()
            return
        self._motion_enabled = False
        self._timer.stop()
        self._resume_timer.start()

    def _resume_motion(self) -> None:
        self._motion_enabled = True
        if self.isVisible():
            self._last_tick = time.monotonic()
            self._timer.start()

    def set_background_image(self, path: str = "", opacity: int = 45) -> None:
        """Set an optional wallpaper; an empty path restores the animated-only background."""
        path = str(path or "")
        if path != self._background_path:
            self._background_path = path
            self._background_pixmap = QPixmap(path) if path else QPixmap()
            self._scaled_background = QPixmap()
            self._scaled_background_size = QSize()
        self._background_opacity = max(0, min(100, int(opacity)))
        self.update()

    def _advance(self):
        now = time.monotonic()
        delta = min(0.08, max(0.0, now - self._last_tick))
        self._last_tick = now
        self._phase = (self._phase + delta * 0.16) % math.tau
        self.update()

    def paintEvent(self, event):
        width, height = self.width(), self.height()
        if width < 2 or height < 2:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = self.palette().color(QPalette.ColorRole.Window).lightness() < 128
        accent = self.palette().color(QPalette.ColorRole.Highlight)
        radius = max(240.0, min(width, height) * 0.88)

        if not self._background_pixmap.isNull() and self._background_opacity:
            if self._scaled_background_size != self.size():
                self._scaled_background = self._background_pixmap.scaled(
                    self.size(), Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                    Qt.TransformationMode.SmoothTransformation,
                )
                self._scaled_background_size = self.size()
            scaled = self._scaled_background
            crop_x = max(0, (scaled.width() - width) // 2)
            crop_y = max(0, (scaled.height() - height) // 2)
            source_rect = scaled.rect().adjusted(crop_x, crop_y, -crop_x, -crop_y)
            painter.setOpacity(self._background_opacity / 100.0)
            painter.drawPixmap(self.rect(), scaled, source_rect)
            painter.setOpacity(1.0)
            veil = QColor(self.palette().color(QPalette.ColorRole.Window))
            veil.setAlpha(105 if dark else 55)
            painter.fillRect(self.rect(), veil)

        if dark:
            # Keep the familiar violet glow anchored in the upper-left corner.
            x = 0.12 + 0.055 * math.sin(self._phase)
            y = 0.16 + 0.045 * math.cos(self._phase * 0.8)
            main_color = accent
            secondary = QColor("#4778c8")
            lights = (
                (x, y, main_color, 35),
                (0.88, 0.78, secondary, 19),
            )
        else:
            # In the light theme the cool blue/teal glow slowly travels diagonally.
            progress = (1.0 - math.cos(self._phase)) * 0.5
            x = 0.10 + 0.78 * progress
            y = 0.08 + 0.80 * progress
            main_color = QColor("#58a6c8")
            secondary = QColor("#8a9de8")
            lights = (
                (x, y, main_color, 25),
                (0.10 + 0.12 * math.sin(self._phase * 0.6), 0.14, secondary, 13),
            )

        for px, py, color, alpha in lights:
            tint = QColor(color)
            tint.setAlpha(alpha)
            gradient = QRadialGradient(QPointF(width * px, height * py), radius)
            gradient.setColorAt(0.0, tint)
            middle = QColor(tint)
            middle.setAlpha(alpha // 3)
            gradient.setColorAt(0.52, middle)
            clear = QColor(tint)
            clear.setAlpha(0)
            gradient.setColorAt(1.0, clear)
            painter.fillRect(self.rect(), gradient)

        dot = QColor(accent if dark else main_color)
        dot.setAlpha(13 if dark else 10)
        painter.setPen(QPen(dot, 1))
        offset_x = int(math.sin(self._phase * 0.7) * 4)
        offset_y = int(math.cos(self._phase * 0.6) * 4)
        for py in range(26 + offset_y, height, 56):
            for px in range(24 + offset_x, width, 56):
                painter.drawPoint(px, py)
        painter.end()
