# -*- coding: utf-8 -*-
"""可复用界面组件：绘制图标、波形播放器、录音、拖拽区、音频卡片、提示条。"""
from __future__ import annotations

import os
import math
import time
import queue
import threading
from pathlib import Path
from typing import Optional

import numpy as np
from PySide6.QtCore import Qt, QEvent, QObject, QPointF, QRectF, QSize, QThread, QTimer, Signal
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetrics, QIcon, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPalette, QPen, QPixmap)
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QLabel,
                               QListView, QPushButton, QSlider, QSizePolicy, QStyle,
                               QStyledItemDelegate, QVBoxLayout, QWidget)

from .theme import C, THEME_SIGNAL, EXPORT_STYLE, is_light
from .engine import Engine, log, probe_duration
from .i18n import t


# ------------------------------------------------------------------ 图标绘制
def _poly(points):
    path = QPainterPath()
    path.moveTo(QPointF(*points[0]))
    for p in points[1:]:
        path.lineTo(QPointF(*p))
    return path


def draw_glyph(p: QPainter, kind: str, rect: QRectF, color: QColor):
    """在 24x24 坐标系内绘制线性图标。"""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.translate(rect.x(), rect.y())
    s = rect.width() / 24.0
    p.scale(s, s)
    p.setPen(QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    p.setBrush(Qt.NoBrush)

    if kind == "play":
        tri = _poly([(7, 5), (19, 12), (7, 19)])
        p.setBrush(QBrush(color))
        p.drawPath(tri)
    elif kind == "pause":
        p.setBrush(QBrush(color))
        p.drawRoundedRect(QRectF(7, 5, 3.4, 14), 1.4, 1.4)
        p.drawRoundedRect(QRectF(13.6, 5, 3.4, 14), 1.4, 1.4)
    elif kind == "stop":
        p.setBrush(QBrush(color))
        p.drawRoundedRect(QRectF(7, 7, 10, 10), 2, 2)
    elif kind == "mic":
        p.drawRoundedRect(QRectF(9, 3, 6, 11), 3, 3)
        path = QPainterPath()
        path.moveTo(QPointF(5.8, 11.2))
        path.lineTo(QPointF(5.8, 11.6))
        path.arcTo(QRectF(5.8, 6.4, 12.4, 12.4), 180, 180)
        path.lineTo(QPointF(18.2, 11.2))
        p.drawPath(path)
        p.drawLine(QPointF(12, 18.8), QPointF(12, 21.2))
        p.drawLine(QPointF(8.6, 21.2), QPointF(15.4, 21.2))
    elif kind == "folder":
        path = QPainterPath()
        path.moveTo(QPointF(3.5, 7.5))
        path.lineTo(QPointF(9.0, 7.5))
        path.lineTo(QPointF(11.0, 9.8))
        path.lineTo(QPointF(20.5, 9.8))
        path.lineTo(QPointF(20.5, 18.5))
        path.lineTo(QPointF(3.5, 18.5))
        path.closeSubpath()
        p.drawPath(path)
        p.drawLine(QPointF(3.5, 7.5), QPointF(3.5, 5.6))
        p.drawLine(QPointF(3.5, 5.6), QPointF(9.0, 5.6))
    elif kind == "save":
        p.drawRoundedRect(QRectF(4.5, 4.5, 15, 15), 2.5, 2.5)
        p.drawLine(QPointF(8, 12.5), QPointF(12, 16.5))
        p.drawLine(QPointF(16, 12.5), QPointF(12, 16.5))
    elif kind == "download":
        p.drawLine(QPointF(12, 4.5), QPointF(12, 15.5))
        p.drawLine(QPointF(7.5, 11), QPointF(12, 15.5))
        p.drawLine(QPointF(16.5, 11), QPointF(12, 15.5))
        p.drawLine(QPointF(4.5, 20), QPointF(19.5, 20))
    elif kind == "trash":
        p.drawRoundedRect(QRectF(5.5, 7.5, 13, 12.5), 2.5, 2.5)
        p.drawLine(QPointF(3.8, 7.5), QPointF(20.2, 7.5))
        p.drawLine(QPointF(9.5, 4.6), QPointF(14.5, 4.6))
        p.drawLine(QPointF(9.8, 11), QPointF(9.8, 16.6))
        p.drawLine(QPointF(14.2, 11), QPointF(14.2, 16.6))
    elif kind == "refresh":
        path = QPainterPath()
        path.arcMoveTo(QRectF(4, 4, 16, 16), 40)
        path.arcTo(QRectF(4, 4, 16, 16), 40, 280)
        p.drawPath(path)
        p.setBrush(QBrush(color))
        p.drawPolygon(_poly([(16.6, 3.2), (19.6, 7.6), (14.9, 8.4)]))
    elif kind == "sparkle":
        p.setBrush(QBrush(color))
        p.setPen(Qt.NoPen)
        star = QPainterPath()
        cx, cy, r, r2 = 12, 11, 7.2, 2.4
        star.moveTo(cx, cy - r)
        star.quadTo(cx + r2 * 0.4, cy - r2 * 0.4, cx + r, cy)
        star.quadTo(cx + r2 * 0.4, cy + r2 * 0.4, cx, cy + r)
        star.quadTo(cx - r2 * 0.4, cy + r2 * 0.4, cx - r, cy)
        star.quadTo(cx - r2 * 0.4, cy - r2 * 0.4, cx, cy - r)
        p.drawPath(star)
        small = QPainterPath()
        small.moveTo(19.4, 15.4)
        small.quadTo(19.8, 17.4, 21.2, 18.2)
        small.quadTo(19.8, 19.0, 19.4, 21.0)
        small.quadTo(19.0, 19.0, 17.6, 18.2)
        small.quadTo(19.0, 17.4, 19.4, 15.4)
        p.drawPath(small)
    elif kind == "info":
        p.drawEllipse(QRectF(4.5, 4.5, 15, 15))
        p.setBrush(QBrush(color))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(10.9, 7.2, 2.2, 2.2))
        p.setPen(QPen(color, 1.8))
        p.drawLine(QPointF(12, 11.6), QPointF(12, 16.8))
    elif kind == "wave":
        p.setBrush(QBrush(color))
        p.setPen(Qt.NoPen)
        for x, h in ((5, 6), (9, 12), (13, 16), (17, 9)):
            p.drawRoundedRect(QRectF(x, 12 - h / 2, 2.4, h), 1.2, 1.2)
    elif kind == "lockwave":
        # 方案 A：挂锁 + 内部声波（锁住这个音色）
        path = QPainterPath()
        path.moveTo(8.2, 10.8)
        path.lineTo(8.2, 8.6)
        path.arcTo(QRectF(8.2, 4.8, 7.6, 7.6), 180, -180)
        path.lineTo(15.8, 10.8)
        p.drawPath(path)
        p.drawRoundedRect(QRectF(5.0, 10.6, 14.0, 9.0), 2.6, 2.6)
        p.setBrush(QBrush(color))
        p.setPen(Qt.NoPen)
        for x, h in ((8.9, 4.2), (12.0, 6.2), (15.1, 4.2)):
            p.drawRoundedRect(QRectF(x - 1.0, 15.1 - h, 2.0, h), 1.0, 1.0)
    elif kind == "sealwave":
        # 方案 B：印章 + 中央声波（封存成档）
        p.drawEllipse(QRectF(4.4, 3.8, 15.2, 15.2))
        p.setBrush(QBrush(color))
        p.setPen(Qt.NoPen)
        for x, h in ((9.4, 4.0), (12.0, 6.6), (14.6, 4.0)):
            p.drawRoundedRect(QRectF(x - 1.0, 11.4 - h / 2, 2.0, h), 1.0, 1.0)
        p.setPen(QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap))
        p.drawLine(QPointF(8.4, 21.0), QPointF(15.6, 21.0))
    elif kind == "voiceprint":
        # 方案 C：声纹（中心点 + 两侧弧）
        p.setBrush(QBrush(color))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QRectF(10.2, 10.2, 3.6, 3.6))
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(color, 1.8, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for r in (5.4, 8.8):
            box = QRectF(12 - r, 12 - r, 2 * r, 2 * r)
            p.drawArc(box, -56 * 16, 112 * 16)
            p.drawArc(box, 124 * 16, 112 * 16)
    elif kind == "pin":
        # 音色固化：大头钉（帽 / 颈 / 盘 / 针），整体斜置 25°，与参考图同款造型
        p.save()
        p.translate(12, 12)
        p.rotate(-25)
        p.translate(-12, -12)
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(color))
        p.drawRoundedRect(QRectF(6.5, 2.9, 11.0, 3.4), 1.7, 1.7)
        p.drawPath(_poly([(8.8, 5.9), (15.2, 5.9), (14.0, 12.2), (10.0, 12.2)]))
        p.drawEllipse(QRectF(6.8, 10.4, 10.4, 4.3))
        p.drawPath(_poly([(11.1, 13.4), (12.9, 13.4), (12.0, 21.8)]))
        p.restore()
    elif kind == "gear":
        p.drawEllipse(QRectF(8.5, 8.5, 7, 7))
        for i in range(8):
            a = i * math.pi / 4
            p.drawLine(QPointF(12 + 6.4 * math.cos(a), 12 + 6.4 * math.sin(a)),
                       QPointF(12 + 9.2 * math.cos(a), 12 + 9.2 * math.sin(a)))
    elif kind == "cube":
        p.drawPath(_poly([(12, 3.6), (19.4, 7.6), (19.4, 15.6), (12, 19.6),
                             (4.6, 15.6), (4.6, 7.6)]))
        p.drawLine(QPointF(12, 3.6), QPointF(12, 11.6))
        p.drawLine(QPointF(12, 11.6), QPointF(19.4, 7.6))
        p.drawLine(QPointF(12, 11.6), QPointF(4.6, 7.6))
    elif kind == "wand":
        p.drawLine(QPointF(4.6, 19.4), QPointF(13.4, 10.6))
        p.setBrush(QBrush(color))
        p.setPen(Qt.NoPen)
        p.drawPath(_poly([(17.4, 4.2), (18.4, 7.0), (21.2, 8.0), (18.4, 9.0),
                             (17.4, 11.8), (16.4, 9.0), (13.6, 8.0), (16.4, 7.0)]))
    elif kind == "checkCircle":
        p.drawEllipse(QRectF(3.6, 3.6, 16.8, 16.8))
        p.drawLine(QPointF(7.6, 12.2), QPointF(10.8, 15.4))
        p.drawLine(QPointF(10.8, 15.4), QPointF(16.6, 8.6))
    elif kind == "edit":
        p.drawLine(QPointF(4.4, 18.6), QPointF(6.0, 13.9))
        p.drawLine(QPointF(6.0, 13.9), QPointF(14.4, 5.5))
        p.drawLine(QPointF(14.4, 5.5), QPointF(18.5, 9.6))
        p.drawLine(QPointF(18.5, 9.6), QPointF(10.1, 18.0))
        p.drawLine(QPointF(10.1, 18.0), QPointF(4.4, 18.6))
    elif kind == "plus":
        p.drawLine(QPointF(12, 5.2), QPointF(12, 18.8))
        p.drawLine(QPointF(5.2, 12), QPointF(18.8, 12))
    elif kind == "search":
        p.drawEllipse(QRectF(5.2, 5.2, 11.2, 11.2))
        p.drawLine(QPointF(16.0, 16.0), QPointF(19.8, 19.8))
    elif kind == "sun":
        p.drawEllipse(QRectF(8.6, 8.6, 6.8, 6.8))
        for deg in range(0, 360, 45):
            a = math.radians(deg)
            p.drawLine(QPointF(12 + 7.4 * math.cos(a), 12 + 7.4 * math.sin(a)),
                       QPointF(12 + 9.6 * math.cos(a), 12 + 9.6 * math.sin(a)))
    elif kind == "moon":
        moon = QPainterPath()
        moon.addEllipse(QRectF(4.4, 4.0, 14.0, 14.0))
        cut = QPainterPath()
        cut.addEllipse(QRectF(8.8, 2.2, 13.2, 13.2))
        p.setBrush(QBrush(color))
        p.setPen(Qt.NoPen)
        p.drawPath(moon.subtracted(cut))
    elif kind == "caption":
        p.drawRoundedRect(QRectF(3.6, 6.2, 16.8, 11.6), 2.4, 2.4)
        p.drawLine(QPointF(6.6, 10.0), QPointF(15.2, 10.0))
        p.drawLine(QPointF(6.6, 13.4), QPointF(12.6, 13.4))
    elif kind == "queue":
        # 任务队列：三行「状态点 + 文本条」，18px 下仍能看出是列表
        for i, y in enumerate((6.8, 12.0, 17.2)):
            p.drawEllipse(QRectF(4.0, y - 1.2, 2.4, 2.4))
            p.drawLine(QPointF(8.8, y), QPointF(19.4 if i != 1 else 17.6, y))
    p.restore()


def glyph_icon(kind: str, color: str = "#E8EDF4", size: int = 18) -> QIcon:
    dpr = 2
    pm = QPixmap(size * dpr, size * dpr)
    pm.fill(Qt.transparent)
    painter = QPainter(pm)
    draw_glyph(painter, kind, QRectF(0, 0, size * dpr, size * dpr), QColor(color))
    painter.end()
    pm.setDevicePixelRatio(dpr)
    return QIcon(pm)


ASSETS_DIR = Path(__file__).resolve().parent / "assets"
_LOGO_CACHE: dict = {}
_LOGO_MASK = None


def _logo_mask() -> QImage:
    """白色图形 + alpha 的遮罩（assets/logo_mask.png），只加载一次。"""
    global _LOGO_MASK
    if _LOGO_MASK is None:
        src = ASSETS_DIR / "logo_mask.png"
        _LOGO_MASK = QImage(str(src)) if src.exists() else QImage()
    return _LOGO_MASK


def app_logo(size: int = 40) -> QPixmap:
    """品牌标志：形状取 logo_mask.png，颜色取当前主题的主渐变（与主按钮同色系）。"""
    dpr = 2
    key = (size, dpr, C["grad1"], C["grad2"])
    cached = _LOGO_CACHE.get(key)
    if cached is not None:
        return cached

    px = size * dpr
    pm = QPixmap(px, px)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    grad = QLinearGradient(0.0, 0.0, float(px), float(px))   # 左上 -> 右下
    grad.setColorAt(0.0, QColor(C["grad1"]))
    grad.setColorAt(1.0, QColor(C["grad2"]))
    p.setPen(Qt.NoPen)
    p.setBrush(QBrush(grad))
    p.drawRect(0, 0, px, px)

    mask = _logo_mask()
    if mask.isNull():
        # 兜底：遮罩缺失时用圆角方块，避免界面出现空白
        path = QPainterPath()
        path.addRoundedRect(QRectF(0, 0, px, px).adjusted(1, 1, -1, -1), px * 0.22, px * 0.22)
        p.fillPath(path, QBrush(QColor(C["grad2"])))
    else:
        p.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        p.drawImage(QRectF(0, 0, px, px), mask.scaled(px, px, Qt.KeepAspectRatio,
                                                      Qt.SmoothTransformation))
        p.setCompositionMode(QPainter.CompositionMode_SourceOver)
    p.end()

    pm.setDevicePixelRatio(dpr)
    _LOGO_CACHE[key] = pm
    return pm


_AVATAR_CACHE: dict = {}


def avatar_pixmap(path, size: int = 46) -> QPixmap:
    """把方形头像裁成圆形（2x 采样），供音色卡片使用。"""
    key = (str(path), int(size))
    cached = _AVATAR_CACHE.get(key)
    if cached is not None:
        return cached

    dpr = 2
    px = int(size) * dpr
    src = QPixmap(str(path)) if path else QPixmap()
    out = QPixmap(px, px)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.SmoothPixmapTransform, True)

    ring = QPainterPath()
    ring.addEllipse(0.0, 0.0, float(px), float(px))
    p.setClipPath(ring)

    if src.isNull():
        p.fillRect(0, 0, px, px, QBrush(QColor(C["panel2"])))
    else:
        scaled = src.scaled(px, px, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        p.drawPixmap((px - scaled.width()) // 2, (px - scaled.height()) // 2, scaled)
    p.end()

    out.setDevicePixelRatio(dpr)
    _AVATAR_CACHE[key] = out
    return out


class LogoLabel(QLabel):
    """品牌标志：固定尺寸，主题切换时自动按新配色重绘。"""

    def __init__(self, size: int = 42, parent=None):
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self.setStyleSheet("background: transparent;")
        self.setPixmap(app_logo(size))
        THEME_SIGNAL.changed.connect(self._refresh)

    def _refresh(self, *_args):
        self.setPixmap(app_logo(self._size))


# ------------------------------------------------------------------ 音频播放
class _AudioEngine:
    """独占 sounddevice 的后台线程。

    旧写法是「后台线程 sd.play + sd.wait，界面线程再 sd.stop」，两个线程同时操作
    PortAudio 的全局流，点播放/停止/切曲时容易在原生层崩掉。现在所有 PortAudio
    调用都只在这一个线程里发生，界面线程只负责投递命令。
    """

    def __init__(self, on_end):
        self._q: "queue.Queue" = queue.Queue()
        self._on_end = on_end
        self._thread = threading.Thread(target=self._loop, name="tts-audio", daemon=True)
        self._thread.start()

    def post(self, cmd):
        self._q.put(cmd)

    def _loop(self):
        try:
            import sounddevice as sd
        except Exception as e:
            log(f"音频后端不可用：{e}")
            sd = None

        pending = None
        while True:
            cmd = pending if pending is not None else self._q.get()
            pending = None
            if cmd is None:                       # 退出线程
                if sd is not None:
                    try:
                        sd.stop()
                    except Exception:
                        pass
                return
            if cmd[0] == "stop":
                if sd is not None:
                    try:
                        sd.stop()
                    except Exception:
                        pass
                continue

            _, token, data, sr = cmd
            if sd is None:
                self._on_end(token, 0.0)
                continue
            try:
                sd.stop()
                sd.play(data, sr, blocking=False)
            except Exception as e:
                log(f"播放异常：{e}")
                self._on_end(token, 0.0)
                continue

            dur = float(len(data)) / float(sr)
            t0 = time.perf_counter()
            completed = True
            while time.perf_counter() - t0 < dur + 0.02:
                try:
                    nxt = self._q.get_nowait()
                except queue.Empty:
                    time.sleep(0.02)
                    continue
                # 收到新命令：先把这个流停掉，再交回外层处理（不会跨线程动 PortAudio）
                try:
                    sd.stop()
                except Exception:
                    pass
                pending = nxt
                completed = False
                break
            if completed:
                try:
                    sd.stop()
                except Exception:
                    pass
                self._on_end(token, dur)


class Player(QObject):
    """全局单例播放器，保证同一时间只有一路音频在响。"""
    stateChanged = Signal(bool)
    positionChanged = Signal(float)
    finished = Signal()
    # 哪条音频被「点到」了（拖波形换位置也算）：暂停态再拖不会有 stateChanged，
    # 光靠 stateChanged 会让列表的高亮留在上一条，所以另外发一路。
    pathTouched = Signal(str)

    def __init__(self):
        super().__init__()
        self.path: Optional[str] = None
        self.data: Optional[np.ndarray] = None
        self.sr: int = 16000
        self.duration: float = 0.0
        self._pos = 0.0
        self._base = 0.0
        self._t0 = 0.0
        self._playing = False
        self._token = 0
        self._lock = threading.Lock()
        self._muted = False
        self._engine: Optional[_AudioEngine] = None

    def _audio(self) -> _AudioEngine:
        if self._engine is None:
            self._engine = _AudioEngine(self._on_natural_end)
        return self._engine

    def _on_natural_end(self, token: int, dur: float):
        with self._lock:
            if token != self._token:
                return
            self._playing = False
            self._pos = self.duration
        self.positionChanged.emit(self.duration)
        self.stateChanged.emit(False)
        self.finished.emit()

    # --- 状态 ---
    @property
    def playing(self) -> bool:
        return self._playing

    def position(self) -> float:
        if self._playing:
            self._pos = min(self.duration, self._base + (time.perf_counter() - self._t0))
        return self._pos

    def load(self, path: str):
        import soundfile as sf
        data, sr = sf.read(str(path), dtype="float32", always_2d=True)
        self.data = data.mean(axis=1)
        self.sr = int(sr)
        self.path = str(path)
        self.duration = len(self.data) / float(sr)
        self._pos = 0.0
        self.positionChanged.emit(0.0)

    def toggle(self, path: Optional[str] = None):
        if path and self.path != str(path):
            self.stop()
            try:
                self.load(path)
            except Exception as e:
                log(f"音频加载失败: {e}")
                return
        if self._playing:
            self.pause()
        else:
            self.play()

    def play(self, path: Optional[str] = None):
        if path and self.path != str(path):
            self.stop()
            try:
                self.load(path)
            except Exception:
                return
        if self.data is None:
            return
        if self._pos >= self.duration - 0.02:
            self._pos = 0.0
        self._start(self._pos)

    def _start(self, pos: float):
        pos = max(0.0, min(pos, self.duration))
        self._pos = pos
        self._base = pos
        self._t0 = time.perf_counter()
        self._token += 1
        token = self._token
        with self._lock:
            self._playing = True
        chunk = np.ascontiguousarray(self.data[int(pos * self.sr):], dtype=np.float32)
        self._audio().post(("play", token, chunk, self.sr))
        self.stateChanged.emit(True)
        if self.path:
            self.pathTouched.emit(str(self.path))

    def _stop_stream(self):
        """请音频线程停掉当前流（不在这里直接调用 sounddevice）。"""
        if self._engine is not None:
            self._engine.post(("stop",))

    def pause(self):
        if not self._playing:
            return
        self._pos = self.position()
        self._token += 1
        self._playing = False
        self._stop_stream()
        self.stateChanged.emit(False)

    def stop(self):
        self._pos = 0.0
        self._token += 1
        if self._playing:
            self._playing = False
            self._stop_stream()
            self.stateChanged.emit(False)
        self.positionChanged.emit(0.0)

    def shutdown(self):
        """退出前调用：停流并结束音频线程，避免进程退出时 PortAudio 还在跑。"""
        try:
            self._token += 1
            self._playing = False
            if self._engine is not None:
                self._engine.post(None)
        except Exception:
            pass

    def seek(self, sec: float):
        sec = max(0.0, min(sec, self.duration))
        if self._playing:
            self._start(sec)
        else:
            self._pos = sec
            self.positionChanged.emit(sec)
            if self.path:
                self.pathTouched.emit(str(self.path))


PLAYER = Player()


# ------------------------------------------------------------------ 录音
class Recorder(QObject):
    levelChanged = Signal(float)

    def __init__(self):
        super().__init__()
        self.available = self._probe()
        self._stream = None
        self._frames: list[np.ndarray] = []
        self._t0 = 0.0
        self._path: Optional[str] = None

    @staticmethod
    def _probe() -> bool:
        try:
            import sounddevice as sd
            sd.query_devices(kind="input")
            return True
        except Exception:
            return False

    @property
    def recording(self) -> bool:
        return self._stream is not None

    def elapsed(self) -> float:
        return (time.perf_counter() - self._t0) if self._stream is not None else 0.0

    def start(self) -> bool:
        if not self.available:
            return False
        import sounddevice as sd
        self._frames = []

        def cb(indata, frames, t, status):
            self._frames.append(indata.copy())

        try:
            self._stream = sd.InputStream(samplerate=16000, channels=1, dtype="float32",
                                          callback=cb, blocksize=1024)
            self._stream.start()
            self._t0 = time.perf_counter()
            return True
        except Exception as e:
            log(f"录音启动失败: {e}")
            self._stream = None
            return False

    def stop(self, out_dir: Path) -> Optional[str]:
        if self._stream is None:
            return None
        try:
            self._stream.stop()
            self._stream.close()
        except Exception:
            pass
        self._stream = None
        if not self._frames:
            return None
        import soundfile as sf
        audio = np.concatenate(self._frames).reshape(-1)
        audio = np.clip(audio, -1.0, 1.0)
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / f"mic_{time.strftime('%Y%m%d-%H%M%S')}.wav"
        sf.write(str(path), audio, 16000, subtype="PCM_16")
        self._path = str(path)
        return self._path


RECORDER = Recorder()


# ------------------------------------------------------------------ 波形
class PlayDot(QPushButton):
    """圆形播放/暂停钮（候选卡用）：淡底圆 + 主题色三角；播放中两竖、圆底转淡青。

    底色固定用中性 chip（卡片本身就是白底/主题底），不跟着「已采用」变白，
    否则白底卡上的圆钮会整圈看不见。
    """

    def __init__(self, size: int = 40, parent=None):
        super().__init__(parent)
        self._playing = False
        self.setObjectName("playDot")
        self.setFixedSize(size, size)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.NoFocus)
        THEME_SIGNAL.changed.connect(lambda _m: self.update())

    def set_playing(self, on: bool):
        on = bool(on)
        if on != self._playing:
            self._playing = on
            self.update()

    def enterEvent(self, e):
        super().enterEvent(e)
        self.update()

    def leaveEvent(self, e):
        super().leaveEvent(e)
        self.update()

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if self._playing:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["accent_dim"]))
        else:
            # 白底卡上 chip 底几乎看不见，用主题色的淡填充 + 半透明描边
            fill = QColor(C["accent"])
            fill.setAlpha(40 if self.underMouse() else 24)
            edge = QColor(C["accent"])
            edge.setAlpha(90 if self.underMouse() else 64)
            p.setPen(QPen(edge, 1))
            p.setBrush(fill)
        p.drawEllipse(r)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["accent"]))
        cx, cy = r.center().x(), r.center().y()
        if self._playing:
            bw, bh, gap = 3.4, 12.0, 4.6
            p.drawRoundedRect(QRectF(cx - gap / 2 - bw, cy - bh / 2, bw, bh), 1.3, 1.3)
            p.drawRoundedRect(QRectF(cx + gap / 2, cy - bh / 2, bw, bh), 1.3, 1.3)
        else:
            w, h = 11.0, 13.0
            p.drawPath(_poly([(cx - w / 2 + 1.2, cy - h / 2),
                              (cx - w / 2 + 1.2, cy + h / 2),
                              (cx + w / 2 + 1.2, cy)]))


class Waveform(QWidget):
    seeked = Signal(float)

    def __init__(self, height: int = 78, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(height)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setCursor(Qt.PointingHandCursor)
        self._peaks: Optional[np.ndarray] = None
        self._duration = 0.0
        self._pos = 0.0
        self._placeholder = t("尚未生成音频")
        self._accent_override: Optional[QColor] = None
        THEME_SIGNAL.changed.connect(lambda _m: self.update())

    def set_audio(self, path: Optional[str], sr: int = 0):
        if not path:
            self._peaks = None
            self._duration = 0.0
            self._pos = 0.0
            self.update()
            return
        try:
            import soundfile as sf
            data, sr = sf.read(str(path), dtype="float32", always_2d=True)
            data = data.mean(axis=1)
            self._duration = len(data) / float(sr)
            n = max(24, int(self.width() / 4)) if self.width() > 40 else 120
            if len(data) < n:
                self._peaks = np.abs(data) if len(data) else None
            else:
                step = max(1, len(data) // n)
                trimmed = data[: step * n].reshape(n, step)
                self._peaks = np.abs(trimmed).max(axis=1)
        except Exception as e:
            log(f"波形读取失败: {e}")
            self._peaks = None
            self._duration = 0.0
        self.update()

    def set_position(self, sec: float):
        self._pos = max(0.0, min(sec, self._duration))
        self.update()

    def set_placeholder(self, text: str):
        self._placeholder = text
        self.update()

    def set_accent(self, color: str):
        self._accent_override = QColor(color)
        self.update()

    def set_bare(self, on: bool = True):
        """裸绘：不画自带底板与描边，波形直接压在外层自备的底色上。"""
        self._bare = bool(on)
        self.update()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self._peaks is not None:
            self.update()

    def mousePressEvent(self, e):
        if self._peaks is not None and self._duration > 0:
            frac = max(0.0, min(1.0, e.position().x() / max(1, self.width())))
            self.seeked.emit(frac * self._duration)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        if not getattr(self, "_bare", False):
            path = QPainterPath()
            path.addRoundedRect(r, 10, 10)
            p.fillPath(path, QColor(C["wave_bg"]))
            p.setPen(QPen(QColor(C["line"]), 1))
            p.drawPath(path)

        if self._peaks is None or self._duration <= 0:
            p.setPen(QColor(C["sub2"]))
            f = p.font(); f.setPointSizeF(9.5); p.setFont(f)
            p.drawText(self.rect(), Qt.AlignCenter, self._placeholder)
            p.end()
            return

        accent = self._accent_override or QColor(C["accent"])
        n = len(self._peaks)
        gap = 2.0
        bar_w = max(2.0, (self.width() - 20 - gap * (n - 1)) / n)
        mid = self.height() / 2
        maxh = self.height() - 22
        played_x = 10 + (self._pos / self._duration) * (self.width() - 20) if self._duration else 0
        base = QColor(C["wave_base"])
        peak = float(self._peaks.max()) or 1.0
        for i in range(n):
            h = 3.0 + (float(self._peaks[i]) / peak) * maxh
            x = 10 + i * (bar_w + gap)
            color = accent if (x + bar_w / 2) <= played_x else base
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawRoundedRect(QRectF(x, mid - h / 2, bar_w, h), bar_w / 2, bar_w / 2)

        if 0 < self._pos < self._duration:
            x = 10 + (self._pos / self._duration) * (self.width() - 20)
            p.setPen(QPen(accent, 2))
            p.drawLine(QPointF(x, 6), QPointF(x, self.height() - 6))
        p.end()


class RangeBar(QWidget):
    """参考音频截取范围：双滑块 + 当前播放位置竖线。"""

    changed = Signal(float, float)
    scrubbed = Signal(float)
    released = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedHeight(24)
        self.setMinimumWidth(160)
        self.setCursor(Qt.PointingHandCursor)
        self.total = 0.0
        self.a = 0.0
        self.b = 0.0
        self.pos = 0.0
        self._drag = None

    def set_total(self, sec: float):
        self.total = max(0.0, float(sec or 0))
        self.a = 0.0
        self.b = self.total
        self.update()

    def set_range(self, a: float, b: float):
        self.a = max(0.0, min(float(a), self.total))
        self.b = max(self.a + 1.0, min(float(b), self.total))
        self.update()

    def set_pos(self, sec: float):
        self.pos = max(0.0, min(float(sec or 0), self.total))
        self.update()

    def _x(self, sec: float) -> float:
        w = max(1, self.width() - 14)
        return 7 + (sec / self.total * w if self.total else 0)

    def _sec(self, x: float) -> float:
        w = max(1, self.width() - 14)
        return max(0.0, min(self.total, (x - 7) / w * self.total))

    def mousePressEvent(self, e):
        if not self.total:
            return
        x = e.position().x()
        da = abs(x - self._x(self.a))
        db = abs(x - self._x(self.b))
        self._drag = "a" if da <= db else "b"
        self._move_to(x)

    def mouseMoveEvent(self, e):
        if self._drag:
            self._move_to(e.position().x())

    def mouseReleaseEvent(self, e):
        had = self._drag
        self._drag = None
        if had:
            self.released.emit()

    def _move_to(self, x: float):
        v = self._sec(x)
        if self._drag == "a":
            self.a = min(v, self.b - 1.0)
        elif self._drag == "b":
            self.b = max(v, self.a + 1.0)
        self.a = max(0.0, self.a)
        self.b = min(self.total, self.b)
        self.update()
        self.changed.emit(self.a, self.b)
        if self._drag:
            self.scrubbed.emit(self.a if self._drag == "a" else self.b)

    def paintEvent(self, ev):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        mid = self.height() / 2
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["panel2"]))
        p.drawRoundedRect(QRectF(7, mid - 3, self.width() - 14, 6), 3, 3)
        if self.total and self.b > self.a:
            p.setBrush(QColor(C["accent"]))
            x1, x2 = self._x(self.a), self._x(self.b)
            p.drawRoundedRect(QRectF(x1, mid - 3, max(2.0, x2 - x1), 6), 3, 3)
            p.drawEllipse(QPointF(x1, mid), 5.5, 5.5)
            p.drawEllipse(QPointF(x2, mid), 5.5, 5.5)
        if self.total:
            p.setPen(QPen(QColor(C["text"]), 1))
            p.drawLine(QPointF(self._x(self.pos), 2), QPointF(self._x(self.pos), self.height() - 2))
        p.end()


# ------------------------------------------------------------------ 通用
class DragGhost(QWidget):
    """拖动列表行时跟着鼠标的长条悬浮窗。

    不是整行原样截图（行是全宽的，贴在光标旁边会被挤在左边没法跟手），
    而是这条素材的紧凑长条：左侧主题青竖条 + 名称 + 一行灰色说明，
    多选整组搬时右上角带「×N」角标 —— 鼠标没松开就能看见正搬的是哪一条。
    """

    H = 56
    MAX_W = 430
    MIN_W = 240

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self._title = ""
        self._meta = ""
        self._badge = ""
        self.setFixedHeight(self.H)
        self.hide()

    # --- 内容
    @staticmethod
    def _row_texts(row: QWidget) -> tuple:
        texts = [lb.text().strip() for lb in row.findChildren(QLabel) if lb.text().strip()]
        title = texts[0] if texts else ""
        meta = texts[1] if len(texts) > 1 else ""
        return title, meta

    def set_from_row(self, row: QWidget, badge: str = ""):
        title, meta = self._row_texts(row)
        self.set_item(title, meta, badge)

    def set_item(self, title: str, meta: str = "", badge: str = ""):
        self._title, self._meta, self._badge = title or "", meta or "", badge
        f = QFont(self.font())
        f.setPixelSize(13)
        f.setBold(True)
        fm = QFontMetrics(f)
        width = max(fm.horizontalAdvance(self._title), 120) + 30
        if self._badge:
            width += 42
        self.setFixedSize(max(self.MIN_W, min(self.MAX_W, width)), self.H)
        self.update()

    def badge(self) -> str:
        return self._badge

    def title(self) -> str:
        return self._title

    # --- 绘制
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        # 阴影（几层渐隐圆角描边，深浅主题都压得住，不用 QGraphicsEffect）
        p.setBrush(Qt.NoBrush)
        for i in (4, 3, 2, 1):
            shade = QColor(0, 0, 0)
            shade.setAlphaF(0.05 if is_light() else 0.10)
            p.setPen(QPen(shade, 1.4))
            p.drawRoundedRect(QRectF(self.rect()).adjusted(0.5 - i * 0.8, 1.5 + i * 0.7,
                                                         -0.5 + i * 0.8, -0.5 + i * 0.7), 12, 12)

        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(r, 11, 11)
        # 悬浮窗底色要比列表行亮一档（深色 #1A212A / 浅色纯白），才看得出是「飘起来的」
        p.setOpacity(0.97)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(C["card"] if is_light() else C["panel2"]))
        p.drawPath(path)
        # 左侧主题青竖条
        p.save()
        p.setClipPath(path)
        p.setBrush(QColor(C["accent"]))
        p.drawRect(QRectF(0, 0, 3.5, self.height()))
        p.restore()
        p.setOpacity(1.0)
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor(C["accent"]), 1))
        p.drawPath(path)

        right_pad = 74 if self._badge else 16
        ft = QFont(self.font())
        ft.setPixelSize(13)
        ft.setBold(True)
        p.setFont(ft)
        p.setPen(QColor(C["text"]))
        title_rect = QRectF(14, 8, self.width() - right_pad - 6, 20)
        elided = p.fontMetrics().elidedText(self._title, Qt.ElideRight, int(title_rect.width()))
        p.drawText(title_rect, Qt.AlignLeft | Qt.AlignVCenter, elided)

        if self._meta:
            f2 = QFont(self.font())
            f2.setPixelSize(11)
            p.setFont(f2)
            p.setPen(QColor(C["sub2"]))
            meta_rect = QRectF(14, 30, self.width() - right_pad - 6, 18)
            p.drawText(meta_rect, Qt.AlignLeft | Qt.AlignVCenter,
                       p.fontMetrics().elidedText(self._meta, Qt.ElideRight, int(meta_rect.width())))

        if self._badge:
            f3 = QFont(self.font())
            f3.setPixelSize(12)
            f3.setBold(True)
            p.setFont(f3)
            tw = p.fontMetrics().horizontalAdvance(self._badge) + 16
            br = QRectF(self.width() - tw - 10, (self.height() - 22) / 2, tw, 22)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(C["accent"]))
            p.drawRoundedRect(br, 11, 11)
            p.setPen(QColor("#FFFFFF"))
            p.drawText(br, Qt.AlignCenter, self._badge)


class RowWave(QWidget):
    """列表行里的迷你波形：一排中性灰竖条，一眼看出这段音频的起伏。

    - 深色主题用 #33404F（wave_base）、浅色用 #C4CEDC，只有「正在播到的那一段」
      才上主题青，所以整页几十行也不会花。
    - 点一下波形 = 从那个位置开始试听（seeked 发 0..1 的比例，页面去调 PLAYER）。
    - 峰值由 wavecache 后台算好再塞进来；还没算好时画一排很淡的短刻度占位，
      不会假装成「空白音频」。
    """

    seeked = Signal(float)

    H = 30

    def __init__(self, parent=None, height: int = None):
        super().__init__(parent)
        self._peaks: Optional[list] = None
        self._ratio = 0.0
        self._active = False
        self.setFixedHeight(int(height or self.H))
        self.setMinimumWidth(110)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip(t("点一下从这里开始试听"))

    # --- 数据
    def set_peaks(self, peaks):
        self._peaks = list(peaks) if peaks else None
        self.update()

    def peaks(self) -> Optional[list]:
        return self._peaks

    def has_data(self) -> bool:
        return bool(self._peaks)

    def set_progress(self, ratio: float, active: bool = True):
        ratio = 0.0 if not active else max(0.0, min(1.0, float(ratio or 0.0)))
        if abs(ratio - self._ratio) < 1e-4 and active == self._active:
            return
        self._ratio = ratio
        self._active = bool(active)
        self.update()

    def progress(self) -> float:
        return self._ratio if self._active else 0.0

    # --- 交互
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.seeked.emit(max(0.0, min(1.0, e.position().x() / max(1, self.width()))))
            e.accept()
            return
        super().mouseReleaseEvent(e)

    # --- 绘制
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        w, h = self.width(), self.height()
        mid = h / 2.0
        base = QColor(C.get("rowwave") or C["wave_base"])
        accent = QColor(C["accent"])

        if not self._peaks:
            # 占位：一排很淡的短刻度（不是一条平线，免得被当成静音）
            ghost = QColor(base)
            ghost.setAlphaF(0.35)
            p.setPen(Qt.NoPen)
            p.setBrush(ghost)
            x = 1.0
            while x < w - 1:
                p.drawRoundedRect(QRectF(x, mid - 1.5, 2.0, 3.0), 1.0, 1.0)
                x += 6.0
            p.end()
            return

        peaks = list(self._peaks)
        # 拉宽之后若每根竖条间距过大，波形会显得像虚线；按最长 8px 的间距抽稀
        # （窗口内取最大值，起伏不会被抹平），窄行保持原样。
        pitch = 8.0
        if w / float(len(peaks)) > pitch:
            n2 = max(1, int(w // pitch))
            k = len(peaks) / float(n2)
            thin = []
            for i in range(n2):
                a = int(i * k)
                b = max(a + 1, int((i + 1) * k))
                seg = peaks[a:b] or peaks[a:a + 1]
                thin.append(max(seg))
            peaks = thin

        n = len(peaks)
        step = w / float(n)
        bar_w = max(1.3, step * 0.62)
        maxh = h - 4.0
        played_x = self._ratio * w
        p.setPen(Qt.NoPen)
        for i, v in enumerate(peaks):
            bar_h = 2.0 + (max(0, min(100, int(v))) / 100.0) * maxh
            x = i * step + (step - bar_w) / 2.0
            if self._active and (x + bar_w) <= played_x:
                p.setBrush(accent)
            else:
                p.setBrush(base)
            p.drawRoundedRect(QRectF(x, mid - bar_h / 2.0, bar_w, bar_h),
                              bar_w / 2.0, bar_w / 2.0)

        if self._active and 0.0 < self._ratio < 1.0:
            p.setPen(QPen(accent, 1.4))
            p.drawLine(QPointF(played_x, 3.0), QPointF(played_x, h - 3.0))
        p.end()


class ElideLabel(QLabel):
    """可收缩的省略号标签：宽度不够时按指定位置打省略号，不会把整行撑宽。"""

    def __init__(self, text: str = "", mode=Qt.ElideRight, parent=None):
        super().__init__(text, parent)
        self._full = text
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)

    def setText(self, text: str):                    # noqa: N802 (Qt 命名)
        self._full = text or ""
        self._apply()

    def fullText(self) -> str:
        return self._full

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply()

    def _apply(self):
        w = max(0, self.width() - 2)
        fm = self.fontMetrics()
        QLabel.setText(self, fm.elidedText(self._full, self._mode, w) if w > 0 else self._full)


def play_at(path: str, frac: float = 0.0):
    """点波形 = 从这一位置开始试听（全局只有一个 PLAYER，换文件先停旧的）。"""
    try:
        if PLAYER.path != str(path):
            PLAYER.stop()
            PLAYER.play(str(path))
        dur = PLAYER.duration
        if dur > 0:
            PLAYER.seek(max(0.0, min(1.0, float(frac or 0.0))) * dur)
    except Exception as e:
        log(f"波形试听失败: {e}")


class Card(QFrame):
    def __init__(self, parent=None, margins=(18, 16, 18, 16), spacing=12):
        super().__init__(parent)
        self.setObjectName("card")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(*margins)
        self.box.setSpacing(spacing)


class Panel(QFrame):
    def __init__(self, parent=None, margins=(14, 12, 14, 12), spacing=10):
        super().__init__(parent)
        self.setObjectName("panel")
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(*margins)
        self.box.setSpacing(spacing)


def label(text: str, kind: str = "label", parent=None) -> QLabel:
    lb = QLabel(text, parent)
    lb.setObjectName(kind)
    return lb


def icon_button(kind: str, color: str = C["text"], size: int = 18, tip: str = "") -> QPushButton:
    b = QPushButton()
    b.setObjectName("iconBtn")
    b.setIcon(glyph_icon(kind, color, size))
    b.setIconSize(QSize(size, size))
    b.setFixedSize(38, 38)
    b.setCursor(Qt.PointingHandCursor)
    if tip:
        b.setToolTip(tip)
    return b


class Chip(QPushButton):
    def __init__(self, text: str, parent=None):
        super().__init__(text, parent)
        self.setObjectName("chip")
        self.setCursor(Qt.PointingHandCursor)


class ComboDelegate(QStyledItemDelegate):
    """下拉菜单项自绘：统一行高、左右留白、圆角选中块，去掉系统默认的方框描边。"""

    ROW_H = 34

    def sizeHint(self, option, index):
        return QSize(super().sizeHint(option, index).width(), self.ROW_H)

    def paint(self, painter, option, index):
        text = str(index.data(Qt.DisplayRole) or "")
        rect = option.rect.adjusted(6, 2, -6, -2)
        selected = bool(option.state & QStyle.State_Selected)
        hover = bool(option.state & QStyle.State_MouseOver)
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        if selected or hover:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(C["select_bg"] if selected else C["chip_hover"]))
            painter.drawRoundedRect(QRectF(rect), 6, 6)
        color = C["text"] if (selected or hover) else C["sub"]
        painter.setPen(QColor(color))
        painter.setFont(QFont(option.font))
        inner = rect.adjusted(12, 0, -8, 0)
        elided = painter.fontMetrics().elidedText(text, Qt.ElideRight, inner.width())
        painter.drawText(inner, Qt.AlignLeft | Qt.AlignVCenter, elided)
        painter.restore()


class Combo(QComboBox):
    """统一下拉框：弹层走自绘列表，避免白色外框、贴边文字与选中方框。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        view = QListView(self)
        view.setObjectName("comboList")
        view.setFrameShape(QFrame.NoFrame)
        view.setUniformItemSizes(True)
        view.setSpacing(0)
        view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        view.setItemDelegate(ComboDelegate(view))
        self.setView(view)
        self.setMaxVisibleItems(9)
        self.setCursor(Qt.PointingHandCursor)

    def showPopup(self):
        super().showPopup()
        host = self.view().window()
        if host is not self:
            host.setFrameShape(QFrame.NoFrame)
            host.setAutoFillBackground(False)


class Segmented(QFrame):
    """横向分段切换（设置页的标签栏）。"""

    changed = Signal(int)

    def __init__(self, items, parent=None):
        super().__init__(parent)
        self.setObjectName("segbar")
        h = QHBoxLayout(self)
        h.setContentsMargins(4, 4, 4, 4)
        h.setSpacing(4)
        self.buttons = []
        for i, text in enumerate(items):
            b = QPushButton(text)
            b.setObjectName("seg")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setChecked(i == 0)
            b.clicked.connect(lambda _c=False, idx=i: self.select(idx))
            h.addWidget(b)
            self.buttons.append(b)

    def select(self, idx: int, emit: bool = True):
        for i, b in enumerate(self.buttons):
            b.setChecked(i == idx)
        if emit:
            self.changed.emit(idx)

    def current(self) -> int:
        for i, b in enumerate(self.buttons):
            if b.isChecked():
                return i
        return 0


class Toast(QFrame):
    """窗口内的轻提示。"""
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("toast")
        self._apply_style()
        THEME_SIGNAL.changed.connect(lambda _m: self._apply_style())
        self.lay = QHBoxLayout(self)
        self.lay.setContentsMargins(14, 9, 14, 9)
        self.lb = QLabel("")
        self.lay.addWidget(self.lb)
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.hide)
        self.hide()

    def _apply_style(self):
        self.setStyleSheet(f"""
            QFrame#toast {{
                background: {C['card']}; border: 1px solid {C['line2']};
                border-radius: 10px;
            }}
            QLabel {{ color: {C['text']}; font-size: 12.5px; background: transparent; }}
        """)

    def show_text(self, text: str, ms: int = 2600):
        p = self.parentWidget()
        if p is None:
            return
        self.lb.setText(text)
        self.adjustSize()
        x = int((p.width() - self.width()) / 2)
        y = int(p.height() - self.height() - 56)
        self.move(x, y)
        self.show()
        self.raise_()
        self._timer.start(ms)


# ------------------------------------------------------------------ 音频卡片
class AudioCard(Card):
    """生成结果播放卡片：波形 + 播放控制 + 保存/导出。"""

    def __init__(self, parent=None):
        super().__init__(parent, margins=(16, 14, 16, 14), spacing=10)
        self.path: Optional[str] = None
        self.toast: Optional[Toast] = None

        top = QHBoxLayout()
        top.setSpacing(10)
        self.lb_title = label(t("生成结果"), "cardTitle")
        self.lb_meta = label(t("生成后自动保存到作品库"), "tiny")
        top.addWidget(self.lb_title)
        top.addWidget(self.lb_meta)
        top.addStretch(1)
        self.box.addLayout(top)

        self.wave = Waveform(82)
        self.wave.seeked.connect(self._seek)
        self.box.addWidget(self.wave)

        row = QHBoxLayout()
        row.setSpacing(10)
        self.btn_play = icon_button("play", C["accent"], 15, t("播放 / 暂停"))
        self.btn_play.clicked.connect(self._toggle)
        self.btn_play.setEnabled(False)
        row.addWidget(self.btn_play)

        self.lb_time = label("00:00 / 00:00", "tiny")
        row.addWidget(self.lb_time)
        row.addStretch(1)

        self.btn_save = QPushButton(t("另存为"))
        self.btn_save.setObjectName("gradFill" if EXPORT_STYLE == "solid" else "gradTint")
        self.btn_save.setCursor(Qt.PointingHandCursor)
        self.btn_save.clicked.connect(self._save_as)

        self.btn_mp3 = QPushButton(t("导出"))
        self.btn_mp3.setObjectName("gradFill")
        self.btn_mp3.setCursor(Qt.PointingHandCursor)
        self.btn_mp3.clicked.connect(self._export_mp3)

        for b in (self.btn_save, self.btn_mp3):
            b.setEnabled(False)
            row.addWidget(b)
        self.box.addLayout(row)

        PLAYER.stateChanged.connect(self._on_state)
        PLAYER.positionChanged.connect(self._on_pos)
        THEME_SIGNAL.changed.connect(lambda _m: self.restyle())
        self._tick = QTimer(self)
        self._tick.setInterval(60)
        self._tick.timeout.connect(self._refresh_time)
        self._tick.start()

    def restyle(self):
        self._sync_icon()
        self.wave.update()

    def set_toast(self, toast: Toast):
        self.toast = toast

    # --- 数据 ---
    def set_result(self, path: str, meta: str = ""):
        self.path = str(path)
        self.lb_meta.setText(meta)
        self.wave.set_audio(self.path)
        self._refresh_time()
        for b in (self.btn_play, self.btn_save, self.btn_mp3):
            b.setEnabled(True)
        self._sync_icon()

    def clear(self):
        self.path = None
        self.wave.set_audio(None)
        self.wave.set_placeholder(t("尚未生成音频"))
        self.lb_meta.setText(t("生成后自动保存到作品库"))
        self.lb_time.setText("00:00 / 00:00")
        for b in (self.btn_play, self.btn_save, self.btn_mp3):
            b.setEnabled(False)
        self.btn_play.setIcon(glyph_icon("play", C["accent"], 15))

    # --- 交互 ---
    def _toggle(self):
        if not self.path:
            return
        PLAYER.toggle(self.path)
        self._sync_icon()

    def _seek(self, sec: float):
        if self.path:
            PLAYER.seek(sec)
            self.wave.set_position(sec)
            self._refresh_time()

    def _on_state(self, playing: bool):
        self._sync_icon()
        if not playing and PLAYER.path == self.path and PLAYER.position() >= PLAYER.duration - 0.05:
            self.wave.set_position(0.0)

    def _sync_icon(self):
        if PLAYER.playing and PLAYER.path == self.path:
            self.btn_play.setIcon(glyph_icon("pause", C["accent"], 15))
        else:
            self.btn_play.setIcon(glyph_icon("play", C["accent"], 15))

    def _on_pos(self, pos: float):
        if PLAYER.path == self.path:
            self.wave.set_position(pos)

    def _refresh_time(self):
        if not self.path:
            return
        cur = PLAYER.position() if PLAYER.path == self.path else 0.0
        dur = PLAYER.duration if PLAYER.path == self.path else probe_duration(self.path)
        self.lb_time.setText(f"{fmt_time(cur)} / {fmt_time(dur)}")

    def _save_as(self):
        if not self.path:
            return
        default = str(Path(self.path).with_name(Path(self.path).stem + "_副本.wav"))
        out, _ = QFileDialog.getSaveFileName(self, "另存为 WAV", default, "WAV 音频 (*.wav)")
        if not out:
            return
        try:
            import shutil
            shutil.copyfile(self.path, out)
            self._notify(f"已另存为 {Path(out).name}")
        except Exception as e:
            self._notify(f"保存失败：{e}")

    def _export_mp3(self):
        """导出面板：WAV 24/16、FLAC 24、MP3 320/256/192，可选响度与采样率。"""
        if not self.path:
            return
        try:
            from .engine import Config
            from .queue_ui import ExportDialog

            dlg = ExportDialog(self.path, Config(), parent=self)
            if dlg.exec() == QDialog.Accepted and dlg.out_path:
                self._notify(f"已导出 {Path(dlg.out_path).name}")
        except Exception as e:
            self._notify(f"导出失败：{e}")

    def _notify(self, text: str):
        if self.toast:
            self.toast.show_text(text)
        else:
            log(text)


def fmt_time(sec: float) -> str:
    sec = max(0.0, float(sec or 0))
    return f"{int(sec // 60):02d}:{int(sec % 60):02d}"

