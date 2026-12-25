# -*- coding: utf-8 -*-
"""任务队列页 + 导出面板（2026-12-24）。

QueuePage   —— 添稿、排队、看状态/字数/耗时、单篇改音色、取消
ExportDialog —— 真音质导出：WAV 24/16、FLAC 24、MP3 320/256/192，
                采样率与响度（ffmpeg loudnorm 两遍法）都在这里选
"""
from __future__ import annotations

import os
import re
import time
import traceback
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QEvent, QPoint, QRect, QTimer, Qt, QThread, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QCheckBox, QDialog, QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
                               QScrollArea, QSizePolicy, QSlider, QStackedWidget, QVBoxLayout,
                               QWidget)

from .engine import (EXPORT_FORMATS, LOUDNESS_PRESETS, MP3_BITRATES, PEAK_PRESETS,
                     SAMPLE_RATES, SPEED_MAX, SPEED_MIN, Config, Engine, estimate_export_bytes,
                     export_audio_file, ffmpeg_path, log, naturalness_values, probe_duration,
                     write_subtitle)
from .taskqueue import (CANCELLED, DONE, FAILED, INTERRUPTED, MODES, RUNNING, WAITING,
                    Job, QueueManager, read_text_file)
from .theme import C, repolish
from .voices import SPEECH_LANGS, VoiceLib
from .widgets import (Chip, Combo, Card, DragGhost, ElideLabel, PLAYER, RowWave, Segmented,
                      Waveform, fmt_time, glyph_icon, icon_button, label, play_at)
from . import durcache, wavecache
from .i18n import t, meta_line

TXT_FILTER = "文本文件 (*.txt *.md);;所有文件 (*)"


def _short_stem(stem: str) -> str:
    """去掉导出文件名前面的 20261224-171848_ 时间戳前缀，预览标题只留内容名。"""
    return re.sub(r"^\d{8}[-_]\d{6}[_-]?", "", stem) or stem

# 状态 → 胶囊配色属性（颜色值在 theme.py 的 QLabel#stPill[st=…]，跟着主题走）
ST_PROP = {
    WAITING: "waiting",
    RUNNING: "running",
    DONE: "done",
    INTERRUPTED: "interrupted",
    FAILED: "failed",
    CANCELLED: "cancelled",
}

# 模式 → 「音色」按钮配色属性（三档半透明底纹在 theme.py 的 QPushButton#voiceBtn[mode=…]）
MODE_PROP = {"声音设计": "design", "精品音色": "preset", "语音克隆": "clone"}


def _speakers() -> list:
    from .pages import SPEAKERS       # 懒导入，避免 pages <-> queue_ui 循环引用
    return SPEAKERS


def save_subtitle_dialog(parent, base_path: str, segments: list) -> Optional[str]:
    """弹「另存字幕」框并把分段写成 srt / vtt，返回写好的路径（取消返回 None）。"""
    if not segments:
        return None
    base = Path(base_path) if base_path else Path("字幕.srt")
    default = str(base.with_suffix(".srt"))
    path, chosen = QFileDialog.getSaveFileName(
        parent, "导出字幕", default, "SRT 字幕 (*.srt);;WebVTT 字幕 (*.vtt)")
    if not path:
        return None
    fmt = "vtt" if (path.lower().endswith(".vtt") or "vtt" in (chosen or "").lower()) else "srt"
    return write_subtitle(path, segments, fmt)


class SubtitleTextDialog(QDialog):
    """老作品没存下稿件时的兜底：贴一段文本，按字数比例铺到音频时长上出字幕。"""

    def __init__(self, base_path: str, dur: float = 0.0, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("导出字幕"))
        self.setMinimumSize(560, 380)
        self.setStyleSheet(f"QDialog{{background:{C['bg']};}}")
        self._text = ""
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        v.addWidget(label(t("这条作品没存下稿件文本"), "strong"))
        tip = label(t("{a} 是早期生成或从别处放进来的，"
                     "没有对应的稿件，所以拼不出字幕。\n"
                     "把这段音频的文字贴进来就能导出（时长 {b}，"
                     "时间轴按句子字数比例分配，可在剪映里再微调）。",
                     a=Path(base_path).name,
                     b=fmt_time(dur) if dur else t("约莫")), "tiny")
        tip.setWordWrap(True)
        v.addWidget(tip)
        self.ed = QPlainTextEdit()
        self.ed.setObjectName("textArea")
        self.ed.setPlaceholderText(t("在这里粘贴 / 输入这段音频对应的文字，换行或句号都会被当成断句…"))
        v.addWidget(self.ed, 1)
        foot = QHBoxLayout()
        self.lb_err = label("", "tinyAcc")
        foot.addWidget(self.lb_err, 1)
        b_cancel = QPushButton(t("取消"))
        b_cancel.setObjectName("ghost")
        b_cancel.setFixedHeight(34)
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton(t("导出字幕"))
        b_ok.setObjectName("primary")
        b_ok.setFixedHeight(34)
        b_ok.clicked.connect(self._ok)
        foot.addWidget(b_cancel)
        foot.addWidget(b_ok)
        v.addLayout(foot)

    def _ok(self):
        txt = (self.ed.toPlainText() or "").strip()
        if not txt:
            self.lb_err.setText(t("先贴一段文字，或者点取消"))
            return
        self._text = txt
        self.accept()

    def text(self) -> str:
        return self._text


class ErrorDialog(QDialog):
    """错误详情：全文可选中、可复制（长 traceback 也能整段拿去搜）。"""

    def __init__(self, job, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("错误详情"))
        self.setMinimumSize(620, 360)
        self.setStyleSheet(f"QDialog{{background:{C['bg']};}}")
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        v.addWidget(label(job.name, "strong"))
        v.addWidget(label(job.voice_text, "tiny"))
        ed = QPlainTextEdit(job.error or "（没有错误信息）")
        ed.setObjectName("textArea")
        ed.setReadOnly(True)
        v.addWidget(ed, 1)
        foot = QHBoxLayout()
        self.lb_copied = label("", "tinyAcc")
        foot.addWidget(self.lb_copied, 1)
        b_copy = QPushButton(t("复制"))
        b_copy.setObjectName("ghost")
        b_copy.setFixedHeight(34)
        b_copy.clicked.connect(lambda: (QApplication.clipboard().setText(job.error or ""),
                                        self.lb_copied.setText(t("已复制到剪贴板"))))
        b_close = QPushButton(t("关闭"))
        b_close.setObjectName("ghost")
        b_close.setFixedHeight(34)
        b_close.clicked.connect(self.accept)
        foot.addWidget(b_copy)
        foot.addWidget(b_close)
        v.addLayout(foot)


# ---------------------------------------------------------------- 音色设置
class JobSetupDialog(QDialog):
    """给这一篇稿子定音色：模式 / 音色 / 语言 / 语速 / 自然度。"""

    def __init__(self, mode: str = "精品音色", payload: Optional[dict] = None,
                 values: Optional[dict] = None, title: str = "设置音色",
                 parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(460)
        self.setStyleSheet(f"QDialog{{background:{C['bg']};}}")
        payload = dict(payload or {})
        values = dict(values or {})
        self._lib = VoiceLib()

        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        v.addWidget(label(title, "strong"))
        tip = label(t("一次定好，整篇沿用；之后还能在队列里单篇改。"), "hint")
        v.addWidget(tip)

        v.addWidget(label(t("模式"), "label"))
        self.seg_mode = Segmented(list(MODES))
        self.seg_mode.select(max(0, list(MODES).index(mode) if mode in MODES else 1), emit=False)
        self.seg_mode.changed.connect(self._sync_mode)
        v.addWidget(self.seg_mode)

        # 音色区：三种模式各一张
        self.stack = QStackedWidget()
        # ① 声音设计：写描述
        w1 = QWidget()
        l1 = QVBoxLayout(w1)
        l1.setContentsMargins(0, 0, 0, 0)
        l1.setSpacing(6)
        l1.addWidget(label(t("音色描述（会拼进 instruct）"), "label"))
        self.ed_instruct = QPlainTextEdit(payload.get("instruct") or "")
        self.ed_instruct.setObjectName("textArea")
        self.ed_instruct.setFixedHeight(64)
        self.ed_instruct.setPlaceholderText(t("例如：温柔的成熟女声，语速偏慢，像在讲睡前故事"))
        l1.addWidget(self.ed_instruct)
        self.stack.addWidget(w1)
        # ② 精品音色：官方 9 个 speaker
        w2 = QWidget()
        l2 = QVBoxLayout(w2)
        l2.setContentsMargins(0, 0, 0, 0)
        l2.setSpacing(6)
        l2.addWidget(label(t("官方音色"), "label"))
        self.cmb_speaker = Combo()
        for disp, key in _speakers():
            self.cmb_speaker.addItem(disp, key)
        idx = self.cmb_speaker.findData(payload.get("speaker") or "Vivian")
        self.cmb_speaker.setCurrentIndex(max(0, idx))
        l2.addWidget(self.cmb_speaker)
        self.stack.addWidget(w2)
        # ③ 语音克隆：固化音色
        w3 = QWidget()
        l3 = QVBoxLayout(w3)
        l3.setContentsMargins(0, 0, 0, 0)
        l3.setSpacing(6)
        l3.addWidget(label(t("固化的音色"), "label"))
        self.cmb_voice = Combo()
        self.voices = self._lib.all()
        for voice in self.voices:
            self.cmb_voice.addItem(f"{voice.name} · {voice.meta_text}", voice.id)
        if not self.voices:
            self.cmb_voice.addItem(t("（库里还没有音色，先去「克隆预设」存一个）"), "")
        vid = payload.get("voice_id") or ""
        if vid:
            i = self.cmb_voice.findData(vid)
            if i >= 0:
                self.cmb_voice.setCurrentIndex(i)
        l3.addWidget(self.cmb_voice)
        self.stack.addWidget(w3)
        v.addWidget(self.stack)

        v.addWidget(label(t("语言"), "label"))
        self.cmb_lang = Combo()
        for disp, val in SPEECH_LANGS:
            self.cmb_lang.addItem(t(disp), val)
        li = self.cmb_lang.findData(payload.get("language") or "Auto")
        self.cmb_lang.setCurrentIndex(max(0, li))
        v.addWidget(self.cmb_lang)

        row = QHBoxLayout()
        row.setSpacing(8)
        row.addWidget(label(t("语速"), "label"))
        self.sl_speed = QSlider(Qt.Horizontal)
        self.sl_speed.setRange(int(SPEED_MIN * 100), int(SPEED_MAX * 100))
        try:
            sp = float(values.get("speed", 1.0))
        except (TypeError, ValueError):
            sp = 1.0
        self.sl_speed.setValue(int(round(sp * 100)))
        row.addWidget(self.sl_speed, 1)
        self.lb_speed = label("1.00×", "tiny")
        self.lb_speed.setFixedWidth(46)
        row.addWidget(self.lb_speed)
        v.addLayout(row)

        row2 = QHBoxLayout()
        row2.setSpacing(8)
        row2.addWidget(label(t("自然度"), "label"))
        self.sl_nat = QSlider(Qt.Horizontal)
        self.sl_nat.setRange(0, 100)
        self.sl_nat.setValue(int(values.get("naturalness", 70) or 70))
        row2.addWidget(self.sl_nat, 1)
        self.lb_nat = label("70", "tiny")
        self.lb_nat.setFixedWidth(46)
        row2.addWidget(self.lb_nat)
        v.addLayout(row2)
        self.sl_speed.valueChanged.connect(self._sync_labels)
        self.sl_nat.valueChanged.connect(self._sync_labels)

        foot = QHBoxLayout()
        self.lb_tip = label("", "tiny")
        foot.addWidget(self.lb_tip, 1)
        b_cancel = QPushButton(t("取消"))
        b_cancel.setObjectName("ghost")
        b_cancel.setFixedHeight(34)
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton(t("确定"))
        b_ok.setObjectName("primary")
        b_ok.setFixedHeight(34)
        b_ok.clicked.connect(self._accept)
        foot.addWidget(b_cancel)
        foot.addWidget(b_ok)
        v.addLayout(foot)

        self._sync_mode()
        self._sync_labels()

    def _sync_mode(self, *_):
        self.stack.setCurrentIndex(self.seg_mode.current())
        if self.seg_mode.current() == 2 and not self.voices:
            self.lb_tip.setText(t("语音克隆需要先固化一个音色"))
        else:
            self.lb_tip.setText("")

    def _sync_labels(self):
        self.lb_speed.setText(f"{self.sl_speed.value() / 100:.2f}×")
        self.lb_nat.setText(str(self.sl_nat.value()))

    def _accept(self):
        if self.seg_mode.current() == 2 and not self.voices:
            self.lb_tip.setText(t("语音克隆需要先在「克隆预设」里存一个音色"))
            return
        self.accept()

    def result_setup(self) -> tuple:
        """返回 (mode, payload, values)。"""
        mode = MODES[self.seg_mode.current()]
        lang = self.cmb_lang.currentData()
        if mode == "声音设计":
            payload = {"language": lang,
                       "instruct": self.ed_instruct.toPlainText().strip()}
        elif mode == "精品音色":
            payload = {"language": lang, "speaker": self.cmb_speaker.currentData()}
        else:
            vid = self.cmb_voice.currentData() or ""
            voice = next((x for x in self.voices if x.id == vid), None)
            mp = voice.main_path if voice else None
            payload = {"language": lang, "voice_id": vid,
                       "voice_name": voice.name if voice else "",
                       "ref_audio": mp or "",
                       "ref_text": (voice.main_text if voice else "") or "",
                       "x_vector_only": not bool(voice.main_text) if voice else True}
        nat = int(self.sl_nat.value())
        derived = naturalness_values(nat)
        values = {"speed": round(self.sl_speed.value() / 100.0, 2), "naturalness": nat,
                  "temperature": derived["temperature"],
                  "subtalker_temperature": derived["subtalker_temperature"],
                  "seg_gap_ms": derived["seg_gap_ms"]}
        return mode, payload, values


class PresetNameDialog(QDialog):
    """把某篇的音色存成方案：起个名字，其余原样带走。"""

    def __init__(self, job, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("存为音色方案"))
        self.setMinimumWidth(420)
        self.setStyleSheet(f"QDialog{{background:{C['bg']};}}")
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        v.addWidget(label(t("存为音色方案"), "strong"))
        v.addWidget(label(t("取自：{a}", a=job.name), "tiny"))
        v.addWidget(label(job.voice_text, "hint"))
        v.addWidget(label(t("方案名"), "label"))
        self.ed_name = QLineEdit(self._guess_name(job))
        self.ed_name.setPlaceholderText(t("例如：纪录片男声 · 慢速"))
        v.addWidget(self.ed_name)
        v.addWidget(label(t("方案只带「模式 / 音色 / 语言 / 语速 / 自然度」，稿件内容不动"), "tiny"))
        foot = QHBoxLayout()
        foot.addStretch(1)
        b_no = QPushButton(t("取消"))
        b_no.setObjectName("ghost")
        b_no.setFixedHeight(34)
        b_no.clicked.connect(self.reject)
        b_ok = QPushButton(t("存下这个方案"))
        b_ok.setObjectName("primary")
        b_ok.setFixedHeight(34)
        b_ok.clicked.connect(self.accept)
        foot.addWidget(b_no)
        foot.addWidget(b_ok)
        v.addLayout(foot)

    @staticmethod
    def _guess_name(job) -> str:
        payload = job.payload or {}
        who = (payload.get("voice_name") or payload.get("speaker")
               or (payload.get("instruct") or "")[:10] or "音色")
        speed = (job.values or {}).get("speed")
        tail = f" · {speed:.2f}x" if isinstance(speed, (int, float)) and abs(speed - 1.0) > 0.01 else ""
        return f"{who}{tail}"

    def name(self) -> str:
        return self.ed_name.text().strip()


class PasteDialog(QDialog):
    """粘贴一段文稿当任务。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("新建内容"))
        self.setMinimumSize(520, 380)
        self.setStyleSheet(f"QDialog{{background:{C['bg']};}}")
        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        v.addWidget(label(t("新建内容"), "strong"))
        v.addWidget(label(t("任务名称"), "label"))
        self.ed_name = QLineEdit(time.strftime("%m%d_%H%M") + "_新建稿")
        self.ed_name.setObjectName("entry")
        v.addWidget(self.ed_name)
        v.addWidget(label(t("正文"), "label"))
        self.ed_text = QPlainTextEdit()
        self.ed_text.setObjectName("textArea")
        self.ed_text.setPlaceholderText(t("把 txt 里的内容粘进来，可以一次粘整篇"))
        v.addWidget(self.ed_text, 1)
        self.lb_count = label(t("0 字"), "tiny")
        v.addWidget(self.lb_count)
        self.ed_text.textChanged.connect(
            lambda: self.lb_count.setText(
                t("{a} 字", a=len(self.ed_text.toPlainText().strip()))))

        foot = QHBoxLayout()
        foot.addStretch(1)
        b_cancel = QPushButton(t("取消"))
        b_cancel.setObjectName("ghost")
        b_cancel.setFixedHeight(34)
        b_cancel.clicked.connect(self.reject)
        b_ok = QPushButton(t("加到队列"))
        b_ok.setObjectName("primary")
        b_ok.setFixedHeight(34)
        b_ok.clicked.connect(self._accept)
        foot.addWidget(b_cancel)
        foot.addWidget(b_ok)
        v.addLayout(foot)

    def _accept(self):
        if not self.ed_text.toPlainText().strip():
            self.lb_count.setText(t("正文不能为空"))
            return
        self.accept()

    def values(self) -> tuple:
        name = self.ed_name.text().strip() or "粘贴稿.txt"
        if not name.lower().endswith(".txt"):
            name += ".txt"
        return name, self.ed_text.toPlainText().strip()


# ---------------------------------------------------------------- 任务行
class _ElideLabel(QLabel):
    """长文本按控件宽度省略：不把整行的最小宽度撑爆，末尾按钮不会被挤出视口。"""

    def __init__(self, text: str = "", mode=Qt.ElideRight, parent=None):
        super().__init__(parent)
        self._full = text or ""
        self._mode = mode
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumWidth(0)
        self.setText(self._full)
        if self._full:
            self.setToolTip(self._full)
        self._refit()

    def set_full_text(self, text: str):
        self._full = text or ""
        self.setToolTip(self._full)
        self._refit()

    def _refit(self):
        fm = self.fontMetrics()
        self.setText(fm.elidedText(self._full, self._mode, max(40, self.width())))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._refit()


class _DropZone(QFrame):
    """列表区：既能接 txt 拖放，也负责在空白处按住拖拽做框选。

    橡皮筋用自绘 QWidget（中性灰，不偏蓝），父级挂在本区上，
    坐标全程是本区坐标 —— 行也是本区的子控件，几何直接可比，滚动也不偏移。
    """

    def __init__(self, page, parent=None):
        super().__init__(parent)
        self.page = page
        self.setObjectName("dropZone")
        self._start = None
        self._base = set()
        self._moved = False
        self._marquee = QWidget(self)
        self._marquee.setObjectName("marquee")
        self._marquee.setAttribute(Qt.WA_StyledBackground, True)
        self._marquee.hide()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.page.setFocus(Qt.MouseFocusReason)
            self._start = e.position().toPoint()
            self._moved = False
            mods = e.modifiers()
            self._base = (set(self.page.selected)
                          if mods & (Qt.ControlModifier | Qt.ShiftModifier) else set())
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._start is None:
            return
        cur = e.position().toPoint()
        if not self._moved and (cur - self._start).manhattanLength() < 4:
            return
        self._moved = True
        r = QRect(self._start, cur).normalized().intersected(self.rect())
        self._marquee.setGeometry(r)
        self._marquee.show()
        self._marquee.raise_()
        self.page.marquee_hit(r, self._base)
        e.accept()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or self._start is None:
            super().mouseReleaseEvent(e)
            return
        self._start = None
        self._marquee.hide()
        if self._moved:
            self.page.finish_marquee()
        else:
            self.page.clear_selection()      # 空白单击 = 取消全选
        e.accept()


class JobRow(QFrame):
    action = Signal(str, str)         # jid, action
    clicked = Signal(str, object)     # jid, KeyboardModifiers（按下即触发，选行）
    released = Signal(str)            # jid（没拖动就松手：多选收敛成单选）
    menuRequested = Signal(str, object)   # jid, 全局坐标（右键菜单）
    dragStarted = Signal(str)         # jid：按住行往上/下拖，开始调顺序
    dragMoved = Signal(object)        # 全局坐标
    dragFinished = Signal()

    def __init__(self, job: Job, parent=None):
        super().__init__(parent)
        self.job = job
        self.setObjectName("panel")

        h = QHBoxLayout(self)
        h.setContentsMargins(14, 10, 12, 10)
        h.setSpacing(12)

        # 状态胶囊：实心色块 + 白字，颜色全在 theme.py 的 QLabel#stPill[st=…] 里
        pill = QLabel(t(job.status))
        pill.setObjectName("stPill")
        pill.setProperty("st", ST_PROP.get(job.status, "waiting"))
        pill.setAlignment(Qt.AlignCenter)
        pill.setFixedSize(62, 26)
        h.addWidget(pill)

        info = QVBoxLayout()
        info.setSpacing(2)
        name = _ElideLabel(job.name, Qt.ElideMiddle)
        name.setStyleSheet("font-size:13px; font-weight:600; background:transparent;")
        info.addWidget(name)
        extra = t(" · 已重试 {a} 次", a=job.tries) if getattr(job, "tries", 0) else ""
        sub = _ElideLabel(meta_line(job.voice_text) + extra + (f" · {job.error}" if job.error else ""),
                          Qt.ElideRight)
        sub.setObjectName("tiny")
        info.addWidget(sub)
        # 文字列定宽，波形才能像作品库那样从固定位置起步、长度收在 280~460
        info.setContentsMargins(0, 0, 0, 0)
        info_box = QWidget()
        info_box.setLayout(info)
        info_box.setFixedWidth(250)
        h.addWidget(info_box, 0, Qt.AlignVCenter)
        # 有波形 / 有进度条的行，中段控件从固定位置起步（与作品库波形同一左边界），
        # 富余空间留到行尾；其余行由这条 stretch 吃掉，否则「取消」这类按钮会被拉成整行宽
        has_wave = job.status == DONE and bool(job.path)
        has_bar = (not has_wave) and job.status in (RUNNING, DONE, CANCELLED) and bool(job.seg_total)
        if not has_wave and not has_bar:
            h.addStretch(1)

        # 进度：跑完的那几篇进度条已经满了、没信息量，换成这条音频的波形
        self.wave = None
        self.bar = None
        self.lb_pct = None
        self.lb_dur = None
        self._dur_path = ""
        if job.status == DONE and job.path:
            wave = RowWave()        # 尺寸与作品库完全一致：定宽 300、高 30
            wave.setFixedWidth(300)
            wave.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            pv = wavecache.cached(job.path)
            if pv:
                wave.set_peaks(pv)
            wave.seeked.connect(lambda frac, p=str(job.path): play_at(p, frac))
            h.addWidget(wave, 1, Qt.AlignVCenter)
            self.wave = wave
            self._wave_path = str(job.path)
            # 波形尾紧跟这条音频的时长（和作品库同一套位置与字号）
            sec = durcache.cached(str(job.path))
            lb_dur = label(fmt_time(sec) if sec else "…", "tiny")
            lb_dur.setMinimumWidth(30)
            lb_dur.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            h.addSpacing(6)
            h.addWidget(lb_dur, 0, Qt.AlignVCenter)
            self.lb_dur = lb_dur
            self._dur_path = str(job.path)
            h.addStretch(1)
        elif job.status in (RUNNING, DONE, CANCELLED) and job.seg_total:
            # 转换中：占的就是跑完时波形那块位置（同宽 300、同一左边界），
            # 段跑完一眼能看出走到第几段，右侧紧跟百分比。
            # 取消/暂停停下来的行也留着这条进度条（停在哪就停在哪），
            # 只是换成中性色，跟还在跑的行区分开。
            bar = QProgressBar()
            bar.setRange(0, 1000)                    # 千分位：段内 token 级步进也能走得很细
            bar.setValue(1000 if job.status == DONE
                         else int(round(1000 * max(0.0, min(1.0, job.pct)))))
            if job.status != RUNNING:
                bar.setProperty("stopped", "true")
            bar.setTextVisible(False)
            bar.setFixedSize(300, 6)
            h.addWidget(bar, 0, Qt.AlignVCenter)
            pct = int(round(100.0 * bar.value() / 1000.0))
            h.addSpacing(8)
            lb_pct = label(f"{pct}%", "tiny")
            lb_pct.setMinimumWidth(34)
            h.addWidget(lb_pct, 0, Qt.AlignVCenter)
            self.bar = bar
            self.lb_pct = lb_pct
            self._wave_path = ""
        else:
            self._wave_path = ""
        if job.status in (RUNNING, DONE, CANCELLED) and job.seg_total:
            seg_txt = (t("{a}/{b} 段", a=job.seg_total, b=job.seg_total) if job.status == DONE
                       else t("{a}/{b} 段", a=job.seg_done, b=job.seg_total))
        else:
            seg_txt = "—"
        # 有波形的那几篇：波形后面已经跟着音频时长，段数不再占位（跑完的行段数是满的，没信息量）
        self.lb_seg = None
        if self.wave is None:
            lb_seg = label(seg_txt, "tiny")
            lb_seg.setFixedWidth(58)
            h.addWidget(lb_seg)
            self.lb_seg = lb_seg

        lb_time = label(job.elapsed_text, "tiny")
        lb_time.setFixedWidth(46)
        h.addWidget(lb_time)
        self.lb_time = lb_time
        # 推理中：耗时每秒自己走一格（引擎只在段边界回调），进度条按段推进
        if job.status == RUNNING:
            self._t_t0 = time.time()
            self._t_tick = QTimer(self)
            self._t_tick.setInterval(1000)
            self._t_tick.timeout.connect(self._tick_elapsed)
            self._t_tick.start()
        if has_bar:
            h.addStretch(1)          # 进度行的富余留在行尾，按钮贴着右边

        if job.status in (WAITING, FAILED, INTERRUPTED, CANCELLED, DONE):
            # 原位换装：按钮文字就是当前模式，三档半透明底纹区分设计/克隆/精品
            b_setup = QPushButton(t(job.mode))
            b_setup.setObjectName("voiceBtn")
            b_setup.setProperty("mode", MODE_PROP.get(job.mode, "preset"))
            b_setup.setProperty("act", "setup")
            b_setup.setFixedHeight(28)
            b_setup.setFixedWidth(b_setup.fontMetrics().horizontalAdvance(t(job.mode)) + 24)
            b_setup.setCursor(Qt.PointingHandCursor)
            b_setup.setToolTip(t("当前音色：{a} · 点这里改", a=t(job.mode)))
            b_setup.clicked.connect(lambda: self.action.emit(job.jid, "setup"))
            h.addWidget(b_setup)

        if job.status == DONE and job.path:
            if job.segments:
                b_sub = icon_button("caption", C["sub"], 15, t("导出字幕（SRT / VTT）"))
                b_sub.setProperty("act", "subtitle")
                b_sub.clicked.connect(lambda: self.action.emit(job.jid, "subtitle"))
                h.addWidget(b_sub)
        elif job.status == RUNNING:
            b_cancel = QPushButton(t("取消"))
            b_cancel.setObjectName("ghostSm")
            b_cancel.setFixedHeight(28)
            b_cancel.setCursor(Qt.PointingHandCursor)
            b_cancel.setProperty("act", "cancel")
            b_cancel.clicked.connect(lambda: self.action.emit(job.jid, "cancel"))
            h.addWidget(b_cancel)
        elif job.status in (FAILED, INTERRUPTED, CANCELLED, WAITING):
            if job.status in (FAILED, INTERRUPTED) and job.error:
                b_info = icon_button("info", C["danger"], 15, t("查看错误详情（可复制）"))
                b_info.setProperty("act", "detail")
                b_info.clicked.connect(lambda: self.action.emit(job.jid, "detail"))
                h.addWidget(b_info)
            b_retry = QPushButton(t("重试") if job.status != WAITING else t("取消"))
            b_retry.setObjectName("ghostSm")
            b_retry.setFixedHeight(28)
            b_retry.setCursor(Qt.PointingHandCursor)
            act = "retry" if job.status != WAITING else "cancel"
            b_retry.setProperty("act", act)
            b_retry.clicked.connect(lambda: self.action.emit(job.jid, act))
            h.addWidget(b_retry)

        # 行尾最后一格：跑完的行放「播放 / 暂停」圆键（与作品库同一套图标与样式），
        # 其余状态下没有音频可听，仍留着移除键（右键菜单与 Del 也能移除）
        self.btn_play = None
        if job.status == DONE and job.path:
            path = str(job.path)
            b_play = icon_button("play", C["accent"], 14, t("试听"))
            b_play.setProperty("act", "play")
            b_play.clicked.connect(lambda _=False, p=path: PLAYER.toggle(p))
            h.addWidget(b_play)
            self.btn_play = b_play
        else:
            b_del = icon_button("trash", C["sub"], 15, t("从队列移除"))
            b_del.setProperty("act", "remove")
            b_del.clicked.connect(lambda: self.action.emit(job.jid, "remove"))
            h.addWidget(b_del)

        self.setCursor(Qt.PointingHandCursor)
        self._press = None            # 按下点（判断是点击还是拖动）
        self._dragging = False

    def set_pct(self, pct: float):
        """后台每步回调来的平滑进度：只动进度条和百分比，不重建整行。"""
        bar = getattr(self, "bar", None)
        if bar is None:
            return
        v = max(0.0, min(1.0, float(pct)))
        bar.setValue(int(round(1000 * v)))
        lb = getattr(self, "lb_pct", None)
        if lb is not None:
            lb.setText(f"{int(round(100 * v))}%")

    def _tick_elapsed(self):
        """推理中行每秒刷一次耗时；任务状态一变就停（行随之重建）。"""
        if getattr(self.job, "status", "") != RUNNING:
            self._t_tick.stop()
            return
        sec = self.job.elapsed + max(0.0, time.time() - self._t_t0)
        lb = getattr(self, "lb_time", None)
        if lb is not None:
            lb.setText(f"{sec:.0f}s" if sec < 60 else f"{sec / 60:.1f}m")

    # --- 选中态（走 QSS 属性，切主题自动跟着变） ---
    def set_selected(self, on: bool):
        self.setProperty("sel", "true" if on else "false")
        repolish(self)

    def sig(self) -> tuple:
        """这一行渲染依赖的字段：没变就不用重建（省掉整页刷新）。"""
        j = self.job
        return (j.status, j.seg_done, j.seg_total, j.elapsed_text, j.error,
                getattr(j, "tries", 0), j.mode, j.path, j.status == DONE and not j.segments)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.position().toPoint()
            self._dragging = False
            self.clicked.emit(self.job.jid, e.modifiers())
            e.accept()
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self._press is None or not (e.buttons() & Qt.LeftButton):
            super().mouseMoveEvent(e)
            return
        if not self._dragging:
            if (e.position().toPoint() - self._press).manhattanLength() < 8:
                return
            self._dragging = True          # 越过 8px 才算拖动，免得手抖误触
            self.setCursor(Qt.ClosedHandCursor)
            self.dragStarted.emit(self.job.jid)
        self.dragMoved.emit(e.globalPosition().toPoint())
        e.accept()

    def mouseReleaseEvent(self, e):
        if self._dragging:
            self._dragging = False
            self._press = None
            self.setCursor(Qt.PointingHandCursor)
            self.dragFinished.emit()
            e.accept()
            return
        if e.button() == Qt.LeftButton and self._press is not None:
            self._press = None
            self.released.emit(self.job.jid)
        super().mouseReleaseEvent(e)

    def contextMenuEvent(self, e):
        # 右键菜单交给页面拼（选中的多行一起生效）
        self.menuRequested.emit(self.job.jid, e.globalPos())
        e.accept()


# ---------------------------------------------------------------- 队列页
class QueuePage(QWidget):
    statusRequested = Signal(str)
    busyChanged = Signal(bool)
    resultsChanged = Signal()

    def __init__(self, engine: Engine, config: Config, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.config = config
        self.mgr = QueueManager(engine, config, parent=self)
        self.mgr.changed.connect(self.sync)      # 增量刷新：只重画变了的那一行
        self.mgr.tokenProgress.connect(self._on_pct)
        self.mgr.status.connect(self.statusRequested.emit)
        self.mgr.busyChanged.connect(self._on_busy)
        self.mgr.jobDone.connect(lambda jid, path: self.resultsChanged.emit())
        self.toast = None
        self.setAcceptDrops(True)     # 整页接拖放，好看的 .txt 稿子直接丢进来
        self.setFocusPolicy(Qt.StrongFocus)
        self.rows: dict = {}          # jid -> JobRow
        self._sig: dict = {}          # jid -> 上一次渲染的签名
        self.selected: set = set()    # 选中的 jid
        self.anchor: Optional[int] = None   # Shift 连选的锚点（按队列顺序的下标）
        self._voice_clip: Optional[dict] = None   # 右键「复制音色」暂存的整套音色
        self._pending_single: Optional[str] = None   # 多选里按下未拖动 → 松手收敛成单选
        self._drag_ids: Optional[list] = None    # 正在拖动调顺序的 jid
        self._drop_pos: Optional[int] = None     # 松手要插到 rest 序列的第几位

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setAutoFillBackground(False)
        self.scroll.setWidget(holder)
        outer.addWidget(self.scroll)
        self.root = QVBoxLayout(holder)
        self.root.setContentsMargins(26, 20, 26, 12)
        self.root.setSpacing(14)

        # 头部 + 工具条
        head = QHBoxLayout()
        head.setSpacing(10)
        box = QVBoxLayout()
        box.setSpacing(4)
        box.addWidget(label(t("批量输出"), "h1"))
        head.addLayout(box, 1)
        self.btn_add = QPushButton(t("添加文本"))
        self.btn_add.setObjectName("ghost")
        self.btn_paste = QPushButton(t("新建内容"))
        self.btn_paste.setObjectName("ghost")
        self.btn_clear = QPushButton(t("清空列表"))
        self.btn_clear.setObjectName("ghost")
        # 开始 / 暂停合成一个按钮：常态「开始任务」，跑起来鼠标移上去变「暂停任务」，点一下停掉当前这篇
        self.btn_start = QPushButton(t("开始任务"))
        self.btn_start.setObjectName("primary")      # 只有主操作走渐变
        self.btn_start.setToolTip(t("按顺序把等待中的任务跑完"))
        self._btn_hover = False
        self.btn_start.installEventFilter(self)
        for b in (self.btn_add, self.btn_paste, self.btn_clear, self.btn_start):
            b.setFixedHeight(38)
            b.setCursor(Qt.PointingHandCursor)
            head.addWidget(b)
        self.root.addLayout(head)

        self.btn_add.clicked.connect(self.add_files)
        self.btn_paste.clicked.connect(self.paste_text)
        self.btn_clear.clicked.connect(self.clear_done)
        self.btn_start.clicked.connect(self._start_or_stop)

        # 汇总条：左「进度四态」— 中「稿量 / 剩余时间」— 右「实测吞吐 + 选中提示」
        # 六项等分铺开（列间一条细竖线），比原来挤在左边、右边一大片空白顺眼
        self.summary = Card(margins=(20, 12, 18, 12), spacing=0)
        row = QHBoxLayout()
        row.setSpacing(0)
        self.stat_labels = {}
        self.stat_units = {}

        def _sep():
            box = QWidget()
            v = QVBoxLayout(box)
            v.setContentsMargins(10, 0, 10, 0)
            v.setSpacing(0)
            line = QFrame()
            line.setObjectName("statSep")
            line.setFixedSize(1, 30)
            v.addWidget(line, 0, Qt.AlignVCenter)
            box.setFixedWidth(21)
            return box

        def _metric(cap, unit, prefix=""):
            box = QWidget()
            cell = QVBoxLayout(box)
            cell.setContentsMargins(0, 0, 0, 0)
            cell.setSpacing(2)
            cell.addWidget(label(t(cap), "tiny"))
            line = QHBoxLayout()
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(3)
            if prefix:
                line.addWidget(label(t(prefix), "statUnit"), 0, Qt.AlignBottom)
            val = label("—", "statValue")
            u = label(t(unit), "statUnit")
            line.addWidget(val, 0, Qt.AlignBottom)
            line.addWidget(u, 0, Qt.AlignBottom)
            line.addStretch(1)
            cell.addLayout(line)
            self.stat_labels[cap] = val
            self.stat_units[cap] = u
            return box

        groups = (("排队中", "篇", ""), ("推理中", "篇", ""), ("已完成", "篇", ""),
                  ("失败", "篇", ""), ("总字数", "字", ""), ("预计剩余", "分钟", "约"))
        for i, (cap, unit, pre) in enumerate(groups):
            if i:
                row.addWidget(_sep())
            row.addWidget(_metric(cap, unit, pre), 1, Qt.AlignVCenter)
        self.lb_tput = label("", "pill")          # 实测吞吐（字/秒），比固定估算可信
        row.addWidget(self.lb_tput, 0, Qt.AlignVCenter)
        row.setContentsMargins(0, 0, 0, 0)
        self.summary.box.addLayout(row)
        self.root.addWidget(self.summary)

        # 列表（整块支持把 txt 直接拖进来，空白处可拖框多选）
        self.drop_zone = _DropZone(self)
        zone = QVBoxLayout(self.drop_zone)
        zone.setContentsMargins(0, 0, 0, 0)
        zone.setSpacing(8)
        self.list_box = QVBoxLayout()
        self.list_box.setSpacing(8)
        zone.addLayout(self.list_box)
        self.empty = label(t("队列是空的 —— 点右上「添加文本」，或把 .txt 稿子直接拖到这个区域"), "hint")
        self.empty.setAlignment(Qt.AlignCenter)
        self.empty.setMinimumHeight(140)
        zone.addWidget(self.empty)
        zone.addStretch(1)
        self.root.addWidget(self.drop_zone, 1)

        # 拖动调顺序时的插入指示线（贴在行与行的空隙里）
        self._drag_line = QWidget(self.drop_zone)
        self._drag_line.setObjectName("dropLine")
        self._drag_line.setAttribute(Qt.WA_StyledBackground, True)
        self._drag_line.hide()

        # 拖动时跟着鼠标的长条悬浮窗（这一行的快照，鼠标没松开就能看见搬的是哪条）
        self._ghost = DragGhost(self.drop_zone)
        # 行内波形：跑完的任务才有 wav，峰值后台算、算好一个填一行
        self._wave_worker: Optional[wavecache.WaveWorker] = None
        self._wave_pending: set = set()
        self._dur_probe = None
        self._dur_pending: set = set()
        # 点行内波形试听时，高亮跟着声音走（别让高亮留在上一条）
        PLAYER.stateChanged.connect(self._on_play_state)
        PLAYER.pathTouched.connect(self._focus_playing)
        # 播着的时候每 60ms 刷一次行内波形的已播段（作品库是同一套节奏）
        self._pos_timer = QTimer(self)
        self._pos_timer.setInterval(60)
        self._pos_timer.timeout.connect(self._on_play_pos)

        # Del 直接删掉选中的任务（从软件里移除）
        sc = QShortcut(QKeySequence(Qt.Key_Delete), self)
        sc.setContext(Qt.WidgetWithChildrenShortcut)
        sc.activated.connect(self.delete_selected)
        # 队列页快捷键：Ctrl+Enter 开始/继续、F2 改音色、Ctrl+R 重试选中
        for seq, slot in ((QKeySequence("Ctrl+Return"), self.start_queue),
                          (QKeySequence("Ctrl+Enter"), self.start_queue),
                          (QKeySequence(Qt.Key_F2), self.setup_selected),
                          (QKeySequence("Ctrl+R"), self.retry_selected),
                          (QKeySequence.SelectAll, self._select_all_shortcut)):
            sc2 = QShortcut(seq, self)
            sc2.setContext(Qt.WidgetWithChildrenShortcut)
            sc2.activated.connect(slot)

        self.rebuild()

    # --- 默认设置 ---
    def _default_setup(self) -> tuple:
        mode = str(self.config.get("last_mode", "精品音色"))
        if mode not in MODES:
            mode = "精品音色"
        payload = {"language": self.config.get("language", "Auto")}
        if mode == "精品音色":
            payload["speaker"] = self.config.get("preset.speaker", "Vivian")
        elif mode == "声音设计":
            payload["instruct"] = ""
        nat = int(self.config.get("preset.naturalness",
                                  self.config.get("design.naturalness", 70)) or 70)
        derived = naturalness_values(nat)
        values = {"speed": 1.0, "naturalness": nat,
                  "temperature": derived["temperature"],
                  "subtalker_temperature": derived["subtalker_temperature"],
                  "seg_gap_ms": derived["seg_gap_ms"]}
        params = {k: self.config.get(k) for k in
                  ("top_p", "top_k", "max_new_tokens", "repetition_penalty")}
        params["temperature"] = derived["temperature"]
        params["subtalker_temperature"] = derived["subtalker_temperature"]
        return mode, payload, params, values

    def _export_opts(self) -> dict:
        return {"fmt": self.config.get("export_fmt", "wav24"),
                "bitrate": self.config.get("export_bitrate", "320k"),
                "sample_rate": int(self.config.get("export_sr", 0) or 0),
                "loudness": self.config.get("export_loudness", "-16")}

    # --- 增稿 ---
    def add_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "添加配音稿", "", TXT_FILTER)
        if not files:
            return
        self._add_paths(files)

    def _add_paths(self, files) -> int:
        """把一批文件读成任务加进队列；返回真正加进去的数量。"""
        mode, payload, params, values = self._default_setup()
        added = 0
        skipped = 0
        for f in files:
            try:
                text = read_text_file(f)
            except Exception as e:
                log(f"读取失败 {f}: {e}")
                skipped += 1
                continue
            if not text.strip():
                skipped += 1
                continue
            self.mgr.add(Path(f).name, text, mode, payload, params, values, self._export_opts())
            added += 1
        if added:
            msg = f"已加入 {added} 个任务（音色：{mode}，可在每行点「音色」单篇改）"
        else:
            msg = "没有可用的文本：拖进来的文件是空的或读不出来"
        if skipped and added:
            msg += f"；{skipped} 个跳过（空文件或读取失败）"
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 3200)
        return added

    # --- 拖入 txt ---
    @staticmethod
    def _txt_paths(mime) -> list:
        if not mime or not mime.hasUrls():
            return []
        out = []
        for u in mime.urls():
            if not u.isLocalFile():
                continue
            p = Path(u.toLocalFile())
            if p.is_file() and p.suffix.lower() in (".txt", ".md", ".text"):
                out.append(str(p))
        return out

    def _drag_hint(self, on: bool):
        self.drop_zone.setProperty("drag", "true" if on else "false")
        repolish(self.drop_zone)
        if not self.mgr.jobs:
            self.empty.setText(t("松手就加进队列") if on
                               else t("队列是空的 —— 点右上「添加文本」，或把 .txt 稿子直接拖到这个区域"))

    def dragEnterEvent(self, e):
        if self._txt_paths(e.mimeData()):
            e.acceptProposedAction()
            self._drag_hint(True)
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        if self._txt_paths(e.mimeData()):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragLeaveEvent(self, e):
        self._drag_hint(False)
        super().dragLeaveEvent(e)

    def dropEvent(self, e):
        files = self._txt_paths(e.mimeData())
        self._drag_hint(False)
        if not files:
            e.ignore()
            return
        e.acceptProposedAction()
        self._add_paths(files)

    def paste_text(self):
        dlg = PasteDialog(self)
        if dlg.exec() != QDialog.Accepted:
            return
        name, text = dlg.values()
        mode, payload, params, values = self._default_setup()
        self.mgr.add(name, text, mode, payload, params, values, self._export_opts())
        self.statusRequested.emit(t("已加入：{a}（{b} 字）", a=name, b=len(text)))

    # --- 操作 ---
    def _on_row_action(self, jid: str, action: str):
        job = self.mgr.get(jid)
        if job is None:
            return
        if action == "cancel":
            self.mgr.cancel(jid)
        elif action == "retry":
            self.mgr.retry(jid)
        elif action == "remove":
            self.mgr.remove(jid)
        elif action == "open":
            if job.path and Path(job.path).exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(job.path))
            else:
                self.statusRequested.emit(t("成品文件不在了，可能被移动或删除"))
        elif action == "setup":
            mode, payload, params, values = self._default_setup()
            dlg = JobSetupDialog(job.mode or mode, job.payload, job.values,
                                 title=f"改音色 · {job.name}", parent=self)
            if dlg.exec() != QDialog.Accepted:
                return
            new_mode, new_payload, new_values = dlg.result_setup()
            self.mgr.update_job_setup(jid, new_mode, new_payload, new_values)
            self.statusRequested.emit(t("已改音色：{a} → {b}", a=job.name, b=new_mode))
        elif action == "detail":
            self.show_error(job)
        elif action == "subtitle":
            self.export_subtitle(job)

    def show_error(self, job: Job):
        ErrorDialog(job, self).exec()

    def export_subtitle(self, job: Job):
        path = save_subtitle_dialog(self, job.path or job.name, job.segments)
        if not path:
            return
        msg = f"字幕已保存：{Path(path).name}"
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 3000)

    def start_queue(self):
        if self.mgr.paused:
            if self.mgr.resume():
                return
            self.sync()
            return
        if not self.mgr.start():
            self.sync()

    def pause_queue(self):
        if self.mgr.paused:               # 再点一下 = 继续
            if self.mgr.resume():
                return
            self.sync()
            return
        if not self.mgr.pause():
            self.sync()

    def _start_or_stop(self):
        """合并按钮的总入口：没在跑就开始，正在跑就停掉当前这一篇。"""
        if self.mgr.running and not self.mgr.paused:
            self.stop_current()
            return
        self.start_queue()

    def stop_current(self):
        """停止当前任务：先让队列别再接着跑下一篇，再把正在生成的这篇中断掉。"""
        if not self.mgr.running:
            return
        self.mgr.pause()
        cur = next((j for j in self.mgr.jobs if j.status == RUNNING), None)
        if cur is not None:
            self.mgr.cancel(cur.jid)
        self.sync()

    def eventFilter(self, obj, ev):
        """鼠标进/出「开始任务」按钮：跑任务时把文字换成「暂停任务」，样式提亮。"""
        if obj is getattr(self, "btn_start", None):
            if ev.type() == QEvent.Enter and not self._btn_hover:
                self._btn_hover = True
                self._update_toolbar()
            elif ev.type() == QEvent.Leave:
                self._btn_hover = False
                self._update_toolbar()
        return super().eventFilter(obj, ev)

    # --- 全选（Ctrl+A）
    def _select_all_shortcut(self):
        fw = QApplication.focusWidget()
        if isinstance(fw, (QLineEdit, QPlainTextEdit)):
            return                                  # 在输入框里按 Ctrl+A 是选文字
        self.select_all()

    def select_all(self):
        ids = [jid for jid in self._ids() if jid]
        if not ids:
            return
        self.selected = set(ids)
        self.anchor = 0
        self._apply_selection()
        msg = f"已全选 {len(ids)} 个任务（Del 移除 · Ctrl+R 重试选中）"
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 2600)

    def retry_selected(self):
        ids = [jid for jid in self._ids() if jid in self.selected]
        if not ids:
            self.statusRequested.emit(t("先选中要重试的任务"))
            return
        n = 0
        for jid in ids:
            job = self.mgr.get(jid)
            if job is not None and job.status in (FAILED, INTERRUPTED, CANCELLED):
                self.mgr.retry(jid)
                n += 1
        msg = f"已重新排队 {n} 篇" if n else t("选中的任务都不在可重试状态")
        self.statusRequested.emit(msg)
        if self.toast and n:
            self.toast.show_text(msg, 2400)

    def setup_selected(self):
        """F2：只对单篇打开「改音色」。"""
        ids = [jid for jid in self._ids() if jid in self.selected]
        if len(ids) != 1:
            self.statusRequested.emit(t("F2 改音色需要先选中一篇"))
            return
        self._on_row_action(ids[0], "setup")

    # --- 音色方案：把一套参数存下来，一次套到多篇 ---
    def _presets(self) -> list:
        return [dict(p) for p in (self.mgr.config.get("voice_presets") or [])
                if isinstance(p, dict) and p.get("name")]

    def _store_presets(self, items: list):
        self.mgr.config.set("voice_presets", list(items))
        self.mgr.config.save()

    def _editable_selected(self) -> list:
        out = []
        for jid in self._ids():
            job = self.mgr.get(jid)
            if job is not None and jid in self.selected and job.status != RUNNING and job.status != DONE:
                out.append(job)
        return out

    def _presets_menu(self) -> QMenu:
        """只搭菜单不弹（出图/自测用）。"""
        presets = self._presets()
        targets = self._editable_selected()
        m = QMenu(self)
        for p in presets:
            a = m.addAction(f"{p['name']} · {p.get('mode', '')}")
            a.setData(("apply", p.get("id")))
            a.setEnabled(bool(targets))
        if not presets:
            a = m.addAction(t("还没有方案：先把一篇的音色存下来"))
            a.setEnabled(False)
        m.addSeparator()
        a_save = m.addAction(t("把选中任务的音色存为方案…"))
        a_save.setData(("save", None))
        a_save.setEnabled(bool(targets))
        if presets:
            sub = m.addMenu("删除方案")
            for p in presets:
                sub.addAction(p["name"]).setData(("del", p.get("id")))
        return m

    def show_presets_menu(self):
        m = self._presets_menu()
        pos = self.btn_presets.mapToGlobal(QPoint(0, self.btn_presets.height() + 4))
        act = m.exec(pos)
        if act is None:
            return
        kind, pid = act.data() or (None, None)
        if kind == "apply":
            self.apply_preset(pid)
        elif kind == "save":
            self.save_preset()
        elif kind == "del":
            self.delete_preset(pid)

    def apply_preset(self, pid: str, only_job=None) -> int:
        preset = next((p for p in self._presets() if p.get("id") == pid), None)
        if preset is None:
            self.statusRequested.emit(t("这个方案已经不在了"))
            return 0
        targets = [only_job] if only_job is not None else self._editable_selected()
        targets = [j for j in targets if j is not None and j.status not in (RUNNING, DONE)]
        for job in targets:
            self.mgr.update_job_setup(job.jid, preset.get("mode", job.mode),
                                      preset.get("payload") or {}, preset.get("values") or {})
        if not targets:
            self.statusRequested.emit(t("先选中要套用的任务（正在跑和已完成的不动）"))
            return 0
        msg = f"已套用「{preset['name']}」到 {len(targets)} 篇"
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 2600)
        return len(targets)

    def save_preset(self):
        targets = self._editable_selected()
        if not targets:
            self.statusRequested.emit(t("先选中一篇要存下来的任务"))
            return
        job = targets[0]
        dlg = PresetNameDialog(job, self)
        if dlg.exec() != QDialog.Accepted:
            return
        name = dlg.name() or PresetNameDialog._guess_name(job)
        items = self._presets()
        items = [p for p in items if p.get("name") != name]      # 同名覆盖，不堆重复项
        items.append({"id": f"p{int(time.time() * 1000)}", "name": name,
                      "mode": job.mode, "payload": dict(job.payload or {}),
                      "values": dict(job.values or {}),
                      "created": time.strftime("%Y-%m-%d %H:%M")})
        self._store_presets(items)
        msg = f"已存下方案「{name}」，下次在「音色方案」里一键套用"
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 3000)

    def delete_preset(self, pid: str):
        items = self._presets()
        keep = [p for p in items if p.get("id") != pid]
        if len(keep) == len(items):
            return
        self._store_presets(keep)
        msg = "已删除该方案"
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 2000)

    def clear_done(self):
        n = self.mgr.clear_done()
        self.statusRequested.emit(f"已清掉 {n} 个已结束的任务" if n else t("没有可清理的任务"))

    def _on_pct(self, jid: str, pct: float):
        """段内平滑进度：只把数塞给那一行的进度条，不重建行（不然会闪）。"""
        row = self.rows.get(jid)
        if row is None:
            return
        if getattr(row.job, "status", "") != RUNNING:
            return
        row.job.pct = pct
        row.set_pct(pct)

    def _on_busy(self, busy: bool):
        self.busyChanged.emit(busy)
        self._update_toolbar()

    def _update_toolbar(self):
        """开始/暂停合并成一个按钮：文字与底色跟着队列状态走。"""
        running = self.mgr.running
        paused = self.mgr.paused
        waiting = sum(1 for j in self.mgr.jobs if j.status == WAITING)
        b = self.btn_start
        if running and not paused:
            # 跑任务时：文字直接就是「暂停任务」（不用悬停才出现），
            # 底色换暖金淡渐变、鼠标移上去由 :hover 自己加深一档
            b.setText(t("暂停任务"))
            b.setObjectName("gradRun")
            b.setEnabled(True)
            b.setToolTip(t("点一下停止当前任务，剩下的仍留在队列里，等下次开始再跑"))
        elif paused:
            b.setText(t("继续任务"))
            b.setObjectName("primary")
            b.setEnabled(True)
            b.setToolTip(t("接着跑剩下的等待项"))
        else:
            b.setText(t("开始任务"))
            b.setObjectName("primary")
            b.setEnabled(waiting > 0)
            b.setToolTip(t("按顺序把等待中的任务跑完"))
        repolish(b)
        self.btn_add.setEnabled(True)
        self.btn_clear.setEnabled(bool(self.mgr.jobs))

    # --- 选中 / 多选 / 框选 / Del ---
    def _ids(self) -> list:
        return [j.jid for j in self.mgr.jobs]

    def _apply_selection(self):
        for jid, row in self.rows.items():
            row.set_selected(jid in self.selected)

    def _on_play_state(self, playing: bool):
        """点行内波形试听：高亮跟到正在响的那一行，波形也跟着走（和作品库同一套）。"""
        self._sync_play_icons()          # 行尾播放键跟着变 ⏸ / ▶
        if playing:
            self._focus_playing(str(PLAYER.path or ""))
            self._pos_timer.start()
            self._on_play_pos()
            return
        self._pos_timer.stop()
        self._park_wave(str(PLAYER.path or ""))

    def _focus_playing(self, path: str):
        """试听哪一条，选中高亮就挪到那一行（听见的和看见的是同一行）。"""
        path = str(path or "")
        if not path:
            return
        for jid, row in self.rows.items():
            if getattr(row, "_wave_path", "") != path:
                continue
            if self.selected != {jid} or self._pending_single:
                self.selected = {jid}
                self._pending_single = None
                ids = self._ids()
                self.anchor = ids.index(jid) if jid in ids else None
                self._apply_selection()
            return

    def _playing_row_wave(self):
        path = str(PLAYER.path or "")
        if not path:
            return None
        for row in self.rows.values():
            w = getattr(row, "wave", None)
            if w is not None and getattr(row, "_wave_path", "") == path:
                return w
        return None

    def _on_play_pos(self):
        w = self._playing_row_wave()
        dur = float(PLAYER.duration or 0.0)
        if w is None or dur <= 0:
            return
        w.set_progress(min(1.0, max(0.0, PLAYER.position()) / dur), True)

    def _park_wave(self, path: str):
        """暂停停在原位（保留已播的青色），真停下/换片才抹回干净状态。"""
        if not path:
            return
        for row in self.rows.values():
            w = getattr(row, "wave", None)
            if w is None or getattr(row, "_wave_path", "") != path:
                continue
            dur = float(PLAYER.duration or 0.0)
            pos = float(PLAYER.position() or 0.0)
            if dur > 0 and pos > 0.02:
                w.set_progress(pos / dur, True)
            else:
                w.set_progress(0.0, False)
            return

    def _restore_wave_progress(self):
        """整页/整行重画后，正在播（或暂停在原位）的那条波形别丢了进度。"""
        if PLAYER.playing:
            self._on_play_pos()
        else:
            self._park_wave(str(PLAYER.path or ""))

    def _click_select(self, jid: str, mods):
        ids = self._ids()
        if jid not in ids:
            return
        i = ids.index(jid)
        ctrl = bool(mods & Qt.ControlModifier)
        shift = bool(mods & Qt.ShiftModifier)
        self._pending_single = None
        if shift and self.anchor is not None:
            a, b = sorted((self.anchor, i))
            rng = set(ids[a:b + 1])
            self.selected = (self.selected | rng) if ctrl else rng
        elif ctrl:
            self.selected = self.selected ^ {jid}
            self.anchor = i
        elif jid in self.selected and len(self.selected) > 1:
            # 按在多选里的一行上：先不收敛，等松手（没拖动就变单选，拖了就整组搬顺序）
            self._pending_single = jid
            self.anchor = i
        else:
            self.selected = {jid}
            self.anchor = i
        self.setFocus(Qt.MouseFocusReason)
        self._apply_selection()

    def _on_row_released(self, jid: str):
        """按下没拖动就松手：多选收敛成这一行（和资源管理器的行为一致）。"""
        if self._pending_single != jid:
            return
        self._pending_single = None
        self.selected = {jid}
        ids = self._ids()
        self.anchor = ids.index(jid) if jid in ids else None
        self._apply_selection()

    def clear_selection(self):
        if self.selected:
            self.selected.clear()
            self._apply_selection()

    def marquee_hit(self, rect, base):
        """框选过程中实时高亮命中的行（rect 是本区坐标）。"""
        hit = {jid for jid, row in self.rows.items() if rect.intersects(row.geometry())}
        self.selected = set(base) | hit
        self._apply_selection()

    def finish_marquee(self):
        ids = self._ids()
        pick = [jid for jid in ids if jid in self.selected]
        self.anchor = ids.index(pick[-1]) if pick else None

    # --- 按住行上下拖动：调整队列顺序（多选时整组搬） ---
    def _reorder_begin(self, jid: str):
        self._pending_single = None
        ids = self._ids()
        if jid not in ids:
            return
        if jid in self.selected and self.selected:
            moving = [x for x in ids if x in self.selected]
        else:
            self.selected = {jid}
            self._apply_selection()
            moving = [jid]
        self._drag_ids = moving
        self._drop_pos = None
        self._drag_line.setFixedHeight(3)
        self._drag_line.show()
        self._drag_line.raise_()
        # 悬浮窗内容：这条任务的名称 + 音色，整组搬时带「×N」
        job = self.mgr.get(jid)
        if job is not None:
            self._ghost.set_item(job.name, job.voice_text,
                                 f"×{len(moving)}" if len(moving) > 1 else "")

    def _ghost_follow(self, gpos):
        """长条悬浮窗实时跟着鼠标（略偏右下，右/下边不出列表区）。"""
        if self._ghost.width() <= 0:
            return
        pt = self.drop_zone.mapFromGlobal(gpos)
        gw, gh = self._ghost.width(), self._ghost.height()
        x = pt.x() + 18
        y = pt.y() - gh // 2
        x = max(2, min(x, self.drop_zone.width() - gw - 2))
        y = max(2, min(y, self.drop_zone.height() - gh - 2))
        self._ghost.move(x, y)
        self._ghost.show()
        self._ghost.raise_()

    def _reorder_move(self, gpos):
        if not self._drag_ids:
            return
        self._autoscroll(gpos)
        ids = self._ids()
        if not ids:
            return
        y = self.drop_zone.mapFromGlobal(gpos).y()
        idx = 0                                   # 要插到第几行之前（含拖动的行）
        for i, jid in enumerate(ids):
            row = self.rows.get(jid)
            if row is not None and y > row.geometry().center().y():
                idx = i + 1
        moving = set(self._drag_ids)
        rest = [x for x in ids if x not in moving]
        pos = idx - sum(1 for x in ids[:idx] if x in moving)
        self._drop_pos = max(0, min(pos, len(rest)))

        if idx <= 0:
            ly = self.rows[ids[0]].geometry().top() - 4
        elif idx >= len(ids):
            ly = self.rows[ids[-1]].geometry().bottom() + 4
        else:
            ly = self.rows[ids[idx]].geometry().top() - 5
        self._drag_line.setGeometry(2, ly, max(40, self.drop_zone.width() - 4), 3)
        self._ghost_follow(gpos)

    def _autoscroll(self, gpos):
        """拖到上下边缘时自己滚，免得长列表搬不动。"""
        vp = self.scroll.viewport()
        pt = vp.mapFromGlobal(gpos)
        bar = self.scroll.verticalScrollBar()
        if pt.y() < 34:
            bar.setValue(bar.value() - 14)
        elif pt.y() > vp.height() - 34:
            bar.setValue(bar.value() + 14)

    def _reorder_end(self):
        ids, pos = self._drag_ids or [], self._drop_pos
        self._drag_ids = None
        self._drop_pos = None
        self._drag_line.hide()
        self._ghost.hide()
        if not ids or pos is None:
            return
        if not self.mgr.reorder(ids, pos):
            return
        self.selected = set(ids)
        order = self._ids()
        self.anchor = order.index(ids[0]) if ids[0] in order else None
        self._apply_selection()
        msg = (f"已调整顺序：{len(ids)} 篇移到第 {pos + 1} 位" if len(ids) > 1
               else f"已调整顺序：{getattr(self.mgr.get(ids[0]), 'name', '任务')} → 第 {pos + 1} 位")
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 2400)

    def delete_selected(self):
        ids = [jid for jid in self._ids() if jid in self.selected]
        if not ids:
            return
        self.anchor = None
        n = self._remove_ids(ids)
        msg = f"已从队列移除 {n} 个任务"
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 2600)

    def _remove_ids(self, ids) -> int:
        """按 id 批量移除（跑着的会先取消），返回实际移除数量。"""
        ids = [jid for jid in ids if jid]
        if not ids:
            return 0
        self.selected.difference_update(ids)
        self.mgr.blockSignals(True)
        try:
            for jid in ids:
                self.mgr.remove(jid)
        finally:
            self.mgr.blockSignals(False)
        self.rebuild()
        return len(ids)

    # --- 右键菜单：改音色 / 复制音色 / 粘贴音色 / 重置 / 移除 ---
    def _voice_desc(self, job: Job) -> str:
        """「精品音色 · Vivian · 中文」这种短描述（去掉末尾字数）。"""
        parts = job.voice_text.split(" · ")
        return " · ".join(parts[:-1]) if len(parts) > 1 else job.voice_text

    def _menu_targets(self, jid: str) -> list:
        """右键作用对象：点在未选中的行上就单选它，点在多选里就整组生效。"""
        ids = self._ids()
        if jid not in self.selected:
            self.selected = {jid}
            self.anchor = ids.index(jid) if jid in ids else None
            self._apply_selection()
        return [j for j in self.mgr.jobs if j.jid in self.selected]

    def _build_menu(self, jid: str) -> Optional[QMenu]:
        """拼出这一行的右键菜单（改音色 / 复制音色 / 粘贴音色 / 重置 / 移除）。"""
        job = self.mgr.get(jid)
        if job is None:
            return None
        targets = self._menu_targets(jid)
        live = [j for j in targets if j.status != RUNNING]
        m = QMenu(self)
        a_setup = m.addAction(t("改音色…"))
        a_setup.setEnabled(job.status != RUNNING)
        presets = self._presets()
        if presets:
            sub = m.addMenu("套用音色方案")
            sub.setEnabled(job.status != RUNNING)
            for p in presets:
                a = sub.addAction(p["name"])
                a.setData(("preset", p.get("id")))
        a_save = m.addAction(t("存为音色方案…"))
        a_save.setEnabled(bool(self._editable_selected()))
        if presets:
            sub_del = m.addMenu("删除音色方案")
            for p in presets:
                sub_del.addAction(p["name"]).setData(("preset_del", p.get("id")))
        if job.status == FAILED:
            m.addAction(t("查看错误详情…"))
            if job.error:
                m.addAction(t("复制错误信息"))
        if job.status == DONE and job.path:
            m.addSeparator()
            m.addAction(t("打开音频文件"))
            m.addAction(t("打开文件目录"))
        if job.status == DONE and job.segments:
            m.addAction(t("导出字幕…"))
        m.addSeparator()
        m.addAction(t("复制音色"))
        a_paste = m.addAction(t("粘贴音色"))
        a_paste.setEnabled(bool(self._voice_clip) and bool(live))
        m.addSeparator()
        a_reset = m.addAction(t("重置"))
        a_reset.setEnabled(bool(live))
        a_retry = m.addAction(t("重试失败项"))
        a_retry.setEnabled(any(j.status in (FAILED, INTERRUPTED) for j in self.mgr.jobs))
        m.addSeparator()
        m.addAction(t("移除"))
        m.targets, m.live, m.job = targets, live, job      # 这次的作用对象
        return m

    def _row_menu(self, jid: str, gpos):
        m = self._build_menu(jid)
        if m is None:
            return
        picked = self._popup(m, gpos)
        targets, live, job = m.targets, m.live, m.job
        m.deleteLater()
        if picked is None:
            return
        text = picked.text()
        data = picked.data()
        if isinstance(data, tuple) and data[0] == "preset":
            self.apply_preset(data[1], only_job=job)
            return
        if isinstance(data, tuple) and data[0] == "preset_del":
            self.delete_preset(data[1])
            return
        if text == "改音色…":
            self._on_row_action(jid, "setup")
        elif text == "存为音色方案…":
            self.save_preset()
        elif text == "打开音频文件":
            self._on_row_action(jid, "open")
        elif text == "打开文件目录":
            p = job.path or ""
            folder = str(Path(p).parent) if p else ""
            if folder and Path(folder).exists():
                QDesktopServices.openUrl(QUrl.fromLocalFile(folder))
            else:
                self.statusRequested.emit(t("成品目录不在了，可能被移动或删除"))
        elif text == "查看错误详情…":
            self.show_error(job)
        elif text == "复制错误信息":
            QApplication.clipboard().setText(job.error or "")
            msg = "错误信息已复制"
            self.statusRequested.emit(msg)
            if self.toast:
                self.toast.show_text(msg, 2000)
        elif text == "导出字幕…":
            self.export_subtitle(job)
        elif text == "重试失败项":
            self.mgr.retry_failed()
        elif text == "复制音色":
            self._copy_voice(job)
        elif text == "粘贴音色":
            self._paste_voice(job, live, len(targets) > 1)
        elif text == "重置":
            self._reset_voice(live, len(targets) > 1)
        elif text == "移除":
            self.anchor = None
            n = self._remove_ids([j.jid for j in targets])
            msg = f"已从队列移除 {n} 个任务"
            self.statusRequested.emit(msg)
            if self.toast:
                self.toast.show_text(msg, 2600)

    def _popup(self, menu: QMenu, gpos):
        """独立一层，方便测试里替换成「自动点某一项」。"""
        return menu.exec(gpos)

    def _copy_voice(self, job: Job):
        self._voice_clip = {"mode": job.mode,
                            "payload": dict(job.payload),
                            "values": dict(job.values),
                            "params": dict(job.params),
                            "desc": self._voice_desc(job)}
        msg = f"已复制音色：{self._voice_clip['desc']}"
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 2800)

    def _paste_voice(self, job: Job, live: list, multi: bool):
        clip = self._voice_clip
        if not clip or not live:
            return
        for j in live:
            self.mgr.update_job_setup(j.jid, clip["mode"], clip["payload"],
                                      clip["values"], clip["params"])
        msg = (f"已把音色粘贴到 {len(live)} 篇：{clip['desc']}" if multi
               else f"已粘贴音色：{job.name} → {clip['desc']}")
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 2800)

    def _reset_voice(self, live: list, multi: bool):
        if not live:
            return
        mode, payload, params, values = self._default_setup()
        for j in live:
            self.mgr.update_job_setup(j.jid, mode, payload, values, params)
        msg = (f"已把 {len(live)} 篇音色重置为默认（{mode}）" if multi
               else f"已重置为默认音色：{live[0].name} → {mode}")
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 2600)

    # --- 重绘：结构变了才整页重建，只有一行变化就只换那一行 ---
    def _make_row(self, job: Job) -> JobRow:
        row = JobRow(job)
        row.action.connect(self._on_row_action)
        row.clicked.connect(self._click_select)
        row.released.connect(self._on_row_released)
        row.menuRequested.connect(self._row_menu)
        row.dragStarted.connect(self._reorder_begin)
        row.dragMoved.connect(self._reorder_move)
        row.dragFinished.connect(self._reorder_end)
        row.set_selected(job.jid in self.selected)
        return row

    def _replace_row(self, job: Job, sig: tuple):
        ids = [j.jid for j in self.mgr.jobs]
        if job.jid not in ids:
            return
        old = self.rows.get(job.jid)
        new = self._make_row(job)
        self.list_box.insertWidget(ids.index(job.jid), new)
        if old is not None:
            old.setParent(None)
            old.deleteLater()
        self.rows[job.jid] = new
        self._sig[job.jid] = sig
        new.show()

    def sync(self):
        """mgr.changed 的常规入口：只重画真正变了的那几行。

        队列跑起来后每段都会发一次变化，整页重建会一直重建全部行
        （行多、字多时肉眼能看出卡顿），这里按签名比对，通常只换 1 行。
        """
        ids = [j.jid for j in self.mgr.jobs]
        if ids != list(self.rows.keys()):
            self.rebuild()
            return
        for job in self.mgr.jobs:
            sig = self._job_sig(job)
            if self._sig.get(job.jid) != sig:
                self._replace_row(job, sig)
        self.empty.setVisible(not self.mgr.jobs)
        self._prime_waves()
        self._prime_durs()
        self._apply_selection()
        self._restore_wave_progress()
        self._sync_play_icons()
        self._refresh_summary()

    @staticmethod
    def _job_sig(job: Job) -> tuple:
        return (job.status, job.seg_done, job.seg_total, job.elapsed_text, job.error,
                getattr(job, "tries", 0), job.mode, job.path,
                job.status == DONE and not job.segments)

    def rebuild(self):
        while self.list_box.count():
            item = self.list_box.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

        jobs = self.mgr.jobs
        self.rows = {}
        self._sig = {}
        self.selected &= {j.jid for j in jobs}
        if self.anchor is not None and self.anchor >= len(jobs):
            self.anchor = None
        for job in jobs:
            row = self._make_row(job)
            self.list_box.addWidget(row)
            self.rows[job.jid] = row
            self._sig[job.jid] = row.sig()
        self.empty.setVisible(not jobs)
        if self._drag_ids is None:
            self._drag_line.hide()
            self._ghost.hide()
        self._prime_waves()
        self._prime_durs()
        self._apply_selection()
        self._restore_wave_progress()
        self._sync_play_icons()
        self._refresh_summary()

    def _sync_play_icons(self):
        """行尾播放键三态：没在响=▶ 试听，正在响=⏸ 暂停，停在中途=▶ 继续。"""
        path = str(PLAYER.path) if PLAYER.path else ""
        playing = bool(PLAYER.playing)
        pos = float(PLAYER.position() or 0.0)
        for row in self.rows.values():
            b = getattr(row, "btn_play", None)
            if b is None:
                continue
            p = getattr(row, "_wave_path", "") or ""
            on = playing and p == path
            b.setIcon(glyph_icon("pause" if on else "play", C["accent"], 14))
            b.setToolTip(t("暂停") if on else (t("继续") if (p == path and pos > 0.02) else t("试听")))

    # --- 行内波形（跑完的任务才有 wav）
    def _prime_waves(self):
        missing = []
        for row in self.rows.values():
            w = getattr(row, "wave", None)
            path = getattr(row, "_wave_path", "")
            if w is not None and path and not w.has_data() and path not in self._wave_pending:
                missing.append(path)
        if not missing:
            return
        self._wave_pending |= set(missing)
        worker = wavecache.WaveWorker(missing, parent=self)
        worker.one.connect(self._on_wave)
        worker.finished.connect(lambda w=worker: self._drop_worker(w))
        self._wave_worker = worker
        worker.start()

    def _drop_worker(self, worker):
        if self._wave_worker is worker:
            self._wave_worker = None
        worker.deleteLater()

    def _on_wave(self, path: str, peaks):
        path = str(path)
        self._wave_pending.discard(path)
        for row in self.rows.values():
            w = getattr(row, "wave", None)
            if w is not None and getattr(row, "_wave_path", "") == path:
                w.set_peaks(peaks)

    # --- 波形尾那段时长（和作品库同一套：先读缓存，缺了后台补）
    def _prime_durs(self):
        missing = []
        for row in self.rows.values():
            lb = getattr(row, "lb_dur", None)
            path = getattr(row, "_dur_path", "")
            if lb is not None and path and lb.text() == "…" and path not in self._dur_pending:
                missing.append(path)
        if not missing:
            return
        self._dur_pending |= set(missing)
        from .pages import DurProbe      # 延迟导入：pages 运行时若已加载则直接复用
        probe = DurProbe(missing, parent=self)
        probe.one.connect(self._on_dur)
        probe.finished.connect(lambda p=probe: self._drop_dur_probe(p))
        self._dur_probe = probe
        probe.start()

    def _drop_dur_probe(self, probe):
        if self._dur_probe is probe:
            self._dur_probe = None
        probe.deleteLater()

    def _on_dur(self, path: str, sec: float):
        path = str(path)
        self._dur_pending.discard(path)
        for row in self.rows.values():
            lb = getattr(row, "lb_dur", None)
            if lb is not None and getattr(row, "_dur_path", "") == path:
                lb.setText(fmt_time(sec))

    def _set_stat(self, cap: str, value, live: bool = False):
        """写一项指标：数字单独放、单位固定小字；0 弱化，正在跑的那项走强调色。"""
        lb = self.stat_labels.get(cap)
        if lb is None:
            return
        unit = self.stat_units.get(cap)
        txt = str(value)
        lb.setText(txt)
        zero = (txt in ("0", "—", "")) or (not txt.strip())
        if lb.property("zero") != zero:
            lb.setProperty("zero", zero)
            repolish(lb)
        if lb.property("live") != live:
            lb.setProperty("live", live)
            repolish(lb)
        if unit is not None and unit.property("live") != live:
            unit.setProperty("live", live)
            repolish(unit)

    def _refresh_summary(self):
        c = self.mgr.counts()
        running = c.get(RUNNING, 0)
        self._set_stat("排队中", c.get(WAITING, 0))
        self._set_stat("推理中", running, live=bool(running))
        self._set_stat("已完成", c.get(DONE, 0))
        self._set_stat("失败", c.get(FAILED, 0) + c.get(INTERRUPTED, 0))
        self._set_stat("总字数", f"{self.mgr.total_chars():,}")
        left = self.mgr.remaining_sec()
        self._set_stat("预计剩余", f"{max(1, round(left / 60))}" if left else "—")
        cps = self.mgr.throughput()
        self.lb_tput.setText(t("实测 {a} 字/秒", a=f"{cps:.1f}") if cps else "")
        self.lb_tput.setVisible(bool(cps))
        self._update_toolbar()


# ---------------------------------------------------------------- 导出面板
class _ChipRow(QFrame):
    """一排可选 chip：选中态走主题 accent 描边 + 淡底（#chip[on="true"]）。"""

    changed = Signal(int)

    def __init__(self, items, cols: int = 0, idx: int = 0, parent=None):
        super().__init__(parent)
        self.btns = []
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(6)
        for i, text in enumerate(items):
            b = Chip(text)
            b.setCursor(Qt.PointingHandCursor)
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            b.clicked.connect(lambda _=False, i=i: self.select(i))
            if cols > 0:
                grid.addWidget(b, i // cols, i % cols)
            else:
                grid.addWidget(b, 0, i)
            self.btns.append(b)
        self._i = -1
        self.select(idx, emit=False)

    def current(self) -> int:
        return max(0, self._i)

    def select(self, i: int, emit: bool = True):
        i = max(0, min(i, len(self.btns) - 1))
        if i == self._i:
            return
        self._i = i
        for k, b in enumerate(self.btns):
            b.setProperty("on", "true" if k == i else "false")
            repolish(b)
        if emit:
            self.changed.emit(i)


class ExportDialog(QDialog):
    """把一个 wav 导成指定规格的成品（V5 布局：左预览 + 右 chip 组 + 底部通栏主按钮）。"""

    def __init__(self, wav_path: str, config: Config, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("导出音频"))
        self.setMinimumWidth(720)
        self.setStyleSheet(f"QDialog{{background:{C['card']};}}")
        self.wav = wav_path
        self.config = config
        try:
            self.sec = probe_duration(wav_path)
        except Exception:
            self.sec = 0.0

        # 预览块配色固定走深色，两种主题下都当"成品画面"看
        pv_bg = "#0C1117"
        pv_line = "#1D2530"
        pv_text = "#E8EDF4"
        pv_sub = "#8D97A6"

        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(label(t("导出音频"), "h1"))
        head.addStretch(1)
        head.addWidget(label(t("成品预览"), "tiny"))
        v.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)
        v.addLayout(body)

        # --- 左：预览块 ---
        prev = QFrame()
        prev.setObjectName("exportPrev")
        prev.setFixedWidth(316)
        prev.setStyleSheet(
            f"QFrame#exportPrev{{background:{pv_bg};border:1px solid {pv_line};"
            "border-radius:12px;}")
        pv = QVBoxLayout(prev)
        pv.setContentsMargins(14, 12, 14, 12)
        pv.setSpacing(8)

        pv_top = QHBoxLayout()
        pv_top.setSpacing(8)
        self._prev_name = _short_stem(Path(wav_path).stem)
        self.lb_prev_name = QLabel(self._prev_name)
        self.lb_prev_name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lb_prev_name.setMinimumWidth(0)
        self.lb_prev_name.setStyleSheet(
            f"color:{pv_sub};font-size:11px;background:transparent;border:none;")
        pv_top.addWidget(self.lb_prev_name, 1)
        sr_lb = QLabel("24 kHz")
        sr_lb.setStyleSheet(
            f"color:{C['accent']};font-size:11px;font-weight:700;"
            "background:transparent;border:none;")
        pv_top.addWidget(sr_lb)
        pv.addLayout(pv_top)

        self.wave = Waveform(96)
        self.wave.setMinimumHeight(96)
        self.wave.set_bare(True)
        self.wave.set_accent(C["accent"])
        self.wave.set_placeholder("读不到波形，导出不受影响")
        try:
            self.wave.set_audio(wav_path, 24000)
            self.wave.set_position(self.sec)
        except Exception:
            pass
        pv.addWidget(self.wave, 1)

        pv_bot = QHBoxLayout()
        pv_bot.setSpacing(8)
        lb_dur = QLabel(fmt_time(self.sec))
        lb_dur.setStyleSheet(
            f"color:{pv_text};font-size:15px;font-weight:700;"
            "background:transparent;border:none;")
        pv_bot.addWidget(lb_dur)
        pv_bot.addStretch(1)
        self.lb_prev_spec = QLabel("")
        self.lb_prev_spec.setStyleSheet(
            f"color:{pv_sub};font-size:11px;background:transparent;border:none;")
        pv_bot.addWidget(self.lb_prev_spec)
        pv.addLayout(pv_bot)
        body.addWidget(prev)

        # --- 右：参数 chip 组 ---
        right = QVBoxLayout()
        right.setSpacing(7)
        body.addLayout(right, 1)

        def cap(text):
            lb = QLabel(text)
            lb.setStyleSheet(
                f"color:{C['sub2']};font-size:11.5px;font-weight:700;"
                "background:transparent;border:none;")
            right.addWidget(lb)
            return lb

        cap("格式")
        self.chip_fmt = _ChipRow([f[1] for f in EXPORT_FORMATS], cols=2)
        right.addWidget(self.chip_fmt)
        self.lb_fmt = label("", "tiny")
        self.lb_fmt.setWordWrap(True)
        right.addWidget(self.lb_fmt)

        self.lb_bit = cap("MP3 码率")
        self.chip_bit = _ChipRow([b[1] for b in MP3_BITRATES])
        right.addWidget(self.chip_bit)

        cap_sr = cap("采样率")
        cap_sr.setToolTip(t("重采样只解决播放器兼容，不会增加细节"))
        self.chip_sr = _ChipRow([s[1] for s in SAMPLE_RATES])
        right.addWidget(self.chip_sr)

        cap("响度（EBU R128）")
        self.chip_loud = _ChipRow([x[1] for x in LOUDNESS_PRESETS], cols=2, idx=1)
        right.addWidget(self.chip_loud)

        cap("峰值上限")
        self.chip_peak = _ChipRow([p[1] for p in PEAK_PRESETS])
        right.addWidget(self.chip_peak)

        cap("文件名")
        self.ed_name = QLineEdit(Path(wav_path).stem)
        self.ed_name.setObjectName("entry")
        self.ed_name.setFixedHeight(32)
        right.addWidget(self.ed_name)
        right.addStretch(1)

        for s in (self.chip_fmt, self.chip_sr, self.chip_loud, self.chip_peak, self.chip_bit):
            s.changed.connect(self._sync)

        # --- 底部：体积/编码器 + 通栏主按钮 ---
        info = QHBoxLayout()
        info.setSpacing(10)
        self.lb_est = label("", "tiny")
        info.addWidget(self.lb_est, 1)
        self.lb_ff = label("", "tiny")
        self.lb_ff.setWordWrap(False)
        info.addWidget(self.lb_ff)
        v.addLayout(info)

        self.lb_msg = label("", "tiny")
        self.lb_msg.setWordWrap(True)
        v.addWidget(self.lb_msg)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        b_cancel = QPushButton(t("取消"))
        b_cancel.setObjectName("ghost")
        b_cancel.setFixedHeight(42)
        b_cancel.setFixedWidth(96)
        b_cancel.clicked.connect(self.reject)
        self.btn_go = QPushButton(t("导出音频"))
        self.btn_go.setObjectName("primary")
        self.btn_go.setFixedHeight(42)
        self.btn_go.clicked.connect(self._export)
        foot.addWidget(b_cancel)
        foot.addWidget(self.btn_go, 1)
        v.addLayout(foot)

        self.out_path = ""
        self._sync()

    # --- 选项 ---
    def _fit_prev_name(self):
        """预览块标题过长时中间省略，避免顶到右侧采样率角标。"""
        w = max(80, self.lb_prev_name.width())
        fm = self.lb_prev_name.fontMetrics()
        self.lb_prev_name.setText(fm.elidedText(self._prev_name, Qt.ElideMiddle, w))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_prev_name()

    def _fmt(self) -> str:
        return EXPORT_FORMATS[self.chip_fmt.current()][0]

    def _fmt_name(self) -> str:
        return EXPORT_FORMATS[self.chip_fmt.current()][1]

    def _sync(self, *_):
        fmt = self._fmt()
        is_mp3 = fmt == "mp3"
        self.lb_bit.setVisible(is_mp3)
        self.chip_bit.setVisible(is_mp3)
        self.lb_fmt.setText(EXPORT_FORMATS[self.chip_fmt.current()][2])
        sr = SAMPLE_RATES[self.chip_sr.current()][0] or 24000
        bitrate = MP3_BITRATES[self.chip_bit.current()][0]
        size = estimate_export_bytes(self.sec, fmt, sr, bitrate)
        mb = size / 1024 / 1024
        self.lb_est.setText(
            f"预计 {mb:.1f} MB · 时长 {fmt_time(self.sec)}"
            + (f" · MP3 {bitrate}" if is_mp3 else ""))
        sr_txt = SAMPLE_RATES[self.chip_sr.current()][1].replace(" 原生", "")
        self.lb_prev_spec.setText(f"{mb:.1f} MB · {self._fmt_name()} · {sr_txt}")
        ff = ffmpeg_path()
        if ff:
            self.lb_ff.setText(t("编码器：{a}（libmp3lame / loudnorm 可用）", a=Path(ff).name))
        else:
            self.lb_ff.setText(t("没找到 ffmpeg：MP3 降到内置编码器（约 96 kbps），响度归一跳过"))
        self._fit_prev_name()

    def _export(self):
        fmt = self._fmt()
        bitrate = MP3_BITRATES[self.chip_bit.current()][0]
        sr = SAMPLE_RATES[self.chip_sr.current()][0]
        loud = LOUDNESS_PRESETS[self.chip_loud.current()][0]
        peak = PEAK_PRESETS[self.chip_peak.current()][0]
        name = self.ed_name.text().strip() or Path(self.wav).stem
        out_dir = self.config.get("output_dir")
        self.btn_go.setEnabled(False)
        self.lb_msg.setText(t("正在导出…"))
        try:
            self.out_path = export_audio_file(
                self.wav, str(Path(out_dir) / name), fmt=fmt, bitrate=bitrate,
                sample_rate=sr, loudness=loud, peak_db=peak)
            self.lb_msg.setText(t("已导出：{a}", a=Path(self.out_path).name))
            self.config.set("export_fmt", fmt)
            self.config.set("export_bitrate", bitrate)
            self.config.set("export_sr", sr)
            self.config.set("export_loudness", loud)
            self.config.save()
            self.accept()
        except Exception as e:
            log("导出失败：\n" + traceback.format_exc())
            self.lb_msg.setText(t("导出失败：{a}", a=e))
        finally:
            self.btn_go.setEnabled(True)


# ---------------------------------------------------------------- 批量导出（作品库多选）
def _batch_target(out_dir: Path, stem: str, fmt: str) -> Path:
    """批量导出的落点：WAV 会在原名后加位深后缀，绝不覆盖作品库里的原始 wav。"""
    ext = {"wav24": ".wav", "wav16": ".wav", "flac24": ".flac", "mp3": ".mp3"}.get(fmt, ".wav")
    name = _short_stem(stem)
    if ext == ".wav":
        name += "_24bit" if fmt == "wav24" else "_16bit"
    dst = out_dir / f"{name}{ext}"
    n = 2
    while dst.exists():
        dst = out_dir / f"{name}-{n}{ext}"
        n += 1
    return dst


class _BatchExportWorker(QThread):
    """一串 wav 依次转格式；跑在后台，界面只收进度，不卡。"""

    tick = Signal(int, int, str)
    done_all = Signal(int, list)

    def __init__(self, paths, config, fmt, bitrate, sample_rate, loudness, peak_db, parent=None):
        super().__init__(parent)
        self.paths = list(paths)
        self.config = config
        self.fmt = fmt
        self.bitrate = bitrate
        self.sample_rate = sample_rate
        self.loudness = loudness
        self.peak_db = peak_db
        self.ok = 0
        self.errors: list = []

    def run(self):
        out_dir = Path(self.config.get("output_dir"))
        total = len(self.paths)
        for i, src in enumerate(self.paths, 1):
            if self.isInterruptionRequested():
                break
            self.tick.emit(i, total, Path(src).name)
            try:
                dst = _batch_target(out_dir, Path(src).stem, self.fmt)
                export_audio_file(str(src), str(dst.with_suffix("")), fmt=self.fmt,
                                  bitrate=self.bitrate, sample_rate=self.sample_rate,
                                  loudness=self.loudness, peak_db=self.peak_db)
                self.ok += 1
            except Exception as e:
                log("批量导出失败：\n" + traceback.format_exc())
                self.errors.append(f"{Path(src).name}：{e}")
        self.done_all.emit(self.ok, self.errors)


class _PickRow(QFrame):
    """批量导出左边的一行：大勾选框 + 作品名/元信息 + 会写出的文件名。"""

    toggled = Signal()

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.setObjectName("pickRow")
        self.path = str(path)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(58)
        self.setProperty("on", "true")

        h = QHBoxLayout(self)
        h.setContentsMargins(12, 8, 12, 8)
        h.setSpacing(11)

        self.cb = QCheckBox()
        self.cb.setChecked(True)
        self.cb.setCursor(Qt.PointingHandCursor)
        self.cb.toggled.connect(self._on_toggle)
        h.addWidget(self.cb, 0, Qt.AlignVCenter)

        info = QVBoxLayout()
        info.setSpacing(2)
        p = Path(self.path)
        t = ElideLabel(_short_stem(p.stem), Qt.ElideMiddle)
        t.setStyleSheet("font-size: 13px; font-weight: 600;")
        info.addWidget(t)
        sec = durcache.cached(self.path)
        try:
            mb = p.stat().st_size / 1024 / 1024
        except OSError:
            mb = 0.0
        meta = f"{p.name}" + (f" · {fmt_time(sec)}" if sec else "") + (f" · {mb:.1f} MB" if mb else "")
        sub = ElideLabel(meta, Qt.ElideMiddle)
        sub.setStyleSheet(f"color: {C['sub2']}; font-size: 11px;")
        info.addWidget(sub)
        h.addLayout(info, 1)

        self.lb_dst = QLabel("")
        self.lb_dst.setStyleSheet(f"color: {C['sub2']}; font-size: 11px;")
        self.lb_dst.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        h.addWidget(self.lb_dst, 0, Qt.AlignVCenter)

    # --- 勾选
    def is_checked(self) -> bool:
        return self.cb.isChecked()

    def set_checked(self, on: bool):
        self.cb.setChecked(bool(on))

    def _on_toggle(self, on: bool):
        self.setProperty("on", "true" if on else "false")
        repolish(self)
        self.toggled.emit()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.cb.toggle()
            e.accept()
            return
        super().mousePressEvent(e)

    def set_target(self, text: str):
        self.lb_dst.setText(text)


class BatchExportDialog(QDialog):
    """作品库批量导出：勾选要导的作品 + 格式，一次导完带进度。"""

    def __init__(self, paths, config: Config, parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("批量导出"))
        self.setMinimumWidth(840)
        self.setStyleSheet(f"QDialog{{background:{C['card']};}}")
        self.paths = [str(p) for p in paths]
        self.config = config
        self.worker = None
        self.out_paths: list = []

        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(12)

        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(label(t("批量导出"), "h1"))
        head.addStretch(1)
        v.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(14)
        v.addLayout(body, 1)

        # --- 左：勾选列表（自绘行：勾选框 + 名字/元信息 + 会写出的文件名）
        left = QVBoxLayout()
        left.setSpacing(8)
        bar = QHBoxLayout()
        bar.setSpacing(6)
        b_all = QPushButton(t("全选"))
        b_all.setObjectName("ghostSm")          # 小号样式：上下 padding 只有 2px，28px 高也不裁字
        b_all.setFixedHeight(28)
        b_all.setCursor(Qt.PointingHandCursor)
        b_all.clicked.connect(lambda: self._check_all(True))
        b_none = QPushButton(t("全不选"))
        b_none.setObjectName("ghostSm")
        b_none.setFixedHeight(28)
        b_none.setCursor(Qt.PointingHandCursor)
        b_none.clicked.connect(lambda: self._check_all(False))
        b_inv = QPushButton(t("反选"))
        b_inv.setObjectName("ghostSm")
        b_inv.setFixedHeight(28)
        b_inv.setCursor(Qt.PointingHandCursor)
        b_inv.clicked.connect(self._check_invert)
        bar.addWidget(b_all)
        bar.addWidget(b_none)
        bar.addWidget(b_inv)
        bar.addStretch(1)
        self.lb_pick = label("", "tiny")
        bar.addWidget(self.lb_pick)
        left.addLayout(bar)

        self.area = QScrollArea()
        self.area.setObjectName("pickArea")
        self.area.setWidgetResizable(True)
        self.area.setMinimumHeight(250)
        self.area.setMinimumWidth(400)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        self.pick_box = QVBoxLayout(holder)
        self.pick_box.setContentsMargins(8, 8, 8, 8)
        self.pick_box.setSpacing(6)
        self.area.setWidget(holder)
        left.addWidget(self.area, 1)

        self.picks: list[_PickRow] = []
        for p in self.paths:
            row = _PickRow(p)
            row.toggled.connect(self._sync_count)
            self.pick_box.addWidget(row)
            self.picks.append(row)
        self.pick_box.addStretch(1)
        body.addLayout(left, 1)

        # --- 右：格式 ---
        right = QVBoxLayout()
        right.setSpacing(7)
        right.setContentsMargins(4, 0, 0, 0)
        right.setSizeConstraint(QVBoxLayout.SetMinimumSize)

        def cap(text):
            lb = QLabel(text)
            lb.setStyleSheet(f"color:{C['sub2']};font-size:11.5px;font-weight:700;"
                             "background:transparent;border:none;")
            right.addWidget(lb)
            return lb

        cap("格式")
        self.chip_fmt = _ChipRow([f[1] for f in EXPORT_FORMATS], cols=2)
        right.addWidget(self.chip_fmt)
        self.lb_fmt = label("", "tiny")
        self.lb_fmt.setWordWrap(True)
        right.addWidget(self.lb_fmt)

        self.lb_bit = cap("MP3 码率")
        self.chip_bit = _ChipRow([b[1] for b in MP3_BITRATES])
        right.addWidget(self.chip_bit)

        cap("采样率").setToolTip(t("重采样只解决播放器兼容，不会增加细节"))
        self.chip_sr = _ChipRow([s[1] for s in SAMPLE_RATES])
        right.addWidget(self.chip_sr)

        cap("响度（EBU R128）")
        self.chip_loud = _ChipRow([x[1] for x in LOUDNESS_PRESETS], cols=2, idx=0)
        right.addWidget(self.chip_loud)

        cap("峰值上限")
        self.chip_peak = _ChipRow([p[1] for p in PEAK_PRESETS])
        right.addWidget(self.chip_peak)
        right.addStretch(1)

        # --- 输出目录：一眼看到写哪儿，随时能改（路径单独占整行，长路径不被挤掉）
        dir_head = QHBoxLayout()
        dir_head.setSpacing(6)
        lb_dir = QLabel(t("输出目录"))
        lb_dir.setStyleSheet(f"color:{C['sub2']};font-size:11.5px;font-weight:700;"
                             "background:transparent;border:none;")
        dir_head.addWidget(lb_dir)
        dir_head.addStretch(1)
        b_dir = QPushButton(t("更改…"))
        b_dir.setObjectName("ghostSm")
        b_dir.setFixedHeight(26)
        b_dir.setCursor(Qt.PointingHandCursor)
        b_dir.setToolTip(t("换一个输出目录（会记住，下次还用这个）"))
        b_dir.clicked.connect(self._pick_dir)
        dir_head.addWidget(b_dir)
        b_open_dir = QPushButton(t("打开"))
        b_open_dir.setObjectName("ghostSm")
        b_open_dir.setFixedHeight(26)
        b_open_dir.setCursor(Qt.PointingHandCursor)
        b_open_dir.setToolTip(t("打开这个目录看看导出的文件"))
        b_open_dir.clicked.connect(self._open_dir)
        dir_head.addWidget(b_open_dir)
        right.addLayout(dir_head)

        self.ed_dir = QLineEdit(str(self.config.get("output_dir")))
        self.ed_dir.setObjectName("entry")
        self.ed_dir.setReadOnly(True)
        self.ed_dir.setFixedHeight(32)
        self.ed_dir.setCursor(Qt.IBeamCursor)
        self.ed_dir.setCursorPosition(0)
        self.ed_dir.setToolTip(t("导出的音频写到这里，点「更改…」换目录"))
        right.addWidget(self.ed_dir)
        body.addLayout(right)

        for s in (self.chip_fmt, self.chip_sr, self.chip_loud, self.chip_peak, self.chip_bit):
            s.changed.connect(self._sync)

        # --- 进度 ---
        self.prg = QProgressBar()
        self.prg.setRange(0, max(1, len(self.paths)))
        self.prg.setValue(0)
        self.prg.setFixedHeight(8)
        self.prg.setTextVisible(False)
        v.addWidget(self.prg)
        self.lb_msg = label("", "tiny")     # 只在导出过程中说进度 / 结果，空闲时不写说明
        self.lb_msg.setWordWrap(True)
        v.addWidget(self.lb_msg)

        foot = QHBoxLayout()
        foot.setSpacing(8)
        self.btn_cancel = QPushButton(t("取消"))
        self.btn_cancel.setObjectName("ghost")
        self.btn_cancel.setFixedHeight(42)
        self.btn_cancel.setFixedWidth(96)
        self.btn_cancel.clicked.connect(self._cancel)
        self.btn_go = QPushButton(t("开始导出"))
        self.btn_go.setObjectName("primary")
        self.btn_go.setFixedHeight(42)
        self.btn_go.clicked.connect(self._start)
        foot.addWidget(self.btn_cancel)
        foot.addWidget(self.btn_go, 1)
        v.addLayout(foot)

        self._sync_count()
        self._sync()
        self.resize(max(840, self.sizeHint().width()), 500)
    def _checked(self) -> list:
        return [r.path for r in self.picks if r.is_checked()]

    def _check_all(self, on: bool):
        for r in self.picks:
            r.set_checked(on)

    def _check_invert(self):
        for r in self.picks:
            r.set_checked(not r.is_checked())

    def _sync_count(self):
        n = len(self._checked())
        self.lb_pick.setText(t("已勾选 {a} / {b} 篇", a=n, b=len(self.paths)))
        if self.worker is None:
            self.btn_go.setEnabled(n > 0)
            self.btn_go.setText(f"导出 {n} 篇" if n else t("开始导出"))
            self.lb_msg.setText("")

    def _dir(self) -> str:
        return str(self.config.get("output_dir"))

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择输出目录", self._dir())
        if not d:
            return
        self.config.set("output_dir", d)
        self.config.save()
        self.ed_dir.setText(d)
        self.ed_dir.setCursorPosition(0)
        self._sync_count()

    def _sync(self, *_):
        fmt = EXPORT_FORMATS[self.chip_fmt.current()][0]
        is_mp3 = fmt == "mp3"
        self.lb_bit.setVisible(is_mp3)
        self.chip_bit.setVisible(is_mp3)
        self.lb_fmt.setText(EXPORT_FORMATS[self.chip_fmt.current()][2])
        # 每行右侧跟着当前格式，显示会写出的文件名（加位深后缀，不覆盖原件）
        ext = {"wav24": "_24bit.wav", "wav16": "_16bit.wav",
               "flac24": ".flac", "mp3": ".mp3"}.get(fmt, ".wav")
        for r in self.picks:
            r.set_target(f"→ {_short_stem(Path(r.path).stem)}{ext}")

    # --- 跑 ---
    def _start(self):
        if self.worker is not None:
            if self.worker.isRunning():
                return
            self.accept()                      # 已经跑完，这个键变成「关闭」
            return
        picked = self._checked()
        if not picked:
            return
        fmt = EXPORT_FORMATS[self.chip_fmt.current()][0]
        self.worker = _BatchExportWorker(
            picked, self.config, fmt,
            MP3_BITRATES[self.chip_bit.current()][0],
            SAMPLE_RATES[self.chip_sr.current()][0],
            LOUDNESS_PRESETS[self.chip_loud.current()][0],
            PEAK_PRESETS[self.chip_peak.current()][0], parent=self)
        self.worker.tick.connect(self._on_tick)
        self.worker.done_all.connect(self._on_done)
        self.prg.setRange(0, len(picked))
        self.prg.setValue(0)
        self.btn_go.setEnabled(False)
        self.btn_go.setText(t("正在导出…"))
        self.btn_cancel.setText(t("停止"))
        self._set_rows_enabled(False)
        self._sync_count()
        self.lb_msg.setText(t("正在导出…"))
        self.worker.start()

    def _set_rows_enabled(self, on: bool):
        for r in self.picks:
            r.setEnabled(on)
            r.cb.setEnabled(on)
        self.ed_dir.setEnabled(on)

    def _on_tick(self, i: int, total: int, name: str):
        self.prg.setValue(i)
        self.lb_msg.setText(t("正在导出 {a}/{b}：{c}", a=i, b=total, c=name))

    def _on_done(self, ok: int, errors: list):
        total = self.prg.maximum()
        self._set_rows_enabled(True)           # 想再导一批还能改勾选
        self.btn_cancel.setText(t("关闭"))
        self.btn_go.setEnabled(True)
        self.btn_go.setText(t("打开输出目录"))
        try:
            self.btn_go.clicked.disconnect()
        except Exception:
            pass
        self.btn_go.clicked.connect(self._open_dir)
        if errors:
            self.lb_msg.setText(f"完成 {ok} 篇，失败 {len(errors)} 篇：{errors[0]}"
                                + (t("（其余略）") if len(errors) > 1 else ""))
        else:
            self.lb_msg.setText(t("全部导完：{a} / {b} 篇，已写入 {c}", a=ok, b=total, c=self._dir()))
        self.config.set("export_fmt", EXPORT_FORMATS[self.chip_fmt.current()][0])
        self.config.set("export_bitrate", MP3_BITRATES[self.chip_bit.current()][0])
        self.config.set("export_sr", SAMPLE_RATES[self.chip_sr.current()][0])
        self.config.set("export_loudness", LOUDNESS_PRESETS[self.chip_loud.current()][0])
        self.config.save()

    def _open_dir(self):
        d = Path(self.config.get("output_dir"))
        try:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(d)))
        except Exception:
            pass

    def _cancel(self):
        if self.worker is not None and self.worker.isRunning():
            self.worker.requestInterruption()
            self.lb_msg.setText(t("正在停下：当前这篇编码完就停"))
            self.btn_cancel.setEnabled(False)
            return
        if self.worker is not None and not self.worker.isRunning():
            self.accept()
            return
        self.reject()

    def closeEvent(self, e):
        if self.worker is not None and self.worker.isRunning():
            self.worker.requestInterruption()
            self.worker.wait(8000)
        super().closeEvent(e)


