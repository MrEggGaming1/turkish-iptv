"""Start-up screen: the same picture as the Pi's boot screen (logo, progress bar, a few words of status), so the
hand-over from boot to app is seamless instead of a stretch of black.

It is used twice: first as a window of its own while the main window is still being built (show_early), then as an
overlay inside the main window until the first channel plays (MainWindow.splash)."""
import math
import time
from pathlib import Path

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QLinearGradient, QPainter, QPixmap, QRadialGradient
from PySide6.QtWidgets import QWidget

import splashmath

LOGO = Path(__file__).resolve().parent / "pi" / "plymouth" / "xtream-tv" / "logo.png"


class SplashView(QWidget):
    finished = Signal()

    def __init__(self, parent=None, note="Starting up..."):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)  # never takes clicks or key presses
        self.setFocusPolicy(Qt.NoFocus)
        self._logo = QPixmap(str(LOGO)) if LOGO.is_file() else QPixmap()
        self._cache_key, self._cache = None, None
        self._lay_key, self._lay = None, None
        self._note = note
        self._alpha = 1.0
        self._fading = False
        self._broken = False
        self._frame = 0
        self.progress = splashmath.Progress()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(40)

    # ---- what the rest of the app uses
    def note(self, text, at_least=None):
        """Change the words under the bar, and move the bar forward to at least `at_least` (0-1)."""
        if at_least is not None:
            self.progress.at_least(at_least)
        if text and text != self._note:
            self._note = text
            self._update_strip()

    def state(self):
        return {**self.progress.state(), "note": self._note}

    def restore(self, state):
        self.progress.restore(state)
        if state.get("note"):
            self._note = state["note"]
        self.update()

    def finish(self, fade=True):
        """Remove the start-up screen (a short fade over the video, or straight away for the early window)."""
        if self._fading:
            return
        self._fading = True
        if not self._timer.isActive():  # already gone (or never started): just tidy up
            self.hide()
            self.deleteLater()
            self.finished.emit()
            return
        if not fade or self.parent() is None:
            self._timer.stop()
            self.hide()
            self.close()
            self.finished.emit()
            return
        self.update()

    # ---- drawing
    def _layout(self):
        key = (self.width(), self.height(), self._logo.width(), self._logo.height())
        if key != self._lay_key:
            self._lay_key = key
            self._lay = splashmath.layout(self.width(), self.height(), self._logo.width() or 1100, self._logo.height() or 1001)
        return self._lay

    def _strip(self):
        """The part of the screen that animates (bar + words): only this is redrawn each tick, not the big logo."""
        lay = self._layout()
        bx, by, bw, bh = lay["bar"]
        top = by - bh * 3
        return QRect(0, max(0, top), self.width(), int(lay["text_y"] + lay["font_px"] * 2 - top))

    def _update_strip(self):
        if not self._fading:
            self.update(self._strip())

    def _tick(self):
        self._frame += 1
        if self._fading:  # fade out over ~0.3 s
            self._alpha -= 0.14
            if self._alpha <= 0:
                self._timer.stop()
                self.hide()
                self.finished.emit()
                self.deleteLater()
            else:
                self.update()
            return
        self.progress.tick()
        self._update_strip()

    def _scaled_logo(self, w, h):
        if self._cache_key != (w, h):
            self._cache_key = (w, h)
            self._cache = self._logo.scaled(w, h, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        return self._cache

    def paintEvent(self, e):
        p = QPainter(self)
        try:
            self._paint(p, e)
        except Exception as ex:  # noqa - a drawing problem must never leave a stuck full-screen overlay
            print(f"[xtreamtv] start-up screen drawing failed: {ex}", flush=True)
            self._broken = True
        finally:
            p.end()
        if self._broken:
            QTimer.singleShot(0, self._give_up)

    def _give_up(self):
        self._timer.stop()
        self.hide()
        self.finished.emit()  # MainWindow then carries on without it

    def _paint(self, p, e):
        p.setOpacity(max(0.0, self._alpha))
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        rect = e.rect()
        p.fillRect(rect, QColor(*splashmath.BG))
        lay = self._layout()
        lx, ly, lw, lh = lay["logo"]
        if not self._logo.isNull():
            if rect.intersects(QRect(lx, ly, lw, lh)):
                p.drawPixmap(lx, ly, self._scaled_logo(lw, lh))
        elif rect.intersects(QRect(0, ly, self.width(), lh)):  # logo file missing: just the name, so it is never blank
            font = QFont(self.font())
            font.setPixelSize(max(24, lh // 8))
            font.setBold(True)
            p.setFont(font)
            p.setPen(QColor(255, 255, 255))
            p.drawText(QRectF(0, ly, self.width(), lh), Qt.AlignCenter, "Xtream TV")
        bx, by, bw, bh = lay["bar"]
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, splashmath.TRACK_ALPHA))
        p.drawRoundedRect(QRectF(bx, by, bw, bh), bh / 2, bh / 2)
        fw = max(float(bh), bw * self.progress.shown)
        grad = QLinearGradient(0, by, 0, by + bh)
        grad.setColorAt(0, QColor(*splashmath.BAR_TOP))
        grad.setColorAt(1, QColor(*splashmath.BAR_BOTTOM))
        p.setBrush(QBrush(grad))
        p.drawRoundedRect(QRectF(bx, by, fw, bh), bh / 2, bh / 2)
        # soft pulsing glow on the head of the bar
        pulse = 0.55 + 0.35 * (1 + math.sin(self._frame / 6.0)) / 2
        r = bh * 2.2
        glow = QRadialGradient(QPointF(bx + fw, by + bh / 2), r)
        glow.setColorAt(0, QColor(255, 120, 150, int(255 * pulse)))
        glow.setColorAt(1, QColor(255, 120, 150, 0))
        p.setBrush(QBrush(glow))
        p.drawEllipse(QPointF(bx + fw, by + bh / 2), r, r)
        font = QFont(self.font())
        font.setPixelSize(lay["font_px"])
        p.setFont(font)
        p.setPen(QColor(*splashmath.TEXT))
        p.drawText(QRectF(0, lay["text_y"], self.width(), lay["font_px"] * 1.8), Qt.AlignHCenter | Qt.AlignTop, self._note)


def show_early(app, fullscreen):
    """Put the start-up screen on screen as early as possible, before the (slow) main window is built.
    Returns the window, or None if anything went wrong: the app must start regardless."""
    try:
        w = SplashView(None)
        w.setWindowTitle("Xtream TV")
        w.setWindowFlags(Qt.FramelessWindowHint)
        if fullscreen:
            w.showFullScreen()
        else:
            w.resize(1280, 720)
            w.show()
        for _ in range(10):  # let the window system actually map and paint it
            app.processEvents()
            time.sleep(0.02)
        return w
    except Exception as e:  # noqa
        print(f"[xtreamtv] start-up screen unavailable: {e}", flush=True)
        return None
