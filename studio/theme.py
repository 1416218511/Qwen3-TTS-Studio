# -*- coding: utf-8 -*-
"""Qwen3-TTS Studio 视觉主题：深色 / 明亮双主题，低饱和底色 + 青蓝强调色。"""
from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import QObject, Signal

ASSETS = Path(__file__).resolve().parent / "assets"

DARK = {
    "bg": "#0A0D11",
    "sidebar": "#0E1216",
    "card": "#141A21",
    "panel": "#11161C",
    "panel2": "#1A212A",
    "line": "#232B36",
    "line2": "#2E3846",
    "text": "#E8EDF4",
    "sub": "#8D97A6",
    "sub2": "#66707F",
    "accent": "#2ED3B7",
    "accent2": "#34B7F1",
    "accent_dim": "#123F3A",
    "on_accent": "#04120F",
    "warn": "#F5A524",
    "danger": "#F2605C",
    "nav_hover": "#151B22",
    "nav_active": "#17202A",
    "chip": "#1A222B",
    "chip_hover": "#1E2830",
    "wave_bg": "#0E1319",
    "wave_base": "#33404F",
    # 行内小波形（作品库 / 批量输出）：比 wave_base 略亮，落在行卡片上才看得清起伏
    "rowwave": "#3B4859",
    "icon": "#E8EDF4",
    "icon_sub": "#8D97A6",
    "input_bg": "#11161C",
    "focus": "#2E7D6F",
    "select_bg": "#1E5B52",
    "grad1": "#3BE3C4",
    "grad2": "#21AFE0",
    "grad1_hover": "#57EDD2",
    "grad2_hover": "#3FBEEA",
    "grad1_down": "#2FCDB0",
    "grad2_down": "#1997C4",
    "disabled_bg": "#1B2A2C",
    "disabled_fg": "#5E6D71",
    "disabled_line": "#233A3B",
    "scroll_handle": "#2A3340",
    "scroll_handle_hover": "#3A4757",
    "warn_bg": "#2A1E22",
    "warn_line": "#4A2A30",
    "warn_fg": "#FF9AA0",
    "rec_active_bg": "#4A2129",
    "rec_active_line": "#8A3742",
    "badge_bg": "#0E2A26",
    "badge_line": "#1E5B52",
    # 任务状态胶囊（实心白字）：等=石板灰 跑=蓝 成=青 断=琥珀 败=红 弃=深灰
    "st_on": "#FFFFFF",
    "st_waiting": "#55616F",
    "st_running": "#2AA9E0",
    "st_done": "#17B79E",
    "st_interrupted": "#E39414",
    "st_failed": "#E04B47",
    # 已取消走空心（不上底）：灰描边 + 灰字，跟实心的「等待中」一眼分开
    "st_cancelled_fg": "#9AA6B6",
    "st_cancelled_edge": "#55616F",
    # 行内「音色」按钮的三档模式色：声音设计=淡紫 / 语音克隆=橙红 / 精品音色=蓝绿
    "mode_design": "#B08CF2",
    "mode_clone": "#FF6B4A",
    "mode_preset": "#2ED3B7",
    # 实底填充用：比上面的亮色压深一档，白字才压得住
    "mode_design_bg": "#7C55DA",
    "mode_clone_bg": "#D64A2E",
    "mode_preset_bg": "#0E8F7A",
    # 半透明色块上的字：深色主题白字，浅色主题落回正文墨色才不会糊
    "voice_ink": "#FFFFFF",
    "voice_fill_a": 0.34,
    # 彩度削减系数 / 描边提亮系数（深色主题靠 34% 填充压彩度，描边不再提亮）
    "voice_keep": 0.50,
    "voice_edge_lighten": 0.0,
}

LIGHT = {
    "bg": "#F4F6FA",
    "sidebar": "#FFFFFF",
    "card": "#FFFFFF",
    "panel": "#F2F5FA",
    "panel2": "#E9EEF6",
    "line": "#E1E6EF",
    "line2": "#D2D9E5",
    "text": "#1B2430",
    "sub": "#5D6A7A",
    "sub2": "#8D97A6",
    "accent": "#0FA98F",
    "accent2": "#1C8FD6",
    "accent_dim": "#DDF3ED",
    "on_accent": "#FFFFFF",
    "warn": "#B8720A",
    "danger": "#D8433F",
    "nav_hover": "#F1F5FA",
    "nav_active": "#EAF6F2",
    "chip": "#EEF2F8",
    "chip_hover": "#E3EAF4",
    "wave_bg": "#EFF3F9",
    "wave_base": "#C4CEDC",
    # 行内小波形：白底上要压深一点才看得清，但仍是中性灰、不上彩
    "rowwave": "#B6C1D1",
    "icon": "#1B2430",
    "icon_sub": "#5D6A7A",
    "input_bg": "#FFFFFF",
    "focus": "#7FD8C6",
    "select_bg": "#BFEDE4",
    "grad1": "#16B79E",
    "grad2": "#1B8FD2",
    "grad1_hover": "#25C9AF",
    "grad2_hover": "#2EA1E2",
    "grad1_down": "#0F9C87",
    "grad2_down": "#157FBA",
    "disabled_bg": "#EDF1F7",
    "disabled_fg": "#A7B1BF",
    "disabled_line": "#DDE4EE",
    "scroll_handle": "#C9D2DE",
    "scroll_handle_hover": "#B3BFCF",
    "warn_bg": "#FFF4E6",
    "warn_line": "#F0CFA0",
    "warn_fg": "#A35C06",
    "rec_active_bg": "#FDE7E8",
    "rec_active_line": "#E9AEB2",
    "badge_bg": "#E7F7F3",
    "badge_line": "#A9DFD4",
    # 任务状态胶囊（实心白字）：浅色下同语义、压深一档保证白字可读
    "st_on": "#FFFFFF",
    "st_waiting": "#7C8899",
    "st_running": "#1C8FD6",
    "st_done": "#0FA98F",
    "st_interrupted": "#B8720A",
    "st_failed": "#D8433F",
    # 已取消走空心（不上底）：灰描边 + 灰字，跟实心的「等待中」一眼分开
    "st_cancelled_fg": "#6E7A89",
    "st_cancelled_edge": "#9AA4B2",
    # 浅色下同语义、压深一档，底纹才有颜色、字也还读得清
    "mode_design": "#8B5CF6",
    "mode_clone": "#E2553B",
    "mode_preset": "#0FA98F",
    "mode_design_bg": "#7B4DE0",
    "mode_clone_bg": "#D24629",
    "mode_preset_bg": "#0C8371",
    "voice_ink": "#FFFFFF",
    # 浅色底上白字必须靠实底，所以浅色主题的色块给到不透明；
    # 为了不让实底发艳，彩度再往下削一档，并用提亮描边补回那圈高光线
    "voice_fill_a": 1.0,
    "voice_keep": 0.32,
    "voice_edge_lighten": 0.52,
}

C = dict(DARK)
MODE = "dark"


class _ThemeSignal(QObject):
    changed = Signal(str)


THEME_SIGNAL = _ThemeSignal()


def is_light() -> bool:
    return MODE == "light"


def set_mode(mode: str):
    """切换调色板并通知所有已存在控件重绘。"""
    global MODE
    MODE = "light" if mode == "light" else "dark"
    C.clear()
    C.update(LIGHT if MODE == "light" else DARK)
    THEME_SIGNAL.changed.emit(MODE)


def _a(name: str) -> str:
    return (ASSETS / name).as_posix()


def _mix(c1: str, c2: str, t: float) -> str:
    """两色线性混合，t=0 取 c1、t=1 取 c2。用来做渐变淡底与描边。"""
    a = c1.lstrip("#")
    b = c2.lstrip("#")
    out = []
    for i in (0, 2, 4):
        x = int(a[i:i + 2], 16)
        y = int(b[i:i + 2], 16)
        out.append(int(round(x + (y - x) * t)))
    return "#%02X%02X%02X" % tuple(out)


def _rgba(hexcolor: str, a: float) -> str:
    """#RRGGBB + 透明度 → QSS 能用的 rgba()，做半透明底纹/描边。"""
    h = hexcolor.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"rgba({r}, {g}, {b}, {int(round(a * 255))})"


def _luma(hexcolor: str) -> float:
    """相对亮度（WCAG），用来算白字对比度。"""
    h = hexcolor.lstrip("#")
    out = []
    for i in (0, 2, 4):
        c = int(h[i:i + 2], 16) / 255.0
        out.append(c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * out[0] + 0.7152 * out[1] + 0.0722 * out[2]


def _contrast_white(hexcolor: str) -> float:
    return 1.05 / (_luma(hexcolor) + 0.05)


def _run_fg(C: dict) -> str:
    """队列「运行中」按钮的文字色：浅色主题压深一档、深色主题提亮一档，
    保证在暖金淡底上仍有 4.5:1 以上对比（实测 4.7~6.8）。"""
    return "#8A5504" if _luma(C["card"]) > 0.5 else "#E8A63C"


def _to_hsl(hexcolor: str):
    h = hexcolor.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    mx, mn = max(r, g, b), min(r, g, b)
    l = (mx + mn) / 2.0
    if mx == mn:
        return 0.0, 0.0, l
    d = mx - mn
    s = d / (2.0 - mx - mn) if l > 0.5 else d / (mx + mn)
    if mx == r:
        hd = ((g - b) / d) % 6
    elif mx == g:
        hd = (b - r) / d + 2
    else:
        hd = (r - g) / d + 4
    return hd * 60.0, s, l


def _from_hsl(hd: float, s: float, l: float) -> str:
    c = (1 - abs(2 * l - 1)) * s
    x = c * (1 - abs((hd / 60.0) % 2 - 1))
    m = l - c / 2
    seg = int(hd // 60) % 6
    rgb = [(c, x, 0), (x, c, 0), (0, c, x), (0, x, c), (x, 0, c), (c, 0, x)][seg]
    return "#%02X%02X%02X" % tuple(int(round((v + m) * 255)) for v in rgb)


def _chip(hexcolor: str, keep: float = 0.5, min_contrast: float = 4.2) -> str:
    """把颜色「减半」：饱和度 × keep，明度不动；再确保白字对比度够读。

    列表行里的模式色块用它 —— 只削彩度不减明度，颜色就不扎眼，白字仍然压得住。
    """
    hd, s, l = _to_hsl(hexcolor)
    out = _from_hsl(hd, s * keep, l)
    for _ in range(14):
        if _contrast_white(out) >= min_contrast:
            break
        hd2, s2, l2 = _to_hsl(out)
        out = _from_hsl(hd2, s2, max(0.16, l2 - 0.025))
    return out


# ---------------------------------------------------------------------------
# 生成结果底栏「另存为 / 导出」的渐变方案
#   soft = 另存为走渐变淡底 + 导出实心（默认）
#   solid = 两个都实心渐变
# 通过环境变量 TTS_EXPORT_STYLE 切换，只用来出对照图。
# ---------------------------------------------------------------------------
EXPORT_STYLE = (os.environ.get("TTS_EXPORT_STYLE") or "soft").strip().lower()


# ---------------------------------------------------------------------------
# 卡片小标题底纹（plain / bar / chip / grad / stripe / dot）
# 通过环境变量 TTS_CARD_TITLE_BG 切换，默认 plain（纯白加粗、无底纹）。
# 只用来出方案对照图；定版后把这里的默认值改成选中的那款即可。
# ---------------------------------------------------------------------------
CARD_TITLE_BG = (os.environ.get("TTS_CARD_TITLE_BG") or "grad").strip().lower()
_TILE_DIR = Path(os.environ.get("TEMP") or os.environ.get("TMP") or ".") / "qwen3tts_title_tiles"


def _title_tile(kind: str) -> str:
    """生成重复底纹小图（12px 见方的 3×3 拼接），返回 QSS url() 可用路径。"""
    from PySide6.QtCore import Qt, QPointF
    from PySide6.QtGui import QColor, QPainter, QPen, QPixmap

    _TILE_DIR.mkdir(parents=True, exist_ok=True)
    path = _TILE_DIR / f"tile_{kind}_{MODE}.png"
    if path.exists():
        return path.as_posix()
    acc = QColor(C["accent"])
    n = 12
    pm = QPixmap(n * 3, n * 3)
    pm.fill(QColor(0, 0, 0, 0))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    if kind == "stripe":
        p.setPen(QPen(QColor(acc.red(), acc.green(), acc.blue(), 78), 1.3))
        y = -n * 3
        while y < n * 6:
            p.drawLine(0, y, n * 3, y - n * 3)
            y += 6
    else:
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(acc.red(), acc.green(), acc.blue(), 105))
        yy = 3.0
        while yy < n * 3:
            xx = 3.0
            while xx < n * 3:
                p.drawEllipse(QPointF(xx, yy), 1.0, 1.0)
                xx += 5
            yy += 5
    p.end()
    pm.save(str(path))
    return path.as_posix()


def _card_title_qss() -> str:
    base = (f"color: {C['text']}; font-size: 12.5px; font-weight: 700;"
            " letter-spacing: 0.3px; background: transparent;")
    v = CARD_TITLE_BG
    acc = C["accent"]
    if v == "bar":
        base = (f"color: {C['text']}; font-size: 12.5px; font-weight: 700;"
                " letter-spacing: 0.3px;")
        return (f"QLabel#cardTitle {{ {base} border: 0px solid transparent;"
                f" border-left: 3px solid {acc};"
                " padding-left: 9px; margin: 1px 0 1px 0; }")
    if v == "chip":
        return (f"QLabel#cardTitle {{ {base} background: rgba(46, 211, 183, 36);"
                f" border: 1px solid rgba(46, 211, 183, 72); border-radius: 6px;"
                " padding: 2px 9px 2px 8px; }")
    if v == "grad":
        return (f"QLabel#cardTitle {{ {base}"
                " background: qlineargradient(x1:0, y1:0, x2:1, y2:0,"
                " stop:0 rgba(46, 211, 183, 78), stop:0.55 rgba(46, 211, 183, 26),"
                " stop:1 rgba(46, 211, 183, 4));"
                f" border-left: 2px solid {acc}; border-radius: 5px;"
                " padding: 2px 14px 2px 8px; }")
    if v in ("stripe", "dot"):
        tile = _title_tile(v)
        bgc = "rgba(46, 211, 183, 26)" if v == "stripe" else "rgba(255, 255, 255, 18)"
        return (f"QLabel#cardTitle {{ {base} background-color: {bgc};"
                f" background-image: url({tile}); background-repeat: repeat;"
                " border-radius: 6px; padding: 2px 9px 2px 8px; }")
    return f"QLabel#cardTitle {{ {base} }}"


def tighten_card_titles(root) -> None:
    """带底纹款的标题要贴住文字宽度，否则会被布局拉成整行色条。"""
    from PySide6.QtWidgets import QLabel, QSizePolicy

    for lb in root.findChildren(QLabel):
        if lb.objectName() == "cardTitle":
            lb.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Preferred)


def build_qss() -> str:
    """按当前调色板生成样式表。

    注意：这里**不再**把 font-family 写死进 QSS。字体族统一由
    QApplication.setFont() 决定（apply_theme 里已设），这样切换界面语言时
    只要换一次 app 字体即可，不必重设整张样式表 —— 重设 QSS 会让所有控件
    重新 polish、丢掉缓存绘制，实测要 0.44s 且会把窗口刷成白板。
    """
    return f"""
* {{
    font-size: 13px;
    color: {C['text']};
    outline: none;
}}

QWidget#root {{ background: {C['bg']}; }}
QWidget#sidebar {{ background: {C['sidebar']}; border-right: 1px solid {C['line']}; }}
QWidget#mainArea {{ background: {C['bg']}; }}
QDialog {{ background: {C['bg']}; }}
QDialog QLabel {{ background: transparent; }}
QMenu {{
    background: {C['card']}; border: 1px solid {C['line2']};
    border-radius: 8px; padding: 4px;
}}
QMenu::item {{ padding: 6px 18px 6px 14px; border-radius: 6px; color: {C['text']}; }}
QMenu::item:selected {{ background: {C['chip_hover']}; color: {C['text']}; }}
QMenu::item:disabled {{ background: transparent; color: {C['sub2']}; }}
QMenu::separator {{ height: 1px; background: {C['line']}; margin: 4px 8px; }}

QFrame#card {{
    background: {C['card']};
    border: 1px solid {C['line']};
    border-radius: 14px;
}}
/* 候选卡「已采用」：加粗主题描边 + 正常卡片底，右上角再挂 #adoptPill 胶囊 */
QFrame#card[adopted="true"] {{
    border: 2px solid {C['accent']};
    background: {C['card']};
}}
/* 候选卡右上角的「已采用」胶囊（实心主题色 + 白字） */
QLabel#adoptPill {{
    background: {C['accent']};
    color: #FFFFFF;
    border-radius: 10px;
    padding: 0 9px;
    font-size: 12px;
    font-weight: 600;
}}
/* 候选卡波形前的圆形播放/暂停钮：底色/图标全部自绘，这里只清掉按钮默认底 */
QPushButton#playDot {{
    background: transparent;
    border: none;
}}
QFrame#panel {{
    background: {C['panel']};
    border: 1px solid {C['line']};
    border-radius: 11px;
}}
QFrame#panel:hover {{ border: 1px solid {C['line2']}; }}
/* 队列行选中：青描边 + 淡青底，跟主题走（深色 #123F3A / 浅色 #DDF3ED） */
QFrame#panel[sel="true"] {{
    background: {C['accent_dim']};
    border: 1px solid {C['accent']};
}}
/* 拖框选择的橡皮筋：中性灰，不带冷蓝偏色，深浅主题都压得住 */
QWidget#marquee {{
    background: rgba(127, 127, 127, 0.14);
    border: 1px solid rgba(127, 127, 127, 0.55);
}}
/* 拖动调顺序的插入位置线：主题青，2px 圆头 */
QWidget#dropLine {{
    background: {C['accent']};
    border-radius: 1px;
}}
/* 任务状态胶囊：实心色块 + 白字，配色走属性，切主题自动跟着变 */
QLabel#stPill {{
    border: none; border-radius: 13px;
    color: {C['st_on']};
    font-size: 11.5px; font-weight: 700;
}}
QLabel#stPill[st="waiting"] {{ background: {C['st_waiting']}; }}
QLabel#stPill[st="running"] {{ background: {C['st_running']}; }}
QLabel#stPill[st="done"] {{ background: {C['st_done']}; }}
QLabel#stPill[st="interrupted"] {{ background: {C['st_interrupted']}; }}
QLabel#stPill[st="failed"] {{ background: {C['st_failed']}; }}
QLabel#stPill[st="cancelled"] {{
    background: transparent;
    border: 1px solid {C['st_cancelled_edge']};
    color: {C['st_cancelled_fg']};
}}
QFrame#divider {{ background: {C['line']}; border: none; max-height: 1px; min-height: 1px; }}
/* 任务队列的拖放区：平时无边框，拖着 txt 进来时亮一圈青色虚线 */
QFrame#dropZone {{ border: 1px dashed transparent; border-radius: 12px; }}
QFrame#dropZone[drag="true"] {{
    border: 1px dashed {C['accent']};
    background: transparent;
}}
QFrame#segbar {{
    background: {C['panel']}; border: 1px solid {C['line']}; border-radius: 11px;
}}

QLabel#brandTitle {{ font-size: 18px; font-weight: 700; }}
QLabel#brandSub {{ font-size: 12px; color: {C['sub2']}; }}
QLabel#h1 {{ font-size: 23px; font-weight: 700; }}
QLabel#hint {{ color: {C['sub']}; font-size: 12px; }}
QLabel#label {{ color: {C['sub']}; font-size: 12px; }}
/* 卡片小标题（文本 / 声音描述 / 生成结果 / 使用提示…）：加粗 + 提亮到正文白 + 可选底纹 */
{_card_title_qss()}
QLabel#tiny {{ color: {C['sub2']}; font-size: 11px; }}
QLabel#tiny[warn="true"] {{ color: {C['warn']}; }}
/* 小号强调字：跟着主题变，别用内联 color 写死（切主题会变不回来） */
QLabel#tinyAcc {{ color: {C['accent']}; font-size: 11px; }}
QLabel#tinyAlert {{ color: {C['danger']}; font-size: 11px; }}
QLabel#sub {{ color: {C['sub']}; font-size: 12px; }}
QLabel#strong {{ font-size: 14px; font-weight: 700; }}
QLabel#statValue {{ font-size: 19px; font-weight: 700; color: {C['text']}; }}
/* 汇总条：0 篇的指标弱化成次要色，正在推理的那项用强调色，别让六个数字一起抢眼 */
QLabel#statValue[zero="true"] {{ color: {C['sub2']}; }}
QLabel#statValue[live="true"] {{ color: {C['accent']}; }}
QLabel#statUnit {{ color: {C['sub2']}; font-size: 11px; font-weight: 600; }}
QLabel#statUnit[live="true"] {{ color: {C['accent']}; }}
QFrame#statSep {{ background: {C['line']}; border: none; }}
QLabel#pill {{
    background: {C['panel2']}; color: {C['sub']};
    border: 1px solid {C['line']};
    border-radius: 9px; padding: 3px 9px; font-size: 11px;
}}
QLabel#pillAccent {{
    background: {C['badge_bg']}; color: {C['accent']};
    border: 1px solid {C['badge_line']}; border-radius: 9px; padding: 3px 9px; font-size: 11px;
}}
QLabel#starPill {{
    background: {C['panel2']}; color: {C['accent2']};
    border: 1px solid {C['line']}; border-radius: 9px; padding: 3px 8px; font-size: 11px;
}}
QFrame#starPill {{
    background: #FFF7E3; border: 1px solid #EBCB7D; border-radius: 9px;
}}
QLabel#starGlyph {{ color: #F4A51C; font-size: 12px; font-weight: 700; background: transparent; }}
QLabel#starCount {{ color: {C['text']}; font-size: 11px; font-weight: 700; background: transparent; }}
QLabel#starName {{ color: {C['sub']}; font-size: 11px; font-weight: 500; background: transparent; }}
QLabel#modelTitle {{ font-size: 16px; font-weight: 700; }}
QLabel#modelBody {{ color: {C['sub']}; font-size: 12px; font-weight: 500; }}
QLabel#modelMeta {{ color: {C['sub2']}; font-size: 11px; font-weight: 500; }}
QLabel#statusDot {{ font-size: 13px; }}
QLabel#statusText {{ color: {C['sub']}; font-size: 12px; }}
QLabel#gpuName {{ color: {C['sub']}; font-size: 11px; }}
QLabel#voiceName {{ font-size: 14px; font-weight: 700; color: {C['text']}; }}
QLabel#voiceDesc {{ font-size: 11.5px; color: {C['sub2']}; }}
QLabel#voiceTag {{
    background: {C['chip']}; color: {C['sub']};
    border-radius: 8px; padding: 2px 8px; font-size: 10.5px;
}}
/* 语言小胶囊 + 音色卡里的说明行：走 QSS 才能跟着主题变 */
QLabel#langPill {{
    color: {C['accent']}; border: 1px solid {C['accent_dim']};
    border-radius: 8px; padding: 1px 6px; font-size: 10.5px;
    background: transparent;
}}
QLabel#voiceLine {{ color: {C['sub']}; font-size: 11.5px; background: transparent; }}

QPushButton#primary {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {C['grad1']}, stop:1 {C['grad2']});
    color: {C['on_accent']};
    border: none;
    border-radius: 10px;
    padding: 11px 22px;
    font-size: 14px;
    font-weight: 700;
}}
QPushButton#primary:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {C['grad1_hover']}, stop:1 {C['grad2_hover']});
}}
QPushButton#primary:pressed {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {C['grad1_down']}, stop:1 {C['grad2_down']});
}}
QPushButton#primary:disabled {{
    background: {C['disabled_bg']}; color: {C['disabled_fg']};
    border: 1px solid {C['disabled_line']};
}}

QPushButton#ghost {{
    background: {C['panel2']};
    border: 1px solid {C['line2']};
    border-radius: 9px;
    padding: 8px 14px;
    color: {C['text']};
}}
QPushButton#ghost:hover {{ background: {C['chip_hover']}; border-color: {C['line2']}; }}
QPushButton#ghost:disabled {{ color: {C['sub2']}; border-color: {C['line']}; background: {C['panel']}; }}

/* 小号朴素按钮：给 24~32px 定高的小按钮用。
   #ghost 的 padding 上下各 8px，26/28px 高时留给文字的只剩 10~12px，
   中文字形高约 18px，会被上下切掉 —— 这里把竖向留白压到 2px。 */
QPushButton#ghostSm {{
    background: {C['panel2']};
    border: 1px solid {C['line2']};
    border-radius: 8px;
    padding: 2px 11px;
    color: {C['text']};
    font-size: 12.5px;
}}
QPushButton#ghostSm:hover {{ background: {C['chip_hover']}; border-color: {C['line2']}; }}
QPushButton#ghostSm:disabled {{ color: {C['sub2']}; border-color: {C['line']}; background: {C['panel']}; }}

/* 队列行内「音色」按钮：原位换装，按钮文字就是当前模式。
   三档颜色按「饱和度减半」削彩度（明度不动，白字照样读得清）——
   声音设计=淡紫 / 语音克隆=橙红 / 精品音色=蓝绿，深浅主题都用白字。 */
QPushButton#voiceBtn {{
    background: {C['panel2']};
    border: 1px solid {C['line2']};
    border-radius: 7px;
    padding: 2px 9px;
    color: {C['text']};
    font-size: 12px;
    font-weight: 600;
}}
QPushButton#voiceBtn[mode="design"] {{
    background: {_rgba(_chip(C['mode_design_bg'], C['voice_keep']), C['voice_fill_a'])};
    border: 1px solid {_rgba(_mix(_chip(C['mode_design_bg'], C['voice_keep']), '#FFFFFF', C['voice_edge_lighten']), 0.95)};
    color: {C['voice_ink']};
}}
QPushButton#voiceBtn[mode="clone"] {{
    background: {_rgba(_chip(C['mode_clone_bg'], C['voice_keep']), C['voice_fill_a'])};
    border: 1px solid {_rgba(_mix(_chip(C['mode_clone_bg'], C['voice_keep']), '#FFFFFF', C['voice_edge_lighten']), 0.95)};
    color: {C['voice_ink']};
}}
QPushButton#voiceBtn[mode="preset"] {{
    background: {_rgba(_chip(C['mode_preset_bg'], C['voice_keep']), C['voice_fill_a'])};
    border: 1px solid {_rgba(_mix(_chip(C['mode_preset_bg'], C['voice_keep']), '#FFFFFF', C['voice_edge_lighten']), 0.95)};
    color: {C['voice_ink']};
}}
QPushButton#voiceBtn[mode="design"]:hover {{
    background: {_rgba(_mix(_chip(C['mode_design_bg'], C['voice_keep']), '#FFFFFF', 0.10), min(1.0, C['voice_fill_a'] + 0.12))};
}}
QPushButton#voiceBtn[mode="clone"]:hover {{
    background: {_rgba(_mix(_chip(C['mode_clone_bg'], C['voice_keep']), '#FFFFFF', 0.10), min(1.0, C['voice_fill_a'] + 0.12))};
}}
QPushButton#voiceBtn[mode="preset"]:hover {{
    background: {_rgba(_mix(_chip(C['mode_preset_bg'], C['voice_keep']), '#FFFFFF', 0.10), min(1.0, C['voice_fill_a'] + 0.12))};
}}
QPushButton#voiceBtn:disabled {{
    background: {C['panel']}; border: 1px solid {C['line']}; color: {C['sub2']};
}}

/* 生成结果底栏的「另存为 / 导出」：走系统青蓝渐变，不再混在灰色按钮里。
   gradFill = 实心渐变（同主按钮）；gradTint = 渐变淡底 + 强调色文字。 */
QPushButton#gradFill {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {C['grad1']}, stop:1 {C['grad2']});
    color: {C['on_accent']};
    border: 1px solid transparent;
    border-radius: 9px;
    padding: 8px 18px;
    font-size: 12.5px;
    font-weight: 600;
}}
QPushButton#gradFill:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {C['grad1_hover']}, stop:1 {C['grad2_hover']});
}}
QPushButton#gradFill:pressed {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {C['grad1_down']}, stop:1 {C['grad2_down']});
}}
QPushButton#gradFill:disabled {{
    background: {C['disabled_bg']}; color: {C['disabled_fg']};
    border: 1px solid {C['disabled_line']};
}}

QPushButton#gradTint {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {_mix(C['card'], C['grad1'], 0.18)},
                stop:1 {_mix(C['card'], C['grad2'], 0.18)});
    color: {C['accent']};
    border: 1px solid {_mix(C['card'], C['accent'], 0.45)};
    border-radius: 9px;
    padding: 8px 18px;
    font-size: 12.5px;
    font-weight: 600;
}}
QPushButton#gradTint:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {_mix(C['card'], C['grad1'], 0.30)},
                stop:1 {_mix(C['card'], C['grad2'], 0.30)});
    border-color: {C['accent']};
}}
QPushButton#gradTint:pressed {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {_mix(C['card'], C['grad1'], 0.40)},
                stop:1 {_mix(C['card'], C['grad2'], 0.40)});
}}
QPushButton#gradTint:disabled {{
    background: {C['panel']}; color: {C['disabled_fg']};
    border: 1px solid {C['disabled_line']};
}}

/* 队列跑着时那颗「开始任务」：换成低饱和暖金的淡渐变（同色相深浅过渡，
   左上略亮、右下更淡），一眼看出「现在有任务在跑」又不刺眼；
   鼠标移上去底色加深一档、文字变「暂停任务」，单击即停当前这篇。
   底色一律用 card 打底按比例混，跟着深浅主题自动走。 */
QPushButton#gradRun {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {_mix(C['card'], C['warn'], 0.26)},
                stop:1 {_mix(C['card'], C['warn'], 0.13)});
    color: {_run_fg(C)};
    border: 1px solid {_mix(C['card'], C['warn'], 0.45)};
    border-radius: 9px;
    padding: 8px 18px;
    font-size: 12.5px;
    font-weight: 600;
}}
QPushButton#gradRun:hover {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {_mix(C['card'], C['warn'], 0.42)},
                stop:1 {_mix(C['card'], C['warn'], 0.26)});
    border-color: {_mix(C['card'], C['warn'], 0.74)};
}}
QPushButton#gradRun:pressed {{
    background: qlineargradient(x1:0, y1:0, x2:1, y2:1,
                stop:0 {_mix(C['card'], C['warn'], 0.54)},
                stop:1 {_mix(C['card'], C['warn'], 0.36)});
}}
QPushButton#gradRun:disabled {{
    background: {C['panel']}; color: {C['disabled_fg']};
    border: 1px solid {C['disabled_line']};
}}

QPushButton#chip {{
    background: {C['chip']};
    border: 1px solid {C['line']};
    border-radius: 13px;
    padding: 5px 12px;
    font-size: 12px;
    color: {C['sub']};
}}
QPushButton#chip:hover {{ color: {C['text']}; border-color: {C['line2']}; background: {C['chip_hover']}; }}
QPushButton#chip:pressed {{ background: {C['accent_dim']}; color: {C['accent']}; }}
QPushButton#chip[on="true"] {{
    background: {C['accent_dim']}; color: {C['accent']};
    border: 1px solid {C['accent']}; font-weight: 600;
}}
QPushButton#chip[on="true"]:hover {{ background: {C['accent_dim']}; color: {C['accent']}; }}

QPushButton#seg {{
    background: transparent; border: 1px solid transparent;
    border-radius: 8px; padding: 7px 18px;
    color: {C['sub']}; font-size: 12.5px;
}}
QPushButton#seg:hover {{ color: {C['text']}; }}
QPushButton#seg:checked {{
    background: {C['card']}; color: {C['accent']};
    border: 1px solid {C['line2']}; font-weight: 600;
}}

QPushButton#nav {{
    background: transparent;
    border: none;
    border-left: 3px solid transparent;
    border-radius: 8px;
    text-align: left;
    padding: 9px 12px;
    color: {C['sub']};
    font-size: 14px;
    font-weight: 500;
}}
QPushButton#nav:hover {{ background: {C['nav_hover']}; color: {C['text']}; }}
QPushButton#nav:checked {{
    background: {C['nav_active']};
    color: {C['text']};
    border-left: 3px solid {C['accent']};
    font-weight: 600;
}}

QPushButton#link {{
    background: transparent; border: none; color: {C['accent']};
    font-size: 12px; padding: 2px 4px;
}}
QPushButton#link:hover {{ color: {C['accent2']}; }}

QPushButton#iconBtn {{
    background: {C['panel2']};
    border: 1px solid {C['line']};
    border-radius: 18px;
    min-width: 36px; max-width: 36px;
    min-height: 36px; max-height: 36px;
}}
QPushButton#iconBtn:hover {{ background: {C['chip_hover']}; border-color: {C['line2']}; }}

QPushButton#record {{
    background: {C['warn_bg']};
    border: 1px solid {C['warn_line']};
    border-radius: 9px;
    padding: 8px 14px;
    color: {C['warn_fg']};
}}
QPushButton#record:hover {{ background: {C['warn_bg']}; }}
QPushButton#record:checked {{
    background: {C['rec_active_bg']}; border-color: {C['rec_active_line']}; color: {C['danger']};
}}

QPushButton#iconMini {{
    background: transparent; border: 1px solid transparent; border-radius: 6px;
    min-width: 22px; max-width: 22px; min-height: 22px; max-height: 22px;
}}
QPushButton#iconMini:hover {{ background: {C['chip_hover']}; border-color: {C['line2']}; }}

QPushButton#ghostDashed {{
    background: transparent; border: 1px dashed {C['line2']}; border-radius: 10px;
    color: {C['sub']}; font-size: 12.5px;
}}
QPushButton#ghostDashed:hover {{ color: {C['accent']}; border-color: {C['accent']};
    background: {C['accent_dim']}; }}

QPlainTextEdit#text, QTextEdit#text {{
    background: {C['input_bg']};
    border: 1px solid {C['line']};
    border-radius: 10px;
    padding: 8px;
    selection-background-color: {C['select_bg']};
    font-size: 13.5px;
}}
QPlainTextEdit#text:focus, QTextEdit#text:focus {{ border: 1px solid {C['focus']}; }}

QPlainTextEdit#textArea {{
    background: {C['input_bg']};
    border: 1px solid {C['line']};
    border-radius: 10px;
    padding: 8px 10px;
    selection-background-color: {C['select_bg']};
    font-size: 13.5px;
}}
QPlainTextEdit#textArea:focus {{ border: 1px solid {C['focus']}; }}

QLineEdit {{
    background: {C['input_bg']};
    border: 1px solid {C['line']};
    border-radius: 9px;
    padding: 9px 12px;
    selection-background-color: {C['select_bg']};
}}
QLineEdit:focus {{ border: 1px solid {C['focus']}; }}
QLineEdit#entry {{ padding: 6px 10px; font-size: 12px; }}

QComboBox {{
    background: {C['input_bg']};
    border: 1px solid {C['line']};
    border-radius: 9px;
    padding: 8px 12px;
    min-height: 20px;
}}
QComboBox:hover {{ border-color: {C['line2']}; }}
QComboBox:focus {{ border: 1px solid {C['focus']}; }}
QComboBox::drop-down {{ border: none; width: 26px; }}
QComboBox::down-arrow {{
    image: url({_a('chevron.svg')});
    width: 11px; height: 11px;
}}
QComboBox QAbstractItemView {{
    background: {C['card']};
    border: 1px solid {C['line2']};
    border-radius: 8px;
    padding: 4px;
    outline: 0;
}}
QListView#comboList {{
    background: {C['card']};
    border: 1px solid {C['line2']};
    border-radius: 8px;
    padding: 0px;
    margin: 0px;
    outline: 0;
}}

QCheckBox {{ color: {C['sub']}; font-size: 12.5px; spacing: 8px; }}
QCheckBox::indicator {{
    width: 17px; height: 17px; border-radius: 5px;
    background: {C['panel2']}; border: 1px solid {C['line2']};
}}
QCheckBox::indicator:checked {{
    background: {C['accent']}; border: 1px solid {C['accent']};
    image: url({_a('check.svg')});
}}

QSlider::groove:horizontal {{
    height: 4px; background: {C['panel2']}; border-radius: 2px;
}}
QSlider::sub-page:horizontal {{ background: {C['accent']}; border-radius: 2px; }}
QSlider::handle:horizontal {{
    width: 14px; height: 14px; margin: -6px 0;
    border-radius: 7px; background: {C['text']};
}}
QSlider::handle:horizontal:hover {{ background: {C['text']}; }}

QProgressBar {{
    background: {C['panel2']}; border: none; border-radius: 3px;
    max-height: 6px; min-height: 6px;
    text-align: center; color: transparent;
}}
QProgressBar::chunk {{
    border-radius: 3px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {C['accent']}, stop:1 {C['accent2']});
}}
/* 取消/暂停后停住的那条：保留进度痕迹，但用中性色，不跟还在跑的抢注意力 */
QProgressBar[stopped="true"]::chunk {{
    border-radius: 3px;
    background: {_mix(C['panel2'], C['sub'], 0.55)};
}}

QListWidget#batchList {{
    background: {C['panel']};
    border: 1px solid {C['line']};
    border-radius: 10px;
    padding: 5px;
    outline: none;
}}QListWidget#batchList::item {{
    padding: 4px 6px;
    border-radius: 6px;
    color: {C['text']};
}}
QListWidget#batchList::item:hover {{ background: {C['nav_hover']}; }}
QListWidget#batchList::item:selected {{ background: {C['nav_active']}; color: {C['text']}; }}
QListWidget#batchList::indicator {{
    width: 14px; height: 14px;
    border: 1px solid {C['line2']};
    border-radius: 4px;
    background: {C['input_bg']};
}}
QListWidget#batchList::indicator:checked {{
    background: {C['accent']};
    border: 1px solid {C['accent']};
}}

/* 批量导出：勾选列表的行（自绘，不再用 QListWidget 的原生条目） */
QScrollArea#pickArea {{
    background: {C['panel']};
    border: 1px solid {C['line']};
    border-radius: 10px;
}}
QScrollArea#pickArea > QWidget > QWidget {{ background: transparent; }}
QFrame#pickRow {{
    background: {C['panel2']};
    border: 1px solid {C['line']};
    border-radius: 9px;
}}
QFrame#pickRow:hover {{ border-color: {C['line2']}; background: {C['nav_hover']}; }}
QFrame#pickRow[on="true"] {{
    background: {C['nav_active']};
    border: 1px solid {C['accent_dim']};
}}
QFrame#pickRow QLabel {{ background: transparent; border: none; }}
QFrame#pickRow QCheckBox::indicator {{
    width: 18px; height: 18px; border-radius: 5px;
    background: {C['input_bg']}; border: 1px solid {C['line2']};
}}
QFrame#pickRow QCheckBox::indicator:checked {{
    background: {C['accent']}; border: 1px solid {C['accent']};
    image: url({_a('check.svg')});
}}
QScrollArea {{ background: transparent; border: none; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {C['scroll_handle']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {C['scroll_handle_hover']}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; }}
QScrollBar::handle:horizontal {{ background: {C['scroll_handle']}; border-radius: 4px; min-width: 30px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}

QToolTip {{
    background: {C['card']}; color: {C['text']};
    border: 1px solid {C['line2']}; border-radius: 6px; padding: 5px 8px;
}}

QMessageBox {{ background: {C['card']}; }}
QMessageBox QLabel {{ color: {C['text']}; font-size: 13px; }}
QMessageBox QPushButton {{
    background: {C['panel2']}; color: {C['text']};
    border: 1px solid {C['line2']}; border-radius: 9px;
    padding: 7px 20px; min-width: 68px;
}}
QMessageBox QPushButton:hover {{ background: {C['chip_hover']}; }}
QMessageBox QPushButton:default {{
    background: {C['accent']}; color: {C['on_accent']}; border: 1px solid {C['accent']};
    font-weight: 600;
}}
"""


def build_palette():
    """按当前主题生成调色板，供未被 QSS 覆盖的原生部件（下拉弹层、菜单、窗口框）使用。"""
    from PySide6.QtGui import QColor, QPalette

    p = QPalette()
    p.setColor(QPalette.Window, QColor(C["bg"]))
    p.setColor(QPalette.WindowText, QColor(C["text"]))
    p.setColor(QPalette.Base, QColor(C["input_bg"]))
    p.setColor(QPalette.AlternateBase, QColor(C["card"]))
    p.setColor(QPalette.Text, QColor(C["text"]))
    p.setColor(QPalette.Button, QColor(C["panel2"]))
    p.setColor(QPalette.ButtonText, QColor(C["text"]))
    p.setColor(QPalette.Highlight, QColor(C["select_bg"]))
    p.setColor(QPalette.HighlightedText, QColor(C["text"]))
    p.setColor(QPalette.BrightText, QColor(C["accent"]))
    p.setColor(QPalette.ToolTipBase, QColor(C["card"]))
    p.setColor(QPalette.ToolTipText, QColor(C["text"]))
    p.setColor(QPalette.PlaceholderText, QColor(C["sub2"]))
    p.setColor(QPalette.Mid, QColor(C["line2"]))
    p.setColor(QPalette.Midlight, QColor(C["line2"]))
    p.setColor(QPalette.Light, QColor(C["card"]))
    p.setColor(QPalette.Dark, QColor(C["line"]))
    p.setColor(QPalette.Shadow, QColor(C["bg"]))
    return p


def apply_theme(app):
    from PySide6.QtGui import QFont
    app.setStyle("Fusion")
    # 字体族按优先级排队：中文走雅黑，日/韩/西里尔字形由后面的族补位，
    # 避免切到日文·韩文·俄文界面时出现缺字方块。
    f = QFont("Microsoft YaHei UI", 10)
    f.setFamilies(["Microsoft YaHei UI", "Segoe UI", "Malgun Gothic",
                   "Yu Gothic UI", "Meiryo", "Microsoft JhengHei UI",
                   "Segoe UI Emoji", "Segoe UI Symbol"])
    app.setFont(f)
    app.setPalette(build_palette())
    app.setStyleSheet(build_qss())


def reapply(app):
    app.setPalette(build_palette())
    app.setStyleSheet(build_qss())
    THEME_SIGNAL.changed.emit(MODE)


def repolish(w):
    """改了动态属性（on / adopted …）之后，让 QSS 立刻按新属性重算。"""
    if w is None:
        return
    st = w.style()
    st.unpolish(w)
    st.polish(w)
    w.update()


def restyle_all():
    """主题切换后，把所有自己管理配色状态的自绘/自设样式控件重刷一遍。

    背景：状态色（锁定中的种子、已采用的候选卡…）如果写进内联 setStyleSheet，
    切主题时全局 QSS 会重建，但内联那层不会 —— 深色下生成的卡片切到浅色主题
    就会留一块深色底。凡是这类控件都实现一个 restyle()，在这里统一回调。
    """
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if app is None:
        return
    for w in app.allWidgets():
        fn = getattr(w, "restyle", None)
        if not callable(fn):
            continue
        try:
            fn()
        except Exception:
            pass


