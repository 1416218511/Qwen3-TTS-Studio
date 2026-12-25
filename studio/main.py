# -*- coding: utf-8 -*-
"""Qwen3-TTS Studio 桌面版入口（v2.2：七页导航 + 模型页信息卡 + 顶部主题切换）。"""
from __future__ import annotations

import os
import sys
import time
import ctypes
from pathlib import Path
from typing import Optional

# 离线补丁必须最早设置
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("MODELSCOPE_OFFLINE", "1")

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt, QTimer, QSize
from PySide6.QtGui import QAction, QFont, QIcon, QKeySequence, QPalette, QShortcut
from PySide6.QtWidgets import (QAbstractScrollArea, QApplication, QButtonGroup, QFrame,
                               QHBoxLayout, QLabel, QMainWindow, QProgressBar, QPushButton,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from studio.engine import (Config, Engine, MODELS_ROOT, ROOT, gpu_info_cached, log,
                           model_path, model_ready, model_size_text, scan_models)
from studio.i18n import LANGS, font_family, get_lang, set_lang, t
from studio.monitor import GpuMonitor, latest as latest_gpu
from studio.pages import (AboutPage, CustomVoicePage, HistoryPage, ModelsPage,
                          SettingsPage, VoiceClonePage, VoiceDesignPage)
from studio.queue_ui import QueuePage
from studio.theme import (C, apply_theme, build_palette, build_qss, is_light, repolish,
                          restyle_all, set_mode, tighten_card_titles)
from studio.widgets import (PLAYER, RECORDER, LogoLabel, Toast, app_logo, glyph_icon,
                            icon_button, label)
from .i18n import t

APP_NAME = "Qwen3-TTS Studio"
APP_VERSION = "v2.3"

NAV_ITEMS = [
    ("nav.design", "声音设计", "sparkle"),
    ("nav.clone", "语音克隆", "mic"),
    ("nav.preset", "精品音色", "wave"),
    ("nav.queue", "批量输出", "queue"),
    ("nav.history", "作品库", "folder"),
    ("nav.models", "模型", "cube"),
    ("nav.settings", "设置", "gear"),
    ("nav.about", "关于软件", "info"),
]

NAV_ICON = 18

# 顶部右上角与主题按钮同排显示的当前模型标识
PAGE_MODEL_BADGES = {
    0: "模型 1.7B · VoiceDesign",
    1: "模型 1.7B · Base",
    2: "模型 1.7B · CustomVoice",
    3: "批量 · 串行跑",
}


DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36


def _colorref(hex_color: str) -> int:
    """#RRGGBB → Windows COLORREF(0x00BBGGRR)。"""
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (b << 16) | (g << 8) | r


def _dwm_set(hwnd: int, attr: int, value: int) -> None:
    val = ctypes.c_uint(int(value) & 0xFFFFFFFF)
    ctypes.windll.dwmapi.DwmSetWindowAttribute(
        hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))


def _title_bar(win: QWidget, dark: bool = True):
    """把系统标题栏刷成界面底色，跟深/浅主题做到无缝。"""
    if os.name != "nt":
        return
    try:
        hwnd = int(win.winId())
        # 1) 先要沉浸式深色：标题栏文字/按钮图标跟着变白或变黑
        val = ctypes.c_int(1 if dark else 0)
        for attr in (DWMWA_USE_IMMERSIVE_DARK_MODE, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(
                hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
        # 2) Win11 再直接指定标题栏/边框/标题文字颜色 = 界面底色，消掉那条色带；
        #    浅色主题回落到系统默认，免得自己刷的白比侧栏白差一档
        try:
            if dark:
                _dwm_set(hwnd, DWMWA_CAPTION_COLOR, _colorref(C["bg"]))
                _dwm_set(hwnd, DWMWA_BORDER_COLOR, _colorref(C["bg"]))
                _dwm_set(hwnd, DWMWA_TEXT_COLOR, _colorref(C["text"]))
            else:
                for attr in (DWMWA_CAPTION_COLOR, DWMWA_BORDER_COLOR, DWMWA_TEXT_COLOR):
                    _dwm_set(hwnd, attr, 0xFFFFFFFF)   # DWMWA_COLOR_DEFAULT
        except Exception:
            pass
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Qwen3TTS.Studio.Desktop")
        except Exception:
            pass
    except Exception:
        pass


def _model_size(p: Path) -> str:
    # 体积只算一次（走 engine 的缓存），避免每次切页都把 12 GB 目录遍历一遍
    return model_size_text(p)


class MainWindow(QMainWindow):
    def __init__(self, engine: Engine, config: Config):
        super().__init__()
        self.engine = engine
        self.config = config
        self.busy_count = 0

        self.setWindowTitle(t("Qwen3-TTS Studio · 桌面版"))
        ico = ROOT / "studio" / "assets" / "app.ico"
        self.setWindowIcon(QIcon(str(ico)) if ico.exists() else QIcon(app_logo(64)))
        self.setMinimumSize(1080, 700)
        w, h = (config.get("window") or [1240, 830])[:2]
        # 不超出可用桌面：否则开窗就比屏幕高/宽，底部与右侧直接被裁
        avail = self.screen().availableGeometry() if self.screen() else None
        if avail is not None:
            w = min(int(w), avail.width() - 40)
            h = min(int(h), avail.height() - 70)
        self.resize(int(w), int(h))
        # 上次关软件时的位置也记着（挪到副屏/拖到左上角，下次还在原地）
        pos = config.get("window_pos") or None
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            try:
                x, y = int(pos[0]), int(pos[1])
                if avail is not None:
                    # 换了显示器/分辨率后别把窗口丢到屏幕外
                    x = max(avail.left() - 40, min(x, avail.right() - 240))
                    y = max(avail.top() - 10, min(y, avail.bottom() - 160))
                self.move(x, y)
            except (TypeError, ValueError):
                pass
        # 让窗口在「还没画第一帧」时用主题底色填充，而不是系统默认的白：
        # 切换语言/启动时那块一闪而过的白板，就是这层擦除色。
        self.setAutoFillBackground(True)
        self.setBackgroundRole(QPalette.Window)

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.side_bar = self._build_sidebar()
        outer.addWidget(self.side_bar)

        main = QWidget()
        main.setObjectName("mainArea")
        ml = QVBoxLayout(main)
        ml.setContentsMargins(0, 0, 0, 0)
        ml.setSpacing(0)

        self.stack = QStackedWidget()
        self.pages = []

        # 顶部工具条：主题切换固定在右上角
        top = QWidget()
        top.setObjectName("topBar")
        top.setFixedHeight(42)
        top.setStyleSheet("background: transparent;")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(26, 4, 26, 0)
        tl.setSpacing(8)
        tl.addStretch(1)
        self.lb_top_model = label("", "pillAccent")
        tl.addWidget(self.lb_top_model)
        self.btn_theme = icon_button("sun" if is_light() else "moon", C["sub"], 17,
                                     t("切换深色/浅色主题"))
        self.btn_theme.clicked.connect(self.toggle_theme)
        tl.addWidget(self.btn_theme)
        ml.addWidget(top)

        ml.addWidget(self.stack, 1)
        self._build_statusbar_holder = self._build_statusbar()
        ml.addWidget(self._build_statusbar_holder)
        outer.addWidget(main, 1)

        self.toast = Toast(main)
        self._create_pages()
        self._wire_pages()
        # 卡片小标题带底纹时，标题要贴住文字宽度（否则被布局拉成整行色条）
        tighten_card_titles(self)

        # 快捷键
        QShortcut(QKeySequence("Ctrl+Return"), self, self._generate_current)
        QShortcut(QKeySequence("Ctrl+Enter"), self, self._generate_current)
        QShortcut(QKeySequence("Escape"), self, PLAYER.stop)

        # GPU 面板定时刷新（查询放在后台线程，界面线程不再起 nvidia-smi 进程）
        self._gpu_mon = GpuMonitor(interval=6.0, parent=self)
        self._gpu_mon.updated.connect(self.refresh_gpu)
        self._gpu_mon.start()

        # 回到上次待的页面（命令行 --page 会在后面覆盖）
        try:
            last = int(self.config.get("last_page") or 0)
        except (TypeError, ValueError):
            last = 0
        self.go_page(max(0, min(last, len(self.pages) - 1)))
        self.settings_page.sync_theme("light" if is_light() else "dark")
        self.refresh_gpu()
        self.refresh_models()
        self.set_status(t("status.ready", "准备就绪，输入文本后点「开始生成」"))
        # 页面是横向不可滚的滚动区，窗口窄于内容最小宽度时右侧会被硬裁，
        # 所以按实测内容宽度把窗口最小宽度抬上去（同时给右侧留安全边距）。
        self._fit_min_width()

    # ------------------------------------------------------- 安全边距 / 自适应
    @staticmethod
    def _page_content(page) -> Optional[QWidget]:
        """页面真正的内容容器：滚动区里的那层 widget，没有滚动区就退回页面本身。"""
        sa = page.findChild(QAbstractScrollArea) if page is not None else None
        if sa is not None and callable(getattr(sa, "widget", None)):
            inner = sa.widget()
            if inner is not None:
                return inner
        return page

    def _fit_min_width(self):
        """按实测内容宽度定窗口最小宽度，保证任何页面都不会被右裁。

        - 中文界面正常只需 ~1240；英文文案更长（设置页一行标签更宽），
          这里给一个上限，超过就不再抬窗口，而是让页面能横向滚动兜底。
        """
        need = 0
        detail = []
        for page in self.pages:
            holder = self._page_content(page)
            if holder is None:
                continue
            holder.ensurePolished()
            # 极窄时仍要能滚到：页面滚动区允许按需出横向滚动条（正常宽度不会出现）
            for sa in page.findChildren(QAbstractScrollArea):
                if sa.horizontalScrollBarPolicy() == Qt.ScrollBarAlwaysOff:
                    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            mw = holder.minimumSizeHint().width()
            detail.append(f"{page.__class__.__name__}={mw}")
            need = max(need, mw)
        if need <= 0:
            return
        side = self.side_bar.width() if hasattr(self, "side_bar") else 244
        # +12：给页面竖向滚动条和边框留位置，否则最小宽度下内容会被压掉几像素
        need += side + 12
        need = min(need, 1560)
        avail = self.screen().availableGeometry() if self.screen() else None
        if avail is not None and avail.width() > 1200:
            need = min(need, avail.width() - 20)
        self.setMinimumWidth(max(1080, need))
        log(f"最小宽度按内容定为 {self.minimumWidth()} (侧栏{side}, 各页最小宽: {', '.join(detail)})")
        if self.width() < self.minimumWidth():
            self.resize(self.minimumWidth(), self.height())

    # ------------------------------------------------------------ 页面装配
    def _create_pages(self):
        self.pages = [
            VoiceDesignPage(self.engine, self.config),
            VoiceClonePage(self.engine, self.config),
            CustomVoicePage(self.engine, self.config),
            QueuePage(self.engine, self.config),
            HistoryPage(self.config),
            ModelsPage(self.config, self.engine),
            SettingsPage(self.config, self.engine),
            AboutPage(self.config, self.engine, APP_VERSION),
        ]
        for p in self.pages:
            self.stack.addWidget(p)
        # 侧栏顺序：声音设计 / 语音克隆 / 精品音色 / 批量输出 / 作品库 / 模型 / 设置 / 关于
        # （「音色固化」页已删除：固化结果直接进语音克隆页的「克隆预设」，不必单独一页）
        self.queue_page: QueuePage = self.pages[3]
        self.history_page: HistoryPage = self.pages[4]
        self.models_page: ModelsPage = self.pages[5]
        self.settings_page: SettingsPage = self.pages[6]
        self.about_page: AboutPage = self.pages[7]

    def _wire_pages(self):
        # 生成页：声音设计 / 语音克隆 / 精品音色
        for p in (self.pages[0], self.pages[1], self.pages[2]):
            p.set_toast(self.toast)
            p.statusRequested.connect(self.set_status)
            p.resultReady.connect(self._on_result)
            p.busyChanged.connect(self._on_busy)
            p.settingsRequested.connect(lambda: self.go_page(6))
        for idx in (3, 4, 5, 6, 7):
            page = self.pages[idx]
            page.statusRequested.connect(self.set_status)
            page.toast = self.toast
        # 任务队列：跑队列时也算「忙」，不能释放显存；出成品要刷新作品库
        self.queue_page.busyChanged.connect(self._on_busy)
        self.queue_page.resultsChanged.connect(lambda: self._on_result(""))
        setts: SettingsPage = self.settings_page
        setts.themeRequested.connect(self.set_theme)
        setts.aboutRequested.connect(lambda: self.go_page(7))
        setts.uiLangRequested.connect(self.set_ui_lang)
        setts.pagesParamsRequested.connect(self._sync_page_params)
        self.about_page.modelsRequested.connect(lambda: self.go_page(5))
        self.models_page.modelsChanged.connect(self.refresh_models)

    def _apply_voice(self, vid: str):
        """套用一个克隆预设：切到语音克隆页并把声音挂上去。"""
        self.go_page(1)
        page = self.pages[1]
        if hasattr(page, "apply_voice"):
            page.apply_voice(vid)

    def _sync_page_params(self, nat=None, sub=None):
        """设置页改了自然度 / 音质细节：让三个生成页的参数条重读配置，滑块跟着变。"""
        for page in self.pages[:3]:
            pbar = getattr(page, "pbar", None)
            if pbar is not None:
                pbar.load_from_config()

    def set_ui_lang(self, code: str):
        """切换界面语言：重建页面（不重启进程，也不影响已生成的文件）。

        关键：整段用 setUpdatesEnabled(False) 包住。重建期间 Qt 不重绘，
        重建完一次性重画 —— 否则「重置 QSS + 销毁 9 个页面」的这 1 秒多里，
        窗口只剩一块要重画的白底，看起来就是白窗一闪。
        """
        if self.busy_count:
            self.toast.show_text(t("set.busyLang", "正在生成，等这次结束再切换语言"))
            return
        if code == get_lang():
            return
        keep = self.stack.currentIndex()
        set_lang(code)
        self.config.set("ui_lang", code)
        self.config.save()
        app = QApplication.instance()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        self.setUpdatesEnabled(False)
        try:
            if app is not None:
                # QSS 不再写死字体族，换语言只需换一次 app 字体（0.00s）
                app.setFont(QFont(font_family(), 10))
            self._reload_chrome_text()
            self._rebuild_pages(keep=keep if keep < 9 else 7)
            # 重绘打开之前把布局与样式先跑完，否则开重绘的第一帧只会画出
            # 一层空背景（浅色主题下就是那块白），内容要等下一帧才补上。
            self._settle_layout()
        finally:
            self.setUpdatesEnabled(True)
            self.repaint()
            QApplication.restoreOverrideCursor()
        self.set_status(t("set.langDone", "界面语言已切换"))

    def _settle_layout(self):
        """在「重绘已关闭」的状态下把布局/样式全部结算完。"""
        try:
            cw = self.centralWidget()
            if cw is not None and cw.layout() is not None:
                cw.layout().activate()
            for w in self.pages:
                w.ensurePolished()
                lay = w.layout()
                if lay is not None:
                    lay.activate()
                for child in w.findChildren(QWidget):
                    child.ensurePolished()
            self.stack.updateGeometry()
            QApplication.processEvents()   # 重绘关着，只是把挂起事件跑完
            # 当前页先离屏画一遍，把绘制缓存备好；否则刚打开重绘的第一帧
            # 只能画出空背景（浅色主题下就是一闪的白）。
            cur = self.stack.currentWidget()
            if cur is not None:
                cur.grab()
        except Exception:
            pass

    def _reload_chrome_text(self):
        for i, (key, zh, _kind) in enumerate(NAV_ITEMS):
            self.nav_buttons[i].setText(t(key, zh))
        self.lb_brand_sub.setText(t("brand.sub", "Studio 桌面版"))
        self.lb_model_title.setText(t("side.localModels", "本地模型"))
        self.btn_free.setText(t("side.freeVram", "释放显存"))
        self.set_status(t("status.ready", "准备就绪，输入文本后点「开始生成」"))
        self.refresh_models()
        self.refresh_gpu()
        self.lb_engine.setText(self._engine_text())

    def _rebuild_pages(self, keep: int = 0):
        while self.stack.count():
            w = self.stack.widget(0)
            self.stack.removeWidget(w)
            w.setParent(None)
            w.deleteLater()
        self._create_pages()
        self._wire_pages()
        self.settings_page.sync_theme("light" if is_light() else "dark")
        self.go_page(max(0, min(keep, len(self.pages) - 1)))
        self.refresh_models()
        # 页面重建后重新量最小宽度（不同语言文案长度不同）
        self._fit_min_width()

    # ------------------------------------------------------------ 侧边栏
    def _build_sidebar(self) -> QWidget:
        side = QWidget()
        side.setObjectName("sidebar")
        side.setFixedWidth(244)
        v = QVBoxLayout(side)
        v.setContentsMargins(14, 16, 14, 12)
        v.setSpacing(8)

        brand = QHBoxLayout()
        brand.setSpacing(10)
        logo = LogoLabel(42)
        brand.addWidget(logo)
        bv = QVBoxLayout()
        bv.setSpacing(1)
        bv.addWidget(label("Qwen3-TTS", "brandTitle"))
        self.lb_brand_sub = label(t("brand.sub", "Studio 桌面版"), "brandSub")
        bv.addWidget(self.lb_brand_sub)
        brand.addLayout(bv)
        brand.addStretch(1)
        v.addLayout(brand)

        self.div = QFrame()
        self.div.setObjectName("divider")
        self.div.setFixedHeight(1)
        self.div.setStyleSheet(f"background: {C['line']};")
        v.addWidget(self.div)
        v.addSpacing(3)

        self.nav_group = QButtonGroup(self)
        self.nav_group.setExclusive(True)
        self.nav_buttons = []
        for i, (key, zh, kind) in enumerate(NAV_ITEMS):
            b = QPushButton(t(key, zh))
            b.setObjectName("nav")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setMinimumHeight(40)
            b.setIconSize(QSize(18, 18))
            b.setIcon(glyph_icon(kind, C["sub"], NAV_ICON))
            b.clicked.connect(lambda _=False, idx=i: self.go_page(idx))
            self.nav_group.addButton(b, i)
            self.nav_buttons.append(b)
            v.addWidget(b)

        v.addSpacing(6)
        v.addWidget(self._build_model_panel())

        v.addStretch(1)

        # GPU 卡片
        gpu = QFrame()
        gpu.setObjectName("panel")
        gl = QVBoxLayout(gpu)
        gl.setContentsMargins(11, 9, 11, 9)
        gl.setSpacing(6)
        self.lb_gpu = label(t("检测显卡中…"), "gpuName")
        gl.addWidget(self.lb_gpu)
        self.bar_vram = QProgressBar()
        self.bar_vram.setRange(0, 100)
        self.bar_vram.setTextVisible(False)
        gl.addWidget(self.bar_vram)
        self.lb_vram = label(t("显存 —"), "tiny")
        gl.addWidget(self.lb_vram)
        self.btn_free = QPushButton(t("side.freeVram", "释放显存"))
        self.btn_free.setObjectName("ghost")
        self.btn_free.setCursor(Qt.PointingHandCursor)
        self.btn_free.clicked.connect(self._free_vram)
        gl.addWidget(self.btn_free)
        v.addWidget(gpu)

        return side

    def _build_model_panel(self) -> QWidget:
        box = QFrame()
        box.setObjectName("panel")
        box.setCursor(Qt.PointingHandCursor)
        box.setToolTip(t("模型根目录：{a}\n点这里打开「模型」页查看详情", a=MODELS_ROOT))
        v = QHBoxLayout(box)
        v.setContentsMargins(11, 9, 11, 9)
        v.setSpacing(8)

        ic = QLabel()
        ic.setFixedSize(17, 17)
        ic.setStyleSheet("background: transparent;")
        ic.setPixmap(glyph_icon("cube", C["sub"], 17).pixmap(17, 17))
        v.addWidget(ic)
        self.lb_model_title = label(t("side.localModels", "本地模型"), "gpuName")
        v.addWidget(self.lb_model_title)
        v.addStretch(1)
        self.lb_model_count = label("", "tiny")
        v.addWidget(self.lb_model_count)
        box.mousePressEvent = lambda ev: self.go_page(5)
        return box

    def refresh_models(self):
        modes = ("声音设计", "语音克隆", "精品音色")
        ready_count = sum(1 for mode in modes if model_ready(mode))
        total = len(modes)
        if ready_count == total:
            self.lb_model_count.setText(t("side.ready", "{a}/{b} 就绪  ▸", a=ready_count, b=total))
            self.lb_model_count.setObjectName("tiny")
            repolish(self.lb_model_count)
            self.lb_model_count.setToolTip(t("三个模型都可用，点开查看详情"))
        else:
            self.lb_model_count.setText(
                t("side.missing", "{a}/{b} 已就绪 · {c} 个缺失  ▸",
                  a=ready_count, b=total, c=total - ready_count))
            self.lb_model_count.setObjectName("tinyAlert")
            repolish(self.lb_model_count)
            self.lb_model_count.setToolTip(t("有模型文件缺失，点开查看详情"))

    def _open_models(self):
        d = MODELS_ROOT
        if d.exists():
            os.startfile(str(d))
        else:
            self.set_status(f"模型目录不存在：{d}")

    # ------------------------------------------------------------ 状态栏
    def _build_statusbar(self) -> QWidget:
        bar = QFrame()
        self.statusbar = bar
        bar.setFixedHeight(42)
        bar.setStyleSheet(f"background: {C['sidebar']}; border-top: 1px solid {C['line']};")
        h = QHBoxLayout(bar)
        h.setContentsMargins(22, 0, 22, 0)
        h.setSpacing(10)

        self.dot = QFrame()
        self.dot.setFixedSize(8, 8)
        self.dot.setStyleSheet(f"background: {C['accent']}; border-radius: 4px;")
        h.addWidget(self.dot)

        self.lb_status = label(t("准备就绪"), "statusText")
        h.addWidget(self.lb_status)
        h.addStretch(1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedWidth(120)
        self.progress.setFixedHeight(5)
        self.progress.setTextVisible(False)
        self.progress.hide()
        h.addWidget(self.progress)

        self.lb_engine = label(t("引擎：空闲"), "tiny")
        h.addWidget(self.lb_engine)
        return bar

    # ------------------------------------------------------------ 主题
    def toggle_theme(self):
        self.set_theme("dark" if is_light() else "light")

    def _sync_theme_button(self):
        kind = "sun" if is_light() else "moon"
        self.btn_theme.setIcon(glyph_icon(kind, C["sub"], 17))
        self.btn_theme.setToolTip(t("切换到深色模式") if is_light() else t("切换到浅色模式"))

    def set_theme(self, mode: str, persist: bool = True):
        set_mode(mode)
        app = QApplication.instance()
        if app is not None:
            # 调色板必须跟着换：弹窗、文件选择框、右键菜单、下拉弹层这些
            # 没有 QSS 规则的原生部件，底色全部取自 QPalette.Window，
            # 只换样式表会让它们在浅色主题下仍然是深色底。
            app.setPalette(build_palette())
            app.setStyleSheet(build_qss())
        self._restyle_chrome()
        restyle_all()
        self._sync_theme_button()
        _title_bar(self, dark=(mode != "light"))
        self.settings_page.sync_theme(mode)
        if persist:
            self.config.set("theme", mode)
            self.config.save()
        self.set_status(t("已切换到明亮主题") if mode == "light" else t("已切换到深色主题"))

    def _restyle_chrome(self):
        self.div.setStyleSheet(f"background: {C['line']};")
        self.statusbar.setStyleSheet(f"background: {C['sidebar']}; border-top: 1px solid {C['line']};")
        self._sync_nav_icons()
        self._on_busy_style()
        self.refresh_models()

    def _sync_nav_icons(self):
        for i, b in enumerate(self.nav_buttons):
            color = C["accent"] if b.isChecked() else C["sub"]
            b.setIcon(glyph_icon(NAV_ITEMS[i][2], color, NAV_ICON))

    # ------------------------------------------------------------ 行为
    def showEvent(self, e):
        super().showEvent(e)
        if not getattr(self, "_minw_done", False):
            self._minw_done = True
            # 首次显示后再量一次：控件 polish 完才有真实的 minimumSizeHint
            QTimer.singleShot(0, self._fit_min_width)

    def go_page(self, idx: int):
        self.stack.setCurrentIndex(idx)
        self.nav_buttons[idx].setChecked(True)
        self._sync_nav_icons()
        self._sync_top_model(idx)
        if idx == 3:
            self.queue_page.rebuild()
        elif idx == 4:
            self.history_page.refresh()
        elif idx == 5:
            self.models_page.refresh()
        elif idx == 7:
            self.about_page.refresh_info()

    def _sync_top_model(self, idx: int):
        """模型页、作品库等非合成页不显示模型标识。"""
        text = t(PAGE_MODEL_BADGES.get(idx, ""))
        self.lb_top_model.setVisible(bool(text))
        self.lb_top_model.setText(text)

    def _generate_current(self):
        cur = self.stack.currentWidget()
        if cur is self.queue_page:
            # 队列页按 Ctrl+Enter = 开始/继续任务，和生成页的「开始生成」保持同一手感
            self.queue_page.start_queue()
            return
        if hasattr(cur, "generate") and cur.btn_gen.isEnabled():
            cur.generate()

    def set_status(self, text: str):
        self.lb_status.setText(text)
        self.lb_engine.setText(self._engine_text())

    def _engine_text(self) -> str:
        mode = self.engine.loaded_mode()
        if not mode:
            return t("status.engine.idle", "引擎：空闲（显存已释放）")
        return t("status.engine.loaded", "引擎：{a} 已加载 · {b}", a=mode, b=self.engine.dtype_name)

    def _on_busy_style(self):
        color = C["warn"] if self.busy_count else C["accent"]
        self.dot.setStyleSheet(f"background: {color}; border-radius: 4px;")

    def _on_busy(self, busy: bool):
        self.busy_count = max(0, self.busy_count + (1 if busy else -1))
        self.progress.setVisible(self.busy_count > 0)
        # 生成途中不允许释放显存：模型还在被推理线程使用
        self.btn_free.setEnabled(self.busy_count == 0)
        self.btn_free.setToolTip(t("生成中不可释放，结束后再点") if self.busy_count else "")
        self._on_busy_style()

    def _on_result(self, path: str):
        self.lb_engine.setText(self._engine_text())
        self.refresh_models()
        # 作品库刷新现在很快（时长走缓存 + 后台探测），生成完直接同步过去
        try:
            self.history_page.refresh()
        except Exception:
            pass

    def refresh_gpu(self, g=None):
        if g is None:
            g = latest_gpu() or gpu_info_cached()
        if not g["available"]:
            self.lb_gpu.setText(t("side.gpu.none", "未检测到 NVIDIA 显卡"))
            return
        name = g["name"].replace("NVIDIA GeForce ", "").replace("NVIDIA ", "")
        self.lb_gpu.setText(name)
        total = g["total"] / 1024.0
        used = g["used"] / 1024.0
        pct = int(min(100, (g["used"] / g["total"] * 100) if g["total"] else 0))
        self.bar_vram.setValue(pct)
        self.lb_vram.setText(t("side.vram", "显存 {a} / {b} GB", a=f"{used:.1f}", b=f"{total:.1f}"))
        free = total - used
        if free < 3.4 and not self.engine.loaded_mode():
            self.lb_vram.setProperty("warn", "true")
            self.lb_vram.setToolTip(t("当前空闲显存不足 3.4 GB，加载模型会失败。\n请关闭占用显存的程序（例如仍在运行的旧 WebUI）。"))
        else:
            self.lb_vram.setProperty("warn", "false")
            self.lb_vram.setToolTip("")
        repolish(self.lb_vram)
        self.lb_engine.setText(self._engine_text())

    def _free_vram(self):
        if self.engine.generating or self.busy_count:
            # 生成途中把模型对象删掉，torch 会在 C++ 层踩到已释放的内存（0xc0000005）
            self.toast.show_text(t("正在生成，等这次结束再释放显存"))
            self.set_status("正在生成，结束后才能释放显存")
            return
        if self.engine.loaded_mode():
            if self.engine.unload(note=self.set_status):
                self.set_status("显存已释放，下次生成会自动重新加载模型")
        else:
            self.set_status("当前没有已加载的模型")
        if hasattr(self, "_gpu_mon"):
            self._gpu_mon.kick()
        self.refresh_models()
        self.toast.show_text(t("显存已释放") if not self.engine.loaded_mode() else t("无模型加载"))

    def closeEvent(self, e):
        # 队列还挂着：先请求中断，再给 worker 一点时间收尾（不硬杀，避免半个文件）
        try:
            qp = getattr(self, "queue_page", None)
            if qp is not None and qp.mgr.running:
                if self.engine.generating:
                    self.engine.cancel()
                w = qp.mgr.worker
                if w is not None:
                    w.wait(15000)
        except Exception:
            pass
        try:
            for p in getattr(self, "pages", []):
                if hasattr(p, "ref"):
                    p.ref.shutdown()
        except Exception:
            pass
        try:
            PLAYER.shutdown()
        except Exception:
            pass
        try:
            if hasattr(self, "models_page"):
                self.models_page.shutdown()
        except Exception:
            pass
        try:
            if getattr(self, "_gpu_mon", None) is not None:
                self._gpu_mon.stop()
                self._gpu_mon.wait(600)
        except Exception:
            pass
        self.config.set("window", [self.width(), self.height()])
        try:
            self.config.set("window_pos", [self.x(), self.y()])
            self.config.set("last_page", int(self.stack.currentIndex()))
        except Exception:
            pass
        self.config.save()
        if self.engine.loaded_mode() and not self.engine.generating:
            self.engine.unload()
        super().closeEvent(e)


def main(argv=None):
    argv = list(argv or sys.argv)
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName("Qwen3TTS")

    # 截图模式（离屏渲染预览图）：--shot 路径 [--page N] [--demo 音频] [--theme light]
    shot = None
    page = 0
    demo = None
    theme_arg = None
    tab = None
    shot_w = None
    shot_h = None
    for i, a in enumerate(argv):
        if a == "--w" and i + 1 < len(argv):
            try:
                shot_w = int(argv[i + 1])
            except ValueError:
                shot_w = None
        if a == "--h" and i + 1 < len(argv):
            try:
                shot_h = int(argv[i + 1])
            except ValueError:
                shot_h = None
    for i, a in enumerate(argv):
        if a == "--shot" and i + 1 < len(argv):
            shot = argv[i + 1]
        if a == "--page" and i + 1 < len(argv):
            try:
                page = int(argv[i + 1])
            except ValueError:
                page = 0
        if a == "--tab" and i + 1 < len(argv):
            try:
                tab = int(argv[i + 1])
            except ValueError:
                tab = None
        if a == "--demo" and i + 1 < len(argv):
            demo = argv[i + 1]
        if a == "--theme" and i + 1 < len(argv):
            theme_arg = argv[i + 1]

    config = Config()
    mode = theme_arg or str(config.get("theme", "dark"))
    set_mode(mode)
    # 界面语言：--lang 优先，否则跟随配置
    lang_arg = None
    for i, a in enumerate(argv):
        if a == "--lang" and i + 1 < len(argv):
            lang_arg = argv[i + 1]
    set_lang(lang_arg or str(config.get("ui_lang", "zh")))
    app.setFont(QFont(font_family(), 10))
    apply_theme(app)

    engine = Engine(config)
    win = MainWindow(engine, config)
    # 首帧一次性画完整：先样式/布局全结算完，再关自动重绘 show，最后开重绘。
    # 不做这一步的话，窗口先被系统贴一块白底，等 Qt 把几百个控件 polish 完
    # 才画出内容 —— 启动时那个白窗就是这么来的。
    win.ensurePolished()
    win._settle_layout()
    win.setUpdatesEnabled(False)
    win.show()
    QTimer.singleShot(0, lambda: (win.setUpdatesEnabled(True), win.repaint()))
    _title_bar(win, dark=(mode != "light"))
    if page:
        win.go_page(page)
    if shot_w or shot_h:
        win.resize(int(shot_w or win.width()), int(shot_h or win.height()))
    if tab is not None:
        win.settings_page.tabs.select(tab, emit=True)
    if demo and Path(demo).exists():
        win.pages[0].audio.set_result(demo, "00:02 · 用时 16.5s · RTF 7.9")

    if shot:
        def grab():
            try:
                win.grab().save(shot)
                log(f"预览图已保存：{shot}")
            except Exception as e:
                log(f"截图失败：{e}")
            QTimer.singleShot(120, app.quit)
        QTimer.singleShot(1200, grab)
    elif "--smoke" in argv:
        QTimer.singleShot(4000, app.quit)

    return app.exec()


if __name__ == "__main__":
    main()










