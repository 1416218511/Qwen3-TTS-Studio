# -*- coding: utf-8 -*-
"""生成参数条与候选抽卡（2026-12-18 新增）。

三块东西：
  ParamBar        —— 种子 / 骰子 / 锁定 / 候选张数 / 自然度 / 情绪 / 音质细节
  CandidateWorker —— 一次生成 N 张候选（种子逐张 +1），音频先落缓存
  CandidatesPanel —— N 张并排试听，点「采用」才进作品库
"""
from __future__ import annotations

import glob
import os
import time
import traceback
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QTimer, Qt, QThread, Signal
from PySide6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPushButton, QSizePolicy, QSlider, QVBoxLayout,
                               QWidget)

from .engine import (EMOTIONS, NAT_DEFAULT, STUDIO_DIR, Config, Engine,
                     log, naturalness_values)
from .theme import C, repolish
from .widgets import (Chip, Combo, PLAYER, Card, PlayDot, Segmented, Waveform,
                      label)
from .i18n import t

CAND_DIR = STUDIO_DIR / "cache" / "cand"


def _fmt(sec: float) -> str:
    sec = max(0.0, float(sec or 0))
    return f"{int(sec // 60):02d}:{int(sec % 60):02d}"


# ---------------------------------------------------------------- 参数条
class ParamBar(Card):
    """生成参数一条：所有跟「随机性」有关的东西都摆在这一行里。"""

    changed = Signal()

    def __init__(self, config: Config, mode: str, parent=None, stacked: bool = False):
        super().__init__(parent, margins=(16, 12, 16, 12), spacing=8)
        self.config = config
        self.mode = mode
        self.stacked = bool(stacked)     # True = 竖排在窄列里（左栏），False = 横排通栏
        self.setObjectName("card")
        # 参数条里的段控只有 1~2 个字，默认 padding 18px 会把文字挤没，这里单独收窄
        self.setStyleSheet("QPushButton#seg{padding:6px 6px;}")

        # ---- 控件先建好，再按横排 / 竖排组装
        self.lb_seed_t = label(t("种子"), "label")
        self.ed_seed = QLineEdit()
        self.ed_seed.setObjectName("entry")
        self.ed_seed.setFixedWidth(96)
        self.ed_seed.setPlaceholderText(t("随机"))
        self.ed_seed.setToolTip(t("留空 = 每次随机；填数字并锁定后可复现同一条"))

        self.btn_dice = QPushButton("🎲")
        self.btn_dice.setObjectName("iconBtn")
        self.btn_dice.setFixedSize(32, 32)
        self.btn_dice.setToolTip(t("换一个随机种子"))
        self.btn_dice.setCursor(Qt.PointingHandCursor)
        self.btn_dice.clicked.connect(self._dice)

        self.btn_lock = QPushButton(t("🔓 未锁定"))
        self.btn_lock.setObjectName("chip")
        self.btn_lock.setCheckable(True)
        self.btn_lock.setCursor(Qt.PointingHandCursor)
        self.btn_lock.setToolTip(t("锁定后每次点生成都用这个种子，同卡同精度可复现同一音色"))
        self.btn_lock.toggled.connect(self._on_lock)

        self.lb_cand_t = label(t("候选"), "label")
        self.seg_count = Segmented(["1", "2", "4"])
        self.seg_count.setFixedWidth(104)

        # 自然度 = 主模型温度 + 段间停顿（0~100）。70 等于旧版默认 0.90 / 250ms。
        self.lb_nat_t = label(t("自然度"), "label")
        self.sl_nat = QSlider(Qt.Horizontal)
        self.sl_nat.setRange(0, 100)
        self.sl_nat.setToolTip(t("往右：语气更活、段与段之间更松；往左：更稳更规整（70 = 旧版默认）"))
        self.lb_nat = label(str(NAT_DEFAULT), "tiny")
        self.lb_nat.setFixedWidth(24)

        # 情绪走 instruct 通道：只有 1.7B VoiceDesign 真的吃这句话。
        self.emotion_enabled = mode == "声音设计"
        self.emo_chips: list[Chip] = []
        self._emotion = ""
        self.seg_strength = Segmented([t("轻"), t("中"), t("强")])
        self.seg_strength.setMinimumWidth(112)

        self.lb_sub_t = label(t("音质细节"), "label")
        self.sl_sub = QSlider(Qt.Horizontal)
        self.sl_sub.setRange(10, 130)
        self.sl_sub.setToolTip(t("副声码器温度：越高气息与齿音越随机，越低越平整"))
        self.lb_sub = label("0.90", "tiny")
        self.lb_sub.setFixedWidth(32)

        for sl, w in ((self.sl_nat, 112), (self.sl_sub, 84)):
            if self.stacked:
                sl.setMinimumWidth(max(120, w))
            else:
                sl.setFixedWidth(w)
        # 竖排时标签别抢空间，否则输入框会被挤到右边
        for lb in (self.lb_seed_t, self.lb_cand_t, self.lb_nat_t, self.lb_sub_t):
            lb.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Preferred)

        if self.stacked:
            self._layout_stacked()
        else:
            self._layout_inline()

        self.load_from_config()
        self.sl_nat.valueChanged.connect(self._sync_labels)
        self.sl_sub.valueChanged.connect(self._sync_labels)
        self.seg_count.changed.connect(lambda _i: self.changed.emit())
        self.ed_seed.textChanged.connect(lambda _t: self.changed.emit())

    # ---- 排布：通栏两行
    def _layout_inline(self):
        r1 = QHBoxLayout()
        r1.setSpacing(10)
        r1.addWidget(self.lb_seed_t)
        r1.addWidget(self.ed_seed)
        r1.addWidget(self.btn_dice)
        r1.addWidget(self.btn_lock)
        r1.addSpacing(8)
        r1.addWidget(self.lb_cand_t)
        r1.addWidget(self.seg_count)
        r1.addSpacing(8)
        r1.addWidget(self.lb_nat_t)
        r1.addWidget(self.sl_nat)
        r1.addWidget(self.lb_nat)
        # 音质细节统一排在自然度右边同一行（情绪通道的模型也是），下面那行只留情绪
        r1.addSpacing(8)
        r1.addWidget(self.lb_sub_t)
        r1.addWidget(self.sl_sub)
        r1.addWidget(self.lb_sub)
        r1.addStretch(1)
        self.box.addLayout(r1)

        if not self.emotion_enabled:
            return

        r2 = QHBoxLayout()
        r2.setSpacing(8)
        r2.addWidget(label(t("情绪"), "label"))
        for name, _word in EMOTIONS:
            ch = Chip(t(name))
            ch.setCheckable(True)
            ch.clicked.connect(lambda _=False, n=name: self._pick_emotion(n))
            self.emo_chips.append(ch)
            r2.addWidget(ch)
        r2.addSpacing(4)
        r2.addWidget(self.seg_strength)
        r2.addStretch(1)
        self.box.addLayout(r2)

    # ---- 排布：窄列竖排（种子 / 候选 / 自然度 / 音质细节）
    def _layout_stacked(self):
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        r1.addWidget(self.lb_seed_t)
        r1.addWidget(self.ed_seed)
        r1.addWidget(self.btn_dice)
        r1.addWidget(self.btn_lock)
        r1.addStretch(1)
        self.box.addLayout(r1)

        r2 = QHBoxLayout()
        r2.setSpacing(8)
        r2.addWidget(self.lb_cand_t)
        r2.addWidget(self.seg_count)
        r2.addStretch(1)
        self.box.addLayout(r2)

        if self.emotion_enabled:
            r_emo = QHBoxLayout()
            r_emo.setSpacing(6)
            r_emo.addWidget(label(t("情绪"), "label"))
            for name, _word in EMOTIONS:
                ch = Chip(t(name))
                ch.setCheckable(True)
                ch.clicked.connect(lambda _=False, n=name: self._pick_emotion(n))
                self.emo_chips.append(ch)
                r_emo.addWidget(ch)
            self.box.addLayout(r_emo)
            r_st = QHBoxLayout()
            r_st.setSpacing(8)
            r_st.addWidget(label(t("强度"), "label"))
            r_st.addWidget(self.seg_strength)
            r_st.addStretch(1)
            self.box.addLayout(r_st)

        r3 = QHBoxLayout()
        r3.setSpacing(8)
        r3.addWidget(self.lb_nat_t)
        r3.addWidget(self.sl_nat, 1)
        r3.addWidget(self.lb_nat)
        self.box.addLayout(r3)

        r4 = QHBoxLayout()
        r4.setSpacing(8)
        r4.addWidget(self.lb_sub_t)
        r4.addWidget(self.sl_sub, 1)
        r4.addWidget(self.lb_sub)
        self.box.addLayout(r4)

    # --- 配置读写 ---
    PREFIX = {"声音设计": "design", "语音克隆": "clone", "精品音色": "preset"}

    def _key(self, k: str) -> str:
        return f"{self.PREFIX.get(self.mode, 'design')}.{k}"

    def _get(self, k: str, default):
        """先读本模式自己的键，没有才回落到全局默认（老版本配置）。"""
        d = self.config
        v = d.get(self._key(k), None)
        if v is None:
            v = d.get(k, default)
        return default if v is None else v

    def load_from_config(self):
        seed = int(self._get("seed", 0) or 0)
        locked = bool(self._get("seed_locked", False))
        self.ed_seed.setText(str(seed) if seed > 0 else "")
        self.btn_lock.setChecked(locked)
        self._on_lock(locked, emit=False)
        # 候选只留 1/2/4；老配置里存过 8 的，回落到 4
        idx = {"1": 0, "2": 1, "4": 2, "8": 2}.get(str(int(self._get("candidates", 1) or 1)), 0)
        self.seg_count.select(idx, emit=False)
        # 自然度：新配置直接读；老配置只有温度，就按同一套映射反推回来
        nat = self._get("naturalness", None)
        if nat is None:
            try:
                temp = float(self._get("temperature", 0.9))
            except (TypeError, ValueError):
                temp = 0.9
            nat = int(round((temp - 0.55) / 0.005))
        self.sl_nat.setValue(max(0, min(100, int(nat))))
        self.sl_sub.setValue(int(round(float(self._get("subtalker_temperature", 0.9)) * 100)))
        if self.emotion_enabled:
            # 情绪是「这一次生成」的选择，不做跨启动记忆：
            # 否则上次测试点的「惊讶」会长期挂在参数条上，悄悄改掉每次的语气。
            # 启动一律回到「不选情绪 + 强度中」，想用就在这次点一下。
            self._emotion = ""
            for ch in self.emo_chips:
                ch.setChecked(False)
            self._paint_chips()
            self.seg_strength.select(1, emit=False)     # 1 = 中
        self._sync_labels()

    def values(self) -> dict:
        txt = self.ed_seed.text().strip()
        try:
            seed = int(txt) if txt else 0
        except ValueError:
            seed = 0
        nat = int(self.sl_nat.value())
        derived = naturalness_values(nat)
        return {
            "seed": max(0, seed),
            "seed_locked": self.btn_lock.isChecked(),
            "candidates": [1, 2, 4][self.seg_count.current()],
            "naturalness": nat,
            # 自然度决定温度与段间停顿；音质细节单独给副声码器温度
            "temperature": derived["temperature"],
            "seg_gap_ms": derived["seg_gap_ms"],
            "subtalker_temperature": round(self.sl_sub.value() / 100.0, 2),
            "emotion": self._emotion if self.emotion_enabled else "",
            "emotion_strength": self.seg_strength.current() + 1,
        }

    def save_to_config(self):
        """只写本模式自己的键：三个页面各记各的，不会互相覆盖。"""
        for k, v in self.values().items():
            self.config.set(self._key(k), v)

    def next_seed(self) -> int:
        """「换一批」用：种子往后跳，界面上同步显出来。"""
        txt = self.ed_seed.text().strip()
        try:
            cur = int(txt)
        except ValueError:
            cur = int.from_bytes(__import__("os").urandom(4), "big") % 2147483647
        nxt = (cur + [1, 2, 4][self.seg_count.current()]) % 2147483647 or 1
        self.ed_seed.setText(str(nxt))
        return nxt

    def set_seed(self, seed: int):
        self.ed_seed.setText(str(int(seed)))
        self.btn_lock.setChecked(True)

    # --- 内部 ---
    def _dice(self):
        import os

        seed = int.from_bytes(os.urandom(4), "big") % 2147483647 + 1
        self.ed_seed.setText(str(seed))

    def _on_lock(self, on: bool, emit: bool = True):
        self.btn_lock.setText(t("🔒 已锁定") if on else t("🔓 未锁定"))
        # 选中态交给 QSS 的 [on="true"] 管，内联 color/background 会在切主题后
        # 停在旧调色板上（深色下锁的种子切到浅色主题仍是一块墨绿）
        self.btn_lock.setProperty("on", "true" if on else "false")
        repolish(self.btn_lock)
        if on and not self.ed_seed.text().strip():
            self._dice()
        if emit:
            self.changed.emit()

    def _pick_emotion(self, name: str):
        if not self.emotion_enabled:
            return
        if self._emotion == name:
            self._emotion = ""
        else:
            self._emotion = name
        for ch in self.emo_chips:
            ch.setChecked(ch.text() == name)
        self._paint_chips()
        self.changed.emit()

    def _paint_chips(self):
        for ch in self.emo_chips:
            ch.setProperty("on", "true" if ch.isChecked() else "false")
            repolish(ch)

    def restyle(self):
        """主题切换后按新调色板重刷锁定态与情绪的选中态。"""
        self.btn_lock.setProperty("on", "true" if self.btn_lock.isChecked() else "false")
        repolish(self.btn_lock)
        self._paint_chips()

    def _sync_labels(self):
        self.lb_nat.setText(str(self.sl_nat.value()))
        self.lb_nat.setToolTip(
            t("温度 {a} · 段间停顿 {b} ms", a="%.2f" % naturalness_values(self.sl_nat.value())["temperature"],
              b="%d" % naturalness_values(self.sl_nat.value())["seg_gap_ms"]))
        self.lb_sub.setText(f"{self.sl_sub.value() / 100:.2f}")
        self.changed.emit()


# ---------------------------------------------------------------- 候选
class CandidateWorker(QThread):
    status = Signal(str)
    done = Signal(list)
    fail = Signal(str)

    def __init__(self, engine: Engine, mode: str, payload: dict, params: dict,
                 count: int, base_seed: int, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.mode = mode
        self.payload = payload
        self.params = params
        self.count = count
        self.base_seed = base_seed
        self._stamp = time.strftime("%Y%m%d-%H%M%S")

    def run(self):
        try:
            CAND_DIR.mkdir(parents=True, exist_ok=True)
            old = set(glob.glob(str(CAND_DIR / "*.wav")))
            items = self.engine.generate_candidates(
                self.mode, self.payload, self.params, self.count,
                self.base_seed, note=self.status.emit)
            fresh = set()
            for i, it in enumerate(items, 1):
                path = self.engine.save_wav(
                    it["audio"], it["sr"], str(CAND_DIR), self.mode,
                    tag=f"候选{i}_种子{it['seed']}")
                it["path"] = path
                it["runner"] = f"候选{i}"
                fresh.add(path)
            # 上一批的临时文件已经没用了（采用的会另存进作品库），顺手清掉
            for p in old - fresh:
                try:
                    os.remove(p)
                except OSError:
                    pass
            self.done.emit(items)
        except Exception as e:
            log("候选生成失败：\n" + traceback.format_exc())
            msg = str(e) or e.__class__.__name__
            if "out of memory" in msg.lower():
                msg = "显存不足：先点左侧「释放显存」，或把候选张数调成 1 张再试"
            self.fail.emit(msg)


class CandidateCard(QFrame):
    """一张候选：点卡片任意位置即采用（不再点行内小按钮）。

    布局：第一行「候选 N  00:25 · RTF 3.5 ……… 种子 xxx + 已采用胶囊」，
    第二行「圆形播放钮 + 波形」。
    """

    adoptRequested = Signal(dict)

    def __init__(self, idx: int, item: dict, parent=None):
        super().__init__(parent)
        self.item = item
        self.idx = idx
        self.setObjectName("card")
        self.setCursor(Qt.PointingHandCursor)
        self._adopted = False

        v = QVBoxLayout(self)
        v.setContentsMargins(12, 10, 12, 11)
        v.setSpacing(9)

        head = QHBoxLayout()
        head.setSpacing(7)
        head.addWidget(label(t("候选 {a}", a=idx), "strong"))
        rtf = 0.0
        if item.get("audio_sec"):
            rtf = item.get("gen_sec", 0.0) / item["audio_sec"]
        self.lb_meta = label(f"{_fmt(item.get('audio_sec', 0))} · RTF {rtf:.1f}", "tiny")
        head.addWidget(self.lb_meta)
        head.addStretch(1)
        self.lb_seed = label(t("种子 {a}", a=item['seed']), "tiny")
        head.addWidget(self.lb_seed)
        self.pill = label(t("已采用"), "adoptPill")
        self.pill.setFixedHeight(20)
        self.pill.setAlignment(Qt.AlignCenter)
        self.pill.hide()
        head.addWidget(self.pill)
        v.addLayout(head)

        row = QHBoxLayout()
        row.setSpacing(11)
        self.btn_play = PlayDot(40)
        self.btn_play.setToolTip(t("试听这一条"))
        self.btn_play.clicked.connect(self._play)
        row.addWidget(self.btn_play, 0, Qt.AlignVCenter)
        self.wave = Waveform(height=52)
        self.wave.set_audio(item.get("path"), item.get("sr", 0))
        self.wave.seeked.connect(self._seek)
        row.addWidget(self.wave, 1)
        v.addLayout(row)

        # 播放时波形走已播段：自己开一个 60ms 的刷子，跟着 PLAYER 走
        self._pos_timer = QTimer(self)
        self._pos_timer.setInterval(60)
        self._pos_timer.timeout.connect(self._tick_pos)
        PLAYER.stateChanged.connect(self._on_play_state)

        self._style(False)

    def _style(self, on: bool):
        # 底色/描边交给 QSS 的 #card[adopted] 规则，胶囊交给 #adoptPill，切主题自动跟着变
        self.setProperty("adopted", "true" if on else "false")
        repolish(self)
        self.lb_seed.setObjectName("tinyAcc" if on else "tiny")
        repolish(self.lb_seed)
        self.pill.setVisible(bool(on))
        self._adopted = bool(on)

    def restyle(self):
        self._style(self._adopted)

    def set_adopted(self, on: bool):
        self._style(on)

    # ---- 交互：点卡片即采用；点圆钮只播/停；点波形只定位
    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.adoptRequested.emit(self.item)
        super().mousePressEvent(e)

    def _mine(self) -> bool:
        return str(PLAYER.path or "") == str(self.item.get("path") or "")

    def _play(self):
        path = self.item.get("path")
        if not path:
            return
        PLAYER.toggle(path)
        self._on_play_state(bool(PLAYER.playing))

    def _seek(self, sec: float):
        path = self.item.get("path")
        if not path:
            return
        if not self._mine():
            PLAYER.play(path)
        PLAYER.seek(sec)
        self.wave.set_position(sec)
        self._on_play_state(bool(PLAYER.playing))

    def _on_play_state(self, playing: bool):
        on = bool(playing) and self._mine()
        self.btn_play.set_playing(on)
        if on:
            self._pos_timer.start()
            self._tick_pos()
        else:
            self._pos_timer.stop()

    def _tick_pos(self):
        if not self._mine():
            self._pos_timer.stop()
            return
        self.wave.set_position(PLAYER.position())


class CandidatesPanel(Card):
    """一次生成的 N 张候选并排显示；空的时候整块隐藏。"""

    adoptRequested = Signal(dict)
    rerollRequested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent, margins=(16, 12, 16, 14), spacing=10)
        self.cards: list[CandidateCard] = []
        self._items: list[dict] = []

        head = QHBoxLayout()
        head.setSpacing(8)
        self.lb_title = label(t("本次候选"), "strong")
        head.addWidget(self.lb_title)
        self.lb_meta = label("", "tiny")
        head.addWidget(self.lb_meta)
        head.addStretch(1)
        self.btn_reroll = QPushButton(t("🎲 换一批"))
        self.btn_reroll.setObjectName("ghostSm")
        self.btn_reroll.setFixedHeight(28)
        self.btn_reroll.setCursor(Qt.PointingHandCursor)
        self.btn_reroll.setToolTip(t("种子往后跳，重新抽一批"))
        self.btn_reroll.clicked.connect(self.rerollRequested.emit)
        head.addWidget(self.btn_reroll)
        self.box.addLayout(head)

        self.grid = QGridLayout()
        self.grid.setSpacing(10)
        self.box.addLayout(self.grid)

        self.lb_empty = label(t("点「生成语音」后在这里挑音色，点一下候选就进作品库"), "tiny")
        self.box.addWidget(self.lb_empty)
        self.hide()

    def show_items(self, items: list[dict]):
        self.clear()
        self._items = list(items or [])
        seed0 = self._items[0]["seed"] if self._items else 0
        gen = sum(float(i.get("gen_sec", 0) or 0) for i in self._items)
        self.lb_title.setText(t("本次候选 {a} 张", a=len(self._items)))
        self.lb_meta.setText(t("种子从 {a} 起 · 总用时 {b}s · 点一下候选即选用",
                               a=seed0, b=f"{gen:.1f}"))
        for i, it in enumerate(self._items, 1):
            card = CandidateCard(i, it)
            card.adoptRequested.connect(self.adoptRequested.emit)
            self.cards.append(card)
            self.grid.addWidget(card, (i - 1) // 4, (i - 1) % 4)   # 一行最多 4 张，8 张就两行
        self.lb_empty.hide()
        self.show()

    def mark_adopted(self, seed: int):
        for c in self.cards:
            c.set_adopted(int(c.item.get("seed", 0)) == int(seed))

    def clear(self):
        for c in self.cards:
            self.grid.removeWidget(c)
            c.setParent(None)
            c.deleteLater()
        self.cards = []
        self._items = []


# ---------------------------------------------------------------- 固化对话框
class SolidifyDialog(QDialog):
    """把「这一次」变成「永远这一个」。"""

    def __init__(self, seed: int, source: str, default_name: str,
                 default_text: str = "", parent=None):
        super().__init__(parent)
        self.setWindowTitle(t("固化为克隆预设"))
        self.setMinimumWidth(440)
        self.setStyleSheet(f"QDialog{{background:{C['bg']};}}")

        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 16)
        v.setSpacing(10)
        v.addWidget(label(t("固化为克隆预设"), "strong"))
        tip = label(t("固化后走 Base（语音克隆）模型：音色变成固定特征，换多少文本都是同一个人。"),
                    "hint")
        tip.setWordWrap(True)
        v.addWidget(tip)

        v.addWidget(label(t("音色名称"), "label"))
        self.ed_name = QLineEdit(default_name)
        self.ed_name.setObjectName("entry")
        v.addWidget(self.ed_name)

        v.addWidget(label(t("一句话说明（写进卡片副标题）"), "label"))
        self.ed_desc = QLineEdit("")
        self.ed_desc.setObjectName("entry")
        self.ed_desc.setPlaceholderText(t("例如：温柔微沙，适合深夜电台"))
        v.addWidget(self.ed_desc)

        v.addWidget(label(t("语言"), "label"))
        self.cmb_lang = Combo()
        for disp, val in (("自动识别", "Auto"), ("中文", "Chinese"), ("英语", "English"),
                          ("日语", "Japanese"), ("韩语", "Korean")):
            self.cmb_lang.addItem(t(disp), val)
        v.addWidget(self.cmb_lang)

        v.addWidget(label(t("质量档"), "label"))
        self.seg_q = Segmented([t("x-vector 快"), t("ICL 高质量")])
        self.seg_q.select(1, emit=False)
        v.addWidget(self.seg_q)

        row = QHBoxLayout()
        row.addWidget(label(t("来源 {a} · 种子 {b}", a=source, b=seed), "tiny"))
        row.addStretch(1)
        b_ok = QPushButton(t("固化"))
        b_ok.setObjectName("primary")
        b_ok.setFixedHeight(34)
        b_ok.clicked.connect(self.accept)
        b_cancel = QPushButton(t("取消"))
        b_cancel.setObjectName("ghost")
        b_cancel.setFixedHeight(34)
        b_cancel.clicked.connect(self.reject)
        row.addWidget(b_cancel)
        row.addWidget(b_ok)
        v.addLayout(row)

        self.spoken_text = default_text

    def result_values(self) -> dict:
        return {
            "name": self.ed_name.text().strip(),
            "desc": self.ed_desc.text().strip(),
            "lang": self.cmb_lang.currentData(),
            "quality": "icl" if self.seg_q.current() == 1 else "xvector",
        }
