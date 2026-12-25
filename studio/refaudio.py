# -*- coding: utf-8 -*-
"""参考音频编辑区：波形、试听、起止截取、音频/视频导入。

交互参照拾音成字的源文件预览：导入后先解码成 16k 单声道 WAV，
波形和范围截取基于这段缓存音频；视频额外显示画面，拖动范围手柄时
会按对应时间抽帧，播放时直接显示视频画面。
"""
from __future__ import annotations

import hashlib
import re
import threading
from pathlib import Path
from typing import Optional

import numpy as np
from PySide6.QtCore import QEvent, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QSlider, QStackedWidget, QStyle,
                               QVBoxLayout, QWidget)

from .engine import log, probe_duration
from .theme import C, THEME_SIGNAL
from .widgets import (PLAYER, RECORDER, Card, RangeBar, Waveform, fmt_time,
                      glyph_icon, icon_button, label)
from .i18n import t

AUDIO_EXTS = {".wav", ".mp3", ".flac", ".m4a", ".ogg", ".aac", ".wma", ".opus"}
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".flv", ".m4v", ".ts", ".wmv"}
AUDIO_FILTER = "音视频文件 (*.wav *.mp3 *.flac *.m4a *.ogg *.aac *.wma *.opus *.mp4 *.mkv *.mov *.avi *.webm *.flv *.m4v *.ts *.wmv);;所有文件 (*)"
CACHE_DIR = Path(__file__).resolve().parent / "cache" / "ref"


def clock_text(sec: float) -> str:
    sec = max(0.0, float(sec or 0))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def clock_exact(sec: float) -> str:
    """范围输入框用：整秒显示 00:03，带小数显示 00:04.7。"""
    sec = max(0.0, float(sec or 0))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    if abs(s - round(s)) < 0.05:
        if h:
            return f"{h}:{m:02d}:{int(round(s)):02d}"
        return f"{m:02d}:{int(round(s)):02d}"
    if h:
        return f"{h}:{m:02d}:{s:04.1f}"
    return f"{m:02d}:{s:04.1f}"


def parse_clock(text: str) -> Optional[float]:
    """支持 12:34 / 1:02:03 / 12:34.5 三种写法。"""
    raw = (text or "").strip().replace("：", ":")
    if not raw:
        return None
    parts = raw.split(":")
    if len(parts) not in (2, 3):
        return None
    try:
        nums = [float(x) for x in parts]
    except ValueError:
        return None
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    return nums[0] * 3600 + nums[1] * 60 + nums[2]


def decode_audio_to_wav(src: str, out_dir: Path, should_stop=None) -> tuple[str, float]:
    """用 PyAV 把任意音/视频文件解码成 16k 单声道 WAV。"""
    import av
    import soundfile as sf

    src_path = Path(src)
    stat = src_path.stat()
    key = hashlib.md5(
        f"{src_path.resolve()}|{stat.st_size}|{int(stat.st_mtime)}".encode()
    ).hexdigest()[:12]
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"decoded_{key}.wav"
    if out.exists() and out.stat().st_size > 0:
        return str(out), probe_duration(str(out))

    def stopped():
        return bool(should_stop and should_stop())

    chunks: list[np.ndarray] = []
    with av.open(str(src_path)) as container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValueError("这个文件里没有音轨")
        resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
        for frame in container.decode(stream):
            if stopped():
                raise RuntimeError("已取消")
            for item in resampler.resample(frame):
                arr = np.asarray(item.to_ndarray(), dtype=np.float32).reshape(-1)
                if arr.size:
                    chunks.append(arr)
        if stopped():
            raise RuntimeError("已取消")
        try:
            for item in resampler.resample(None):
                arr = np.asarray(item.to_ndarray(), dtype=np.float32).reshape(-1)
                if arr.size:
                    chunks.append(arr)
        except Exception:
            pass

    if not chunks:
        raise ValueError("这个文件解码不出声音")

    data = np.concatenate(chunks)
    data = np.clip(data, -1.0, 1.0)
    sf.write(str(out), data, 16000, subtype="PCM_16")
    return str(out), len(data) / 16000.0


def grab_video_frame(src: str, sec: float = 0.0):
    """抽一帧视频画面，返回 (rgb 字节, 宽, 高)；失败返回 None。"""
    try:
        import av

        with av.open(str(src)) as container:
            stream = next((s for s in container.streams if s.type == "video"), None)
            if stream is None:
                return None
            stream.thread_type = "AUTO"
            try:
                tb = float(stream.time_base or 0) or 1.0 / 1000.0
                container.seek(int(max(0.0, sec) / tb), stream=stream,
                               any_frame=False, backward=True)
            except Exception:
                pass
            for frame in container.decode(stream):
                img = frame.to_ndarray(format="rgb24")
                h, w = img.shape[:2]
                return img.tobytes(), w, h
    except Exception as e:
        log(f"视频抽帧失败: {e}")
        return None


class VideoFrameWorker(QThread):
    """拖动范围/进度时合并抽帧请求，只渲染最后一帧。"""
    ready = Signal(object)  # (bytes, w, h) 或 None

    def __init__(self, src: str, parent=None):
        super().__init__(parent)
        self.src = str(src)
        self._cond = threading.Condition()
        self._req: Optional[float] = None
        self._halt = False

    def request(self, sec: float):
        with self._cond:
            self._req = max(0.0, float(sec))
            self._cond.notify()

    def halt(self):
        with self._cond:
            self._halt = True
            self._req = None
            self._cond.notify()

    def run(self):
        while True:
            with self._cond:
                while self._req is None and not self._halt:
                    self._cond.wait(0.3)
                if self._halt:
                    return
                sec = self._req
                self._req = None
            self.ready.emit(grab_video_frame(self.src, sec))


class RefDecodeWorker(QThread):
    ready = Signal(str, str, float)   # 原文件, 缓存 wav, 时长
    failed = Signal(str, str)

    def __init__(self, src: str, parent=None):
        super().__init__(parent)
        self.src = str(src)
        self._halt = False

    def halt(self):
        self._halt = True

    def run(self):
        try:
            src = Path(self.src)
            if src.suffix.lower() == ".wav":
                wav = str(src)
                dur = probe_duration(wav)
            else:
                wav, dur = decode_audio_to_wav(
                    str(src), CACHE_DIR, should_stop=lambda: self._halt)
            if self._halt:
                return
            self.ready.emit(self.src, str(wav), float(dur or 0.0))
        except Exception as e:
            if self._halt:
                return
            log(f"参考音视频解码失败: {e}")
            self.failed.emit(self.src, str(e))


class RefAudioBox(Card):
    """参考音频：波形 / 播放 / 起止截取 / 音频与视频导入。"""
    fileChanged = Signal(str)

    def __init__(self, inbox_dir: Path, parent=None):
        super().__init__(parent, margins=(16, 12, 16, 12), spacing=7)
        self.path: Optional[str] = None          # 16k 缓存 wav，供播放和克隆使用
        self.source_path: Optional[str] = None   # 用户选择的原文件
        self.inbox_dir = inbox_dir
        self.is_video = False
        self._duration = 0.0
        self._pos = 0.0
        self.a = 0.0
        self.b = 0.0
        self._dragging = False
        self._worker: Optional[RefDecodeWorker] = None
        self._frame_worker: Optional[VideoFrameWorker] = None
        self._poster_img: Optional[QImage] = None
        self._token = 0
        self._display_name: Optional[str] = None
        self._sub_override: Optional[str] = None

        self.setAcceptDrops(True)

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(label(t("参考音频"), "cardTitle"))
        self.lb_file = label(t("尚未选择"), "tiny")
        head.addWidget(self.lb_file, 1)
        self.lb_tag = label("", "pillAccent")
        self.lb_tag.hide()
        head.addWidget(self.lb_tag)
        self.lb_dur = label("", "tiny")
        head.addWidget(self.lb_dur)
        self.box.addLayout(head)

        # 预览区：音频用波形；视频用画面（暂停/拖动时用 PyAV 抽帧）
        self.wave = Waveform(76)
        self.wave.set_placeholder("拖入音频或视频，或点下方「选择文件」")
        self.wave.seeked.connect(self._on_wave_seek)
        self.poster_lb = QLabel()
        self.poster_lb.setAlignment(Qt.AlignCenter)
        self.poster_lb.setStyleSheet(
            "background: #000; border-radius: 10px; color: #7A8797;")
        self.stack = QStackedWidget()
        self.stack.addWidget(self.wave)
        self.stack.addWidget(self.poster_lb)
        self.stack.setFixedHeight(76)
        self.box.addWidget(self.stack)


        # 播放控制：未选择文件时隐藏
        self.ctrl = QWidget()
        row = QHBoxLayout(self.ctrl)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(7)
        self.btn_play = icon_button("play", C["sub"], 14, t("试听参考音频"))
        self.btn_play.setFixedSize(30, 26)
        self.btn_play.setEnabled(False)
        self.btn_play.clicked.connect(self._toggle_play)
        row.addWidget(self.btn_play)
        self.lb_time = label("00:00 / 00:00", "tiny")
        self.lb_time.setFixedWidth(88)
        self.lb_time.setAlignment(Qt.AlignCenter)
        row.addWidget(self.lb_time)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(0, 0)
        self.slider.setEnabled(False)
        self.slider.sliderPressed.connect(self._seek_start)
        self.slider.sliderMoved.connect(self._seek_move)
        self.slider.sliderReleased.connect(self._seek_end)
        self.slider.installEventFilter(self)
        row.addWidget(self.slider, 1)
        self.box.addWidget(self.ctrl)
        self.ctrl.hide()

        # 截取范围：手动输入 + 双滑块
        self.range_box = QWidget()
        rv = QVBoxLayout(self.range_box)
        rv.setContentsMargins(0, 1, 0, 0)
        rv.setSpacing(2)
        rrow = QHBoxLayout()
        rrow.setSpacing(6)
        rrow.addWidget(label(t("截取范围"), "label"))
        self.ed_a = QLineEdit()
        self.ed_a.setFixedWidth(92)
        self.ed_a.setAlignment(Qt.AlignCenter)
        self.ed_a.setPlaceholderText("00:00")
        self.ed_b = QLineEdit()
        self.ed_b.setFixedWidth(92)
        self.ed_b.setAlignment(Qt.AlignCenter)
        self.ed_b.setPlaceholderText("00:00")
        self.btn_all = QPushButton(t("全片"))
        self.btn_all.setObjectName("link")
        self.btn_all.setCursor(Qt.PointingHandCursor)
        rrow.addWidget(self.ed_a)
        rrow.addWidget(label("→", "tiny"))
        rrow.addWidget(self.ed_b)
        rrow.addWidget(self.btn_all)
        self.lb_range = label("", "tiny")
        rrow.addWidget(self.lb_range, 1)
        rv.addLayout(rrow)
        self.bar = RangeBar()
        self.bar.changed.connect(self._on_bar)
        self.bar.scrubbed.connect(self._on_scrub)
        self.bar.released.connect(self._on_range_release)
        rv.addWidget(self.bar)
        self.box.addWidget(self.range_box)
        self.range_box.hide()

        self.ed_a.editingFinished.connect(self._on_edit)
        self.ed_b.editingFinished.connect(self._on_edit)
        self.btn_all.clicked.connect(self._all)

        # 文件 / 录音 / 清除
        brow = QHBoxLayout()
        brow.setSpacing(7)
        self.btn_pick = QPushButton(t("选择文件"))
        self.btn_pick.setObjectName("ghost")
        self.btn_pick.setCursor(Qt.PointingHandCursor)
        self.btn_pick.clicked.connect(self._pick)
        brow.addWidget(self.btn_pick)

        self.btn_rec = QPushButton(t("录音"))
        self.btn_rec.setObjectName("record")
        self.btn_rec.setCheckable(True)
        self.btn_rec.setCursor(Qt.PointingHandCursor)
        self.btn_rec.clicked.connect(self._toggle_rec)
        if not RECORDER.available:
            self.btn_rec.setEnabled(False)
            self.btn_rec.setToolTip(t("未检测到麦克风设备"))
        brow.addWidget(self.btn_rec)
        brow.addStretch(1)
        self.btn_clear = QPushButton(t("取消选择"))
        self.btn_clear.setObjectName("link")
        self.btn_clear.setCursor(Qt.PointingHandCursor)
        self.btn_clear.clicked.connect(self.clear_file)
        self.btn_clear.hide()
        brow.addWidget(self.btn_clear)
        self.box.addLayout(brow)

        self.lb_hint = label(t("支持 wav / mp3 / flac / m4a / ogg / aac，视频 mp4 / mov / mkv 自动抽音轨"), "hint")
        self.lb_hint.setWordWrap(True)
        self.box.addWidget(self.lb_hint)

        self._rec_timer = QTimer(self)
        self._rec_timer.setInterval(200)
        self._rec_timer.timeout.connect(self._rec_tick)
        self._tick = QTimer(self)
        self._tick.setInterval(120)
        self._tick.timeout.connect(self._sync_player)
        self._tick.start()
        PLAYER.stateChanged.connect(lambda _p: self._sync_player())
        PLAYER.positionChanged.connect(lambda _p: self._sync_player())
        THEME_SIGNAL.changed.connect(lambda _m: self.wave.update())

    # ------------------------------------------------------------- 文件导入
    def _pick(self):
        out, _ = QFileDialog.getOpenFileName(self, "选择参考音频或视频", "", AUDIO_FILTER)
        if out:
            self.set_file(out)

    def set_file(self, path: str, display: Optional[str] = None, sub: Optional[str] = None):
        self.source_path = str(path)
        self.path = None
        self._display_name = display
        self._sub_override = sub
        self._token += 1
        token = self._token
        self._duration = 0.0
        self._pos = 0.0
        self.a = 0.0
        self.b = 0.0
        self._dragging = False
        self.set_tag(None)

        name = display or Path(path).name
        self.lb_file.setText(name)
        self.lb_file.setToolTip(str(path))
        ext = Path(path).suffix.lower()
        is_video = ext in VIDEO_EXTS
        self.is_video = is_video
        self._poster_img = None
        if PLAYER.playing:
            PLAYER.pause()
        if self._frame_worker is not None:
            self._frame_worker.halt()
            self._frame_worker.wait(500)
            self._frame_worker = None
        self.lb_dur.setText(t("正在抽音轨…") if is_video else t("正在读取…"))
        self.wave.set_audio(None)
        self.wave.set_placeholder(t("正在抽音轨…") if is_video else t("正在读取音频…"))
        self.lb_hint.setText(t("视频已导入，正在抽取画面和音轨…") if is_video
                             else t("正在准备波形和试听…"))
        self.ctrl.hide()
        self.range_box.hide()
        self.btn_play.setEnabled(False)
        self.slider.setEnabled(False)
        self.slider.setRange(0, 0)
        self.btn_clear.show()

        if is_video:
            self.stack.setFixedHeight(150)
            self.setMinimumHeight(380)
            self.stack.setCurrentWidget(self.poster_lb)
            self.poster_lb.clear()
            self.poster_lb.setText(t("正在抽取视频画面…"))
            self._frame_worker = VideoFrameWorker(str(path), parent=self)
            self._frame_worker.ready.connect(self._on_video_frame)
            self._frame_worker.start()
            self._frame_worker.request(0.0)
        else:
            self.stack.setFixedHeight(76)
            self.setMinimumHeight(0)
            self.stack.setCurrentWidget(self.wave)

        self.fileChanged.emit(str(path))

        if ext == ".wav":
            try:
                dur = probe_duration(str(path))
                self._on_decoded(str(path), str(path), dur, token)
            except Exception as e:
                self._on_decode_failed(str(path), str(e), token)
            return

        self._worker = RefDecodeWorker(str(path), parent=self)
        self._worker.ready.connect(lambda src, wav, dur, tk=token: self._on_decoded(src, wav, dur, tk))
        self._worker.failed.connect(lambda src, err, tk=token: self._on_decode_failed(src, err, tk))
        self._worker.start()

    def _on_decoded(self, src: str, wav: str, dur: float, token: int):
        if token != self._token or src != self.source_path:
            return
        self.path = wav
        self._duration = max(0.0, float(dur or 0))
        if self._duration <= 0:
            self._duration = probe_duration(wav)
        self._pos = 0.0
        self.a, self.b = 0.0, self._duration
        self.wave.set_audio(wav)
        self.wave.set_position(0.0)
        self.wave.set_placeholder(t("尚未生成音频"))
        if self.is_video:
            self.stack.setFixedHeight(150)
            self.setMinimumHeight(380)
            self.stack.setCurrentWidget(self.poster_lb)
        else:
            self.stack.setFixedHeight(76)
            self.setMinimumHeight(0)
            self.stack.setCurrentWidget(self.wave)
        self.slider.setRange(0, max(1, int(self._duration * 1000)))
        self.slider.setValue(0)
        self.slider.setEnabled(True)
        self.btn_play.setEnabled(True)
        self.bar.set_total(self._duration)
        self.bar.set_range(0.0, self._duration)
        self._sync_range_texts()
        self.ctrl.show()
        self.range_box.show()

        ext = Path(src).suffix.lower().lstrip(".").upper()
        kind = t("视频") if Path(src).suffix.lower() in VIDEO_EXTS else t("音频")
        self.lb_dur.setText(t("{a} · {b} · {c} 秒", a=t(kind), b=ext,
                              c=f"{self._duration:.1f}"))
        self.lb_hint.setText(
            self._sub_override
            or (t("已从视频抽取音轨；拖范围手柄会同步显示对应画面") if kind == "视频"
                else t("点播放试听；拖动范围条截取需要克隆的那一段"))
        )
        self._sync_player()

    def _on_decode_failed(self, src: str, err: str, token: int):
        if token != self._token or src != self.source_path:
            return
        self.path = None
        self.wave.set_audio(None)
        self.wave.set_placeholder("这个文件没有可用音轨，请换一个")
        if self.is_video:
            self.stack.setFixedHeight(150)
            self.setMinimumHeight(380)
            self.stack.setCurrentWidget(self.poster_lb)
        else:
            self.stack.setFixedHeight(76)
            self.setMinimumHeight(0)
            self.stack.setCurrentWidget(self.wave)
        self.lb_dur.setText(t("读取失败"))
        self.lb_hint.setText(t("读取失败：{a}", a=err[:90]))
        self.ctrl.hide()
        self.range_box.hide()
        self.btn_play.setEnabled(False)

    # ------------------------------------------------------------- 视频画面
    def _on_video_frame(self, data):
        if not self.is_video or data is None:
            if data is None and self.is_video:
                self.poster_lb.setText(t("这个视频抽不出画面，声音仍可试听"))
            return
        raw, w, h = data
        self._poster_img = QImage(raw, w, h, w * 3, QImage.Format_RGB888).copy()
        self._apply_poster()
        self.stack.setCurrentWidget(self.poster_lb)

    def _apply_poster(self):
        if self._poster_img is None:
            return
        pw = max(1, self.stack.width())
        ph = max(1, self.stack.height())
        pix = QPixmap.fromImage(self._poster_img).scaled(
            pw, ph, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self.poster_lb.setPixmap(pix)
        self.poster_lb.setText("")

    def _request_video_frame(self, sec: float):
        if self._frame_worker is not None:
            self._frame_worker.request(sec)

    def _show_video_frame(self, sec: float):
        """暂停/拖动时先切到画面页，再异步抽该时间点的一帧。"""
        if not self.is_video:
            return
        self.stack.setCurrentWidget(self.poster_lb)
        if self._poster_img is not None:
            self._apply_poster()
        else:
            self.poster_lb.setText(t("正在定位画面…"))
        self._request_video_frame(sec)

    # ------------------------------------------------------------- 声音预设
    def set_tag(self, voice_name: Optional[str]):
        if voice_name:
            self.lb_tag.setText(t("使用中 · {a}", a=voice_name))
            self.lb_tag.show()
        else:
            self.lb_tag.clear()
            self.lb_tag.hide()

    def clear_file(self):
        self._token += 1
        if self.path and PLAYER.path == self.path:
            PLAYER.pause()
        self.is_video = False
        if self._frame_worker is not None:
            self._frame_worker.halt()
            self._frame_worker.wait(500)
            self._frame_worker = None
        self._poster_img = None
        self.source_path = None
        self.path = None
        self._duration = 0.0
        self._pos = 0.0
        self.a = self.b = 0.0
        self._display_name = None
        self._sub_override = None
        self.lb_file.setText(t("尚未选择"))
        self.lb_file.setToolTip("")
        self.lb_dur.setText("")
        self.lb_hint.setText(t("支持 wav / mp3 / flac / m4a / ogg / aac，视频 mp4 / mov / mkv 自动抽音轨"))
        self.wave.set_audio(None)
        self.wave.set_placeholder("拖入音频或视频，或点下方「选择文件」")
        self.wave.set_position(0.0)
        self.poster_lb.clear()
        self.poster_lb.setText("")
        self.stack.setFixedHeight(76)
        self.setMinimumHeight(0)
        self.stack.setCurrentWidget(self.wave)
        self.ctrl.hide()
        self.range_box.hide()
        self.btn_play.setEnabled(False)
        self.slider.setEnabled(False)
        self.slider.setRange(0, 0)
        self.btn_clear.hide()
        self.set_tag(None)
        self._sync_player()
        self.fileChanged.emit("")

    # ------------------------------------------------------------- 录音
    def _toggle_rec(self, checked: bool):
        if checked:
            if not RECORDER.start():
                self.btn_rec.setChecked(False)
                self.lb_hint.setText(t("录音启动失败，请检查麦克风"))
                return
            self.btn_rec.setText(t("停止录音"))
            self._rec_timer.start()
        else:
            path = RECORDER.stop(self.inbox_dir)
            self._rec_timer.stop()
            self.btn_rec.setText(t("录音"))
            if path:
                self.set_file(path, display=f"录音 · {Path(path).name}")
                self.lb_hint.setText(t("已录制 {a} 秒，可截取其中一段", a=f"{probe_duration(path):.1f}"))
            else:
                self.lb_hint.setText(t("没有录到声音"))

    def _rec_tick(self):
        self.lb_hint.setText(t("录音中… {a}s（再次点击结束）", a=f"{RECORDER.elapsed():.1f}"))

    # ------------------------------------------------------------- 范围
    def _sync_range_texts(self):
        self.ed_a.setText(clock_exact(self.a))
        self.ed_b.setText(clock_exact(self.b))
        span = max(0.0, self.b - self.a)
        self.lb_range.setText(t("共 {a}", a=clock_exact(span)))

    def _on_bar(self, a: float, b: float):
        self.a, self.b = a, b
        self._sync_range_texts()

    def _on_scrub(self, sec: float):
        if not self.path:
            return
        self._pos = max(0.0, min(sec, self._duration))
        if PLAYER.playing:
            PLAYER.pause()
        self._seek_to(self._pos)

    def _on_range_release(self):
        if self.path:
            self._seek_to(self._pos)

    def _on_edit(self):
        if not self.path:
            return
        a = parse_clock(self.ed_a.text())
        b = parse_clock(self.ed_b.text())
        if a is None:
            a = self.a
        if b is None:
            b = self.b
        a = max(0.0, min(a, self._duration))
        b = max(0.0, min(b, self._duration))
        if b - a < 1.0:
            if a >= self._duration - 1.0:
                a = max(0.0, self._duration - 1.0)
            b = min(self._duration, a + 1.0)
        self.a, self.b = a, b
        self.bar.set_range(a, b)
        self._sync_range_texts()
        if PLAYER.playing:
            PLAYER.pause()
        self._seek_to(a)
        self.slider.setValue(int(a * 1000))
        self.lb_time.setText(f"{clock_text(a)} / {clock_text(self._duration)}")

    def _all(self):
        if not self.path:
            return
        self.a, self.b = 0.0, self._duration
        self.bar.set_range(self.a, self.b)
        self._sync_range_texts()

    # ------------------------------------------------------------- 播放
    def _on_wave_seek(self, sec: float):
        if not self.path:
            return
        self._seek_to(max(0.0, min(sec, self._duration)))

    def _seek_to(self, sec: float):
        if not self.path:
            return
        sec = max(0.0, min(sec, self._duration))
        if PLAYER.playing:
            PLAYER.pause()
        if PLAYER.path != self.path:
            PLAYER.stop()
            try:
                PLAYER.load(self.path)
            except Exception as e:
                log(f"参考音频加载失败: {e}")
                return
        self._pos = sec
        PLAYER.seek(sec)
        if self.is_video:
            self._show_video_frame(sec)
        self.slider.setValue(int(sec * 1000))
        self.lb_time.setText(f"{clock_text(sec)} / {clock_text(self._duration)}")
        self.wave.set_position(sec)
        self.bar.set_pos(sec)

    def _toggle_play(self):
        if not self.path:
            return
        if PLAYER.playing and PLAYER.path == self.path:
            PLAYER.pause()
            self._sync_player()
            return
        if PLAYER.path != self.path:
            PLAYER.stop()
            try:
                PLAYER.load(self.path)
            except Exception as e:
                self.lb_hint.setText(t("试听加载失败：{a}", a=e))
                return
            self._pos = self.a
            PLAYER.seek(self.a)
        if self._pos < self.a - 0.02 or self._pos >= self.b - 0.02:
            self._pos = self.a
            PLAYER.seek(self.a)
        if self.is_video:
            self.stack.setCurrentWidget(self.poster_lb)
            self._show_video_frame(self._pos)
        PLAYER.play()
        self._sync_player()

    def _sync_player(self):
        if not self.path:
            return
        mine = PLAYER.path == self.path
        playing = mine and PLAYER.playing
        if mine:
            self._pos = min(PLAYER.position(), self._duration)
        if playing and self._pos >= self.b - 0.03:
            PLAYER.pause()
            PLAYER.seek(self.b)
            self._pos = self.b
            playing = False
            if self.is_video:
                self._show_video_frame(self.b)
        if self.is_video:
            if playing:
                self._show_video_frame(self._pos)
            elif self._poster_img is not None:
                self._apply_poster()
                self.stack.setCurrentWidget(self.poster_lb)
        self.btn_play.setIcon(glyph_icon("pause" if playing else "play",
                                         C["accent"] if playing else C["sub"], 14))
        if not self._dragging:
            self.slider.setValue(int(self._pos * 1000))
        self.lb_time.setText(f"{clock_text(self._pos)} / {clock_text(self._duration)}")
        self.wave.set_position(self._pos)
        self.bar.set_pos(self._pos)

    def _seek_start(self):
        self._dragging = True
        if PLAYER.playing:
            PLAYER.pause()

    def _seek_move(self, value: int):
        self._pos = max(0.0, min(value / 1000.0, self._duration))
        self.lb_time.setText(f"{clock_text(self._pos)} / {clock_text(self._duration)}")
        self.wave.set_position(self._pos)
        self.bar.set_pos(self._pos)
        if self.is_video:
            self._show_video_frame(self._pos)

    def _seek_end(self):
        self._dragging = False
        self._seek_to(self.slider.value() / 1000.0)

    def eventFilter(self, obj, ev):
        if obj is self.slider:
            if ev.type() == QEvent.MouseButtonPress:
                self._dragging = True
                value = QStyle.sliderValueFromPosition(
                    self.slider.minimum(), self.slider.maximum(),
                    int(ev.position().x()), max(1, self.slider.width()))
                self.slider.setValue(value)
                self._seek_move(value)
            elif ev.type() == QEvent.MouseButtonRelease:
                self._seek_end()
        return super().eventFilter(obj, ev)

    # ------------------------------------------------------------- 克隆片段
    def clone_audio_path(self) -> str:
        """返回最终给克隆模型的参考音频；截取了范围时生成临时片段。"""
        if not self.path:
            raise ValueError("请先选择或录制一段参考音频")
        if self._duration <= 0:
            return self.path
        if self.a <= 0.01 and self.b >= self._duration - 0.02:
            return self.path

        import soundfile as sf

        src = Path(self.path)
        try:
            st = src.stat()
            key = hashlib.md5(
                f"{src}|{st.st_size}|{int(st.st_mtime)}|{self.a:.3f}|{self.b:.3f}".encode()
            ).hexdigest()[:12]
        except Exception:
            key = hashlib.md5(f"{src}|{self.a:.3f}|{self.b:.3f}".encode()).hexdigest()[:12]
        out_dir = CACHE_DIR / "segments"
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"segment_{key}.wav"
        if out.exists() and out.stat().st_size > 0:
            return str(out)

        data, sr = sf.read(str(src), dtype="float32", always_2d=True)
        data = data.mean(axis=1)
        start = max(0, int(self.a * sr))
        end = min(len(data), int(self.b * sr))
        if end <= start:
            raise ValueError("截取范围太短，请至少保留 1 秒")
        sf.write(str(out), data[start:end], sr, subtype="PCM_16")
        return str(out)

    # ------------------------------------------------------------- 拖拽
    def shutdown(self):
        """关闭窗口前停掉抽帧/解码线程，避免 QThread 运行中销毁导致退出崩溃。"""
        self._token += 1
        try:
            self._tick.stop()
            self._rec_timer.stop()
        except Exception:
            pass
        try:
            if self.path and PLAYER.path == self.path:
                PLAYER.pause()
        except Exception:
            pass
        if self._frame_worker is not None:
            try:
                self._frame_worker.halt()
                self._frame_worker.wait(2000)
            except Exception:
                pass
            self._frame_worker = None
        if self._worker is not None:
            try:
                self._worker.halt()
                self._worker.wait(3000)
            except Exception:
                pass
            self._worker = None

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        for url in e.mimeData().urls():
            p = url.toLocalFile()
            if p and Path(p).is_file():
                self.set_file(p)
                break
