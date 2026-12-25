# -*- coding: utf-8 -*-
"""声音预设界面：声音卡片、我的声音面板、编辑/新建声音弹窗。

数据全部走 VoiceLib（studio/voices.py），界面上只负责选、填、套用。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QSize, QTimer, Signal
from PySide6.QtWidgets import (QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                               QSizePolicy, QVBoxLayout, QWidget)

from .engine import probe_duration
from .i18n import t as tr
from .theme import C, THEME_SIGNAL
from .voices import SPEECH_LANGS, Sample, Voice, VoiceLib
from .widgets import Card, Combo, PLAYER, fmt_time, glyph_icon, label

PAGE_SIZE = 6          # 一页 6 个：一行 2 个 × 三行
ROWS = 3               # 固定三行（数量不足也占位，面板高度不跟着变）
COLS = 2
CARD_ROW_H = 86        # 每行卡片固定高度


def mini_button(kind: str, color: str, tip: str, slot) -> QPushButton:
    b = QPushButton()
    b.setObjectName("iconMini")
    b.setIcon(glyph_icon(kind, color, 13))
    b.setFixedSize(24, 24)
    b.setCursor(Qt.PointingHandCursor)
    b.setToolTip(tip)
    b.clicked.connect(slot)
    return b


def lang_display(code: str) -> str:
    for disp, val in SPEECH_LANGS:
        if val == code:
            return tr(disp)
    return code or "Auto"


# 固化来源 → 角标（点色沿用软件自身色板：青绿 / 青蓝 / 次级灰）
SRC_COLORS = {"声音设计": "accent", "精品音色": "accent2", "语音克隆": "sub"}
SRC_FALLBACK = "导入"
_PREFIX_RE = re.compile(
    r"^(?:种子\s*\d+\s*·\s*(?:声音设计|精品音色|语音克隆)\s*[｜|]\s*"
    r"|种子\s*\d+\s*·\s*"
    r"|(?:声音设计|精品音色|语音克隆)\s*[｜|]\s*)")


def source_text(v) -> str:
    s = str(getattr(v, "source", "") or "").strip()
    return s if s else SRC_FALLBACK


def _short(text: str, limit: int) -> str:
    """卡片里的长文本按字数截断：两列并排时不会把卡片撑宽，也不会半字崩掉。"""
    s = (text or "").strip()
    return s if len(s) <= limit else s[:limit] + "…"


def clean_desc(v) -> str:
    """去掉固化时拼在描述前的「种子 x · 来源 ｜」，这些信息改用角标显示。"""
    return _PREFIX_RE.sub("", (v.desc or "").strip()).strip()


# ---------------------------------------------------------------- 声音卡片
class VoiceCard(QFrame):
    clicked = Signal(str)
    editClicked = Signal(str)
    deleteClicked = Signal(str)

    def __init__(self, voice: Voice, active: bool = False, parent=None):
        super().__init__(parent)
        self.voice = voice
        self.active = active
        self.setObjectName("voiceCard")
        self.setMinimumHeight(86)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._style()

        v = QVBoxLayout(self)
        v.setContentsMargins(12, 9, 12, 8)
        v.setSpacing(3)

        top = QHBoxLayout()
        top.setSpacing(6)
        self.lb_name = QLabel(_short(voice.name or "未命名", 12))
        self.lb_name.setStyleSheet("font-size: 13px; font-weight: 600; background: transparent;")
        top.addWidget(self.lb_name)
        top.addStretch(1)

        # 来源角标：这张卡是从哪个模块固化出来的
        src = source_text(voice)
        dot = C[SRC_COLORS.get(src, "sub2")]
        self.lb_src = QLabel(f'<span style="color:{dot}">●</span>'
                             f'<span style="color:{C["sub"]}"> {src}</span>')
        self.lb_src.setTextFormat(Qt.RichText)
        self.lb_src.setStyleSheet(
            f"background: {C['card']}; border: 1px solid {C['line']}; border-radius: 8px;"
            " padding: 1px 7px; font-size: 10.5px;")
        tip = f"来源：{src}"
        if voice.seed:
            tip += f" · 种子 {voice.seed}"
        if voice.quality:
            tip += " · " + (tr("ICL 高质量") if voice.quality == "icl" else tr("x-vector 快"))
        tip += "\n套用后走克隆模型，换任何文本都是这个人"
        self.lb_src.setToolTip(tip)
        top.addWidget(self.lb_src)

        self.lb_lang = QLabel(lang_display(voice.lang))
        self.lb_lang.setObjectName("langPill")
        top.addWidget(self.lb_lang)
        v.addLayout(top)

        desc = clean_desc(voice) or (voice.main_sample.text.strip()[:28] if voice.main_sample else "")
        if desc:
            self.lb_desc = QLabel(desc[:18] + ("…" if len(desc) > 18 else ""))
            self.lb_desc.setToolTip(desc)
            self.lb_desc.setObjectName("voiceLine")
            v.addWidget(self.lb_desc)

        bottom = QHBoxLayout()
        bottom.setSpacing(6)
        n = len(voice.samples)
        dur = fmt_time(voice.main_sample.sec if voice.main_sample else 0)
        meta = (tr("voice.meta", "{a} · {b} 个样本", a=dur, b=n) if n != 1
                else tr("voice.meta1", "{a} · 1 个样本", a=dur))
        self.lb_meta = QLabel(meta)
        self.lb_meta.setObjectName("tiny")
        if voice.seed:
            self.lb_meta.setToolTip(tr("种子 {a}", a=voice.seed))
        bottom.addWidget(self.lb_meta)
        if active:
            inuse = QLabel(tr("voice.inUse", "使用中"))
            inuse.setObjectName("tinyAcc")
            bottom.addWidget(inuse)
        bottom.addStretch(1)
        self.btn_play = mini_button("play", C["sub"], "试听主样本", self._on_play)
        self.btn_edit = mini_button("edit", C["sub"], tr("voice.edit", "编辑声音"),
                                    lambda: self.editClicked.emit(self.voice.id))
        self.btn_del = mini_button("trash", C["sub"], "删除声音",
                                   lambda: self.deleteClicked.emit(self.voice.id))
        for b in (self.btn_play, self.btn_edit, self.btn_del):
            bottom.addWidget(b)
        v.addLayout(bottom)

        # 卡片是两列并排，会被压窄：名字这类关键信息照常显示，长描述不参与最小宽度博弈，
        # 由 minimumSizeHint() 给一个 300 的底线兜住，别让长文本把整页顶宽、右侧被裁。

    def minimumSizeHint(self):
        # 只冻结最小宽度：实际宽度由布局拉伸决定，正常窗口下文字照常完整显示
        return QSize(260, super().minimumSizeHint().height())

    def _style(self):
        border = C["accent"] if self.active else C["line"]
        bg = C["accent_dim"] if self.active else C["panel2"]
        self.setStyleSheet(
            f"QFrame#voiceCard {{ background: {bg}; border: 1px solid {border}; border-radius: 10px; }}")

    def _on_play(self):
        path = self.voice.main_path
        if path:
            PLAYER.toggle(path)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.voice.id)
        super().mousePressEvent(e)


# ---------------------------------------------------------------- 我的声音
class VoicesPanel(Card):
    applyRequested = Signal(str)
    editRequested = Signal(str)
    deleteRequested = Signal(str)
    createRequested = Signal()
    importRequested = Signal()

    def __init__(self, lib: VoiceLib, parent=None):
        super().__init__(parent, margins=(16, 14, 16, 14), spacing=10)
        self.lib = lib
        self.active_id: Optional[str] = None
        self.page = 0

        head = QHBoxLayout()
        head.setSpacing(8)
        head.addWidget(label(tr("voice.title", "克隆预设"), "cardTitle"))
        self.lb_count = label("", "tiny")
        head.addWidget(self.lb_count)
        head.addStretch(1)
        self.btn_new = QPushButton(tr("voice.new", "+ 新建声音"))
        self.btn_new.setObjectName("ghostSm")
        self.btn_new.setCursor(Qt.PointingHandCursor)
        self.btn_new.setFixedHeight(30)
        self.btn_new.clicked.connect(self.createRequested.emit)
        head.addWidget(self.btn_new)
        self.btn_import = QPushButton(tr("voice.import", "导入音频"))
        self.btn_import.setObjectName("link")
        self.btn_import.setCursor(Qt.PointingHandCursor)
        self.btn_import.clicked.connect(self.importRequested.emit)
        head.addWidget(self.btn_import)
        self.box.addLayout(head)

        holder = QWidget()
        holder.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.grid = QGridLayout(holder)
        self.grid.setContentsMargins(0, 0, 0, 0)
        self.grid.setHorizontalSpacing(10)
        self.grid.setVerticalSpacing(10)
        for c in range(COLS):
            self.grid.setColumnStretch(c, 1)
        # 三行固定高度：卡片多少都不改面板高度，避免列表长短带着整页跳
        for r in range(ROWS):
            self.grid.setRowMinimumHeight(r, CARD_ROW_H)
            self.grid.setRowStretch(r, 1)
        holder.setFixedHeight(ROWS * CARD_ROW_H + (ROWS - 1) * self.grid.verticalSpacing())
        self.holder = holder
        self.box.addWidget(holder)

        # 空库虚线占位：只建一次，靠显隐切换，避免每次重建都塞一个新按钮进布局
        self.empty_ph = QPushButton(tr("voice.emptyBtn", "＋ 存一个新声音（3~15 秒参考音频）"))
        self.empty_ph.setObjectName("ghostDashed")
        self.empty_ph.setMinimumHeight(92)
        self.empty_ph.setCursor(Qt.PointingHandCursor)
        self.empty_ph.clicked.connect(self.createRequested.emit)
        self.empty_ph.hide()
        self.box.addWidget(self.empty_ph)

        self.lb_empty = label(tr("voice.empty", "还没有声音，先把一段参考音频存进来。"), "tiny")
        self.lb_empty.setWordWrap(True)
        self.box.addWidget(self.lb_empty)

        pager = QHBoxLayout()
        pager.setSpacing(6)
        pager.addStretch(1)
        self.btn_prev = QPushButton("‹")
        self.btn_next = QPushButton("›")
        for b in (self.btn_prev, self.btn_next):
            b.setObjectName("link")
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedWidth(22)
            pager.addWidget(b)
        self.lb_page = label("1 / 1", "tiny")
        pager.addWidget(self.lb_page)
        self.btn_prev.clicked.connect(lambda: self._flip(-1))
        self.btn_next.clicked.connect(lambda: self._flip(1))
        self.box.addLayout(pager)

        tip = label(tr("voice.hint", "点卡片即套用：参考音频、参考文本、语言一次填好。"), "tiny")
        tip.setWordWrap(True)
        self.box.addWidget(tip)
        self.box.addStretch(1)      # 卡片区不拉伸，多出来的高度留在底部（我的音色页整页很高）

        THEME_SIGNAL.changed.connect(self._on_theme)
        self.refresh()

    # --- 状态 ---
    def set_active(self, vid: Optional[str]):
        self.active_id = vid
        self.refresh()

    def _flip(self, step: int):
        self.page = max(0, self.page + step)
        self._rebuild()

    def _on_theme(self, _mode):
        self._rebuild()

    # --- 刷新 ---
    def refresh(self):
        self._voices = self.lib.all()
        pages = max(1, (len(self._voices) + PAGE_SIZE - 1) // PAGE_SIZE)
        self.page = max(0, min(self.page, pages - 1))
        self.lb_count.setText(tr("voice.count", "{a} 个", a=len(self._voices)))
        self.lb_empty.setVisible(False)      # 空库改用虚线占位块，不再重复一句提示
        self._rebuild()

    def _rebuild(self):
        voices = getattr(self, "_voices", [])
        while self.grid.count():
            item = self.grid.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        start = self.page * PAGE_SIZE
        chunk = voices[start:start + PAGE_SIZE]
        for i, v in enumerate(chunk):
            card = VoiceCard(v, v.id == self.active_id)
            card.setFixedHeight(CARD_ROW_H)
            card.clicked.connect(self.applyRequested.emit)
            card.editClicked.connect(self.editRequested.emit)
            card.deleteClicked.connect(self.deleteRequested.emit)
            self.grid.addWidget(card, i // COLS, i % COLS)
        self.holder.setVisible(bool(voices))

        if not voices:
            # 空库时给一块虚线占位，别让整页空着
            self.empty_ph.show()
        else:
            self.empty_ph.hide()

        pages = max(1, (len(voices) + PAGE_SIZE - 1) // PAGE_SIZE)
        self.lb_page.setText(f"{self.page + 1} / {pages}")
        show = pages > 1
        for b in (self.btn_prev, self.btn_next, self.lb_page):
            b.setVisible(show)
        self.btn_prev.setEnabled(self.page > 0)
        self.btn_next.setEnabled(self.page < pages - 1)


# ---------------------------------------------------------------- 编辑弹窗
class VoiceDialog(QDialog):
    """新建 / 编辑声音。样本在弹窗里增删，保存时才复制入库。"""

    def __init__(self, lib: VoiceLib, voice: Optional[Voice] = None,
                 prefill: Optional[list[dict]] = None, lang: str = "Auto", parent=None):
        super().__init__(parent)
        self.lib = lib
        self.voice = voice
        self.samples: list[dict] = []
        self.err = ""

        if voice:
            for s in voice.samples:
                self.samples.append({"file": s.file, "src": str(voice.path_of(s.file)),
                                     "text": s.text, "sec": s.sec})
        for p in (prefill or []):
            sec = p.get("sec") or probe_duration(str(p["src"]))
            self.samples.append({"file": "", "src": str(p["src"]),
                                 "text": p.get("text", ""), "sec": sec})

        self.setWindowTitle(tr("voice.edit", "编辑声音") if voice else tr("voice.create", "新建声音"))
        self.resize(920, 566)
        root = QVBoxLayout(self)
        root.setContentsMargins(26, 22, 26, 18)
        root.setSpacing(6)

        root.addWidget(label(tr("voice.edit", "编辑声音") if voice else tr("voice.create", "新建声音"), "h1"))
        root.addWidget(label(tr("voice.editDesc", "更新这个声音的档案和样本。")
                             if voice else tr("把参考音频、参考文本和语言存成一个声音，以后点一下就套用。"), "sub"))
        root.addSpacing(8)

        cols = QHBoxLayout()
        cols.setSpacing(20)
        root.addLayout(cols, 1)

        # --- 左：样本 ---
        lv = QVBoxLayout()
        lv.setSpacing(10)
        cols.addLayout(lv, 5)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        inner = QWidget()
        self.sample_box = QVBoxLayout(inner)
        self.sample_box.setContentsMargins(0, 0, 4, 0)
        self.sample_box.setSpacing(10)
        self.scroll.setWidget(inner)
        lv.addWidget(self.scroll, 1)

        self.btn_add = QPushButton(tr("voice.addSample", "＋  添加样本"))
        self.btn_add.setObjectName("ghostDashed")
        self.btn_add.setCursor(Qt.PointingHandCursor)
        self.btn_add.setFixedHeight(38)
        self.btn_add.clicked.connect(self._pick_samples)

        self.lb_note = label(tr("voice.sampleNote",
                                "单个样本 30 秒内效果最好；多个样本各自独立存档，生成时使用主样本。"), "tiny")
        self.lb_note.setWordWrap(True)

        line = QFrame()
        line.setFixedWidth(1)
        line.setStyleSheet(f"background: {C['line']};")
        cols.addWidget(line)

        # --- 右：字段 ---
        rv = QVBoxLayout()
        rv.setSpacing(6)
        cols.addLayout(rv, 5)

        rv.addWidget(label(tr("voice.name", "名称"), "label"))
        self.ed_name = QLineEdit(voice.name if voice else "")
        self.ed_name.setPlaceholderText(tr("例如：舌尖美食 · 男声"))
        rv.addWidget(self.ed_name)
        rv.addSpacing(4)

        rv.addWidget(label(tr("voice.desc", "描述（可选）"), "label"))
        self.ed_desc = QPlainTextEdit(voice.desc if voice else "")
        self.ed_desc.setObjectName("textArea")
        self.ed_desc.setFixedHeight(92)
        self.ed_desc.setPlaceholderText(tr("例如：纪录片旁白腔，用在中餐介绍里"))
        rv.addWidget(self.ed_desc)
        rv.addSpacing(4)

        rv.addWidget(label(tr("voice.lang", "语言"), "label"))
        self.cmb_lang = Combo()
        for disp, val in SPEECH_LANGS:
            self.cmb_lang.addItem(tr(disp), val)
        cur = (voice.lang if voice else lang) or "Auto"
        idx = self.cmb_lang.findData(cur)
        self.cmb_lang.setCurrentIndex(max(0, idx))
        rv.addWidget(self.cmb_lang)
        rv.addSpacing(4)

        rv.addWidget(label(tr("voice.main", "主样本"), "label"))
        self.cmb_main = Combo()
        self.cmb_main.currentIndexChanged.connect(lambda _i: self._mark_main())
        rv.addWidget(self.cmb_main)
        rv.addStretch(1)

        self.lb_err = label("", "tiny")
        self.lb_err.setWordWrap(True)
        self.lb_err.hide()
        root.addWidget(self.lb_err)

        foot = QHBoxLayout()
        foot.addStretch(1)
        self.btn_cancel = QPushButton(tr("voice.cancel", "取消"))
        self.btn_cancel.setObjectName("ghost")
        self.btn_cancel.setFixedHeight(38)
        self.btn_cancel.setMinimumWidth(110)
        self.btn_cancel.clicked.connect(self.reject)
        self.btn_save = QPushButton(tr("voice.save", "保存更改") if voice
                                    else tr("voice.createBtn", "创建声音"))
        self.btn_save.setObjectName("primary")
        self.btn_save.setFixedHeight(38)
        self.btn_save.setMinimumWidth(130)
        self.btn_save.clicked.connect(self._save)
        foot.addWidget(self.btn_cancel)
        foot.addWidget(self.btn_save)
        root.addSpacing(4)
        root.addLayout(foot)

        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._sync_play_icons)
        self._timer.start()

        self._rebuild_rows()
        THEME_SIGNAL.changed.connect(self._on_theme)

    # --- 样本行 ---
    def _rebuild_rows(self):
        while self.sample_box.count():
            item = self.sample_box.takeAt(0)
            w = item.widget()
            if w is not None and w is not self.btn_add and w is not self.lb_note:
                w.deleteLater()

        main = self._main_file()
        main_idx = 0
        for i, s in enumerate(self.samples):
            if main and s.get("file") == main:
                main_idx = i
                break
        self._num_labels: list[QLabel] = []
        for i, s in enumerate(self.samples):
            self.sample_box.addWidget(self._make_row(i, s, i == main_idx))

        if not self.samples:
            hint = label(tr("点下面「添加样本」选一段 3~15 秒的人声。"), "tiny")
            hint.setWordWrap(True)
            self.sample_box.addWidget(hint)
        self.sample_box.addWidget(self.btn_add)
        self.sample_box.addWidget(self.lb_note)
        self.sample_box.addStretch(1)

        self.cmb_main.blockSignals(True)
        self.cmb_main.clear()
        for i, s in enumerate(self.samples):
            self.cmb_main.addItem(f"#{i + 1} · {fmt_time(s.get('sec', 0))}", i)
        self.cmb_main.setCurrentIndex(main_idx if self.samples else -1)
        self.cmb_main.blockSignals(False)
        self._mark_main()

    def _mark_main(self):
        cur = self.cmb_main.currentIndex()
        for i, lb in enumerate(getattr(self, "_num_labels", [])):
            lb.setText(f"#{i + 1}" + (tr("  主") if i == cur else ""))

    def _main_file(self) -> str:
        if self.voice and self.voice.main:
            return self.voice.main
        for i, s in enumerate(self.samples):
            if i == 0:
                return s.get("file") or ""
        return ""

    def _make_row(self, idx: int, s: dict, is_main: bool) -> QFrame:
        f = QFrame()
        f.setObjectName("sampleRow")
        border = C["accent"] if is_main else C["line"]
        f.setStyleSheet(f"QFrame#sampleRow {{ background: {C['panel2']}; border: 1px solid {border};"
                        " border-radius: 10px; }"
                        f"QFrame#sampleRow QLabel {{ background: transparent; border: none; color: {C['text']}; }}")

        v = QVBoxLayout(f)
        v.setContentsMargins(12, 9, 12, 8)
        v.setSpacing(6)

        top = QHBoxLayout()
        top.setSpacing(8)
        ed = QPlainTextEdit(s.get("text", ""))
        ed.setObjectName("sampleText")
        ed.setFixedHeight(56)
        ed.setStyleSheet(f"QPlainTextEdit#sampleText {{ background: transparent; border: none;"
                         f" padding: 0px; color: {C['text']}; font-size: 12px; }}")
        ed.setPlaceholderText(tr("voice.textPh", "这段音频里说的话（可选，填了更像真人）"))
        ed.textChanged.connect(lambda e=ed, item=s: item.__setitem__("text", e.toPlainText()))
        top.addWidget(ed, 1)
        num = QLabel(f"#{idx + 1}" + (tr("  主") if is_main else ""))
        num.setStyleSheet(f"color: {C['sub2']}; font-size: 10.5px; background: transparent;")
        top.addWidget(num, 0, Qt.AlignTop)
        self._num_labels.append(num)
        v.addLayout(top)

        bar = QHBoxLayout()
        bar.setSpacing(8)
        play = mini_button("play", C["sub"], "试听", lambda _=False, item=s: self._play(item))
        play._sample = s
        bar.addWidget(play)
        bar.addWidget(label(fmt_time(s.get("sec", 0)), "tiny"))
        bar.addStretch(1)
        bar.addWidget(mini_button("trash", C["sub"], "删除这条样本",
                                  lambda _=False, i=idx: self._remove(i)))
        v.addLayout(bar)
        return f

    def _play(self, s: dict):
        src = s.get("src") or (self.lib.blob_dir / s.get("file", ""))
        if Path(src).exists():
            PLAYER.toggle(str(src))

    def _sync_play_icons(self):
        playing_path = PLAYER.path if PLAYER.playing else None
        for btn in self.findChildren(QPushButton, "iconMini"):
            s = getattr(btn, "_sample", None)
            if not s:
                continue
            src = s.get("src") or str(self.lib.blob_dir / s.get("file", ""))
            is_cur = playing_path and str(playing_path) == str(src)
            btn.setIcon(glyph_icon("pause" if is_cur else "play", C["sub"], 13))

    def _remove(self, idx: int):
        if 0 <= idx < len(self.samples):
            self.samples.pop(idx)
            self._rebuild_rows()

    def _pick_samples(self):
        files, _ = QFileDialog.getOpenFileNames(
            self, "选择参考音频", "", "音频文件 (*.wav *.mp3 *.flac *.m4a *.ogg *.aac);;所有文件 (*)")
        self.add_files(files)

    def add_files(self, files: list[str]):
        for f in files:
            p = Path(f)
            if not p.is_file():
                continue
            self.samples.append({"file": "", "src": str(p), "text": "", "sec": probe_duration(str(p))})
        if files and not self.ed_name.text().strip():
            self.ed_name.setText(Path(files[0]).stem[:40])
        self._rebuild_rows()

    def _on_theme(self, _mode):
        self._rebuild_rows()

    # --- 保存 ---
    def _save(self):
        name = self.ed_name.text().strip()
        if not name:
            return self._fail(tr("voice.errName", "名称不能为空"))
        if not self.samples:
            return self._fail(tr("voice.errSample", "至少需要一条参考音频样本"))

        built: list[Sample] = []
        for s in self.samples:
            file = s.get("file") or ""
            if file and self.lib.ensure_sample(file):
                built.append(Sample(file, s.get("text", "").strip(), s.get("sec", 0)))
                continue
            try:
                got = self.lib.add_audio(s.get("src", ""))
            except FileNotFoundError:
                return self._fail(tr("voice.errFile", "文件不存在"))
            except ValueError as e:
                return self._fail(self._localize(str(e)))
            got.text = s.get("text", "").strip()
            built.append(got)

        main_idx = self.cmb_main.currentIndex()
        main_file = built[main_idx].file if 0 <= main_idx < len(built) else built[0].file
        try:
            if self.voice:
                self.voice = self.lib.update(self.voice, name, self.ed_desc.toPlainText(),
                                             self.cmb_lang.currentData(), built, main_file)
            else:
                self.voice = self.lib.create(name, self.ed_desc.toPlainText(),
                                             self.cmb_lang.currentData(), built, main_file)
        except ValueError as e:
            return self._fail(self._localize(str(e)))
        self.accept()

    def _localize(self, msg: str) -> str:
        table = {
            "名称不能为空": tr("voice.errName", "名称不能为空"),
            "至少需要一条参考音频样本": tr("voice.errSample", "至少需要一条参考音频样本"),
            "文件不存在": tr("voice.errFile", "文件不存在"),
            "格式不支持，请用 wav / mp3 / flac / m4a": tr("voice.errFormat", "格式不支持，请用 wav / mp3 / flac / m4a"),
            "这个音频无法解析，换一个文件试试": tr("voice.errRead", "这个音频无法解析，换一个文件试试"),
        }
        for k, v in table.items():
            if msg.startswith(k):
                return v if msg == k else msg.replace(k, v, 1)
        if msg.startswith("音频太长"):
            return tr("voice.errLong", "音频太长，请截成 3~15 秒的一段")
        return msg

    def _fail(self, msg: str):
        self.err = msg
        self.lb_err.setText(msg)
        self.lb_err.show()
