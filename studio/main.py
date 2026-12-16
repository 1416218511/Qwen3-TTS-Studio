# -*- coding: utf-8 -*-
"""Qwen3-TTS Studio 桌面版入口（v2.2：七页导航 + 模型页信息卡 + 顶部主题切换）。"""
from __future__ import annotations

import os
import sys
import time
import ctypes
from pathlib import Path

# 离线补丁必须最早设置
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("MODELSCOPE_OFFLINE", "1")

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PySide6.QtCore import Qt, QTimer, QSize
from PySide6.QtGui import QAction, QFont, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (QApplication, QButtonGroup, QFrame, QHBoxLayout, QLabel,
                               QMainWindow, QProgressBar, QPushButton, QStackedWidget,
                               QVBoxLayout, QWidget)

from studio.engine import (Config, Engine, MODELS_ROOT, ROOT, gpu_info_cached, log,
                           model_path, model_ready, model_size_text, scan_models)
from studio.i18n import LANGS, font_family, get_lang, set_lang, t
from studio.monitor import GpuMonitor, latest as latest_gpu
from studio.pages import (AboutPage, CustomVoicePage, HistoryPage, ModelsPage, SettingsPage,
                          VoiceClonePage, VoiceDesignPage)
from studio.theme import C, apply_theme, build_qss, is_light, set_mode
from studio.widgets import (PLAYER, RECORDER, LogoLabel, Toast, app_logo, glyph_icon,
                            icon_button, label)

APP_NAME = "Qwen3-TTS Studio"
APP_VERSION = "v2.2"

NAV_ITEMS = [
    ("nav.design", "声音设计", "sparkle"),
    ("nav.clone", "语音克隆", "mic"),
    ("nav.preset", "精品音色", "wave"),
    ("nav.models", "模型", "cube"),
    ("nav.history", "作品库", "folder"),
    ("nav.settings", "设置", "gear"),
    ("nav.about", "关于软件", "info"),
]

NAV_ICON = 18

# 顶部右上角与主题按钮同排显示的当前模型标识
PAGE_MODEL_BADGES = {
    0: "模型 1.7B · VoiceDesign",
    1: "模型 1.7B · Base",
    2: "模型 1.7B · CustomVoice",
}


def _title_bar(win: QWidget, dark: bool = True):
    """Windows 10/11 标题栏深浅（配合界面主题）。"""
    if os.name != "nt":
        return
    try:
        hwnd = int(win.winId())
        val = ctypes.c_int(1 if dark else 0)
        for attr in (20, 19):
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(val), ctypes.sizeof(val))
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

        self.setWindowTitle("Qwen3-TTS Studio · 桌面版")
        ico = ROOT / "studio" / "assets" / "app.ico"
        self.setWindowIcon(QIcon(str(ico)) if ico.exists() else QIcon(app_logo(64)))
        self.setMinimumSize(1080, 700)
        w, h = (config.get("window") or [1240, 830])[:2]
        self.resize(int(w), int(h))

        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        outer.addWidget(self._build_sidebar())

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
                                     "切换深色/浅色主题")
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

        # 快捷键
        QShortcut(QKeySequence("Ctrl+Return"), self, self._generate_current)
        QShortcut(QKeySequence("Ctrl+Enter"), self, self._generate_current)
        QShortcut(QKeySequence("Escape"), self, PLAYER.stop)

        # GPU 面板定时刷新（查询放在后台线程，界面线程不再起 nvidia-smi 进程）
        self._gpu_mon = GpuMonitor(interval=6.0, parent=self)
        self._gpu_mon.updated.connect(self.refresh_gpu)
        self._gpu_mon.start()

        self.go_page(0)
        self.settings_page.sync_theme("light" if is_light() else "dark")
        self.refresh_gpu()
        self.refresh_models()
        self.set_status(t("status.ready", "准备就绪，输入文本后点「开始生成」"))

    # ------------------------------------------------------------ 页面装配
    def _create_pages(self):
        self.pages = [
            VoiceDesignPage(self.engine, self.config),
            VoiceClonePage(self.engine, self.config),
            CustomVoicePage(self.engine, self.config),
            ModelsPage(self.config, self.engine),
            HistoryPage(self.config),
            SettingsPage(self.config, self.engine),
            AboutPage(self.config, self.engine, APP_VERSION),
        ]
        for p in self.pages:
            self.stack.addWidget(p)
        self.models_page: ModelsPage = self.pages[3]
        self.history_page: HistoryPage = self.pages[4]
        self.settings_page: SettingsPage = self.pages[5]
        self.about_page: AboutPage = self.pages[6]

    def _wire_pages(self):
        for p in self.pages[:3]:
            p.set_toast(self.toast)
            p.statusRequested.connect(self.set_status)
            p.resultReady.connect(self._on_result)
            p.busyChanged.connect(self._on_busy)
            p.settingsRequested.connect(lambda: self.go_page(5))
        for idx in range(3, len(self.pages)):
            page = self.pages[idx]
            page.statusRequested.connect(self.set_status)
            page.toast = self.toast
        setts: SettingsPage = self.settings_page
        setts.themeRequested.connect(self.set_theme)
        setts.aboutRequested.connect(lambda: self.go_page(6))
        setts.uiLangRequested.connect(self.set_ui_lang)
        self.about_page.modelsRequested.connect(lambda: self.go_page(3))
        self.models_page.modelsChanged.connect(self.refresh_models)

    def set_ui_lang(self, code: str):
        """切换界面语言：重建页面（不重启进程，也不影响已生成的文件）。"""
        if self.busy_count:
            self.toast.show_text(t("set.busyLang", "正在生成，等这次结束再切换语言"))
            return
        if code == get_lang():
            return
        set_lang(code)
        self.config.set("ui_lang", code)
        self.config.save()
        app = QApplication.instance()
        if app is not None:
            app.setFont(QFont(font_family(), 10))
            app.setStyleSheet(build_qss())
        self._reload_chrome_text()
        self._rebuild_pages(keep=5)
        self.set_status(t("set.langDone", "界面语言已切换"))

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
        self.lb_gpu = label("检测显卡中…", "gpuName")
        gl.addWidget(self.lb_gpu)
        self.bar_vram = QProgressBar()
        self.bar_vram.setRange(0, 100)
        self.bar_vram.setTextVisible(False)
        gl.addWidget(self.bar_vram)
        self.lb_vram = label("显存 —", "tiny")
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
        box.setToolTip(f"模型根目录：{MODELS_ROOT}\n点这里打开「模型」页查看详情")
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
        box.mousePressEvent = lambda ev: self.go_page(3)
        return box

    def refresh_models(self):
        modes = ("声音设计", "语音克隆", "精品音色")
        ready_count = sum(1 for mode in modes if model_ready(mode))
        total = len(modes)
        if ready_count == total:
            self.lb_model_count.setText(t("side.ready", "{a}/{b} 就绪  ▸", a=ready_count, b=total))
            self.lb_model_count.setStyleSheet(f"color: {C['sub2']}; font-size: 11.5px;")
            self.lb_model_count.setToolTip("三个模型都可用，点开查看详情")
        else:
            self.lb_model_count.setText(
                t("side.missing", "{a}/{b} 已就绪 · {c} 个缺失  ▸",
                  a=ready_count, b=total, c=total - ready_count))
            self.lb_model_count.setStyleSheet(f"color: {C['danger']}; font-size: 11.5px;")
            self.lb_model_count.setToolTip("有模型文件缺失，点开查看详情")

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

        self.lb_status = label("准备就绪", "statusText")
        h.addWidget(self.lb_status)
        h.addStretch(1)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setFixedWidth(120)
        self.progress.setFixedHeight(5)
        self.progress.setTextVisible(False)
        self.progress.hide()
        h.addWidget(self.progress)

        self.lb_engine = label("引擎：空闲", "tiny")
        h.addWidget(self.lb_engine)
        return bar

    # ------------------------------------------------------------ 主题
    def toggle_theme(self):
        self.set_theme("dark" if is_light() else "light")

    def _sync_theme_button(self):
        kind = "sun" if is_light() else "moon"
        self.btn_theme.setIcon(glyph_icon(kind, C["sub"], 17))
        self.btn_theme.setToolTip("切换到深色模式" if is_light() else "切换到浅色模式")

    def set_theme(self, mode: str, persist: bool = True):
        set_mode(mode)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_qss())
        self._restyle_chrome()
        self._sync_theme_button()
        _title_bar(self, dark=(mode != "light"))
        self.settings_page.sync_theme(mode)
        if persist:
            self.config.set("theme", mode)
            self.config.save()
        self.set_status("已切换到明亮主题" if mode == "light" else "已切换到深色主题")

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
    def go_page(self, idx: int):
        self.stack.setCurrentIndex(idx)
        self.nav_buttons[idx].setChecked(True)
        self._sync_nav_icons()
        self._sync_top_model(idx)
        if idx == 3:
            self.models_page.refresh()
        elif idx == 4:
            self.history_page.refresh()
        elif idx == 6:
            self.about_page.refresh_info()

    def _sync_top_model(self, idx: int):
        """模型页、作品库等非合成页不显示模型标识。"""
        text = PAGE_MODEL_BADGES.get(idx, "")
        self.lb_top_model.setVisible(bool(text))
        self.lb_top_model.setText(text)

    def _generate_current(self):
        cur = self.stack.currentWidget()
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
        self.btn_free.setToolTip("生成中不可释放，结束后再点" if self.busy_count else "")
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
            self.lb_vram.setStyleSheet(f"color: {C['warn']};")
            self.lb_vram.setToolTip("当前空闲显存不足 3.4 GB，加载模型会失败。\n请关闭占用显存的程序（例如仍在运行的旧 WebUI）。")
        else:
            self.lb_vram.setStyleSheet("")
            self.lb_vram.setToolTip("")
        self.lb_engine.setText(self._engine_text())

    def _free_vram(self):
        if self.engine.generating or self.busy_count:
            # 生成途中把模型对象删掉，torch 会在 C++ 层踩到已释放的内存（0xc0000005）
            self.toast.show_text("正在生成，等这次结束再释放显存")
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
        self.toast.show_text("显存已释放" if not self.engine.loaded_mode() else "无模型加载")

    def closeEvent(self, e):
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
    win.show()
    _title_bar(win, dark=(mode != "light"))
    if page:
        win.go_page(page)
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








