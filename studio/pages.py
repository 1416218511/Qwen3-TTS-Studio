# -*- coding: utf-8 -*-
"""页面：声音设计 / 语音克隆 / 精品音色 / 模型 / 作品库 / 设置 / 关于。"""
from __future__ import annotations

import os
import re
import time
import threading
import traceback
from pathlib import Path
from typing import Optional

import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRect, Qt, QRectF, QThread, QTimer, Signal, QUrl
from PySide6.QtGui import (QColor, QDesktopServices, QFont, QIcon, QImage, QKeySequence, QPainter,
                           QPen, QPixmap, QShortcut)
from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer
from PySide6.QtMultimediaWidgets import QVideoWidget
from PySide6.QtWidgets import (QApplication, QStyle, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFrame,
                               QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QMenu,
                               QPlainTextEdit, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QSlider,
                               QStackedWidget, QVBoxLayout, QWidget)

from . import model_download
from .engine import (Config, Engine, MODELS_ROOT, MODEL_PATHS, NAT_DEFAULT, NAT_TEMP_BASE,
                     NAT_TEMP_STEP, ROOT, STUDIO_DIR, gpu_info_cached, log, model_path,
                     model_ready, model_size_text, naturalness_values, one_cue,
                     probe_duration, scan_models)
from . import durcache
from . import wavecache
from .i18n import LANGS, get_lang, meta_line, t as tr
from .theme import C, THEME_SIGNAL, repolish
from .voices import SPEECH_LANGS as LANGUAGES, Voice, VoiceLib
from .voices_ui import VoiceDialog, VoicesPanel
from .refaudio import RefAudioBox
from .genui import CandidateWorker, CandidatesPanel, ParamBar, SolidifyDialog
from .widgets import (ASSETS_DIR, AudioCard, Card, Chip, Combo, DragGhost, ElideLabel, Panel,
                      PLAYER, RowWave, play_at,
                      Segmented, LogoLabel, app_logo, avatar_pixmap, fmt_time, glyph_icon,
                      icon_button, label)

SPEAKERS = [
    ("薇薇安 · 温柔女声", "Vivian"), ("塞蕾娜 · 知性女声", "Serena"),
    ("福叔 · 中年男声", "Uncle_Fu"), ("迪伦 · 青年男声", "Dylan"),
    ("埃里克 · 磁性男声", "Eric"), ("瑞恩 · 沉稳男声", "Ryan"),
    ("艾登 · 少年男声", "Aiden"), ("小野安娜 · 日系女声", "Ono_Anna"),
    ("素熙 · 韩系女声", "Sohee"),
]


# ---------------------------------------------------------------- 生成线程
class GenerateWorker(QThread):
    status = Signal(str)
    ok = Signal(object, int, dict)
    fail = Signal(str)

    def __init__(self, engine: Engine, mode: str, payload: dict, params: dict, out_dir: str):
        super().__init__()
        self.engine = engine
        self.mode = mode
        self.payload = payload
        self.params = params
        self.out_dir = out_dir

    def run(self):
        try:
            audio, sr = self.engine.generate(self.mode, self.payload, self.params, note=self.status.emit)
            path = self.engine.save_wav(audio, sr, self.out_dir, self.mode)
            # 成品旁同步存一份字幕到「字幕」文件夹：作品库按文案搜索不依赖队列还在不在
            try:
                from . import substore
                substore.archive_srt(path, getattr(self.engine, "last_segments", None),
                                     self.payload.get("text", ""),
                                     len(audio) / float(sr or 1), self.out_dir)
            except Exception:
                log("字幕存档失败（不影响成品）：\n" + traceback.format_exc())
            meta = {
                "path": path,
                "sr": sr,
                "audio_sec": len(audio) / float(sr),
                "gen_sec": getattr(self.engine, "last_seconds", 0.0),
                "load_sec": self.engine.load_seconds,
                "dtype": self.engine.dtype_name,
                "attn": self.engine.attn,
                "mode": self.mode,
            }
            self.ok.emit(audio, sr, meta)
        except Exception as e:
            log("生成失败：\n" + traceback.format_exc())
            msg = str(e) or e.__class__.__name__
            low = msg.lower()
            if "out of memory" in low or "no available memory" in low:
                msg = ("显存不足：请先关闭其他占用显存的程序（例如仍在运行的旧 WebUI），"
                       "点左侧「释放显存」后重试。")
            self.fail.emit(msg)


class DurProbe(QThread):
    """后台探测音频时长：作品库刷新不再阻塞界面（以前每个文件一次 ffprobe）。"""
    one = Signal(str, float)

    def __init__(self, paths, parent=None):
        super().__init__(parent)
        self.paths = list(paths)

    def run(self):
        for p in self.paths:
            if self.isInterruptionRequested():
                return
            try:
                sec = probe_duration(p)
            except Exception:
                sec = 0.0
            if sec > 0:
                durcache.put(p, sec)
                self.one.emit(p, sec)
        durcache.save()


# ---------------------------------------------------------------- 小面板
class ParamsPanel(Panel):
    """当前采样参数速览 + 跳转设置。"""
    settingsRequested = Signal()

    def __init__(self, config: Config, parent=None):
        super().__init__(parent)
        self.config = config
        head = QHBoxLayout()
        head.addWidget(label(tr("label.params", "当前参数"), "label"))
        head.addStretch(1)
        b = QPushButton(tr("label.tune", "去调整"))
        b.setObjectName("link")
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(self.settingsRequested.emit)
        head.addWidget(b)
        self.box.addLayout(head)
        self.lb = label(self._text(), "hint")
        self.lb.setWordWrap(True)
        self.box.addWidget(self.lb)

    def _text(self) -> str:
        d = self.config.data
        return (f"温度 {d.get('temperature', 0.9):.2f} · 随机性（top_p）{d.get('top_p', 1.0):.2f} · "
                f"候选词范围（top_k）{d.get('top_k', 50)}\n"
                f"防复读强度 {d.get('repetition_penalty', 1.05):.2f} · "
                f"最大长度 {d.get('max_new_tokens', 4096)}")

    def refresh(self):
        self.lb.setText(self._text())

class BasePage(QWidget):
    statusRequested = Signal(str)
    resultReady = Signal(str)
    busyChanged = Signal(bool)
    settingsRequested = Signal()

    def __init__(self, engine: Engine, config: Config, mode: str, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.config = config
        self.mode = mode
        self.worker: Optional[GenerateWorker] = None
        self.cand_worker: Optional[CandidateWorker] = None
        self.pbar: Optional[ParamBar] = None
        self.cands: Optional[CandidatesPanel] = None
        self.items: list = []          # 本次候选
        self.adopted: Optional[dict] = None
        self._gen_text = "开始生成"
        self.toast = None

        # 内容放进滚动容器：候选展开、窗口变矮时不会把输入框挤扁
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
        self.holder = holder
        outer.addWidget(self.scroll)
        self.root = QVBoxLayout(holder)
        self.root.setContentsMargins(26, 20, 26, 12)
        self.root.setSpacing(16)

    # --- 头部 ---
    def add_header(self, title: str, desc: str, show_title: bool = False):
        """页头：默认不显示大标题（省掉一行，界面整体上移），只留灰色说明行。"""
        head = QHBoxLayout()
        head.setSpacing(10)
        box = QVBoxLayout()
        box.setSpacing(4 if show_title else 0)
        if show_title:
            box.addWidget(label(title, "h1"))
        box.addWidget(label(desc, "hint"))
        head.addLayout(box)
        head.addStretch(1)
        self.root.addLayout(head)

    def build_editor(self, text_value: str, min_h: int = 140,
                     grow: bool = False) -> QPlainTextEdit:
        self.editor = QPlainTextEdit()
        self.editor.setObjectName("text")
        self.editor.setPlainText(text_value)
        if grow:
            # 跟着卡片一起长：只给最小高度，剩余空间由输入框吃掉
            self.editor.setMinimumHeight(min_h)
            self.editor.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        else:
            self.editor.setFixedHeight(min_h)
        self.editor.setPlaceholderText(tr("在这里输入要合成的文本…（Ctrl+Enter 直接生成）"))
        self.editor.setStyleSheet("font-size: 14px;")
        self.editor.textChanged.connect(self._update_count)
        return self.editor

    def _update_count(self):
        text = self.editor.toPlainText()
        chars = len(text.strip())
        est = chars / 4.2 if chars else 0
        self.lb_count.setText(tr("cnt.chars", "{a} 字 · 预计 {b} 秒语音", a=chars, b=f"{est:.0f}"))

    def lang_combo(self) -> QComboBox:
        combo = Combo()
        for disp, val in LANGUAGES:
            combo.addItem(tr(disp), val)
        idx = max(0, combo.findData(self.config.get("language", "Auto")))
        combo.setCurrentIndex(idx)
        return combo

    def add_generate_row(self, text: str = "开始生成", host=None):
        self._gen_text = text
        self.btn_gen = QPushButton(text)
        self.btn_gen.setObjectName("primary")
        self.btn_gen.setCursor(Qt.PointingHandCursor)
        self.btn_gen.setMinimumHeight(46)
        self.btn_gen.clicked.connect(self.generate)
        (host or self.root).addWidget(self.btn_gen)

    # --- 种子 / 候选 / 情绪 ---
    def add_param_bar(self, host, stacked: bool = False):
        """生成参数条（种子、候选张数、自然度、情绪、音质细节）。

        stacked=True 时竖排，塞进左栏窄位；默认横排通栏。
        """
        self.pbar = ParamBar(self.config, self.mode, stacked=stacked)
        self.pbar.changed.connect(self._on_param_changed)
        host.addWidget(self.pbar)
        return self.pbar

    def add_candidates(self, host):
        """候选抽卡区，默认隐藏，出结果才出现。"""
        self.cands = CandidatesPanel()
        self.cands.adoptRequested.connect(self.adopt_candidate)
        self.cands.rerollRequested.connect(self.reroll)
        host.addWidget(self.cands)
        return self.cands

    def add_solidify_row(self, host):
        """采用之后的固化入口，跟着结果走。"""
        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_solidify = QPushButton(tr("＋ 固化为克隆预设"))
        self.btn_solidify.setObjectName("ghost")
        self.btn_solidify.setFixedHeight(34)
        self.btn_solidify.setCursor(Qt.PointingHandCursor)
        self.btn_solidify.setEnabled(False)
        self.btn_solidify.setToolTip(tr("把采用的这一条做成固定音色，换文本也不会变人"))
        self.btn_solidify.clicked.connect(self.solidify)
        row.addWidget(self.btn_solidify)
        self.lb_seed_info = label("", "tiny")
        row.addWidget(self.lb_seed_info)
        row.addStretch(1)
        host.addLayout(row)
        return self.btn_solidify

    def _on_param_changed(self):
        """参数改动后 400ms 再落盘：拖滑杆不会每一帧都写一次 config.json。"""
        if self.pbar is None:
            return
        if getattr(self, "_save_timer", None) is None:
            self._save_timer = QTimer(self)
            self._save_timer.setSingleShot(True)
            self._save_timer.timeout.connect(self._flush_params)
        self._save_timer.start(400)

    def _flush_params(self):
        if self.pbar is not None:
            self.pbar.save_to_config()
            self.config.save()

    # --- 生成 ---
    def params(self) -> dict:
        d = self.config.data
        out = {k: d.get(k) for k in ("top_p", "top_k", "max_new_tokens", "repetition_penalty")}
        if self.pbar is not None:
            v = self.pbar.values()
            out["temperature"] = v["temperature"]
            out["subtalker_temperature"] = v["subtalker_temperature"]
        else:
            out["temperature"] = d.get("temperature", 0.9)
        return out

    def payload(self) -> dict:
        raise NotImplementedError

    def _pbar_values(self) -> dict:
        if self.pbar is not None:
            return self.pbar.values()
        return {"seed": 0, "seed_locked": False, "candidates": 1,
                "naturalness": 70, "temperature": 0.9, "seg_gap_ms": 250,
                "speed": 1.0, "subtalker_temperature": 0.9,
                "emotion": "", "emotion_strength": 2}

    def generate(self):
        if (self.cand_worker is not None and self.cand_worker.isRunning()) or \
                (self.worker is not None and self.worker.isRunning()):
            return
        # 引擎只允许一路推理：别的页还在生成时直接提示，避免模型被中途卸载
        if self.engine.generating:
            msg = "正在生成中，请等这次结束再开始下一段"
            self.statusRequested.emit(msg)
            if self.toast:
                self.toast.show_text(msg)
            return
        text = self.editor.toPlainText().strip()
        if not text:
            self.statusRequested.emit(tr("请先输入文本"))
            self.editor.setFocus()
            return

        v = self._pbar_values()
        self._flush_params()          # 参数落盘：改完立刻点生成也不丢设置
        try:
            payload = self.payload()
        except ValueError as e:
            self.statusRequested.emit(str(e))
            if self.toast:
                self.toast.show_text(str(e))
            return
        # 自然度（温度 + 段间停顿）、情绪都跟着 payload 走；语速滑块已移除，payload 恒为 1.0
        payload["speed"] = v.get("speed", 1.0)
        payload["seg_gap_ms"] = v.get("seg_gap_ms", 250)
        payload.setdefault("emotion", v["emotion"])
        payload.setdefault("emotion_strength", v["emotion_strength"])

        count = int(v["candidates"] or 1)
        base_seed = int(v["seed"] or 0) if (v["seed_locked"] and v["seed"]) else 0

        self.adopted = None
        if getattr(self, "btn_solidify", None) is not None:
            self.btn_solidify.setEnabled(False)
        self._set_busy(True)
        self.cand_worker = CandidateWorker(self.engine, self.mode, payload,
                                           self.params(), count, base_seed)
        self.cand_worker.status.connect(self.statusRequested.emit)
        self.cand_worker.done.connect(self._on_candidates)
        self.cand_worker.fail.connect(self._on_fail)
        self.cand_worker.start()

    def _on_candidates(self, items):
        self._set_busy(False)
        self.items = list(items or [])
        if not self.items:
            self._on_fail("模型没有返回音频，请重试")
            return
        if self.cands is not None:
            self.cands.show_items(self.items)
        # 只出一张就没得挑，直接采用；多张留给用户点
        if len(self.items) == 1:
            self.adopt_candidate(self.items[0])
        else:
            seed0 = self.items[0]["seed"]
            self.statusRequested.emit(
                tr("已出 {a} 张候选（种子 {b} 起）· 点一下候选即选用", a=len(self.items), b=seed0))
        if not self.config.get("keep_model", True):
            self.engine.unload(note=self.statusRequested.emit)

    def adopt_candidate(self, item: dict):
        """采用一张候选：进作品库、上 AudioCard、可试听。"""
        try:
            path = self.engine.save_wav(item["audio"], item["sr"],
                                        self.config.get("output_dir"), self.mode,
                                        tag=f"种子{item['seed']}")
        except Exception as e:
            self._on_fail(f"保存失败：{e}")
            return
        # 文本随成品一起存档，作品库按文案能搜到（不依赖队列项还在）
        try:
            from . import substore
            payload = getattr(self, "last_payload", None) or {}
            substore.archive_srt(path, item.get("segments") or getattr(self.engine, "last_segments", None),
                                 item.get("text") or payload.get("text", ""),
                                 item.get("audio_sec") or 0.0,
                                 self.config.get("output_dir"))
        except Exception:
            log("字幕存档失败（不影响成品）：\n" + traceback.format_exc())
        self.adopted = dict(item)
        self.adopted["path"] = path
        card = self.audio_card()
        if card:
            rtf = (item.get("gen_sec", 0.0) / item["audio_sec"]) if item.get("audio_sec") else 0
            card.set_result(path,
                            f"{fmt_time(item['audio_sec'])} · 用时 {item.get('gen_sec', 0):.1f}s "
                            f"· RTF {rtf:.2f} · 种子 {item['seed']}")
        if self.cands is not None:
            self.cands.mark_adopted(item["seed"])
        if getattr(self, "btn_solidify", None) is not None:
            self.btn_solidify.setEnabled(True)
        if getattr(self, "lb_seed_info", None) is not None:
            self.lb_seed_info.setText(
                tr("已采用 · 种子 {a}（锁定后同参数可复现）", a=item['seed']))
        self.statusRequested.emit(tr("已采用 · 音频 {a}s", a=format(item['audio_sec'], ":.1f")))
        self.resultReady.emit(path)
        if self.config.get("autoplay", True):
            PLAYER.play(path)
            if card:
                card._sync_icon()

    def reroll(self):
        """换一批：种子往后跳，重新抽。"""
        if self.pbar is not None:
            self.pbar.next_seed()
            self.pbar.btn_lock.setChecked(True)
        self.generate()

    def solidify(self):
        """把采用的这一条固化成「我的音色」。"""
        item = self.adopted
        if not item:
            self.statusRequested.emit(tr("先采用一张候选，再固化"))
            return
        text = self.editor.toPlainText().strip()
        default_name = (text[:12] + "…") if len(text) > 12 else (text or "我的音色")
        dlg = SolidifyDialog(item["seed"], self.mode, default_name,
                             default_text=text, parent=self)
        if dlg.exec() != QDialog.Accepted:
            return
        vals = dlg.result_values()
        if not vals["name"]:
            self.statusRequested.emit(tr("名称不能为空"))
            return
        try:
            voice = self.engine.solidify(
                self.voices_lib(), item["path"], text, vals["name"], vals["desc"],
                vals["lang"], item["seed"], self.mode, vals["quality"])
        except Exception as e:
            log("固化失败：\n" + traceback.format_exc())
            self.statusRequested.emit(tr("固化失败：{a}", a=e))
            return
        self.statusRequested.emit(tr("已固化为「{a}」，可在「克隆预设」里套用", a=voice.name))
        if self.toast:
            self.toast.show_text(tr("已固化为「{a}」", a=voice.name))

    def voices_lib(self):
        if getattr(self, "_vlib", None) is None:
            from .voices import VoiceLib

            self._vlib = VoiceLib()
        return self._vlib

    def _on_fail(self, msg: str):
        self._set_busy(False)
        self.statusRequested.emit(tr("失败：{a}", a=msg))
        if self.toast:
            self.toast.show_text(tr("生成失败：{a}", a=msg), 4000)

    def _set_busy(self, busy: bool):
        self.btn_gen.setEnabled(not busy)
        self.btn_gen.setText(tr("生成中…") if busy else self._gen_text)
        if self.pbar is not None:
            self.pbar.setEnabled(not busy)
        self.busyChanged.emit(busy)

    def audio_card(self) -> Optional[AudioCard]:
        return getattr(self, "audio", None)

    def set_toast(self, toast):
        self.toast = toast
        if self.audio_card():
            self.audio_card().set_toast(toast)


# ---------------------------------------------------------------- 声音设计
class VoiceDesignPage(BasePage):
    PROMPTS = [
        ("甜美女声", "甜美的年轻女声，语气轻快有亲和力，适合日常对话"),
        ("萝莉音", "甜美的萝莉音，音调偏高，活泼可爱，带一点撒娇感"),
        ("沉稳男声", "低沉厚重的成熟男声，语速平稳，有说服力"),
        ("播音腔", "标准普通话播音腔，字正腔圆，语速适中偏慢"),
        ("磁性低音", "磁性有力的低音男声，气声明显，适合广告旁白"),
        ("温柔旁白", "温柔的旁白女声，气息柔和，适合纪录片解说"),
    ]

    def __init__(self, engine, config, parent=None):
        super().__init__(engine, config, "声音设计", parent)
        self.add_header(tr("page.design.title", "声音设计"), tr("page.design.desc", "用一句话描述音色，直接创造全新的声音"))

        body = QHBoxLayout()
        body.setSpacing(16)
        self.root.addLayout(body)

        # 左：参数/文本
        left = QVBoxLayout()
        left.setSpacing(12)
        body.addLayout(left, 5)

        c1 = Card()
        left.addWidget(c1)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label(tr("label.text", "文本"), "cardTitle"))
        top.addStretch(1)
        self.cmb_lang = self.lang_combo()
        self.cmb_lang.setFixedWidth(148)
        top.addWidget(self.cmb_lang)
        top.addSpacing(4)
        self.lb_count = label(tr("cnt.chars", "{a} 字 · 预计 {b} 秒语音", a=0, b=0), "tiny")
        top.addWidget(self.lb_count)
        c1.box.addLayout(top)
        c1.box.addWidget(self.build_editor("哥哥，你回来啦，人家等了你好久好久了，要抱抱！"), 1)

        c1.box.addWidget(label(tr("label.instruct", "声音描述"), "cardTitle"))
        self.ed_instruct = QPlainTextEdit()
        self.ed_instruct.setObjectName("textArea")
        self.ed_instruct.setFixedHeight(160)
        c1.box.addWidget(self.ed_instruct)

        chips = QHBoxLayout()
        chips.setSpacing(8)
        for name, text in self.PROMPTS[:4]:
            ch = Chip(tr(name))
            ch.clicked.connect(lambda _=False, t=text: self.ed_instruct.setPlainText(t))
            chips.addWidget(ch)
        chips.addStretch(1)
        c1.box.addLayout(chips)

        chips2 = QHBoxLayout()
        chips2.setSpacing(8)
        for name, text in self.PROMPTS[4:]:
            ch = Chip(tr(name))
            ch.clicked.connect(lambda _=False, t=text: self.ed_instruct.setPlainText(t))
            chips2.addWidget(ch)
        sample = QPushButton(tr("换一段示例文案"))
        sample.setObjectName("link")
        sample.setCursor(Qt.PointingHandCursor)
        sample.clicked.connect(self._sample_text)
        chips2.addStretch(1)
        chips2.addWidget(sample)
        c1.box.addLayout(chips2)

        self.params_panel = ParamsPanel(config)
        self.params_panel.settingsRequested.connect(self.settingsRequested.emit)
        left.addStretch(1)
        self._update_count()

        # 右：结果
        right = QVBoxLayout()
        right.setSpacing(12)
        body.addLayout(right, 6)
        self.audio = AudioCard()
        right.addWidget(self.audio)

        tip = Panel()
        tip.box.addWidget(label(tr("label.tips", "使用提示"), "cardTitle"))
        t = label("\n".join(tr(x) for x in (
            "· 声音描述越具体越好：年龄、性别、音色、语气、场景都可以写进去。",
            "· 描述留空也能生成，但音色随机性较大。",
            "· 文本建议控制在 300 字以内，太长容易漏字或拖音。",
            "· 首次生成需要加载模型（约 10~30 秒），之后同模式生成会快很多。")), "hint")
        t.setWordWrap(True)
        tip.box.addWidget(t)
        right.addWidget(tip)
        right.addStretch(1)

        # 参数条 + 生成 + 候选 + 固化（全宽，横跨两栏）
        self.add_param_bar(self.root)
        self.add_generate_row(tr("btn.generate", "生成语音"), host=self.root)
        self.add_candidates(self.root)
        self.add_solidify_row(self.root)
        self.root.addStretch(1)

    def _sample_text(self):
        samples = [
            "哥哥，你回来啦，人家等了你好久好久了，要抱抱！",
            "欢迎收听今天的晚间资讯，我是你们的老朋友，接下来为您播报最新消息。",
            "这款产品采用全新一代材料，轻到几乎感觉不到它的存在。",
            "别怕，我在这里，慢慢说，我一直都在听。",
        ]
        cur = self.editor.toPlainText()
        idx = (samples.index(cur) + 1) % len(samples) if cur in samples else 0
        self.editor.setPlainText(samples[idx])

    def payload(self) -> dict:
        return {"text": self.editor.toPlainText(), "language": self.cmb_lang.currentData(),
                "instruct": self.ed_instruct.toPlainText().strip()}


# ---------------------------------------------------------------- 语音克隆
class VoiceClonePage(BasePage):
    def __init__(self, engine, config, parent=None):
        super().__init__(engine, config, "语音克隆", parent)
        self.add_header(tr("page.clone.title", "语音克隆"), tr("page.clone.desc", "丢一段参考音频，复刻说话人的音色与说话方式"))

        self.lib = VoiceLib()
        self.active_voice: Optional[str] = None
        self._active_path: Optional[str] = None

        body = QHBoxLayout()
        body.setSpacing(16)
        self.root.addLayout(body)

        left = QVBoxLayout()
        left.setSpacing(12)
        body.addLayout(left, 5)

        self.ref = RefAudioBox(ROOT / "studio" / "cache" / "mic")
        self.ref.fileChanged.connect(self._on_ref_file)
        left.addWidget(self.ref)

        # 参考文本并进「参考音频」这张卡片：两者同属参考素材，共用一个底纹
        lr = QHBoxLayout()
        lr.setSpacing(8)
        lr.addWidget(label(tr("label.refText", "参考文本"), "cardTitle"))
        lr.addStretch(1)
        self.lb_mode = label(tr("留空 = 零样本模式"), "tiny")
        lr.addWidget(self.lb_mode)
        self.ref.box.addSpacing(3)
        self.ref.box.addLayout(lr)
        self.ed_ref = QPlainTextEdit()
        self.ed_ref.setObjectName("textArea")
        self.ed_ref.setFixedHeight(110)
        self.ed_ref.setPlaceholderText(tr("填上参考音频里的原话，效果会更接近真人；留空则只用音色特征"))
        self.ed_ref.textChanged.connect(self._update_mode)
        self.ref.box.addWidget(self.ed_ref)

        # 要克隆的说法单独一张卡片
        c1 = Card()
        left.addWidget(c1)
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label(tr("label.text", "文本"), "cardTitle"))
        top.addStretch(1)
        self.cmb_lang = self.lang_combo()
        self.cmb_lang.setFixedWidth(148)
        top.addWidget(self.cmb_lang)
        top.addSpacing(4)
        self.lb_count = label(tr("cnt.chars", "{a} 字 · 预计 {b} 秒语音", a=0, b=0), "tiny")
        top.addWidget(self.lb_count)
        c1.box.addLayout(top)
        c1.box.addWidget(self.build_editor("你好，很高兴认识你，这是我的声音克隆测试。", 140, grow=True), 1)

        self.params_panel = ParamsPanel(config)
        self.params_panel.settingsRequested.connect(self.settingsRequested.emit)
        left.addStretch(1)
        self._update_count()
        self._update_mode()

        right = QVBoxLayout()
        right.setSpacing(12)
        body.addLayout(right, 6)
        self.audio = AudioCard()
        right.addWidget(self.audio)

        self.voices = VoicesPanel(self.lib)
        self.voices.applyRequested.connect(self.apply_voice)
        self.voices.editRequested.connect(self.edit_voice)
        self.voices.deleteRequested.connect(self.delete_voice)
        self.voices.createRequested.connect(self.new_voice)
        self.voices.importRequested.connect(self.import_voice)
        right.addWidget(self.voices)

        tip = Panel()
        tip.box.addWidget(label(tr("复刻建议"), "cardTitle"))
        t = label("\n".join(tr(x) for x in (
            "· 参考音频 3~15 秒最稳，单人、无背景音乐、无混响。",
            "· 填了参考文本走 ICL 模式：音色 + 语气细节都更像，推荐。",
            "· 留空则只提取音色向量（x-vector）：相似度略低，但对杂音更宽容。",
            "· 支持直接导入视频（mp4 / mov / mkv），自动抽音轨；可截取其中一段用于克隆。",
            "· 参考音频会自动转成 16k 单声道，mp3 / m4a 也能直接用。")), "hint")
        t.setWordWrap(True)
        tip.box.addWidget(t)
        right.addWidget(tip)
        right.addStretch(1)

        # 参数条 + 生成 + 候选 + 固化（全宽）
        self.add_param_bar(self.root)
        self.add_generate_row(tr("btn.clone", "克隆声音"), host=self.root)
        self.add_candidates(self.root)
        self.add_solidify_row(self.root)
        self.root.addStretch(1)

    def _update_mode(self):
        if self.ed_ref.toPlainText().strip():
            self.lb_mode.setText(tr("ICL 高质量模式"))
            self.lb_mode.setObjectName("pillAccent")
        else:
            self.lb_mode.setText(tr("留空 = 零样本模式"))
            self.lb_mode.setObjectName("tiny")
        self.lb_mode.style().unpolish(self.lb_mode)
        self.lb_mode.style().polish(self.lb_mode)

    def payload(self) -> dict:
        if not self.ref.path:
            raise ValueError("请先选择或录制一段参考音频")
        ref_text = self.ed_ref.toPlainText().strip()
        return {"text": self.editor.toPlainText(), "language": self.cmb_lang.currentData(),
                "ref_audio": self.ref.clone_audio_path(), "ref_text": ref_text,
                # 显式声明模式：留空参考文本 = 只取音色向量；给了 voice_id 就用它的固化特征
                "x_vector_only": not bool(ref_text),
                "voice_id": self.active_voice or ""}

    # --- 声音预设 ---
    def _on_ref_file(self, path: str):
        """手动换音频 / 清空时，摘掉「使用中」标记。"""
        if not path or path != self._active_path:
            self.active_voice = None
            self._active_path = None
            self.voices.set_active(None)

    def apply_voice(self, vid: str):
        v = self.lib.get(vid)
        if v is None:
            self.voices.refresh()
            self.statusRequested.emit(tr("这个声音已经不存在了，列表已刷新"))
            return
        mp = v.main_path
        if not mp:
            self.statusRequested.emit(tr("「{a}」的音频文件缺失，请编辑后补一条样本", a=v.name))
            return
        self._active_path = mp
        self.ref.set_file(mp, display=f"预设 · {v.name}",
                          sub="来自声音库副本，原文件删掉也不影响")
        self.ref.set_tag(v.name)
        self.ed_ref.setPlainText(v.main_text)
        idx = self.cmb_lang.findData(v.lang)
        if idx >= 0:
            self.cmb_lang.setCurrentIndex(idx)
        self.active_voice = vid
        self.voices.set_active(vid)
        self.statusRequested.emit(tr("voice.applied", "已套用声音：{a}", a=v.name))

    def new_voice(self):
        prefill = []
        if self.ref.path and Path(self.ref.path).exists():
            prefill.append({"src": self.ref.path, "text": self.ed_ref.toPlainText().strip()})
        dlg = VoiceDialog(self.lib, None, prefill, lang=self.cmb_lang.currentData(), parent=self)
        if dlg.exec() == QDialog.Accepted and dlg.voice:
            self.voices.refresh()
            self.apply_voice(dlg.voice.id)

    def import_voice(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "导入音频", "", "音频文件 (*.wav *.mp3 *.flac *.m4a *.ogg *.aac);;所有文件 (*)")
        if not files:
            return
        dlg = VoiceDialog(self.lib, None, [], lang=self.cmb_lang.currentData(), parent=self)
        dlg.add_files(files)
        if dlg.exec() == QDialog.Accepted and dlg.voice:
            self.voices.refresh()
            self.apply_voice(dlg.voice.id)

    def edit_voice(self, vid: str):
        v = self.lib.get(vid)
        if v is None:
            self.voices.refresh()
            return
        dlg = VoiceDialog(self.lib, v, [], lang=self.cmb_lang.currentData(), parent=self)
        if dlg.exec() == QDialog.Accepted:
            self.voices.refresh()
            if self.active_voice == vid:
                self._active_path = None   # 主样本可能被换掉，重新套用一次
                self.apply_voice(vid)

    def delete_voice(self, vid: str):
        v = self.lib.get(vid)
        if v is None:
            self.voices.refresh()
            return
        box = QMessageBox(self)
        box.setWindowTitle(tr("删除声音"))
        box.setText(tr("voice.delAsk", "确定删除「{a}」？库里的 {b} 个样本文件也会一起删掉。",
                       a=v.name, b=len(v.samples)))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        if box.exec() != QMessageBox.Yes:
            return
        if self.active_voice == vid and PLAYER.playing:
            PLAYER.stop()
        self.lib.delete(vid)
        if self.active_voice == vid:
            self.active_voice = None
            self._active_path = None
            self.ref.clear_file()
        self.voices.set_active(None)
        self.voices.refresh()
        self.statusRequested.emit(tr("已删除声音「{a}」", a=v.name))


# ---------------------------------------------------------------- 精品音色
# ---------------------------------------------------------------- 精品音色（音色资产库）
VOICE_ASSETS = [
    dict(key="Vivian", name="薇薇安", en="Vivian", gender="女", age="青年",
         langs="中文 · 英语", scene="新闻播报", tags=["自然", "亲和"],
         desc="温暖专业的女声，吐字清晰、节奏稳定，适合新闻播报、企业宣传与知识口播。"),
    dict(key="Serena", name="塞蕾娜", en="Serena", gender="女", age="青年",
         langs="中文 · 英语", scene="情感电台", tags=["温柔", "知性"],
         desc="温柔知性的女声，气息柔和，适合情感电台、有声书与长文旁白。"),
    dict(key="Uncle_Fu", name="福叔", en="Uncle_Fu", gender="男", age="中年",
         langs="中文 · 英语", scene="纪录片", tags=["厚重", "可信"],
         desc="低沉厚重的中年男声，颗粒感明显，适合纪录片、企业宣传与专题解说。"),
    dict(key="Ryan", name="瑞恩", en="Ryan", gender="男", age="青年",
         langs="中文 · 英语", scene="新闻播报", tags=["明亮", "自信"],
         desc="明亮自信的男声，咬字利落，适合新闻播报、产品发布与商务演示。"),
    dict(key="Aiden", name="艾登", en="Aiden", gender="男", age="少年",
         langs="中文 · 英语", scene="教育解说", tags=["清澈", "自然"],
         desc="清澈自然的少年音，节奏轻快，适合课程讲解、知识科普与动画旁白。"),
    dict(key="Ono_Anna", name="小野安娜", en="Ono_Anna", gender="女", age="青年",
         langs="中文 · 日语", scene="二次元", tags=["甜美元气", "活泼"],
         desc="日系甜美少女音，轻快活泼，适合二次元内容、角色配音与游戏对白。"),
    dict(key="Sohee", name="素熙", en="Sohee", gender="女", age="青年",
         langs="中文 · 韩语", scene="情感播客", tags=["温柔", "安静"],
         desc="韩系温柔女声，轻声细语，适合情感播客、Vlog 旁白与生活分享。"),
    dict(key="Eric", name="埃里克", en="Eric", gender="男", age="中年",
         langs="中文 · 英语", scene="广告配音", tags=["磁性", "低沉"],
         desc="磁性低沉的成熟男声，气声充足，适合广告旁白、品牌片与高端宣传片。"),
    dict(key="Dylan", name="迪伦", en="Dylan", gender="男", age="青年",
         langs="中文 · 英语", scene="短视频", tags=["活力", "阳光"],
         desc="阳光有活力的青年男声，节奏轻快，适合短视频、Vlog 与游戏解说。"),
]

SCENE_FILTERS = ["全部场景", "新闻播报", "情感电台", "纪录片", "广告配音", "教育解说", "二次元", "情感播客", "短视频"]
AGE_FILTERS = ["全部年龄", "少年", "青年", "中年"]
GENDER_FILTERS = ["全部性别", "女声", "男声"]
LANG_FILTERS = ["全部语言", "中文", "英语", "日语", "韩语"]

PREVIEW_DIR = STUDIO_DIR / "preview_samples"


class PreviewWorker(QThread):
    """按需生成一句试听（生成完缓存到 studio\\preview_samples，下次秒播）。"""
    ok = Signal(str, str)
    fail = Signal(str, str)

    def __init__(self, engine: Engine, key: str, text: str, out_dir: Path, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.key = key
        self.text = text
        self.out_dir = out_dir

    def run(self):
        try:
            audio, sr = self.engine.generate(
                "精品音色",
                {"text": self.text, "language": "Chinese", "speaker": self.key, "instruct": ""},
                {"temperature": 0.85, "top_p": 0.95, "top_k": 50,
                 "repetition_penalty": 1.05, "max_new_tokens": 320},
            )
            self.out_dir.mkdir(parents=True, exist_ok=True)
            path = self.out_dir / f"{self.key}.wav"
            import soundfile as sf
            sf.write(str(path), np.clip(audio, -1.0, 1.0), sr, subtype="PCM_16")
            self.ok.emit(self.key, str(path))
        except Exception as e:
            log("试听生成失败：\n" + traceback.format_exc())
            self.fail.emit(self.key, str(e) or e.__class__.__name__)


class VoiceAssetCard(QFrame):
    """音色卡：头像 + 名字 + 语言 + 场景标签 + 描述 + 试听。"""
    picked = Signal(str)
    previewRequested = Signal(str)

    def __init__(self, data: dict, parent=None):
        super().__init__(parent)
        self.data = data
        self.key = data["key"]
        self._selected = False
        self._busy = False
        self.setObjectName("voiceAsset")
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(200)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        v = QVBoxLayout(self)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(7)

        top = QHBoxLayout()
        top.setSpacing(10)
        self.av = QLabel()
        self.av.setFixedSize(46, 46)
        self.av.setStyleSheet("background: transparent;")
        self.av.setPixmap(avatar_pixmap(ASSETS_DIR / "voices" / f"{self.key}.png", 46))
        top.addWidget(self.av)

        tv = QVBoxLayout()
        tv.setSpacing(1)
        name_row = QHBoxLayout()
        name_row.setSpacing(6)
        name_row.addWidget(label(data["name"] if get_lang() == "zh" else data["en"], "voiceName"))
        name_row.addStretch(1)
        self.lb_sel = label(tr("✓ 已选"), "pillAccent")
        self.lb_sel.setVisible(False)
        name_row.addWidget(self.lb_sel)
        tv.addLayout(name_row)
        short_lang = data["langs"].replace("中文", "中").replace("英语", "英").replace("日语", "日").replace("韩语", "韩").replace(" · ", "/")
        meta = tr("{a} · {b} · {c} · {d}", a=data['en'], b=tr(data['gender']),
                  c=tr(data['age']), d=tr(short_lang))
        self.lb_meta = label(meta, "tiny")
        self.lb_meta.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lb_meta.setToolTip(tr("{a} · {b} · {c} · {d}", a=data['en'], b=tr(data['gender'] + "声"),
                                   c=tr(data['age']), d=meta_line(data['langs'])))
        tv.addWidget(self.lb_meta)
        top.addLayout(tv, 1)
        v.addLayout(top)

        desc = tr(data["desc"])
        if len(desc) > 34:
            desc = desc[:33] + "…"
        self.lb_desc = label(desc, "voiceDesc")
        self.lb_desc.setWordWrap(True)
        self.lb_desc.setFixedHeight(40)
        self.lb_desc.setToolTip(tr(data["desc"]))
        v.addWidget(self.lb_desc)

        tags = QHBoxLayout()
        tags.setSpacing(6)
        for txt in [data["scene"]] + data["tags"]:
            tags.addWidget(label(tr(txt), "voiceTag"))
        tags.addStretch(1)
        v.addLayout(tags)
        v.addStretch(1)

        self.btn = QPushButton(tr("试听"))
        self.btn.setObjectName("ghostSm")
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.setFixedHeight(30)
        self.btn.clicked.connect(lambda: self.previewRequested.emit(self.key))
        v.addWidget(self.btn)

        self.restyle()

    def restyle(self):
        if self._selected:
            self.setStyleSheet(
                f"QFrame#voiceAsset{{background:{C['card']};"
                f"border:1.6px solid {C['accent']};border-radius:14px;}}")
        else:
            self.setStyleSheet(
                f"QFrame#voiceAsset{{background:{C['panel']};"
                f"border:1px solid {C['line']};border-radius:14px;}}")

    def set_selected(self, on: bool):
        self._selected = on
        self.lb_sel.setVisible(bool(on))
        self.restyle()

    def set_busy(self, on: bool):
        self._busy = on
        self.btn.setEnabled(not on)
        self.btn.setText(tr("生成试听…") if on else tr("试听"))

    def mousePressEvent(self, e):
        self.picked.emit(self.key)
        super().mousePressEvent(e)


class CustomVoicePage(BasePage):

    def __init__(self, engine, config, parent=None):
        super().__init__(engine, config, "精品音色", parent)
        self.speaker_key = "Vivian"
        self.cards: list[VoiceAssetCard] = []
        self._preview: Optional[PreviewWorker] = None
        self._previewing = None

        self.add_header(tr("page.preset.title", "精品音色"),
                        tr("page.preset.desc2", "9 个官方音色，可试听、可按性别 / 年龄段 / 场景 / 语言筛选"))

        body = QHBoxLayout()
        body.setSpacing(16)
        self.root.addLayout(body, 1)     # 音色卡片区占满高度，参数条竖排挂在左栏

        # ---------------- 左：文本 / 情感 / 生成 / 结果（先写词再选音色，从左往右读）
        left = QVBoxLayout()
        left.setSpacing(10)
        body.addLayout(left, 5)

        c1 = Card(margins=(18, 14, 18, 14), spacing=8)
        top = QHBoxLayout()
        top.addWidget(label(tr("label.text", "文本"), "cardTitle"))
        top.addStretch(1)
        self.lb_count = label(tr("cnt.chars", "{a} 字 · 预计 {b} 秒语音", a=0, b=0), "tiny")
        top.addWidget(self.lb_count)
        c1.box.addLayout(top)
        c1.box.addWidget(self.build_editor("其实我真的有发现，我是一个特别善于观察别人情绪的人。", 176))
        lang_row = QHBoxLayout()
        lang_row.setSpacing(8)
        lang_row.addWidget(label(tr("语言"), "label"))
        self.cmb_lang = self.lang_combo()
        lang_row.addWidget(self.cmb_lang, 1)
        c1.box.addLayout(lang_row)
        left.addWidget(c1)

        self.audio = AudioCard()
        left.addWidget(self.audio)
        # 参数条（种子 / 候选 / 自然度 / 音质细节）竖排放在左栏，紧贴生成结果下方
        self.add_param_bar(left, stacked=True)
        left.addStretch(1)

        # ---------------- 右：音色资产库
        right = QVBoxLayout()
        right.setSpacing(10)
        body.addLayout(right, 5)

        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.f_gender = self._filter_combo(GENDER_FILTERS)
        self.f_age = self._filter_combo(AGE_FILTERS)
        self.f_scene = self._filter_combo(SCENE_FILTERS)
        self.f_lang = self._filter_combo(LANG_FILTERS)
        for cb in (self.f_gender, self.f_age, self.f_scene, self.f_lang):
            cb.setFixedWidth(108)
            cb.currentIndexChanged.connect(self._apply_filter)
            bar.addWidget(cb)
        btn_reset = QPushButton(tr("重置"))
        btn_reset.setObjectName("link")
        btn_reset.setCursor(Qt.PointingHandCursor)
        btn_reset.clicked.connect(self._reset_filter)
        bar.addWidget(btn_reset)
        bar.addStretch(1)
        right.addLayout(bar)

        self.lb_filter = label("", "tiny")
        right.addWidget(self.lb_filter)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        holder.setStyleSheet("background: transparent;")
        scroll.setWidget(holder)
        self.grid = QGridLayout(holder)
        self.grid.setContentsMargins(0, 0, 14, 0)
        self.grid.setSpacing(10)
        for data in VOICE_ASSETS:
            card = VoiceAssetCard(data)
            card.picked.connect(self._pick)
            card.previewRequested.connect(self._preview_speaker)
            self.cards.append(card)
        right.addWidget(scroll, 1)

        self._apply_filter()
        self._pick(self.speaker_key)
        THEME_SIGNAL.changed.connect(lambda _m: self._restyle())

        # 参数条已在左栏（见上）；这里是通栏的生成 / 候选 / 固化
        self.add_generate_row(tr("btn.synth", "合成语音"), host=self.root)
        self.add_candidates(self.root)
        self.add_solidify_row(self.root)

    # ---------------- 筛选
    def _filter_combo(self, items: list) -> Combo:
        cb = Combo()
        for it in items:
            cb.addItem(tr(it), it)
        return cb

    def _reset_filter(self):
        for cb in (self.f_gender, self.f_age, self.f_scene, self.f_lang):
            cb.setCurrentIndex(0)

    def _match(self, d: dict) -> bool:
        g = self.f_gender.currentData() or ""
        a = self.f_age.currentData() or ""
        s = self.f_scene.currentData() or ""
        l = self.f_lang.currentData() or ""
        if g != GENDER_FILTERS[0] and (g[0] != d["gender"]):
            return False
        if a != AGE_FILTERS[0] and a != d["age"]:
            return False
        if s != SCENE_FILTERS[0] and s != d["scene"]:
            return False
        if l != LANG_FILTERS[0] and l not in d["langs"]:
            return False
        return True

    def _apply_filter(self, *_):
        for card in self.cards:
            self.grid.removeWidget(card)
        for r in range(12):
            self.grid.setRowStretch(r, 0)
        row = col = 0
        shown = 0
        for card in self.cards:
            ok = self._match(card.data)
            card.setVisible(ok)
            if ok:
                self.grid.addWidget(card, row, col)
                col += 1
                if col >= 2:
                    col = 0
                    row += 1
                shown += 1
        self.grid.setRowStretch(row, 1)
        self.lb_filter.setText(tr("显示 {a} / {b} 个音色", a=shown, b=len(self.cards)))

    # ---------------- 选择 / 试听
    def _pick(self, key: str):
        self.speaker_key = key
        for card in self.cards:
            card.set_selected(card.key == key)
        name = next((d["name"] for d in VOICE_ASSETS if d["key"] == key), key)
        self.statusRequested.emit(tr("已选择音色「{a}」，输入文本后点合成语音", a=name))
        if self.toast:
            self.toast.show_text(tr("当前音色：{a}", a=name))

    def _preview_speaker(self, key: str):
        name = next((d["name"] for d in VOICE_ASSETS if d["key"] == key), key)
        path = PREVIEW_DIR / f"{key}.wav"
        if path.exists() and path.stat().st_size > 0:
            PLAYER.play(str(path))
            self.statusRequested.emit(tr("试听「{a}」", a=name))
            return
        if self.engine.generating:
            if self.toast:
                self.toast.show_text(tr("正在生成音频，等这次结束再试听"))
            return
        card = next((c for c in self.cards if c.key == key), None)
        if card:
            card.set_busy(True)
        self._previewing = key
        self.statusRequested.emit(tr("正在为「{a}」生成试听…", a=name))
        self._preview = PreviewWorker(self.engine,
                                      key,
                                      f"你好，我是{name}。很高兴认识你，这是我的音色试听。",
                                      PREVIEW_DIR, parent=self)
        self._preview.ok.connect(self._on_preview_ok)
        self._preview.fail.connect(self._on_preview_fail)
        self._preview.start()

    def _on_preview_ok(self, key: str, path: str):
        card = next((c for c in self.cards if c.key == key), None)
        if card:
            card.set_busy(False)
        self.statusRequested.emit(tr("试听生成完成，已开始播放"))
        PLAYER.play(path)
        if self.toast:
            self.toast.show_text(tr("试听已生成，下次点同一音色秒开"))

    def _on_preview_fail(self, key: str, msg: str):
        card = next((c for c in self.cards if c.key == key), None)
        if card:
            card.set_busy(False)
        self.statusRequested.emit(tr("试听生成失败：{a}", a=msg))
        if self.toast:
            self.toast.show_text(tr("试听生成失败：{a}", a=msg), 4000)

    def _restyle(self):
        for card in self.cards:
            card.restyle()

    # ---------------- 生成
    def payload(self) -> dict:
        # 精品音色模型（0.6B CustomVoice）在库代码里会丢弃 instruct，
        # 这里不再假装能写语气，只传文本 / 语言 / 音色。
        return {"text": self.editor.toPlainText(), "language": self.cmb_lang.currentData(),
                "speaker": self.speaker_key, "instruct": ""}


# ---------------------------------------------------------------- 模型
# ---------------------------------------------------------------- 模型
def _fmt_stars(n: int) -> str:
    """14900 → '14.9K'；不足一千就直接显示数字。"""
    if n >= 1000000:
        return f"{n / 1000000:.1f}M".replace(".0M", "M")
    if n >= 1000:
        return f"{n / 1000:.1f}K".replace(".0K", "K")
    return str(int(n))


class StarFetchWorker(QThread):
    """启动时去 GitHub 取一次真实星标数。失败就静默保留本地缓存值。"""
    ok = Signal(str, str)          # (格式化数字, 同步时间)

    API = "https://api.github.com/repos/QwenLM/Qwen3-TTS"

    def run(self):
        try:
            import json as _json
            import urllib.request
            req = urllib.request.Request(
                self.API,
                headers={"User-Agent": "QwenTTS-Studio/2.3",
                         "Accept": "application/vnd.github+json"},
            )
            with urllib.request.urlopen(req, timeout=6) as r:
                data = _json.loads(r.read().decode("utf-8", "ignore"))
            n = int(data.get("stargazers_count") or 0)
            if n <= 0:
                return
            self.ok.emit(_fmt_stars(n), time.strftime("%Y-%m-%d %H:%M"))
        except Exception as e:
            log(f"星标同步失败（沿用本地值）：{e}")


class ModelsPage(QWidget):
    """模型页：按内容识别三个 Qwen3-TTS 模型，并展示完整信息卡。"""
    statusRequested = Signal(str)
    modelsChanged = Signal()

    REPO_URL = "https://github.com/QwenLM/Qwen3-TTS"
    STARS = "14.9K"

    SPECS = [
        {
            "name": "声音设计",
            "en": "VoiceDesign",
            "tag": "自由造声",
            "desc": "用一段文字描述年龄、性别、音色、语气和场景，直接创造全新的声音；不需要参考录音。",
            "fit": "适合广告配音、旁白、角色声音、短视频口播。",
            "feat": "描述越具体越稳定；描述留空会随机造声，适合先试方向再细调。",
            "hf": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
        },
        {
            "name": "语音克隆",
            "en": "Base",
            "tag": "复刻音色",
            "desc": "给一段参考音频，复刻说话人的音色与说话方式；支持跨语言使用，参考文本可留空走零样本。",
            "fit": "适合个人 IP、影视解说、角色配音、批量口播。",
            "feat": "参考音频越干净、越长，相似度越高；填参考文本会走 ICL 高质量模式。",
            "hf": "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
        },
        {
            "name": "精品音色",
            "en": "CustomVoice",
            "tag": "预置主播",
            "desc": "内置 9 个官方主播音色，覆盖温柔女声、沉稳男声、日系/韩系与北京/四川方言；不需要参考录音。",
            "fit": "适合批量口播、课程、客服、有声书。",
            "feat": "可直接选音色，并用文字指令控制情绪、语速和语气。",
            "hf": "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
        },
    ]

    def __init__(self, config: Config, engine: Engine, parent=None):
        super().__init__(parent)
        self.config = config
        self.engine = engine
        self.toast = None
        self.rows: list[dict] = []
        self._dl_worker = None
        self._dl_key = ""
        self._dl_failed = ""
        self._star_worker = None
        self.star_labels: list = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        outer.addWidget(scroll)
        inner = QWidget()
        inner.setStyleSheet("background: transparent;")
        scroll.setWidget(inner)
        root = QVBoxLayout(inner)
        root.setContentsMargins(26, 20, 26, 16)
        root.setSpacing(12)

        # 页头
        head = QHBoxLayout()
        box = QVBoxLayout()
        box.setSpacing(4)
        box.addWidget(label(tr("page.models.title", "模型"), "h1"))
        box.addWidget(label(tr("模型页：已安装模型全部在本地加载；缺失时可在线下载，文件夹改名不影响识别"), "hint"))
        head.addLayout(box)
        head.addStretch(1)

        self.lb_summary = label("", "pillAccent")
        head.addWidget(self.lb_summary, alignment=Qt.AlignVCenter)
        btn_open = QPushButton(tr("打开 models 目录"))
        btn_open.setObjectName("ghost")
        btn_open.setCursor(Qt.PointingHandCursor)
        btn_open.clicked.connect(self.open_dir)
        head.addWidget(btn_open)
        btn_refresh = QPushButton(tr("btn.refresh", "刷新"))
        btn_refresh.setObjectName("ghost")
        btn_refresh.setCursor(Qt.PointingHandCursor)
        btn_refresh.clicked.connect(self.refresh)
        head.addWidget(btn_refresh)
        root.addLayout(head)

        # 存储位置
        c1 = Card(margins=(16, 12, 16, 12), spacing=6)
        c1.box.addWidget(label(tr("存储位置"), "label"))
        self.lb_path = label(str(MODELS_ROOT), "hint")
        self.lb_path.setTextInteractionFlags(Qt.TextSelectableByMouse)
        c1.box.addWidget(self.lb_path)
        root.addWidget(c1)

        # 三个模型卡
        for spec in self.SPECS:
            root.addWidget(self._build_model_card(spec))

        # 识别说明
        info = Panel()
        info.box.addWidget(label(tr("自动识别规则"), "label"))
        t = label(tr("读取每个模型 config.json 的 tts_model_type 判断类型，不再依赖文件夹名或绝对路径；"
                     "同一类型有多份完整模型时，优先使用权重文件最大的那一份。"),
                  "hint")
        t.setWordWrap(True)
        info.box.addWidget(t)
        root.addWidget(info)

        bar = QHBoxLayout()
        bar.addWidget(label(tr("模型版本 · Qwen3-TTS-12Hz-1.7B · 本地推理"), "tiny"))
        bar.addStretch(1)
        root.addLayout(bar)
        root.addStretch(1)

        self.refresh()
        self._sync_stars()

    # ------------------------------------------------------------ 星标
    def _sync_stars(self):
        """启动时同步一次 GitHub 星标；后台线程跑，失败不影响界面。"""
        if self._star_worker is not None and self._star_worker.isRunning():
            return
        w = StarFetchWorker(self)
        w.ok.connect(self._on_stars)
        w.finished.connect(w.deleteLater)
        self._star_worker = w
        w.start()

    def _on_stars(self, text: str, when: str):
        try:
            for lb in self.star_labels:
                lb.setText(text)
                lb.setToolTip(tr("QwenLM/Qwen3-TTS · GitHub 星标 · 启动时实时同步（{a}）", a=when))
            self.config.set("github_stars", text)
            self.config.save()
            log(f"星标已同步：{text}（{when}）")
        except Exception as e:
            log(f"星标写入失败：{e}")

    def _build_model_card(self, spec: dict) -> QWidget:
        card = Card(margins=(16, 13, 16, 13), spacing=7)
        top = QHBoxLayout()
        top.setSpacing(10)

        title_box = QVBoxLayout()
        title_box.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        title_row.addWidget(label(tr("{a} · {b}", a=tr(spec["name"]), b=spec["en"]), "modelTitle"))
        title_row.addWidget(label(tr(spec["tag"]), "pillAccent"))
        title_row.addStretch(1)
        title_box.addLayout(title_row)
        top.addLayout(title_box, 1)

        icon = QLabel()
        icon.setFixedSize(20, 20)
        icon.setStyleSheet("background: transparent;")
        top.addWidget(icon)
        status = label("", "tiny")
        status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        top.addWidget(status)

        btn_dir = QPushButton(tr("打开目录"))
        btn_dir.setObjectName("ghostSm")
        btn_dir.setCursor(Qt.PointingHandCursor)
        btn_dir.clicked.connect(lambda _=False, k=spec["name"]: self.open_model(k))
        btn_dir.setFixedHeight(32)
        top.addWidget(btn_dir)
        btn_dl = QPushButton(tr("下载模型"))
        btn_dl.setObjectName("ghostSm")
        btn_dl.setCursor(Qt.PointingHandCursor)
        btn_dl.clicked.connect(lambda _=False, k=spec["name"]: self.start_download(k))
        btn_dl.setFixedHeight(32)
        btn_dl.hide()
        top.addWidget(btn_dl)
        card.box.addLayout(top)

        badges = QHBoxLayout()
        badges.setSpacing(6)
        star = self._star_badge()
        star.setToolTip(tr("QwenLM/Qwen3-TTS · GitHub 星标 · 启动时实时同步"))
        badges.addWidget(star)
        badges.addWidget(label("1.7B", "pill"))
        size = label("", "pill")
        badges.addWidget(size)
        badges.addWidget(label("12Hz", "pill"))
        badges.addWidget(label("24 kHz", "pill"))
        badges.addWidget(label(tr("10 语言"), "pill"))
        badges.addStretch(1)
        card.box.addLayout(badges)

        desc = label(tr(spec["desc"]), "modelBody")
        desc.setWordWrap(True)
        card.box.addWidget(desc)

        fit = label(tr("适合：") + tr(spec["fit"]), "modelMeta")
        fit.setWordWrap(True)
        card.box.addWidget(fit)

        feat = label(tr("特点：") + tr(spec["feat"]), "modelMeta")
        feat.setWordWrap(True)
        card.box.addWidget(feat)

        meta = label("", "modelMeta")
        meta.setWordWrap(True)
        meta.setTextInteractionFlags(Qt.TextSelectableByMouse)
        card.box.addWidget(meta)

        src = QHBoxLayout()
        src.setSpacing(3)
        src.addWidget(label(tr("来源："), "tiny"))
        for text, url in (("GitHub", self.REPO_URL),
                          ("Hugging Face", f"https://huggingface.co/{spec['hf']}")):
            b = QPushButton(text)
            b.setObjectName("link")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, u=url: QDesktopServices.openUrl(QUrl(u)))
            src.addWidget(b)
            src.addWidget(label("·", "tiny"))
        src.addStretch(1)
        card.box.addLayout(src)

        # 下载区：只有未安装时才显示
        dl_panel = Panel(margins=(10, 8, 10, 8), spacing=6)
        dl_panel.hide()
        dl_row = QHBoxLayout()
        dl_row.setSpacing(8)
        dl_bar = QProgressBar()
        dl_bar.setRange(0, 100)
        dl_bar.setValue(0)
        dl_bar.setTextVisible(False)
        dl_bar.setFixedHeight(7)
        dl_row.addWidget(dl_bar, 1)
        dl_pct = label("0%", "tiny")
        dl_pct.setMinimumWidth(170)
        dl_pct.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        dl_row.addWidget(dl_pct)
        dl_panel.box.addLayout(dl_row)
        dl_stage = label("", "tiny")
        dl_stage.setWordWrap(True)
        dl_panel.box.addWidget(dl_stage)
        dl_btns = QHBoxLayout()
        dl_btns.setSpacing(8)
        btn_cancel = QPushButton(tr("取消下载"))
        btn_cancel.setObjectName("ghostSm")
        btn_cancel.setCursor(Qt.PointingHandCursor)
        btn_cancel.setFixedHeight(32)
        btn_cancel.clicked.connect(self.cancel_download)
        dl_btns.addWidget(btn_cancel)
        btn_src = QPushButton(tr("切换线路"))
        btn_src.setObjectName("ghostSm")
        btn_src.setCursor(Qt.PointingHandCursor)
        btn_src.setFixedHeight(32)
        btn_src.setToolTip(tr("下载慢就换一条线路，已下载的部分会接着用"))
        btn_src.clicked.connect(self.pick_download_source)
        btn_src.hide()
        dl_btns.addWidget(btn_src)
        dl_btns.addStretch(1)
        dl_panel.box.addLayout(dl_btns)
        card.box.addWidget(dl_panel)

        self.rows.append({"key": spec["name"], "icon": icon, "status": status,
                          "size": size, "meta": meta, "btn_dl": btn_dl,
                          "dl_panel": dl_panel, "dl_bar": dl_bar,
                          "dl_pct": dl_pct, "dl_stage": dl_stage,
                          "btn_cancel": btn_cancel, "btn_src": btn_src})
        return card

    def _star_badge(self) -> QFrame:
        """参考拾音成字的金色星标：星形与数字加重，GitHub 弱化。

        数字用上次同步到的真实值，启动后由后台线程刷新成最新。
        """
        frame = QFrame()
        frame.setObjectName("starPill")
        lay = QHBoxLayout(frame)
        lay.setContentsMargins(8, 2, 8, 2)
        lay.setSpacing(3)
        lay.addWidget(label("★", "starGlyph"))
        lb = label(str(self.config.get("github_stars", self.STARS)), "starCount")
        lb.setToolTip(tr("QwenLM/Qwen3-TTS · GitHub 星标 · 启动时实时同步"))
        self.star_labels.append(lb)
        lay.addWidget(lb)
        lay.addWidget(label("GitHub", "starName"))
        return frame

    def refresh(self):
        found = scan_models()
        loaded = self.engine.loaded_mode()
        self.lb_summary.setText(tr("{a}/3 已就绪", a=len(found)))
        for row in self.rows:
            key = row["key"]
            path = found.get(key)
            ready = path is not None
            icon = row["icon"]
            status = row["status"]
            size = row["size"]
            meta = row["meta"]
            btn_dl = row["btn_dl"]
            downloading = (self._dl_worker is not None
                           and self._dl_worker.isRunning()
                           and self._dl_key == key)
            if ready:
                icon.setPixmap(glyph_icon("checkCircle", C["accent"], 20).pixmap(20, 20))
                icon.setToolTip(tr("已安装"))
                if loaded == key:
                    status.setText(tr("使用中 · 已加载"))
                    status.setObjectName("tinyAcc")
                    repolish(status)
                else:
                    status.setText(tr("已安装"))
                    status.setObjectName("tinyAcc")
                    repolish(status)
                size.setText(_size_text(path))
                meta.setText(tr("路径：models\\{a}　·　显存建议 8 GB", a=path.name))
                btn_dl.hide()
                row["dl_panel"].hide()
            else:
                icon.setPixmap(glyph_icon("download", C["sub2"], 20).pixmap(20, 20))
                icon.setToolTip(tr("未安装 · 可在线下载，也可以手动放入 models 目录"))
                status.setText(tr("下载中…") if downloading else tr("未安装"))
                status.setObjectName("tiny")
                repolish(status)
                size.setText("4.2 GB")
                expected = MODEL_PATHS[key]
                meta.setText(tr("路径：models\\{a}（未找到完整模型；改名后仍会识别）", a=expected.name))
                btn_dl.setVisible(not downloading)
                if not downloading:
                    btn_dl.setText(tr("重试下载") if self._dl_failed == key else tr("下载模型"))
            icon.setCursor(Qt.PointingHandCursor)
            icon.mousePressEvent = (lambda ev, k=key: self.open_model(k))

    def _row_for(self, key: str) -> dict:
        for row in self.rows:
            if row["key"] == key:
                return row
        return {}

    def start_download(self, key: str):
        if self._dl_worker is not None and self._dl_worker.isRunning():
            if self.toast is not None:
                self.toast.show_text(tr("已有模型正在下载，先取消或等它完成"))
            return
        if not model_download.REPOS.get(key):
            return
        row = self._row_for(key)
        if not row:
            return
        self._dl_key = key
        self._dl_failed = ""
        self._dl_worker = model_download.ModelDownloadWorker(key, self)
        w = self._dl_worker
        w.progress.connect(self._dl_progress)
        w.stage.connect(self._dl_stage)
        w.done.connect(self._dl_done)
        w.finished.connect(self._dl_finished)
        row["dl_panel"].show()
        row["dl_bar"].setValue(0)
        row["dl_pct"].setText("0%")
        row["dl_stage"].setText(tr("正在准备下载…"))
        row["btn_cancel"].setEnabled(True)
        row["btn_cancel"].setText(tr("取消下载"))
        row["btn_src"].hide()
        row["btn_dl"].hide()
        row["status"].setText(tr("下载中…"))
        self.statusRequested.emit(tr("开始下载「{a}」模型…", a=key))
        w.start()

    def cancel_download(self):
        w = self._dl_worker
        if w is None or not w.isRunning():
            return
        w.cancel()
        row = self._row_for(self._dl_key)
        if row:
            row["btn_cancel"].setEnabled(False)
            row["btn_cancel"].setText(tr("正在取消…"))
            row["dl_stage"].setText(tr("正在停止下载，已下载的部分会保留…"))

    def pick_download_source(self):
        w = self._dl_worker
        if w is None or not w.isRunning():
            return
        row = self._row_for(self._dl_key)
        if not row:
            return
        items = w.source_list()
        menu = QMenu(self)
        menu.setStyleSheet("QMenu { padding: 6px; }")
        menu.addAction(tr("　下载线路（点击切换，已下的部分不重下）")).setEnabled(False)
        menu.addSeparator()
        cur = w.cur_source()
        for i, (name, _url, _mbps) in enumerate(items):
            mark = "✓ " if name == cur else "　 "
            act = menu.addAction(mark + name)
            act.triggered.connect(lambda _=False, k=i: self.switch_download_source(k))
        menu.exec(row["btn_src"].mapToGlobal(row["btn_src"].rect().bottomLeft()))

    def switch_download_source(self, idx: int):
        w = self._dl_worker
        if w is None or not w.isRunning():
            return
        w.switch_source(idx)
        items = w.source_list()
        name = items[idx][0] if 0 <= idx < len(items) else ""
        row = self._row_for(self._dl_key)
        if row:
            row["btn_src"].setText(tr("切换线路 · {a}", a=name))
            row["dl_stage"].setText(tr("正在切到「{a}」，从已下载的部分续传…", a=name))

    def _dl_stage(self, key: str, text: str):
        row = self._row_for(self._dl_key)
        if row:
            row["dl_stage"].setText(text)

    def _dl_progress(self, d: dict):
        row = self._row_for(self._dl_key)
        if not row:
            return
        pct = int(d.get("pct") or 0)
        row["dl_bar"].setValue(max(0, min(100, pct)))
        parts = [f"{pct}%"]
        total = d.get("total") or 0
        got = d.get("got") or 0
        if total:
            parts.append(f"{model_download.fmt_bytes(got)} / {model_download.fmt_bytes(total)}")
        spd = d.get("speed") or 0
        if spd:
            parts.append(model_download.fmt_speed(spd))
            if d.get("eta"):
                parts.append("剩余 " + model_download.fmt_eta(d["eta"]))
        row["dl_pct"].setText(" · ".join(parts))
        src = d.get("src") or ""
        if src:
            row["btn_src"].setText(tr("切换线路 · {a}", a=src))
            row["btn_src"].show()
        files, total_files = d.get("done_files") or 0, d.get("total_files") or 0
        if total_files:
            path = str(d.get("path") or "")
            name = Path(path).name if path else ""
            row["dl_stage"].setText(
                f"正在下载 {min(files + 1, total_files)}/{total_files}"
                + (f" · {name}" if name else ""))

    def _dl_done(self, ok: bool, msg: str):
        key = self._dl_key
        row = self._row_for(key)
        if row:
            row["btn_cancel"].hide()
            row["btn_src"].hide()
            row["dl_stage"].setText(msg)
            if ok:
                row["dl_bar"].setValue(100)
                row["dl_pct"].setText(tr("100% · 已完成"))
            else:
                self._dl_failed = key
        if ok:
            self.statusRequested.emit(msg)
            self.refresh()
            self.modelsChanged.emit()
            if self.toast is not None:
                self.toast.show_text(msg)
        elif self.toast is not None:
            self.toast.show_text(msg)

    def _dl_finished(self):
        worker = self.sender()
        if worker is not self._dl_worker:
            return
        self._dl_worker = None
        self._dl_key = ""
        self.refresh()

    def shutdown(self):
        """退出软件时停止下载线程，保留 .part 以便下次续传。"""
        w = self._dl_worker
        if w is not None and w.isRunning():
            w.cancel()
            w.wait(3000)

    def open_model(self, key: str):
        path = scan_models().get(key)
        if path is not None:
            os.startfile(str(path))
            return
        box = QMessageBox(self)
        box.setWindowTitle(tr("模型未安装"))
        box.setIcon(QMessageBox.Information)
        box.setTextFormat(Qt.PlainText)
        box.setText(tr("{a} 模型文件缺失。", a=key))
        box.setInformativeText(
            f"把完整的模型文件夹放进：\n{MODELS_ROOT}\n\n"
            "文件夹名可以自定义，程序会读取 config.json 的 tts_model_type 自动识别。")
        box.setStandardButtons(QMessageBox.Ok)
        box.setMinimumWidth(460)
        box.exec()

    def open_dir(self):
        if MODELS_ROOT.exists():
            os.startfile(str(MODELS_ROOT))
        else:
            self.statusRequested.emit(tr("模型目录不存在：{a}", a=MODELS_ROOT))


# ---------------------------------------------------------------- 作品库
class _SelZone(QFrame):
    """作品库列表区：在空白处按住左键拖拽 = 框选（和批量输出页同一套）。

    橡皮筋是自绘 QWidget（中性灰，不偏蓝），父级挂本区、坐标全程用本区坐标，
    行也是本区子控件，几何直接可比较，滚动不会偏。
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
            self.page.clear_selection()       # 空白单击 = 取消全选
        e.accept()


class _HistoryRow(QFrame):
    """作品库一行：点选 / Ctrl / Shift 由页面算，按住上下拖 = 调顺序（可整组搬）。"""

    clicked = Signal(str, object)         # path, KeyboardModifiers
    released = Signal(str)                # path（没拖动就松手）
    dragStarted = Signal(str)
    dragMoved = Signal(object)
    dragFinished = Signal()
    menuRequested = Signal(str, object)   # path, 全局坐标（右键：目录/字幕/音频/移出）

    def __init__(self, path: str, parent=None):
        super().__init__(parent)
        self.path = path
        self.setObjectName("panel")
        self._press = None
        self._dragging = False

    def set_selected(self, on: bool):
        self.setProperty("sel", "true" if on else "false")
        repolish(self)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._press = e.position().toPoint()
            self._dragging = False
            self.clicked.emit(self.path, e.modifiers())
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
            self._dragging = True           # 越过 8px 才算拖，免得手抖误触
            self.setCursor(Qt.ClosedHandCursor)
            self.dragStarted.emit(self.path)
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
            self.released.emit(self.path)
        super().mouseReleaseEvent(e)

    def contextMenuEvent(self, e):
        # 右键菜单交给页面拼（目录 / 字幕 / 音频 / 移出列表，多选时整批生效）
        self.menuRequested.emit(self.path, e.globalPos())
        e.accept()


class HistoryPage(QWidget):
    statusRequested = Signal(str)

    def __init__(self, config: Config, parent=None):
        super().__init__(parent)
        self.config = config
        self.toast = None
        self.rows: list[QWidget] = []
        self.row_map: dict[str, QWidget] = {}
        self._dur_labels: dict[str, QLabel] = {}
        self._dur_meta: dict[str, tuple] = {}
        self._probe: Optional[DurProbe] = None
        # 行内波形：path -> RowWave，峰值由 wavecache 后台算，算好一个填一个
        self._waves: dict[str, QWidget] = {}
        self._play_btns: dict[str, QPushButton] = {}
        self._wave_worker: Optional[wavecache.WaveWorker] = None
        self._play_path: Optional[str] = None
        # 选择（和批量输出页同一套）：点选 / Ctrl 加选 / Shift 连选 / 空白框选 / Del 删除
        self.selected: set[str] = set()
        self.anchor: Optional[int] = None
        self._pending_single: Optional[str] = None
        self._order: list[str] = []          # 当前完整排序（文件名），拖动排序后落盘
        self._shown_paths: list[str] = []
        self._drag_paths: list[str] = []
        self._drop_pos: Optional[int] = None
        self.setFocusPolicy(Qt.StrongFocus)

        root = QVBoxLayout(self)
        root.setContentsMargins(26, 20, 26, 12)
        root.setSpacing(14)

        head = QHBoxLayout()
        box = QVBoxLayout()
        box.setSpacing(4)
        box.addWidget(label(tr("作品库"), "h1"))
        head.addLayout(box)
        head.addStretch(1)

        self.lb_total = label("", "tiny")
        head.addWidget(self.lb_total)
        head.addSpacing(6)

        # 「打开输出目录 / 导字幕 / 导音频 / 移出列表」都收进行的右键菜单了，
        # 头部长条只留刷新与批量导出（刷新在左、批量导出在右，主操作走渐变），
        # 行尾只留一颗试听键，界面干净
        btn_ref = QPushButton(tr("btn.refresh", "刷新"))
        btn_ref.setObjectName("ghost")
        btn_ref.setCursor(Qt.PointingHandCursor)
        btn_ref.clicked.connect(self.refresh)
        head.addWidget(btn_ref)

        btn_batch = QPushButton(tr("批量导出"))
        btn_batch.setObjectName("gradFill")          # 主操作：软件自身主题渐变
        btn_batch.setCursor(Qt.PointingHandCursor)
        btn_batch.setToolTip(tr("选中若干篇就只导这些；没选就导当前筛选出来的全部（WAV / FLAC / MP3，带进度，不会覆盖原 wav）"))
        btn_batch.clicked.connect(self._batch_export)
        head.addWidget(btn_batch)
        root.addLayout(head)

        # ---------------- 概况：作品数 / 累计时长 / 平均时长
        # 跟「批量输出」页的汇总条同一套版式：一条卡片、三项等分、细竖线分隔、单位小字
        self.stat_vals: dict[str, QLabel] = {}
        self.summary_strip = Card(margins=(20, 12, 18, 12), spacing=0)
        srow = QHBoxLayout()
        srow.setSpacing(0)
        srow.setContentsMargins(0, 0, 0, 0)

        def _vsep():
            b = QWidget()
            v = QVBoxLayout(b)
            v.setContentsMargins(10, 0, 10, 0)
            v.setSpacing(0)
            ln = QFrame()
            ln.setObjectName("statSep")
            ln.setFixedSize(1, 30)
            v.addWidget(ln, 0, Qt.AlignVCenter)
            b.setFixedWidth(21)
            return b

        for i, (cap, unit) in enumerate((("作品总数", "篇"), ("累计时长", ""), ("平均时长", ""))):
            if i:
                srow.addWidget(_vsep())
            cell_w = QWidget()
            cell = QVBoxLayout(cell_w)
            cell.setContentsMargins(0, 0, 0, 0)
            cell.setSpacing(2)
            cell.addWidget(label(tr(cap), "tiny"))
            line = QHBoxLayout()
            line.setContentsMargins(0, 0, 0, 0)
            line.setSpacing(3)
            val = label("—", "statValue")
            line.addWidget(val, 0, Qt.AlignBottom)
            if unit:
                line.addWidget(label(tr(unit), "statUnit"), 0, Qt.AlignBottom)
            line.addStretch(1)
            cell.addLayout(line)
            self.stat_vals[cap] = val
            srow.addWidget(cell_w, 1, Qt.AlignVCenter)
        self.summary_strip.box.addLayout(srow)
        root.addWidget(self.summary_strip)

        # ---------------- 搜索 + 类型筛选
        tool = QHBoxLayout()
        tool.setSpacing(8)
        self.q = QLineEdit()
        self.q.setObjectName("entry")
        self.q.setPlaceholderText(tr("搜索作品名或稿件内容…"))
        self.q.setFixedHeight(34)
        self.q.setMaximumWidth(300)
        self.q.addAction(glyph_icon("search", C["sub2"], 14), QLineEdit.LeadingPosition)
        self.q.textChanged.connect(lambda *_: self.refresh())
        tool.addWidget(self.q)
        self.f_mode = Combo()
        self.f_mode.addItems([tr(x) for x in ("全部类型", "声音设计", "语音克隆", "精品音色")])
        for _i, _m in enumerate(("全部类型", "声音设计", "语音克隆", "精品音色")):
            self.f_mode.setItemData(_i, _m)
        self.f_mode.setFixedWidth(124)
        self.f_mode.currentIndexChanged.connect(lambda *_: self.refresh())
        tool.addWidget(self.f_mode)
        tool.addStretch(1)
        self.lb_sel = label("", "tiny")
        tool.addWidget(self.lb_sel)
        self.lb_filter2 = label("", "tiny")
        tool.addWidget(self.lb_filter2)
        root.addLayout(tool)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.zone = _SelZone(self)
        self.vbox = QVBoxLayout(self.zone)
        self.vbox.setContentsMargins(0, 0, 8, 0)
        self.vbox.setSpacing(8)
        self.vbox.addStretch(1)
        self.scroll.setWidget(self.zone)
        root.addWidget(self.scroll, 1)

        # 拖动调顺序时那条青色插入线（挂在列表区上，几何用本区坐标）
        self._drag_line = QWidget(self.zone)
        self._drag_line.setObjectName("dropLine")
        self._drag_line.setAttribute(Qt.WA_StyledBackground, True)
        self._drag_line.hide()

        # 拖动时跟着鼠标的长条悬浮窗（行快照 + ×N），和批量输出页同一套
        self._ghost = DragGhost(self.zone)

        # Del 删除选中（只在作品库页内有焦点时生效，搜索框里按 Del 不会删文件）
        sc_del = QShortcut(QKeySequence(Qt.Key_Delete), self)
        sc_del.setContext(Qt.WidgetWithChildrenShortcut)
        sc_del.activated.connect(self._del_shortcut)

        # Ctrl+A 全选当前筛选出来的作品（焦点在搜索框里时让给输入框，不抢）
        sc_all = QShortcut(QKeySequence.SelectAll, self)
        sc_all.setContext(Qt.WidgetWithChildrenShortcut)
        sc_all.activated.connect(self._select_all_shortcut)

        self.empty = label(tr("还没有作品，去生成第一段语音吧。"), "hint")
        self.empty.setAlignment(Qt.AlignCenter)
        root.addWidget(self.empty, 1, Qt.AlignCenter)

        self.refresh()
        THEME_SIGNAL.changed.connect(lambda _m: self.refresh())
        # 试听进度：只有「正在响的那一篇」的波形上青，其余保持中性灰
        PLAYER.positionChanged.connect(self._on_play_pos)
        PLAYER.stateChanged.connect(self._on_play_state)
        PLAYER.pathTouched.connect(self._focus_playing)
        # Player 只在 seek / 播完时发位置，播放途中靠这个 120ms 的计时器刷新播放头
        self._pos_timer = QTimer(self)
        self._pos_timer.setInterval(120)
        self._pos_timer.timeout.connect(lambda: self._on_play_pos(PLAYER.position()))

    def _open_dir(self):
        d = Path(self.config.get("output_dir"))
        d.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(d))
        except Exception as e:
            self.statusRequested.emit(tr("打开失败：{a}", a=e))

    def refresh(self):
        while self.vbox.count() > 1:
            item = self.vbox.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self.rows.clear()
        self.row_map.clear()
        self._dur_labels.clear()
        self._dur_meta.clear()
        self._waves.clear()
        self._play_btns.clear()

        d = Path(self.config.get("output_dir"))
        all_files = self._ordered_files(d)

        from .taskqueue import text_for_output          # 本地导入：避开模块循环

        q = self.q.text().strip().lower() if getattr(self, "q", None) is not None else ""
        mode_f = self.f_mode.currentData() if getattr(self, "f_mode", None) is not None else "全部类型"
        files = []
        self._q_hits = {}                       # 命中稿件时记下是哪段句子，行上给个小标记
        for f in all_files:
            if mode_f != "全部类型" and mode_f not in f.stem:
                continue
            if not q:
                files.append(f)
                continue
            if q in f.stem.lower():             # 先按作品名
                files.append(f)
                continue
            txt = text_for_output(str(f))       # 再按稿件内容
            pos = txt.lower().find(q) if txt else -1
            if pos < 0:
                continue
            self._q_hits[f.name] = txt[max(0, pos - 8):pos + len(q) + 12].replace("\n", " ")
            files.append(f)

        # 概况：始终统计全部作品，不受搜索影响
        secs = [durcache.cached(str(f)) for f in all_files]
        known = [s for s in secs if s]
        total_sec = sum(known)
        if "作品总数" in self.stat_vals:
            n_all = len(all_files)
            v_total = self.stat_vals["作品总数"]
            v_total.setText(str(n_all))
            zero = (n_all == 0)
            if v_total.property("zero") != zero:
                v_total.setProperty("zero", zero)
                repolish(v_total)
            self.stat_vals["累计时长"].setText(fmt_time(total_sec) if known else "00:00")
            avg = total_sec / len(known) if known else 0
            self.stat_vals["平均时长"].setText(fmt_time(avg) if known else "00:00")
        if getattr(self, "lb_filter2", None) is not None:
            self.lb_filter2.setText(f"显示 {len(files)} / {len(all_files)}" if (q or mode_f != "全部类型") else "")

        self.empty.setVisible(not files)
        if getattr(self, "empty", None) is not None:
            self.empty.setText(tr("没有匹配的作品，试试清空搜索词或换个类型") if (all_files and not files)
                               else tr("还没有作品，去生成第一段语音吧。"))
        self.scroll.setVisible(bool(files))
        if getattr(self, "lb_total", None) is not None:
            total_sec = sum(durcache.cached(str(f)) or 0 for f in files)
            self.lb_total.setText(tr("共 {a} 个作品", a=len(files))
                                  + (tr(" · 累计 {a}", a=fmt_time(total_sec)) if total_sec else ""))

        need_probe: list[str] = []
        need_wave: list[str] = []
        shown = files[:200]
        self._shown_files = shown                 # 批量导出就导这一批（跟当前筛选一致）
        self._shown_paths = [str(f) for f in shown]
        for f in shown:
            row = _HistoryRow(str(f))
            row.setObjectName("panel")
            h = QHBoxLayout(row)
            h.setContentsMargins(14, 10, 12, 10)
            h.setSpacing(10)

            name = f.stem
            parts = name.split("_", 1)
            title = parts[1] if len(parts) > 1 else name
            mode = next((m for m in ("声音设计", "语音克隆", "精品音色") if m in name), "音频")
            stamp = time.strftime("%m-%d %H:%M", time.localtime(f.stat().st_mtime))
            mb = f.stat().st_size / 1024 / 1024

            info = QVBoxLayout()
            info.setSpacing(2)
            t = ElideLabel(title, Qt.ElideRight)
            t.setStyleSheet("font-size: 13px; font-weight: 600; background: transparent;")
            info.addWidget(t)

            # 时长优先读缓存；没缓存先显示占位符，交给后台线程探测
            key = str(f)
            sec = durcache.cached(key)
            dur_txt = fmt_time(sec) if sec else "…"
            sub = QLabel(f"{stamp} · {mb:.1f} MB")
            sub.setStyleSheet(f"color: {C['sub2']}; font-size: 11px; background: transparent;")
            info.addWidget(sub)
            hit = getattr(self, "_q_hits", {}).get(f.name)
            if hit:
                lb_hit = ElideLabel(f"稿件命中：…{hit}…", Qt.ElideRight)
                lb_hit.setStyleSheet(f"color: {C['accent']}; font-size: 11px; background: transparent;")
                info.addWidget(lb_hit)
            # 文字列定宽（不占多余空白），波形才能整体往前靠
            info_box = QWidget()
            info_box.setLayout(info)
            info.setContentsMargins(0, 0, 0, 0)
            info_box.setFixedWidth(250)
            h.addWidget(info_box, 0, Qt.AlignVCenter)
            self._dur_meta[key] = (stamp, mb)

            # 行内波形：一眼看出这段音频的起伏；点一下从那个位置试听
            # 定宽 300、高 30 —— 与「批量输出」页完成行的波形同一尺寸，两页看起来是一套
            wave = RowWave()
            wave.setFixedWidth(300)
            wave.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            pv = wavecache.cached(key)
            if pv:
                wave.set_peaks(pv)
            else:
                need_wave.append(key)
            wave.seeked.connect(lambda frac, p=key: play_at(p, frac))
            h.addSpacing(4)
            h.addWidget(wave, 1, Qt.AlignVCenter)
            # 波形尾紧跟这条音频的时长（副行里那个 00:04 已挪到这儿）
            lb_dur = QLabel(dur_txt)
            lb_dur.setStyleSheet(f"color: {C['sub2']}; font-size: 11px; background: transparent;")
            lb_dur.setMinimumWidth(30)
            lb_dur.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            h.addSpacing(6)
            h.addWidget(lb_dur, 0, Qt.AlignVCenter)
            h.addStretch(1)
            self._waves[key] = wave
            self._dur_labels[key] = lb_dur
            if not sec:
                need_probe.append(key)

            pill = QLabel(tr(mode))
            pill.setObjectName("pill")
            h.addWidget(pill, alignment=Qt.AlignVCenter)

            b_play = icon_button("play", C["accent"], 14, tr("试听"))
            b_play.clicked.connect(lambda _=False, p=str(f): PLAYER.toggle(p))
            h.addWidget(b_play)
            self._play_btns[key] = b_play

            row.clicked.connect(self._click_select)
            row.released.connect(self._on_row_released)
            row.dragStarted.connect(self._reorder_begin)
            row.dragMoved.connect(self._reorder_move)
            row.dragFinished.connect(self._reorder_end)
            row.menuRequested.connect(self._row_menu)
            row.set_selected(str(f) in self.selected)
            self.vbox.insertWidget(self.vbox.count() - 1, row)
            row.show()
            self.rows.append(row)
            self.row_map[str(f)] = row

        self.vbox.activate()
        # 行重建后：选中的都是还在的才留着，hint 跟着更新
        self.selected &= set(self._shown_paths)
        if self.anchor is not None and self.anchor >= len(self._shown_paths):
            self.anchor = None
        self._apply_selection()
        self._sync_play_icons()      # 重建成新按钮后，正在响的那行还得显示成暂停

        # 后台补齐缺失的时长（不阻塞界面）
        if self._probe is not None and self._probe.isRunning():
            self._probe.requestInterruption()
        if need_probe:
            self._probe = DurProbe(need_probe, parent=self)
            self._probe.one.connect(self._on_dur)
            self._probe.start()
        # 后台算波形峰值（同样先显示占位，算好一个填一行）
        if self._wave_worker is not None and self._wave_worker.isRunning():
            self._wave_worker.requestInterruption()
        if need_wave:
            self._wave_worker = wavecache.WaveWorker(need_wave, parent=self)
            self._wave_worker.one.connect(self._on_wave)
            self._wave_worker.start()
        durcache.prune([str(p) for p in files])
        wavecache.prune([str(p) for p in files])

    # --- 波形 / 试听进度
    def _sync_play_icons(self):
        """试听键三态：没在响=▶试听，正在响=⏸暂停，停在中途=▶继续。"""
        path = str(PLAYER.path) if PLAYER.path else ""
        playing = bool(PLAYER.playing)
        pos = float(PLAYER.position() or 0.0)
        for p, b in self._play_btns.items():
            if b is None:
                continue
            on = playing and p == path
            b.setIcon(glyph_icon("pause" if on else "play", C["accent"], 14))
            b.setToolTip(tr("暂停") if on else (tr("继续") if (p == path and pos > 0.02) else tr("试听")))

    def _on_wave(self, path: str, peaks):
        w = self._waves.get(str(path))
        if w is not None and hasattr(w, "set_peaks"):
            w.set_peaks(peaks)

    def _on_play_pos(self, sec: float):
        # 只重画「正在响的那一篇」，别的行不动
        if not self._waves:
            return
        path = PLAYER.path
        if self._play_path and self._play_path != path:
            old = self._waves.get(self._play_path)
            if old is not None:
                old.set_progress(0.0, False)
            self._play_path = None
        w = self._waves.get(str(path)) if path else None
        if w is None:
            return
        dur = float(PLAYER.duration or 0.0)
        if dur <= 0:
            return
        self._play_path = str(path)
        w.set_progress(max(0.0, min(1.0, sec / dur)), PLAYER.playing)

    def _on_play_state(self, playing: bool):
        if playing:
            # 高亮跟着声音走：播哪一篇就选中哪一行
            self._focus_playing(PLAYER.path)
            self._pos_timer.start()
            self._on_play_pos(PLAYER.position())
            self._sync_play_icons()
            return
        self._pos_timer.stop()
        self._sync_play_icons()
        path = str(PLAYER.path) if PLAYER.path else ""
        w = self._waves.get(path)
        if w is None:
            return
        # 暂停停在原位（保留已播的那段青色），真正停下/换片才回到干净状态
        dur = float(PLAYER.duration or 0.0)
        pos = float(PLAYER.position() or 0.0)
        if dur > 0 and pos > 0.02:
            w.set_progress(pos / dur, True)
        else:
            w.set_progress(0.0, False)

    def _ordered_files(self, d: Path) -> list[Path]:
        """作品顺序：手动拖过的按记住的顺序，新作品默认排在它们上面（时间倒序）。"""
        if not d.exists():
            self._order = []
            return []

        def mtime(p: Path) -> float:
            try:
                return p.stat().st_mtime
            except OSError:
                return 0.0

        try:
            paths = list(d.glob("*.wav"))
        except OSError:
            paths = []
        order = [n for n in (self.config.get("history_order") or []) if isinstance(n, str)]
        rank = {n: i for i, n in enumerate(order)}
        fresh = [p for p in paths if p.name not in rank]
        kept = [p for p in paths if p.name in rank]
        fresh.sort(key=mtime, reverse=True)
        kept.sort(key=lambda p: rank[p.name])
        all_files = fresh + kept
        self._order = [p.name for p in all_files]
        return all_files

    # --- 选中 / 多选 / 框选 / Del / 拖动排序（和批量输出页同一套） ---
    def _ids(self) -> list:
        return list(self._shown_paths)

    def _apply_selection(self):
        for path, row in self.row_map.items():
            if hasattr(row, "set_selected"):
                row.set_selected(path in self.selected)
        n = len(self.selected)
        if getattr(self, "lb_sel", None) is not None:
            self.lb_sel.setText(f"已选 {n} 篇 · Del 删除 · 批量导出只导这些" if n else "")

    def _focus_playing(self, path: str):
        """试听哪一篇，选中高亮就挪到那一行 —— 听见的和看见的必须是同一行。

        以前点行尾的试听按钮只播声音、不动选中，高亮还留在上一次点的那一行，
        看着像「播的是上面那篇」。
        """
        path = str(path or "")
        if not path or path not in self.row_map:
            return
        if self.selected == {path} and not self._pending_single:
            return
        self.selected = {path}
        self._pending_single = None
        ids = self._ids()
        self.anchor = ids.index(path) if path in ids else None
        self._apply_selection()

    # --- 右键菜单：打开文件目录 / 导出字幕 / 导出音频 / 移出列表
    def _menu_targets(self, path: str) -> list:
        """右键作用在哪些篇上：右的是多选里的一行就整批，否则只这一行。"""
        ids = self._ids()
        if path in self.selected and len(self.selected) > 1:
            return [p for p in ids if p in self.selected]
        return [path]

    def build_row_menu(self, path: str):
        """拼右键菜单（单拎出来，测试里不用真弹窗也能查条目与可用性）。"""
        targets = self._menu_targets(path)
        m = QMenu(self)
        m.targets = targets
        if len(targets) > 1:
            head = m.addAction(tr("已选 {a} 篇 · 下面的操作整批生效", a=len(targets)))
            head.setEnabled(False)
            m.addSeparator()
        m.act_dir = m.addAction(tr("打开文件目录"))
        m.act_sub = m.addAction(tr("导出字幕（SRT / VTT）"))
        m.act_exp = m.addAction(tr("导出音频（WAV / FLAC / MP3）"))
        # 字幕一次一篇（每条要单独定文件名/位置），多选时置灰，免得连环弹框
        m.act_sub.setEnabled(len(targets) == 1)
        m.addSeparator()
        m.act_del = m.addAction(tr("移出列表") if len(targets) == 1
                                else f"移出列表（{len(targets)} 篇）")
        return m

    def _menu_exec(self, menu, gpos):
        """弹菜单；单拎成一个方法，测试里可以钉住某一条，不用真点。"""
        return menu.exec(gpos)

    def _row_menu(self, path: str, gpos):
        if path not in self.selected:
            # 右键点没选中的行：选中先挪过来（和资源管理器一致）
            self.selected = {path}
            ids = self._ids()
            self.anchor = ids.index(path) if path in ids else None
            self._apply_selection()
        m = self.build_row_menu(path)
        targets = list(m.targets)
        act = self._menu_exec(m, gpos)
        if act is None:
            return
        if act is m.act_dir:
            self._open_dir()
        elif act is m.act_sub:
            self._subtitle(targets[0])
        elif act is m.act_exp:
            self._export(targets[0])
        elif act is m.act_del:
            self._delete_paths(targets)

    def _click_select(self, path: str, mods):
        ids = self._ids()
        if path not in ids:
            return
        i = ids.index(path)
        ctrl = bool(mods & Qt.ControlModifier)
        shift = bool(mods & Qt.ShiftModifier)
        self._pending_single = None
        if shift and self.anchor is not None:
            a, b = sorted((self.anchor, i))
            rng = set(ids[a:b + 1])
            self.selected = (self.selected | rng) if ctrl else rng
        elif ctrl:
            self.selected = self.selected ^ {path}
            self.anchor = i
        elif path in self.selected and len(self.selected) > 1:
            # 按在多选里的一行：先不收敛，等松手（没拖动 = 变单选，拖了 = 整组搬顺序）
            self._pending_single = path
            self.anchor = i
        else:
            self.selected = {path}
            self.anchor = i
        self.setFocus(Qt.MouseFocusReason)
        self._apply_selection()

    def _on_row_released(self, path: str):
        if self._pending_single != path:
            return
        self._pending_single = None
        self.selected = {path}
        ids = self._ids()
        self.anchor = ids.index(path) if path in ids else None
        self._apply_selection()

    def clear_selection(self):
        if self.selected:
            self.selected.clear()
            self._pending_single = None
            self._apply_selection()

    def marquee_hit(self, rect, base):
        hit = {path for path, row in self.row_map.items() if rect.intersects(row.geometry())}
        self.selected = set(base) | hit
        self._apply_selection()

    def finish_marquee(self):
        ids = self._ids()
        pick = [p for p in ids if p in self.selected]
        self.anchor = ids.index(pick[-1]) if pick else None

    def _reorder_begin(self, path: str):
        self._pending_single = None
        ids = self._ids()
        if path not in ids:
            return
        if path in self.selected and self.selected:
            moving = [p for p in ids if p in self.selected]
        else:
            self.selected = {path}
            self._apply_selection()
            moving = [path]
        self._drag_paths = moving
        self._drop_pos = None
        self._drag_line.setFixedHeight(3)
        self._drag_line.show()
        self._drag_line.raise_()
        src = self.row_map.get(path)
        if src is not None:
            self._ghost.set_from_row(src, f"×{len(moving)}" if len(moving) > 1 else "")

    def _ghost_follow(self, gpos):
        """长条悬浮窗实时跟着鼠标（略偏右下，不出列表区）。"""
        if self._ghost.width() <= 0:
            return
        pt = self.zone.mapFromGlobal(gpos)
        gw, gh = self._ghost.width(), self._ghost.height()
        x = pt.x() + 18
        y = pt.y() - gh // 2
        x = max(2, min(x, self.zone.width() - gw - 2))
        y = max(2, min(y, self.zone.height() - gh - 2))
        self._ghost.move(x, y)
        self._ghost.show()
        self._ghost.raise_()

    def _reorder_move(self, gpos):
        if not self._drag_paths:
            return
        self._autoscroll(gpos)
        ids = self._ids()
        if not ids:
            return
        y = self.zone.mapFromGlobal(gpos).y()
        idx = 0                                   # 要插到第几行之前（含拖动的行）
        for i, path in enumerate(ids):
            row = self.row_map.get(path)
            if row is not None and y > row.geometry().center().y():
                idx = i + 1
        moving = set(self._drag_paths)
        rest = [p for p in ids if p not in moving]
        pos = idx - sum(1 for p in ids[:idx] if p in moving)
        self._drop_pos = max(0, min(pos, len(rest)))

        if idx <= 0:
            ly = self.row_map[ids[0]].geometry().top() - 4
        elif idx >= len(ids):
            ly = self.row_map[ids[-1]].geometry().bottom() + 4
        else:
            ly = self.row_map[ids[idx]].geometry().top() - 5
        self._drag_line.setGeometry(2, ly, max(40, self.zone.width() - 4), 3)
        self._ghost_follow(gpos)

    def _autoscroll(self, gpos):
        """拖到上下边缘时自己滚，长列表也搬得动。"""
        vp = self.scroll.viewport()
        pt = vp.mapFromGlobal(gpos)
        bar = self.scroll.verticalScrollBar()
        if pt.y() < 34:
            bar.setValue(bar.value() - 14)
        elif pt.y() > vp.height() - 34:
            bar.setValue(bar.value() + 14)

    def _reorder_end(self):
        moving, pos = list(self._drag_paths or []), self._drop_pos
        self._drag_paths, self._drop_pos = [], None
        self._drag_line.hide()
        self._ghost.hide()
        if not moving or pos is None:
            return
        ids = self._ids()
        if not ids:
            return
        rest = [p for p in ids if p not in set(moving)]
        pos = max(0, min(pos, len(rest)))
        names = [Path(p).name for p in moving]
        order = [n for n in self._order if n not in names]
        if pos < len(rest):
            anchor = Path(rest[pos]).name
            g = order.index(anchor) if anchor in order else len(order)
        elif rest:
            last = Path(rest[-1]).name
            g = (order.index(last) + 1) if last in order else len(order)
        else:
            g = 0
        new_order = order[:g] + names + order[g:]
        self.config.set("history_order", new_order)
        self.config.save()
        self.selected = set(moving)
        self._apply_selection()
        self.refresh()
        msg = (f"已调整顺序：{len(moving)} 篇移到第 {pos + 1} 位" if len(moving) > 1
               else f"已调整顺序：{Path(moving[0]).stem} → 第 {pos + 1} 位（记在配置里）")
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 2600)

    def _del_shortcut(self):
        fw = QApplication.focusWidget()
        if isinstance(fw, (QLineEdit, QPlainTextEdit)):
            return                                  # 正在输入框里按 Del，别删文件
        self._delete_selected()

    def delete_selected(self):
        self._delete_selected()

    # --- 全选（Ctrl+A）：只选当前筛选出来的那些行
    def _select_all_shortcut(self):
        fw = QApplication.focusWidget()
        if isinstance(fw, (QLineEdit, QPlainTextEdit)):
            return                                  # 在搜索框里按 Ctrl+A 是选文字
        self.select_all()

    def select_all(self):
        ids = [p for p in self._ids() if p]
        if not ids:
            return
        self.selected = set(ids)
        self.anchor = 0
        self._apply_selection()
        msg = f"已全选 {len(ids)} 篇（Del 删除 · 批量导出只导这些）"
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 2600)

    def _delete_selected(self):
        self._delete_paths([p for p in self._ids() if p in self.selected])

    def _delete_paths(self, paths):
        """真正的删除：确认一次，逐个删盘 + 从顺序/缓存里摘掉（Del 与右键「移出列表」共用）。"""
        paths = [p for p in (paths or []) if p]
        if not paths:
            return
        box = QMessageBox(self)
        box.setWindowTitle(tr("删除作品"))
        if len(paths) == 1:
            box.setText(tr("确定删除「{a}」？\n文件会从磁盘移除，无法恢复。", a=Path(paths[0]).name))
        else:
            box.setText(tr("确定删除选中的 {a} 个作品？\n文件会从磁盘移除，无法恢复。", a=len(paths)))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        if box.exec() != QMessageBox.Yes:
            return
        ok = 0
        err = ""
        for p in paths:
            try:
                if PLAYER.path == p and PLAYER.playing:
                    PLAYER.stop()
                os.remove(p)
                self._forget(p)
                ok += 1
            except Exception as e:
                err = str(e)
        self.selected.clear()
        self.anchor = None
        self.refresh()
        msg = f"已删除 {ok} 个作品" if ok else tr("删除失败")
        if err:
            msg += f"（{len(paths) - ok} 个没删掉：{err}）"
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 3000)

    def _forget(self, path: str):
        """把一个文件从「选中」和记住的顺序里去掉。"""
        self.selected.discard(path)
        name = Path(path).name
        order = [n for n in (self.config.get("history_order") or []) if isinstance(n, str)]
        if name in order:
            order = [n for n in order if n != name]
            self.config.set("history_order", order)
            self.config.save()

    def _on_dur(self, path: str, sec: float):
        lb = self._dur_labels.get(path)
        if lb is None:
            return
        try:
            lb.setText(fmt_time(sec))
        except Exception:
            pass

    def _subtitle(self, path: str):
        """导字幕：优先用队列留下的分段轴；老作品有稿件就整段一条；都没有就让人贴文本。"""
        from .queue_ui import save_subtitle_dialog, SubtitleTextDialog
        from .taskqueue import segments_for_output, text_for_output

        segs = segments_for_output(path)
        source = "队列分段"
        if not segs:
            txt = text_for_output(path)
            if not txt:
                # 老作品：队列里没有稿件，弹框让用户贴一段，别让菜单点了没反应
                sec = durcache.cached(path) or 0.0
                if not sec:
                    try:
                        sec = probe_duration(path)
                    except Exception:
                        sec = 0.0
                dlg = SubtitleTextDialog(path, sec, parent=self)
                if dlg.exec() != QDialog.Accepted:
                    msg = "这条作品没有稿件，字幕需要文本：可右键「导出字幕」后贴一段再导"
                    self.statusRequested.emit(msg)
                    if self.toast:
                        self.toast.show_text(msg, 3200)
                    return
                txt = dlg.text()
                sec = sec or max(0.6, len(txt) / 4.6)
                segs = one_cue(txt, sec)
                source = "贴入文本"
            else:
                sec = durcache.cached(path) or 0.0
                if not sec:
                    try:
                        sec = probe_duration(path)
                    except Exception:
                        sec = 0.0
                segs = one_cue(txt, sec)
                source = "整段一条"
        out = save_subtitle_dialog(self, path, segs)
        if not out:
            return
        msg = f"字幕已保存（{source}）：{Path(out).name}"
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg, 3000)

    def _export(self, path: str):
        """导出面板：格式 / 采样率 / 响度 / 峰值，全部真生效。"""
        from .queue_ui import ExportDialog

        dlg = ExportDialog(path, self.config, parent=self)
        if dlg.exec() == QDialog.Accepted and dlg.out_path:
            msg = f"已导出 {Path(dlg.out_path).name}"
            self.statusRequested.emit(msg)
            if self.toast:
                self.toast.show_text(msg, 3200)
            self.refresh()

    def _batch_export(self):
        """选中几篇就只导这几篇；没选就导当前筛选出来的全部（格式/采样率/响度一次定）。"""
        from .queue_ui import BatchExportDialog

        sel = [p for p in self._ids() if p in self.selected]
        files = [Path(p) for p in sel] if sel else list(getattr(self, "_shown_files", []) or [])
        if not files:
            self.statusRequested.emit(tr("列表里没有可导出的作品"))
            return
        dlg = BatchExportDialog(files, self.config, parent=self)
        dlg.exec()
        self.refresh()

    def _delete(self, path: str, row: QWidget):
        box = QMessageBox(self)
        box.setWindowTitle(tr("删除作品"))
        box.setText(tr("确定删除「{a}」？\n文件会从磁盘移除，无法恢复。", a=Path(path).name))
        box.setStandardButtons(QMessageBox.Yes | QMessageBox.No)
        box.setDefaultButton(QMessageBox.No)
        if box.exec() != QMessageBox.Yes:
            return
        try:
            if PLAYER.path == path and PLAYER.playing:
                PLAYER.stop()
            os.remove(path)
            self._forget(path)
            self.refresh()
            self.statusRequested.emit(tr("已删除"))
        except Exception as e:
            self.statusRequested.emit(tr("删除失败：{a}", a=e))


# ---------------------------------------------------------------- 设置
DEV_NAME = "醉清风影视制作"
DEV_QQ = "1416218511"
DEV_HOME = "https://space.bilibili.com/32739052"


def _open_url(url: str):
    QDesktopServices.openUrl(QUrl(url))


def _size_text(path: Path) -> str:
    return model_size_text(path)


class SettingsPage(QWidget):
    statusRequested = Signal(str)
    themeRequested = Signal(str)
    aboutRequested = Signal()
    modelsRequested = Signal()
    uiLangRequested = Signal(str)
    # 自然度 / 音质细节改完落到三个生成页：通知主窗口让页面参数条重读配置
    pagesParamsRequested = Signal(int, float)

    # 采样参数里两位资的小数位：自然度是整数滑杆，其余按这里显示 / 落盘
    DECIMALS = {"temperature": 3, "subtalker_temperature": 2, "top_p": 2,
                "repetition_penalty": 2, "naturalness": 0, "top_k": 0, "max_new_tokens": 0}

    def __init__(self, config: Config, engine: Engine, parent=None):
        super().__init__(parent)
        self.config = config
        self.engine = engine
        self.toast = None

        root = QVBoxLayout(self)
        root.setContentsMargins(26, 20, 26, 12)
        root.setSpacing(14)

        box = QVBoxLayout()
        box.setSpacing(4)
        box.addWidget(label(tr("page.settings.title", "设置"), "h1"))
        box.addWidget(label(tr("page.settings.desc", "外观主题、输出目录、采样参数与作者信息，切换标签即时生效"), "hint"))
        root.addLayout(box)

        self.tabs = Segmented([tr("set.basic", "基础与外观"), tr("set.sample", "采样参数"), tr("set.author", "作者信息")])
        root.addWidget(self.tabs, alignment=Qt.AlignLeft)

        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)

        self.sliders = {}
        self._link_guard = False      # 自然度 ↔ 温度互相回填时防递归
        self.stack.addWidget(self._page_general())
        self.stack.addWidget(self._page_params())
        self.stack.addWidget(self._page_author())
        self.tabs.changed.connect(self.stack.setCurrentIndex)

        # 底部操作条
        act = QHBoxLayout()
        act.setSpacing(10)
        act.addStretch(1)
        reset = QPushButton(tr("btn.reset", "恢复默认"))
        reset.setObjectName("ghost")
        reset.setCursor(Qt.PointingHandCursor)
        reset.clicked.connect(self._reset)
        act.addWidget(reset)
        save = QPushButton(tr("btn.save", "保存并应用"))
        save.setObjectName("primary")
        save.setCursor(Qt.PointingHandCursor)
        save.clicked.connect(self._save)
        act.addWidget(save)
        root.addLayout(act)

        theme_mode = "light" if str(self.config.get("theme", "dark")) == "light" else "dark"
        self.sync_theme(theme_mode)
        for c in self.findChildren(Card):
            c.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)

    # ---------------------------------------------------------- 基础与外观
    def _page_general(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        row.setAlignment(Qt.AlignTop)

        left = QVBoxLayout()
        left.setSpacing(14)
        c_out = Card()
        c_out.box.addWidget(label(tr("set.outDir", "输出与默认语言"), "label"))
        line = QHBoxLayout()
        line.setSpacing(10)
        self.ed_dir = QLineEdit(self.config.get("output_dir"))
        line.addWidget(self.ed_dir, 1)
        b = QPushButton(tr("set.chooseDir", "选择目录"))
        b.setObjectName("ghost")
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(self._pick_dir)
        line.addWidget(b)
        c_out.box.addLayout(line)
        c_out.box.addWidget(label(tr("生成的 WAV 会按 时间_模式 命名保存在这里，可在作品库直接转 MP3"), "tiny"))

        lbox = QVBoxLayout()
        lbox.setSpacing(6)
        lbox.addWidget(label(tr("set.defaultLang", "默认语言"), "label"))
        self.cmb_lang = Combo()
        for disp, val in LANGUAGES:
            self.cmb_lang.addItem(tr(disp), val)
        self.cmb_lang.setCurrentIndex(max(0, self.cmb_lang.findData(self.config.get("language"))))
        lbox.addWidget(self.cmb_lang)
        c_out.box.addLayout(lbox)
        left.addWidget(c_out)

        c_beh = Card()
        c_beh.box.addWidget(label(tr("set.behavior", "行为"), "label"))
        self.chk_auto = QCheckBox(tr("set.checkAuto", "生成完成后自动播放"))
        self.chk_auto.setChecked(bool(self.config.get("autoplay")))
        self.chk_keep = QCheckBox(tr("set.checkKeep", "保留已加载模型（切换模式时才释放显存）"))
        self.chk_keep.setChecked(bool(self.config.get("keep_model")))
        c_beh.box.addWidget(self.chk_auto)
        c_beh.box.addWidget(self.chk_keep)
        c_beh.box.addWidget(label(tr("显存只有 8G 时，建议关闭「保留模型」，让三块功能轮流使用显存"), "tiny"))
        left.addWidget(c_beh)

        c_queue = Card()
        c_queue.box.addWidget(label(tr("批量输出"), "label"))
        qrow = QHBoxLayout()
        qrow.setSpacing(10)
        qrow.addWidget(label(tr("失败自动重试"), "label"))
        qrow.addStretch(1)
        self.cmb_retry = Combo()
        for n in (0, 1, 2, 3):
            self.cmb_retry.addItem(tr("不重试") if n == 0 else tr("重试 {a} 次", a=n), n)
        try:
            cur_retry = int(self.config.get("queue_retry_limit") or 0)
        except (TypeError, ValueError):
            cur_retry = 0
        self.cmb_retry.setCurrentIndex(max(0, self.cmb_retry.findData(cur_retry)))
        qrow.addWidget(self.cmb_retry)
        c_queue.box.addLayout(qrow)
        self.chk_srt = QCheckBox(tr("队列跑完后，同时存一份 SRT 字幕"))
        self.chk_srt.setChecked(bool(self.config.get("export_srt")))
        c_queue.box.addWidget(self.chk_srt)
        c_queue.box.addWidget(label(tr("重试是同一篇自动重排队（不额外消耗磁盘），超限才标「失败」；"
                                       "字幕按实测音频时长对齐，剪映 / PR 可直接拖入"), "tiny"))
        left.addWidget(c_queue)
        left.addStretch(1)

        right = QVBoxLayout()
        right.setSpacing(14)

        # 界面语言（只换界面文案，不动合成语言）
        c_lang = Card()
        hdr = QHBoxLayout()
        hdr.setSpacing(8)
        hdr.addWidget(label(tr("label.uiLang", "界面语言"), "label"))
        hdr.addStretch(1)
        self.lb_lang_now = label("", "tiny")
        hdr.addWidget(self.lb_lang_now)
        c_lang.box.addLayout(hdr)
        c_lang.box.addWidget(label(tr("set.uiLangHint", "只换界面文字，不改合成语言与生成效果；切换后立即生效"),
                                "tiny"))
        self.cmb_ui = Combo()
        for disp, val in LANGS:
            self.cmb_ui.addItem(disp, val)
        self.cmb_ui.setCurrentIndex(max(0, self.cmb_ui.findData(get_lang())))
        self.cmb_ui.currentIndexChanged.connect(self._on_ui_lang)
        c_lang.box.addWidget(self.cmb_ui)
        right.addWidget(c_lang)

        c_theme = Card()
        c_theme.box.addWidget(label(tr("set.theme", "外观主题"), "label"))
        c_theme.box.addWidget(label(tr("切换后立即生效，并记住这次选择"), "tiny"))
        self.seg_theme = Segmented([tr("深色"), tr("明亮")])
        self.seg_theme.changed.connect(self._on_theme)
        c_theme.box.addWidget(self.seg_theme, alignment=Qt.AlignLeft)
        self.lb_theme = label(tr("深色：低饱和深灰底，适合夜间与剪辑环境"), "tiny")
        self.lb_theme.setWordWrap(True)
        c_theme.box.addWidget(self.lb_theme)
        right.addWidget(c_theme)

        c_env = Card()
        c_env.box.addWidget(label(tr("set.env", "环境"), "label"))
        self.lb_env = label(self._env_text(), "hint")
        self.lb_env.setWordWrap(True)
        c_env.box.addWidget(self.lb_env)
        self.lb_voices = label("", "tiny")
        self.lb_voices.setWordWrap(True)
        c_env.box.addWidget(self.lb_voices)
        row_env = QHBoxLayout()
        row_env.setSpacing(8)
        b_models = QPushButton(tr("set.modelDir", "查看模型目录"))
        b_models.setObjectName("ghost")
        b_models.setCursor(Qt.PointingHandCursor)
        b_models.clicked.connect(self._open_models)
        row_env.addWidget(b_models)
        b_voice = QPushButton(tr("打开声音库"), )
        b_voice.setObjectName("ghost")
        b_voice.setCursor(Qt.PointingHandCursor)
        b_voice.clicked.connect(self._open_voices)
        row_env.addWidget(b_voice)
        b_about = QPushButton(tr("set.aboutBtn", "关于软件"))
        b_about.setObjectName("ghost")
        b_about.setCursor(Qt.PointingHandCursor)
        b_about.clicked.connect(self.aboutRequested.emit)
        row_env.addWidget(b_about)
        row_env.addStretch(1)
        c_env.box.addLayout(row_env)
        right.addWidget(c_env)
        right.addStretch(1)

        row.addLayout(left, 1)
        row.addLayout(right, 1)
        self._sync_voices_text()
        return page

    def _sync_voices_text(self):
        try:
            lib = VoiceLib()
            n = len(lib.all())
            self.lb_voices.setText(tr("声音库 · {a} 个声音 · {b}", a=n, b=lib.root))
        except Exception as e:
            self.lb_voices.setText(tr("声音库读取失败：{a}", a=e))

    def _open_voices(self):
        try:
            d = VoiceLib().root
            d.mkdir(parents=True, exist_ok=True)
            os.startfile(str(d))
        except Exception as e:
            self.statusRequested.emit(tr("打开失败：{a}", a=e))

    # ---------------------------------------------------------- 采样参数
    def _page_params(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        row.setAlignment(Qt.AlignTop)

        c2 = Card()
        c2.box.addWidget(label(tr("采样参数（前两项最常用，后面进阶）"), "label"))
        grid = QGridLayout()
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(12)
        # 自然度是主参数（温度由它换算）；老配置没有 naturalness 时按旧温度反推
        raw_nat = self.config.data.get("naturalness")
        if raw_nat is None:
            try:
                raw_nat = int(round((float(self.config.get("temperature", 0.9)) - NAT_TEMP_BASE)
                                    / NAT_TEMP_STEP))
            except (TypeError, ValueError):
                raw_nat = NAT_DEFAULT
        nat_default = max(0, min(100, int(raw_nat)))
        temp_default = naturalness_values(nat_default)["temperature"]
        specs = [
            # 自然度 = 主温度 + 段间停顿，三页共用一个起点；温度滑杆由它换算
            ("naturalness", "自然度", 0, 100, 1, nat_default, "默认 70；往右更活、更松，往左更稳"),
            ("subtalker_temperature", "音质细节", 0.1, 1.3, 0.01,
             self.config.get("subtalker_temperature", 0.9), "副声码器温度，默认 0.90"),
            ("temperature", "温度 temperature", 0.1, 2.0, 0.005, temp_default,
             "跟自然度联动：0.55 + 0.005×自然度"),
            ("top_p", "随机性 top_p", 0.1, 1.0, 0.02, 1.0, "越大越发散，1.0 表示不裁剪"),
            ("top_k", "候选词范围 top_k", 1, 100, 1, 50, "越小越保守，50 是默认"),
            ("repetition_penalty", "防复读强度", 1.0, 1.5, 0.01, 1.05, "1.0 不干预；1.05~1.15 温和；过高易念错字"),
            ("max_new_tokens", "最大长度 max_new_tokens", 512, 8192, 256, 4096, "控制最长语音长度"),
        ]
        for i, (key, name, lo, hi, step, default, hint) in enumerate(specs):
            grid.addWidget(label(tr(name), "label"), i, 0)
            s = QSlider(Qt.Horizontal)
            s.setRange(int(round(lo / step)), int(round(hi / step)))
            # 自然度 / 温度由上面算出来（自然度是主参数），其余四项读配置
            val = default if key in ("naturalness", "temperature") else self.config.get(key, default)
            s.setValue(int(round(float(val) / step)))
            grid.addWidget(s, i, 1)
            vlb = label("", "tiny")
            vlb.setMinimumWidth(46)
            vlb.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(vlb, i, 2)
            grid.addWidget(label(tr(hint), "tiny"), i, 3)
            self.sliders[key] = (s, step, vlb)
            s.valueChanged.connect(lambda _v, k=key: self._sync_slide(k))
            self._sync_slide(key)
        c2.box.addLayout(grid)
        c2.box.addSpacing(4)
        # 三页现在各自是多少：省得「设置页改完没反应」的误会
        self.lb_nat_now = label("", "tiny")
        self.lb_nat_now.setWordWrap(True)
        c2.box.addWidget(self.lb_nat_now)
        c2.box.addStretch(1)
        row.addWidget(c2, 3)

        c3 = Card()
        c3.box.addWidget(label(tr("怎么调"), "label"))
        tips = [
            ("自然度（默认 70）",
             "一个滑杆同时管主模型温度与段间停顿：往右语气更活、更有起伏、段与段之间更松；往左更稳更规整。"
             "建议 60~85；长期贴在 90 以上容易拖音，压到 30 以下会明显发平。"),
            ("音质细节（默认 0.90）",
             "只动副声码器温度，管气息、齿音、口水音的随机度。0.85~0.95 最自然；"
             "1.10 以上容易出毛刺与嘶声，压到 0.60 以下会发闷发糊。"),
            ("温度",
             "跟自然度联动（0.55 + 0.005×自然度），拖它等于拖自然度：日常念白 0.90，想更稳 0.70，想起伏 1.05。"),
            ("top_p / top_k", "保持 1.0 / 50 即可，调低会让发音更保守、更平。"),
            ("防复读强度", "出现拖音、复读时，从 1.05 调到 1.10~1.15；太高会念错字。"),
            ("最大长度", "只影响上限，长文本（几百字）建议 4096 以上。"),
        ]
        for name, desc in tips:
            t = label(tr(name), "strong")
            t.setStyleSheet("font-size: 12.5px;")
            c3.box.addWidget(t)
            d = label(tr(desc), "hint")
            d.setWordWrap(True)
            c3.box.addWidget(d)
        c3.box.addStretch(1)
        row.addWidget(c3, 2)
        self._sync_pages_note()
        return page

    def _pages_triplet(self) -> dict:
        """三个生成页各自的自然度 / 音质细节（配置里按 design./clone./preset. 分开存）。"""
        out = {}
        for pfx, name in (("design", "设计"), ("clone", "克隆"), ("preset", "精品")):
            nat = self.config.data.get(f"{pfx}.naturalness")
            sub = self.config.data.get(f"{pfx}.subtalker_temperature")
            out[name] = (None if nat is None else int(nat),
                         None if sub is None else float(sub))
        return out

    def _sync_pages_note(self):
        if getattr(self, "lb_nat_now", None) is None:
            return
        trip = self._pages_triplet()
        vals = [(NAT_DEFAULT if nat is None else int(nat),
                 0.90 if sub is None else round(float(sub), 2))
                for nat, sub in trip.values()]
        if len({v for v in vals}) == 1:
            n, sb = vals[0]
            self.lb_nat_now.setText(
                tr("三页当前一致：自然度 {a} · 音质细节 {b}", a=n, b=f"{sb:.2f}")
                + tr("　—— 改上面两项后点「保存并应用」三页一起生效；点「恢复默认」直接回到 70 / 0.90。"))
            return
        text = " · ".join(f"{name} {n} / {sb:.2f}"
                          for name, (n, sb) in zip(trip.keys(), vals))
        self.lb_nat_now.setText(
            "三页当前（自然度 / 音质细节）：" + text +
            "　—— 点「保存并应用」会把三页一起对齐成上面的值；点「恢复默认」直接回到 70 / 0.90。")


    # ---------------------------------------------------------- 作者信息
    def _page_author(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(14)
        row.setAlignment(Qt.AlignTop)

        c1 = Card()
        head = QHBoxLayout()
        head.setSpacing(12)
        logo = LogoLabel(46)
        head.addWidget(logo, alignment=Qt.AlignVCenter)
        hv = QVBoxLayout()
        hv.setSpacing(2)
        hv.addWidget(label(tr("醉清风影视制作"), "brandTitle"))
        hv.addWidget(label(tr("Qwen3-TTS 全能懒人包 · 桌面版"), "brandSub"))
        head.addLayout(hv)
        head.addStretch(1)
        c1.box.addLayout(head)
        c1.box.addSpacing(4)

        def info_row(title: str, value: str, btn_text: str, slot):
            r = QHBoxLayout()
            r.setSpacing(8)
            k = label(tr(title), "label")
            k.setFixedWidth(64)
            r.addWidget(k)
            v = QLabel(value)
            v.setStyleSheet("font-size: 12.5px;")
            v.setTextInteractionFlags(Qt.TextSelectableByMouse)
            r.addWidget(v, 1)
            b = QPushButton(tr(btn_text))
            b.setObjectName("ghost")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(slot)
            r.addWidget(b)
            return r

        c1.box.addLayout(info_row("开发者", DEV_NAME, "复制", self._copy_name))
        c1.box.addLayout(info_row("QQ", DEV_QQ, "复制 QQ", self._copy_qq))
        c1.box.addLayout(info_row("主页", "space.bilibili.com/32739052", "打开主页", lambda: _open_url(DEV_HOME)))
        c1.box.addStretch(1)
        c1.box.addWidget(label(tr("软件免费分享，转载请注明作者与出处；请勿用于商业转售。"), "tiny"))
        row.addWidget(c1, 1)

        c2 = Card()
        c2.box.addWidget(label(tr("关于这个软件"), "label"))
        desc = label(
            tr("把 Qwen3-TTS 的三个 1.7B 模型（声音设计 / 语音克隆 / 精品音色）重写成原生 Qt 桌面界面，"
               "不再需要浏览器与 Gradio 页面。"), "hint")
        desc.setWordWrap(True)
        c2.box.addWidget(desc)
        for line_text in ["声音设计：一句话描述，直接造出新音色",
                          "语音克隆：给一段参考音频，复刻那个人的声音",
                          "精品音色：9 位官方说话人，支持情绪与风格控制"]:
            c2.box.addWidget(label("· " + tr(line_text), "tiny"))
        c2.box.addSpacing(4)
        b = QPushButton(tr("查看完整功能说明"))
        b.setObjectName("ghost")
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(self.aboutRequested.emit)
        c2.box.addWidget(b, alignment=Qt.AlignLeft)
        c2.box.addWidget(label(tr("模型目录：见「基础与外观」页的环境卡片，或点「查看模型目录」。"), "tiny"))
        c2.box.addStretch(1)
        row.addWidget(c2, 1)
        return page

    # ---------------------------------------------------------- 主题
    def _on_ui_lang(self, idx: int):
        code = self.cmb_ui.itemData(idx)
        if not code or code == get_lang():
            return
        # 先把下拉弹层收干净再切：弹层是独立顶层窗口，如果它的父页面在
        # 弹层还没关完时就被销毁，会留下一个白底、无标题的空窗口。
        try:
            self.cmb_ui.hidePopup()
        except Exception:
            pass
        QTimer.singleShot(160, lambda c=code: self.uiLangRequested.emit(c))

    def _on_theme(self, idx: int):
        mode = "light" if idx == 1 else "dark"
        self._theme_text(mode)
        self.config.set("theme", mode)
        self.config.save()
        self.themeRequested.emit(mode)

    def _theme_text(self, mode: str):
        self.lb_theme.setText(tr("明亮：白底浅灰分层，适合白天办公与截图分享")
                              if mode == "light" else
                              tr("深色：低饱和深灰底，适合夜间与剪辑环境"))

    def sync_theme(self, mode: str):
        idx = 1 if mode == "light" else 0
        self.seg_theme.select(idx, emit=False)
        self._theme_text(mode)

    # ---------------------------------------------------------- 行为
    def _env_text(self) -> str:
        g = gpu_info_cached()
        models = MODELS_ROOT
        return tr("模型目录：{a}\n输出目录：{b}\n显卡：{c}\n引擎：{d}",
                  a=models,
                  b=self.config.get('output_dir'),
                  c=f"{g['name']} · {g['total'] / 1024:.1f} GB",
                  d=tr("PySide6 原生界面 · Qwen3-TTS 1.7B 三模型"))

    def _open_models(self):
        d = MODELS_ROOT
        if d.exists():
            os.startfile(str(d))
        else:
            self.statusRequested.emit(tr("模型目录不存在：{a}", a=d))

    def _copy_name(self):
        QApplication.clipboard().setText(DEV_NAME)
        self.statusRequested.emit(tr("已复制开发者名称"))

    def _copy_qq(self):
        QApplication.clipboard().setText(DEV_QQ)
        self.statusRequested.emit(tr("已复制 QQ：{a}", a=DEV_QQ))

    def _pick_dir(self):
        d = QFileDialog.getExistingDirectory(self, "选择输出目录", self.ed_dir.text())
        if d:
            self.ed_dir.setText(d)

    def _slide_value(self, key: str):
        s, step, _v = self.sliders[key]
        dec = self.DECIMALS.get(key, 2)
        v = s.value() * step
        return int(round(v)) if dec == 0 else round(float(v), dec)

    def _sync_slide(self, key: str):
        s, step, vlb = self.sliders[key]
        dec = self.DECIMALS.get(key, 2)
        val = s.value() * step
        vlb.setText(str(int(round(val))) if dec == 0 else f"{val:.{dec}f}")
        if self._link_guard:
            return
        # 自然度 ↔ 温度是同一个量（温度 = 0.55 + 0.005×自然度），拖任一个另一个跟着走
        pair = {"naturalness": "temperature", "temperature": "naturalness"}.get(key)
        if not pair or pair not in self.sliders:
            return
        self._link_guard = True
        try:
            if key == "naturalness":
                t_step = self.sliders["temperature"][1]
                temp = naturalness_values(s.value())["temperature"]
                self.sliders["temperature"][0].setValue(int(round(temp / t_step)))
            else:
                nat = int(round((s.value() * step - NAT_TEMP_BASE) / NAT_TEMP_STEP))
                self.sliders["naturalness"][0].setValue(max(0, min(100, nat)))
        finally:
            self._link_guard = False

    def _apply_to_pages(self, nat: int, sub: float):
        """把自然度 / 音质细节写进三个生成页各自的配置键，并让页面参数条重读。"""
        nat = max(0, min(100, int(nat)))
        sub = round(float(sub), 2)
        derived = naturalness_values(nat)
        for pfx in ("design", "clone", "preset"):
            self.config.set(f"{pfx}.naturalness", nat)
            self.config.set(f"{pfx}.temperature", derived["temperature"])
            self.config.set(f"{pfx}.seg_gap_ms", int(derived["seg_gap_ms"]))
            self.config.set(f"{pfx}.subtalker_temperature", sub)
        # 队列页与兜底路径读的是全局键
        self.config.set("naturalness", nat)
        self.config.set("temperature", derived["temperature"])
        self.config.set("seg_gap_ms", int(derived["seg_gap_ms"]))
        self.config.set("subtalker_temperature", sub)
        self.config.save()
        self.pagesParamsRequested.emit(nat, sub)
        self._sync_pages_note()

    def _reset(self):
        from .engine import DEFAULT_CONFIG
        self._link_guard = True
        try:
            for key, (s, step, _v) in self.sliders.items():
                s.setValue(int(round(float(DEFAULT_CONFIG.get(key, 0)) / step)))
        finally:
            self._link_guard = False
        self.cmb_lang.setCurrentIndex(max(0, self.cmb_lang.findData("Auto")))
        self.chk_auto.setChecked(True)
        self.chk_keep.setChecked(True)
        self.cmb_retry.setCurrentIndex(
            max(0, self.cmb_retry.findData(int(DEFAULT_CONFIG.get("queue_retry_limit", 1)))))
        self.chk_srt.setChecked(bool(DEFAULT_CONFIG.get("export_srt", False)))
        self._on_theme(0)
        # 自然度 / 音质细节是三个页面共用的：这里一并归位，省得之前调乱了还在用
        nat = int(DEFAULT_CONFIG.get("naturalness", NAT_DEFAULT))
        sub = float(DEFAULT_CONFIG.get("subtalker_temperature", 0.9))
        self._apply_to_pages(nat, sub)
        self._sync_slide("naturalness")
        self._sync_slide("subtalker_temperature")
        msg = f"已恢复默认：三页自然度 / 音质细节同步回到 {nat} / {sub:.2f}"
        self.statusRequested.emit(msg)
        if self.toast:
            self.toast.show_text(msg)

    def _save(self):
        d = self.ed_dir.text().strip() or str(ROOT / "outputs")
        self.config.set("output_dir", d)
        self.config.set("language", self.cmb_lang.currentData())
        self.config.set("autoplay", self.chk_auto.isChecked())
        self.config.set("keep_model", self.chk_keep.isChecked())
        self.config.set("queue_retry_limit", int(self.cmb_retry.currentData() or 0))
        self.config.set("export_srt", self.chk_srt.isChecked())
        self.config.set("theme", "light" if self.seg_theme.current() == 1 else "dark")
        for key in list(self.sliders):
            self.config.set(key, self._slide_value(key))
        # 自然度 / 音质细节保存即推到三个页面（页面参数条随之刷新）
        self._apply_to_pages(self._slide_value("naturalness"),
                             self._slide_value("subtalker_temperature"))
        self.config.save()
        self.lb_env.setText(self._env_text())
        self.statusRequested.emit(tr("设置已保存"))
        if self.toast:
            self.toast.show_text(tr("设置已保存"))


# ---------------------------------------------------------------- 关于软件
class AboutPage(QWidget):
    statusRequested = Signal(str)
    modelsRequested = Signal()
    uiLangRequested = Signal(str)

    FEATURES = [
        ("sparkle", "声音设计 · Voice Design",
         "通过自然语言描述（如“甜美的萝莉音”）直接创建定制化音色，不用任何参考音频。"),
        ("mic", "语音克隆 · Voice Clone",
         "基于一段参考音频和文本，完美复刻目标人物的声音；有参考文本时相似度更高。"),
        ("wave", "精品音色 · CustomVoice",
         "使用官方预设的高质量说话人，支持愤怒、开心、悲伤、撒娇等情感与风格控制。"),
    ]

    def __init__(self, config: Config, engine: Engine, version: str = "v1.1", parent=None):
        super().__init__(parent)
        self.config = config
        self.engine = engine
        self.version = version
        self.toast = None

        root = QVBoxLayout(self)
        root.setContentsMargins(26, 20, 26, 12)
        root.setSpacing(14)

        head = QHBoxLayout()
        hv = QVBoxLayout()
        hv.setSpacing(4)
        hv.addWidget(label(tr("关于软件"), "h1"))
        hv.addWidget(label(tr("Qwen3-TTS 全能懒人包 · 原生桌面版的功能说明与作者信息"), "hint"))
        head.addLayout(hv)
        head.addStretch(1)
        head.addWidget(label(tr("{a} · 桌面版", a=version), "pillAccent"), alignment=Qt.AlignVCenter)
        root.addLayout(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder = QWidget()
        v = QVBoxLayout(holder)
        v.setContentsMargins(0, 0, 8, 0)
        v.setSpacing(14)

        # 功能说明
        c1 = Card()
        c1.box.addWidget(label(tr("功能说明"), "label"))
        for kind, title, desc in self.FEATURES:
            r = QHBoxLayout()
            r.setSpacing(12)
            ico = QLabel()
            ico.setPixmap(glyph_icon(kind, C["accent"], 20).pixmap(20, 20))
            ico.setFixedSize(20, 20)
            ico.setStyleSheet("background: transparent;")
            r.addWidget(ico, alignment=Qt.AlignTop)
            col = QVBoxLayout()
            col.setSpacing(2)
            col.addWidget(label(tr(title), "strong"))
            d = label(tr(desc), "hint")
            d.setWordWrap(True)
            col.addWidget(d)
            r.addLayout(col, 1)
            c1.box.addLayout(r)
            c1.box.addSpacing(2)

        tip = label(
            tr("本工具由阿里巴巴通义实验室 Qwen 团队研发，本项目已集成三个 1.7B 模型。"
               "切换功能时会自动释放旧模型，建议显存 8G 及以上。离线模型内置在本地，不联网也能生成。"), "tiny")
        tip.setWordWrap(True)
        c1.box.addWidget(tip)

        link_row = QHBoxLayout()
        link_row.setSpacing(6)
        link_row.addWidget(label(tr("官方资料与演示："), "tiny"))
        link = QLabel('<a href="https://qwen.ai/blog?id=qwen3tts-0115" '
                     'style="color:%s; text-decoration:none;">qwen.ai/blog?id=qwen3tts-0115</a>' % C["accent"])
        link.setOpenExternalLinks(True)
        link_row.addWidget(link)
        link_row.addStretch(1)
        c1.box.addLayout(link_row)
        v.addWidget(c1)

        # 作者 + 技术信息（横向两栏）
        row_bt = QHBoxLayout()
        row_bt.setSpacing(14)
        row_bt.setAlignment(Qt.AlignTop)

        c3 = Card()
        c3.box.addWidget(label(tr("作者"), "label"))
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        k = label(tr("开发者"), "label")
        k.setFixedWidth(64)
        r1.addWidget(k)
        r1.addWidget(label(DEV_NAME, "strong"), 1)
        b1 = QPushButton(tr("复制"))
        b1.setObjectName("ghost")
        b1.setCursor(Qt.PointingHandCursor)
        b1.clicked.connect(lambda: (QApplication.clipboard().setText(DEV_NAME),
                                    self.statusRequested.emit(tr("已复制开发者名称"))))
        r1.addWidget(b1)
        c3.box.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(8)
        k2 = label("QQ", "label")
        k2.setFixedWidth(64)
        r2.addWidget(k2)
        r2.addWidget(label(DEV_QQ, "strong"), 1)
        b2 = QPushButton(tr("复制 QQ"))
        b2.setObjectName("ghost")
        b2.setCursor(Qt.PointingHandCursor)
        b2.clicked.connect(lambda: (QApplication.clipboard().setText(DEV_QQ),
                                    self.statusRequested.emit(tr("已复制 QQ：{a}", a=DEV_QQ))))
        r2.addWidget(b2)
        c3.box.addLayout(r2)

        r3 = QHBoxLayout()
        r3.setSpacing(8)
        k3 = label(tr("主页"), "label")
        k3.setFixedWidth(64)
        r3.addWidget(k3)
        home = QLabel(f'<a href="{DEV_HOME}" style="color:{C["accent"]}; text-decoration:none;">{DEV_HOME}</a>')
        home.setOpenExternalLinks(True)
        r3.addWidget(home, 1)
        b3 = QPushButton(tr("打开主页"))
        b3.setObjectName("ghost")
        b3.setCursor(Qt.PointingHandCursor)
        b3.clicked.connect(lambda: _open_url(DEV_HOME))
        r3.addWidget(b3)
        c3.box.addLayout(r3)
        c3.box.addWidget(label(tr("B 站：搜索「醉清风影视制作」；软件免费分享，转载请注明作者与出处。"), "tiny"))
        c3.box.addStretch(1)
        row_bt.addWidget(c3, 1)

        # 技术信息
        c4 = Card()
        c4.box.addWidget(label(tr("技术信息"), "label"))
        info_box = QVBoxLayout()
        info_box.setSpacing(3)
        self.info_labels = []
        for line in self._info_text().split("\n"):
            w = label(line, "hint")
            w.setTextInteractionFlags(Qt.TextSelectableByMouse)
            w.setWordWrap(True)
            info_box.addWidget(w)
            self.info_labels.append(w)
        c4.box.addLayout(info_box)
        c4.box.addStretch(1)
        row = QHBoxLayout()
        row.setSpacing(8)
        bm = QPushButton(tr("打开模型目录"))
        bm.setObjectName("ghost")
        bm.setCursor(Qt.PointingHandCursor)
        bm.clicked.connect(self._open_models)
        row.addWidget(bm)
        bo = QPushButton(tr("打开输出目录"))
        bo.setObjectName("ghost")
        bo.setCursor(Qt.PointingHandCursor)
        bo.clicked.connect(self._open_outputs)
        row.addWidget(bo)
        row.addStretch(1)
        c4.box.addLayout(row)
        row_bt.addWidget(c4, 1)
        v.addLayout(row_bt)

        v.addStretch(1)
        scroll.setWidget(holder)
        root.addWidget(scroll, 1)

    def _info_text(self) -> str:
        g = gpu_info_cached()
        models = MODELS_ROOT
        found = scan_models()
        lines = [tr("版本：{a} · PySide6 原生界面 · Gradio 原版可回滚", a=self.version),
                 tr("显卡：{a}", a=f"{g['name']} · {g['total'] / 1024:.1f} GB"),
                 tr("模型位置：{a}", a=models)]
        for name in ("声音设计", "语音克隆", "精品音色"):
            p = found.get(name)
            state = tr("已安装") if p else tr("缺失")
            short = p.name if p else tr("未找到完整模型")
            size = _size_text(p) if p else "4.2 GB"
            lines.append(tr("　{a} · {b}（{c}，{d}）", a=tr(name), b=short, c=state, d=size))
        lines.append(tr("模型目录里的文件夹可以改名，程序按 config.json 的 tts_model_type 自动识别；缺失模型可在模型页在线下载。"))
        return "\n".join(lines)

    def refresh_info(self):
        for w, line in zip(self.info_labels, self._info_text().split("\n")):
            w.setText(line)

    def _open_models(self):
        d = MODELS_ROOT
        if d.exists():
            os.startfile(str(d))
        else:
            self.statusRequested.emit(tr("模型目录不存在：{a}", a=d))

    def _open_outputs(self):
        d = Path(self.config.get("output_dir"))
        d.mkdir(parents=True, exist_ok=True)
        os.startfile(str(d))


















