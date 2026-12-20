"""Небольшие, необязательные анимации интерфейса на штатных средствах Qt."""

from ._common import *


class AnimatedStack(QStackedWidget):
    """Переключение через снимок старой страницы: новая не участвует в движении."""

    DURATION_MS = 240

    def __init__(self, parent=None):
        super().__init__(parent)
        self._animations_enabled = False
        self._transition_group = None
        self._transition_overlay = None

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._animations_enabled = True

    def setCurrentWidget(self, widget) -> None:
        self.setCurrentIndex(self.indexOf(widget))

    def _finish_transition(self) -> None:
        group = self._transition_group
        overlay = self._transition_overlay
        self._transition_group = None
        self._transition_overlay = None
        if group is not None:
            group.stop()
            group.deleteLater()
        if overlay is not None:
            overlay.hide()
            overlay.deleteLater()

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._transition_overlay is not None:
            self._transition_overlay.setGeometry(self.rect())

    def setCurrentIndex(self, index: int) -> None:
        previous_index = self.currentIndex()
        if index == previous_index:
            return
        if self._transition_group is not None or self._transition_overlay is not None:
            self._finish_transition()

        previous = self.currentWidget()
        if (
            not self._animations_enabled
            or previous is None
            or index < 0
            or index >= self.count()
            or not self.isVisible()
            or self.width() < 2
        ):
            super().setCurrentIndex(index)
            return

        # Capture the page that is currently on screen. Qt can switch the real
        # stack immediately; the snapshot masks that operation until it fades.
        snapshot = previous.grab()
        super().setCurrentIndex(index)

        overlay = _SnapshotOverlay(snapshot, self)
        overlay.setGeometry(self.rect())
        effect = QGraphicsOpacityEffect(overlay)
        effect.setOpacity(1.0)
        overlay.setGraphicsEffect(effect)
        overlay.show()
        overlay.raise_()

        group = QParallelAnimationGroup(self)
        fade = QPropertyAnimation(effect, b"opacity", group)
        fade.setDuration(self.DURATION_MS)
        fade.setStartValue(1.0)
        fade.setEndValue(0.0)
        fade.setEasingCurve(QEasingCurve.Type.OutCubic)

        slide = QPropertyAnimation(overlay, b"pos", group)
        slide.setDuration(self.DURATION_MS)
        slide.setStartValue(QPoint(0, 0))
        slide.setEndValue(QPoint(-max(24, self.width() // 14), 0))
        slide.setEasingCurve(QEasingCurve.Type.OutCubic)

        self._transition_group = group
        self._transition_overlay = overlay
        group.finished.connect(self._finish_transition)
        group.start()

def animate_scrollbar(scrollbar, target: int, owner: QWidget, duration: int = 340) -> None:
    """Плавно прокручивает полосу, не создавая таймеров или потоков."""
    animation = getattr(owner, "_scroll_animation", None)
    if animation is not None:
        animation.stop()
        animation.deleteLater()

    target = max(scrollbar.minimum(), min(int(target), scrollbar.maximum()))
    if scrollbar.value() == target:
        owner._scroll_animation = None
        return

    animation = QPropertyAnimation(scrollbar, b"value", owner)
    animation.setDuration(duration)
    animation.setStartValue(scrollbar.value())
    animation.setEndValue(target)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    owner._scroll_animation = animation
    animation.finished.connect(
        lambda o=owner, a=animation: (setattr(o, "_scroll_animation", None), a.deleteLater())
    )
    animation.start()




class _SnapshotOverlay(QWidget):
    """Непрозрачный снимок старого интерфейса для короткого crossfade."""

    def __init__(self, snapshot: QPixmap, parent: QWidget):
        super().__init__(parent)
        self._snapshot = snapshot
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setGeometry(parent.rect())

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(self.rect(), self._snapshot)
        painter.end()


def animate_widget_snapshot(owner: QWidget, snapshot: QPixmap, duration: int = 380) -> None:
    """Растворяет снимок прежнего интерфейса поверх уже обновлённой темы."""
    previous = getattr(owner, "_theme_overlay", None)
    previous_animation = getattr(owner, "_theme_animation", None)
    if previous_animation is not None:
        previous_animation.stop()
        previous_animation.deleteLater()
    if previous is not None:
        previous.hide()
        previous.deleteLater()

    overlay = _SnapshotOverlay(snapshot, owner)
    effect = QGraphicsOpacityEffect(overlay)
    effect.setOpacity(1.0)
    overlay.setGraphicsEffect(effect)
    overlay.show()
    overlay.raise_()

    animation = QPropertyAnimation(effect, b"opacity", owner)
    animation.setDuration(duration)
    animation.setStartValue(1.0)
    animation.setEndValue(0.0)
    animation.setEasingCurve(QEasingCurve.Type.OutCubic)
    owner._theme_overlay = overlay
    owner._theme_animation = animation

    def cleanup():
        if getattr(owner, "_theme_overlay", None) is overlay:
            owner._theme_overlay = None
            owner._theme_animation = None
        overlay.deleteLater()
        animation.deleteLater()

    animation.finished.connect(cleanup)
    animation.start()
