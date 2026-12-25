# -*- coding: utf-8 -*-
"""
Qwen3-TTS Studio - 推理引擎
复用 Qwen3-TTS 三个 1.7B 模型，负责：模型加载/卸载、三种模式生成、音频归一化、保存与导出。
"""
from __future__ import annotations

import os
import re
import sys
import time
import json
import threading
import subprocess
import tempfile
import hashlib
import traceback
from pathlib import Path
from typing import Callable, Optional

import numpy as np

# ---------------------------------------------------------------- 路径
ROOT = Path(__file__).resolve().parent.parent          # D:\QwenTTS
STUDIO_DIR = ROOT / "studio"
BIN_DIR = ROOT / "bin"
FFMPEG = BIN_DIR / "ffmpeg.exe"
FFPROBE = BIN_DIR / "ffprobe.exe"

MODELS_ROOT = ROOT / "models"

# config.json 里的 tts_model_type 是模型类型的权威标识。
# 目录名只用于“找不到时的默认位置”，不再参与识别。
MODEL_TYPE_TO_MODE = {
    "voice_design": "声音设计",
    "base": "语音克隆",
    "custom_voice": "精品音色",
}
MODE_TO_MODEL_TYPE = {v: k for k, v in MODEL_TYPE_TO_MODE.items()}

MODEL_PATHS = {
    "声音设计": MODELS_ROOT / "Qwen3-TTS-12Hz-1.7B-VoiceDesign",
    "语音克隆": MODELS_ROOT / "Qwen3-TTS-12Hz-1.7B-Base",
    "精品音色": MODELS_ROOT / "Qwen3-TTS-12Hz-1.7B-CustomVoice",
}


def read_model_config(path: Path) -> dict:
    try:
        return json.loads((Path(path) / "config.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def model_type_at(path: Path) -> str:
    """读取模型目录里的 tts_model_type；不依赖目录名。"""
    cfg = read_model_config(path)
    kind = str(cfg.get("tts_model_type") or "").strip().lower()
    return kind if kind in MODEL_TYPE_TO_MODE else ""


def model_ready_at(path: Path) -> bool:
    """完整模型：根 config + 主权重 + speech_tokenizer 子模型。"""
    p = Path(path)
    try:
        return (p.is_dir() and (p / "config.json").exists()
                and any(p.glob("*.safetensors"))
                and (p / "speech_tokenizer" / "config.json").exists())
    except Exception:
        return False


def scan_models() -> dict[str, Path]:
    """扫描 models 下所有目录，按模型内容而不是目录名归类。

    同一类型如果有多份完整模型，保留主权重总量最大的那一份。
    """
    found: dict[str, tuple[int, Path]] = {}
    try:
        dirs = [p for p in MODELS_ROOT.iterdir() if p.is_dir() and not p.name.startswith(".")]
    except Exception:
        dirs = []
    for p in dirs:
        kind = model_type_at(p)
        if not kind or not model_ready_at(p):
            continue
        try:
            weight = sum(f.stat().st_size for f in p.glob("*.safetensors"))
        except Exception:
            weight = 0
        prev = found.get(kind)
        if prev is None or weight > prev[0]:
            found[kind] = (weight, p)
    return {MODEL_TYPE_TO_MODE[kind]: item[1] for kind, item in found.items()}


def model_path(mode: str, refresh: bool = False) -> Optional[Path]:
    """优先返回扫描到的实际目录；缺失时返回默认预期目录，便于界面提示。"""
    found = scan_models()
    return found.get(mode) or MODEL_PATHS.get(mode)


def model_ready(mode: str) -> bool:
    found = scan_models()
    return mode in found

LOG_FILE = STUDIO_DIR / "studio.log"


LOG_MAX_MB = 2.0          # 单个日志上限，超了滚成 studio.1.log（只留一份旧的）


def _rotate_log() -> None:
    """日志轮转：挂机跑队列会一天写几十兆，滚一份旧的免得无限长。"""
    try:
        if LOG_FILE.exists() and LOG_FILE.stat().st_size > LOG_MAX_MB * 1024 * 1024:
            old = LOG_FILE.with_name(LOG_FILE.stem + ".1.log")
            if old.exists():
                old.unlink()
            LOG_FILE.replace(old)
    except Exception:
        pass


def log(msg: str) -> None:
    """同时写控制台与日志文件（窗口模式下没有控制台）。"""
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        STUDIO_DIR.mkdir(parents=True, exist_ok=True)
        _rotate_log()
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ---------------------------------------------------------------- 配置
DEFAULT_CONFIG = {
    "output_dir": str(ROOT / "outputs"),
    "language": "Auto",
    "autoplay": True,
    "keep_model": True,
    "temperature": 0.9,
    "naturalness": 70,          # 自然度 0~100：换算主温度与段间停顿（70 = 温度 0.90 / 250ms）
    "top_p": 1.0,
    "top_k": 50,
    "repetition_penalty": 1.05,
    "max_new_tokens": 4096,
    # 音色采样控制（2026-12-18 新增）
    "seed": 0,                  # 0 = 每次随机
    "seed_locked": False,       # 锁种子：同参数同卡可复现同一条
    "candidates": 1,            # 一次出几张候选
    "speed": 1.0,               # 语速倍率，1.0 为原速，后处理变速不变调
    "subtalker_temperature": 0.9,   # 副声码器温度：影响气息与音质细节
    "emotion": "",              # 情绪标签，拼进 instruct
    "emotion_strength": 2,      # 1 轻 / 2 中 / 3 强
    # 长文本分段：超过 chunk_threshold 字就切成 chunk_chars 字以内逐段生成再接起来。
    # 这两个值是「每段字数」和「触发阈值」，不是总长度上限，一万字也照切。
    "chunk_enabled": True,
    "chunk_chars": 120,
    "chunk_threshold": 150,
    "seg_gap_ms": 250,
    "github_stars": "14.9K",
    "last_mode": "声音设计",
    "window": [1240, 830],
    # 队列行为（2026-12-25）
    "queue_retry_limit": 1,     # 单篇失败后自动重试次数；0 = 不自动重试
    "export_srt": False,        # 跑完顺手在同目录存一份同名 .srt 字幕
    "queue_preview_next": True, # 后台预取下一篇的模型/文本，压首段等待
    # 界面记忆
    "window_pos": None,         # [x, y]，None = 交给系统居中
    "last_page": 0,             # 关软件时停在哪一页
    "voice_presets": [],        # 队列用的一整套音色方案（命名保存）
    "history_order": [],        # 作品库里手动拖出来的顺序（存文件名，没列到的按时间倒序排在上面）
    "schema": 4,                # 配置结构版本，升级时自动补键（v4：作品库/模型换位）
}


class Config:
    # 一次性归一标记：老版本把三页自然度存成 100 / 60 / 70、音质细节 0.99 / 0.85 / 0.75，
    # 这些是调试期留下的值，启动时统一拉回 70 / 0.90；之后用户自己改的值会照常保留。
    PARAMS_DEFAULT_FLAG = "params_normalized_v1"

    def __init__(self, path: Path = STUDIO_DIR / "config.json"):
        self.path = path
        self.data = dict(DEFAULT_CONFIG)
        self.load()
        self.normalize_param_defaults()
        self.migrate()

    def migrate(self):
        """按 schema 号补齐新键：老配置不会因为少一个键就取到意外的默认值。"""
        try:
            schema = int(self.data.get("schema") or 1)
        except (TypeError, ValueError):
            schema = 1
        if schema >= int(DEFAULT_CONFIG["schema"]):
            return
        if schema < 4:
            # v4：侧栏把「作品库」挪到「模型」上面，旧配置记住的页码（4=模型 / 5=作品库）跟着换回来
            lp = self.data.get("last_page")
            if lp in (4, 5):
                self.data["last_page"] = 5 if lp == 4 else 4
        added = []
        for k, v in DEFAULT_CONFIG.items():
            if k not in self.data:
                self.data[k] = v
                added.append(k)
        self.data["schema"] = int(DEFAULT_CONFIG["schema"])
        self.save()
        if added:
            log(f"配置升级到 schema {self.data['schema']}，补齐 {len(added)} 个键：{', '.join(added)}")

    def normalize_param_defaults(self):
        """启动时把三页的自然度 / 音质细节归一为默认 70 / 0.90（只做一次）。"""
        if self.data.get(self.PARAMS_DEFAULT_FLAG):
            return
        try:
            derived = naturalness_values(NAT_DEFAULT)      # 温度 0.90、段间 250ms
        except Exception:
            derived = {"temperature": 0.9, "seg_gap_ms": 250}
        for pfx in ("design", "clone", "preset"):
            self.data[f"{pfx}.naturalness"] = NAT_DEFAULT
            self.data[f"{pfx}.temperature"] = derived["temperature"]
            self.data[f"{pfx}.seg_gap_ms"] = int(derived["seg_gap_ms"])
            self.data[f"{pfx}.subtalker_temperature"] = 0.9
        self.data["naturalness"] = NAT_DEFAULT
        self.data["temperature"] = derived["temperature"]
        self.data["seg_gap_ms"] = int(derived["seg_gap_ms"])
        self.data["subtalker_temperature"] = 0.9
        self.data[self.PARAMS_DEFAULT_FLAG] = True
        self.save()
        log(f"自然度 / 音质细节已归一为默认 {NAT_DEFAULT} / 0.90（一次性，之后保留你的改动）")

    def load(self):
        try:
            if self.path.exists():
                with open(self.path, "r", encoding="utf-8") as f:
                    self.data.update(json.load(f))
        except Exception as e:
            log(f"配置读取失败，使用默认值: {e}")

    def save(self):
        try:
            STUDIO_DIR.mkdir(parents=True, exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            log(f"配置保存失败: {e}")

    def get(self, key, default=None):
        return self.data.get(key, DEFAULT_CONFIG.get(key, default))

    def set(self, key, value):
        self.data[key] = value


# ---------------------------------------------------------------- 音频工具
def _run_hidden(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    """静默调用外部程序（不弹黑框）。"""
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, **kwargs)


def normalize_ref_audio(src: str, work_dir: Optional[Path] = None) -> str:
    """把参考音频统一转成 16k 单声道 wav，避免 mp3/m4a/flac 读不了。"""
    src_path = Path(src)
    if not src_path.exists():
        raise FileNotFoundError(f"参考音频不存在：{src}")

    try:
        stat = src_path.stat()
        key = hashlib.md5(f"{src_path}|{stat.st_size}|{int(stat.st_mtime)}".encode()).hexdigest()[:12]
    except Exception:
        key = hashlib.md5(str(src_path).encode()).hexdigest()[:12]

    work_dir = work_dir or (STUDIO_DIR / "cache" / "ref")
    work_dir.mkdir(parents=True, exist_ok=True)
    out = work_dir / f"ref_{key}.wav"
    if out.exists() and out.stat().st_size > 0:
        return str(out)

    if FFMPEG.exists():
        p = _run_hidden([str(FFMPEG), "-y", "-i", str(src_path), "-ac", "1", "-ar", "16000",
                         "-sample_fmt", "s16", str(out)])
        if out.exists() and out.stat().st_size > 0:
            return str(out)
        log(f"ffmpeg 转换参考音频失败: {p.stderr[-300:] if p.stderr else ''}")

    # 兜底：soundfile 直接读（仅 wav/flac/ogg 等）
    import soundfile as sf
    data, sr = sf.read(str(src_path), dtype="float32", always_2d=True)
    data = data.mean(axis=1)
    sf.write(str(out), data, sr, subtype="PCM_16")
    return str(out)


def probe_duration(path: str) -> float:
    """快速拿音频时长（秒）。"""
    try:
        if FFPROBE.exists():
            p = _run_hidden([str(FFPROBE), "-v", "error", "-show_entries", "format=duration",
                             "-of", "default=noprint_wrappers=1:nokey=1", str(path)], timeout=30)
            return float((p.stdout or "0").strip())
    except Exception:
        pass
    try:
        import soundfile as sf
        info = sf.info(str(path))
        return float(info.frames) / float(info.samplerate)
    except Exception:
        return 0.0


# ---------------------------------------------------------------- 长文本分段
# Qwen3-TTS 是自回归逐帧生成（12Hz 码本、13 位/秒），一次连续生成超过一分钟，
# 后半段就会语速失控、吞字、糊成听不清的声音——这是模型本身的长程退化，
# 不是参数没调好。所有能用的长文方案都是「切成短段逐段生成再拼接」，
# 下面这套就是干这个的。每段都落在模型的舒适区，质量回到短句水平。

SENT_ENDS = "。！？!?；;…"
CLAUSE_ENDS = "，,、：:"


def split_text(text: str, max_chars: int = 120, min_chars: int = 36) -> list[str]:
    """按标点把长文本切成 ≤max_chars 字的短段，切点尽量落在标点上。

    顺序：句末标点 → 逗号类标点 → 按字数硬切；最后把 <min_chars 的碎片
    并到前一段，避免出现孤立的一两个字。
    """
    raw = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    if not raw.strip():
        return []
    max_chars = max(24, int(max_chars))
    min_chars = min(int(min_chars), max_chars - 1)

    # 1) 切句（标点跟着上一句走）
    sentences: list[str] = []
    buf = ""
    for ch in raw:
        buf += ch
        if ch in SENT_ENDS or ch == "\n":
            if buf.strip():
                sentences.append(buf)
            buf = ""
    if buf.strip():
        sentences.append(buf)

    # 2) 单句超长 → 按逗号类标点再切
    pieces: list[str] = []
    for s in sentences:
        s = s.strip("\n")
        if not s.strip():
            continue
        if len(s) <= max_chars:
            pieces.append(s)
            continue
        cur = ""
        for ch in s:
            cur += ch
            if ch in CLAUSE_ENDS and len(cur) >= max_chars * 0.55:
                pieces.append(cur)
                cur = ""
        if cur.strip():
            pieces.append(cur)

    # 3) 还是超长 → 硬切，优先借用逗号/空格
    final: list[str] = []
    for p in pieces:
        while len(p) > max_chars:
            cut = max_chars
            window = p[:max_chars]
            for i in range(len(window) - 1, int(max_chars * 0.6), -1):
                if window[i] in CLAUSE_ENDS or window[i] == " ":
                    cut = i + 1
                    break
            final.append(p[:cut])
            p = p[cut:]
        if p.strip():
            final.append(p)

    # 4) 贪心打包：把相邻短句拼到接近 max_chars，减少段数（每段短一句就多一次
    #    prefill，段太碎还会让停顿变得机械）
    merged: list[str] = []
    for p in final:
        if merged and len(merged[-1]) + len(p) <= max_chars:
            merged[-1] += p
        else:
            merged.append(p)
    # 末尾一段太短就并回上一段，允许略微超长
    if len(merged) >= 2 and len(merged[-1]) < min_chars \
            and len(merged[-1]) + len(merged[-2]) <= max_chars * 1.25:
        merged[-2] += merged.pop()
    return [m.strip() for m in merged if m.strip()]


def estimate_seconds(text: str) -> float:
    """按字数粗估这段读出来有多长（中文约 4.2 字/秒，拉丁字母按 12 字符/秒）。"""
    text = text or ""
    cjk = sum(1 for ch in text if "\u2e80" <= ch <= "\u9fff")
    other = len(text) - cjk
    return max(0.6, cjk / 4.2 + other / 12.0)


# talker 每 token 约对应音频一帧（80ms）→ 12.5 帧/秒，用来把「预估音频时长」折成 token 预算
_TOK_PER_SEC = 12.5
# 生成耗时相对音频时长的倍率（与队列的 RTF≈2.9 同一套经验值）
_GEN_RTF = 2.9


def concat_audio(parts: list, sr: int, gap_ms: int = 250, fade_ms: int = 8) -> "np.ndarray":
    """把分段音频接成一条：段间插静音，接缝做淡入淡出，避免爆音。"""
    if not parts:
        return np.zeros(0, dtype=np.float32)
    gap = np.zeros(max(0, int(sr * gap_ms / 1000.0)), dtype=np.float32)
    fade = max(0, int(sr * fade_ms / 1000.0))
    out: list = []
    for i, a in enumerate(parts):
        a = np.asarray(a, dtype=np.float32).reshape(-1)
        if fade and a.size > fade * 3:
            a = a.copy()
            a[:fade] *= np.linspace(0.0, 1.0, fade, dtype=np.float32)
            a[-fade:] *= np.linspace(1.0, 0.0, fade, dtype=np.float32)
        if i and gap.size:
            out.append(gap)
        out.append(a)
    return np.concatenate(out).astype(np.float32)


def gpu_info() -> dict:
    """用 nvidia-smi 快速取显卡信息（不导入 torch，启动更快）。"""
    info = {"name": "GPU", "total": 0.0, "used": 0.0, "available": False}
    try:
        p = _run_hidden(["nvidia-smi", "--query-gpu=name,memory.total,memory.used",
                         "--format=csv,noheader,nounits"], timeout=15)
        line = (p.stdout or "").strip().splitlines()[0]
        parts = [x.strip() for x in line.split(",")]
        info.update(name=parts[0], total=float(parts[1]), used=float(parts[2]), available=True)
    except Exception:
        pass
    return info


_GPU_CACHE = {"t": 0.0, "v": None}
_GPU_LOCK = threading.Lock()


def gpu_info_cached(ttl: float = 5.0) -> dict:
    """取缓存的显卡信息，避免在界面线程里反复起 nvidia-smi 进程（这是卡顿主因）。"""
    with _GPU_LOCK:
        v, t = _GPU_CACHE["v"], _GPU_CACHE["t"]
    if v is not None and (ttl <= 0 or time.time() - t < ttl):
        return dict(v)
    return gpu_info_refresh()


def gpu_info_refresh() -> dict:
    """强制重新查询一次，并写入缓存（仅供后台监视线程调用）。"""
    v = gpu_info()
    with _GPU_LOCK:
        _GPU_CACHE["v"] = dict(v)
        _GPU_CACHE["t"] = time.time()
    return dict(v)


_SIZE_CACHE: dict[str, str] = {}


def model_size_text(p) -> str:
    """模型目录体积（只算一次，避免每次切页遍历上万文件）。"""
    key = str(p)
    if key in _SIZE_CACHE:
        return _SIZE_CACHE[key]
    try:
        total = sum(f.stat().st_size for f in Path(p).rglob("*") if f.is_file())
        v = f"{total / 1024 ** 3:.1f} GB" if total else "—"
    except Exception:
        v = "—"
    _SIZE_CACHE[key] = v
    return v


# ---------------------------------------------------------------- 情绪与语速
# 情绪不是模型参数，是写进 instruct 的自然语言。Qwen3-TTS 的 instruct 通道
# 只在「声音设计」和「精品音色」两个模型上存在；Base（克隆）没有 instruct 输入，
# 所以克隆模式的情绪按钮要置灰，只能靠语速和温度间接影响。
EMOTIONS = [
    ("开心", "开心愉悦"), ("愤怒", "愤怒激动"), ("悲伤", "悲伤低落"),
    ("撒娇", "撒娇黏人"), ("严肃", "严肃克制"), ("温柔", "温柔轻缓"),
    ("慵懒", "慵懒松弛"), ("惊讶", "惊讶上扬"),
]
EMOTION_DEGREE = {1: "稍微", 2: "比较", 3: "非常"}
SPEED_MIN, SPEED_MAX = 0.7, 1.4

# ---------------------------------------------------------------- 自然度
# 一个 0~100 的滑杆同时管三件「听起来自然不自然」的事：
#   主模型温度（发音选择多随机）、副声码器温度（气息与齿音的随机性）、段间停顿。
# 70 正好等于旧版默认（温度 0.90 / 副温度 0.90 / 段间 250ms），
# 所以不动滑杆时，行为和改造前完全一致。
NAT_DEFAULT = 70
NAT_TEMP_BASE, NAT_TEMP_STEP = 0.55, 0.005      # 温度 = 0.55 + 0.005×自然度 → 0.55~1.05
NAT_SUB_BASE, NAT_SUB_STEP = 0.55, 0.005        # 同上
NAT_GAP_BASE, NAT_GAP_STEP = 180.0, 1.0         # 段间停顿 ms = 180 + 1.0×自然度 → 180~280


def naturalness_values(nat) -> dict:
    """自然度 → 引擎真参数。越自然 = 温度和停顿都大一点，但都不越过崩坏区。"""
    try:
        n = float(nat)
    except (TypeError, ValueError):
        n = float(NAT_DEFAULT)
    n = min(100.0, max(0.0, n))
    return {
        "temperature": round(NAT_TEMP_BASE + NAT_TEMP_STEP * n, 3),
        "subtalker_temperature": round(NAT_SUB_BASE + NAT_SUB_STEP * n, 3),
        "seg_gap_ms": int(round(NAT_GAP_BASE + NAT_GAP_STEP * n)),
    }


class Cancelled(RuntimeError):
    """用户主动取消了一次推理。"""


def emotion_instruct(emotion: str, strength: int = 2) -> str:
    """把情绪标签翻成 instruct 片段；strength 1/2/3 对应稍微/比较/非常。"""
    emo = (emotion or "").strip()
    if not emo:
        return ""
    word = dict(EMOTIONS).get(emo, emo)
    deg = EMOTION_DEGREE.get(int(strength or 2), "比较")
    return f"用{deg}{word}的语气说话，情绪自然，不要夸张"


def merge_instruct(base: str, emotion: str, strength: int = 2) -> str:
    """音色描述 + 情绪描述合成一条 instruct。"""
    base = (base or "").strip().rstrip("。；;，,")
    emo = emotion_instruct(emotion, strength)
    if not emo:
        return base
    return f"{base}，{emo}" if base else emo


def apply_speed(audio: "np.ndarray", rate: float) -> "np.ndarray":
    """变速不变调。1.0 直接返回；超出 0.7~1.4 的点会被夹住。"""
    try:
        rate = float(rate or 1.0)
    except (TypeError, ValueError):
        return audio
    rate = min(SPEED_MAX, max(SPEED_MIN, rate))
    if abs(rate - 1.0) < 0.01 or audio.size < 2048:
        return audio
    try:
        import librosa

        out = librosa.effects.time_stretch(
            np.asarray(audio, dtype=np.float32), rate=rate)
        return np.asarray(out, dtype=np.float32).reshape(-1)
    except Exception as e:
        log(f"变速失败，按原速输出：{e}")
        return audio


def _apply_seed(seed) -> Optional[int]:
    """把种子灌进 torch 的全局随机数，返回实际生效的种子。

    seed 为空或 0 表示「随机」，此时取一个随机数并返回，方便界面记录复现。
    """
    try:
        import torch
    except Exception:
        return None
    try:
        seed = int(seed or 0)
    except (TypeError, ValueError):
        seed = 0
    if seed <= 0:
        seed = int.from_bytes(os.urandom(4), "big") % 2147483647 + 1
    torch.manual_seed(seed)
    try:
        torch.cuda.manual_seed_all(seed)
    except Exception:
        pass
    try:
        import random
        random.seed(seed)
        np.random.seed(seed % (2 ** 32))
    except Exception:
        pass
    return seed


# ---------------------------------------------------------------- 引擎
class Engine:
    """三合一的 TTS 推理引擎，按需加载模型，切换前自动释放显存。"""

    def __init__(self, config=None):
        self.model = None
        self.mode: Optional[str] = None
        self.dtype_name = ""
        self.attn = ""
        self.load_seconds = 0.0
        self._torch = None
        self._generating = False
        self._config = config
        self._prompt_cache: dict = {}
        # 取消信号：置位后，正在跑的 talker.generate 会在下一个 token 停下
        self._cancel_evt = threading.Event()
        # 段内进度：talker 每步生成都会回调，折算成 0~1 交给队列的进度条
        self._frac_cb = None
        self._frac_base = None       # 本段第一步的 input_ids 长度（含 prompt）
        self._frac_last = 0.0        # 上次上报时间（节流）
        self._frac_est_tok = 1       # 本段预估 token 数
        self._frac_est_sec = 1.0     # 本段预估生成秒数
        self._frac_t0 = 0.0          # 本段开始时间
        # 上一次生成的分段轴：[{text, start, dur}]，字幕导出与「跑完自动存 srt」用
        self.last_segments: list = []

    @property
    def cfg(self):
        """配置对象。宿主没传就自己建一个，只读，不影响界面那一份。"""
        if self._config is None:
            try:
                self._config = Config()
            except Exception:
                self._config = Config(Path(os.devnull))
        return self._config

    # --- 基础 ---
    @property
    def torch(self):
        if self._torch is None:
            import torch
            self._torch = torch
        return self._torch

    def loaded_mode(self) -> Optional[str]:
        return self.mode if self.model is not None else None

    @property
    def generating(self) -> bool:
        """是否正在推理。生成中释放模型会让 torch 在 C++ 层踩空，是闪退的头号原因。"""
        return self._generating

    # --- 取消（任务队列用）---
    def cancel(self):
        """请求中断当前推理。

        置位后：正在跑的 token 循环会在下一步停下（由 _install_cancel_hook 挂的
        StoppingCriteria 生效，实测 0.33s 内返回）；分段循环在每段之间也会检查。
        """
        self._cancel_evt.set()
        log("收到取消请求")

    def clear_cancel(self):
        self._cancel_evt.clear()

    @property
    def cancel_requested(self) -> bool:
        return self._cancel_evt.is_set()

    def _check_cancel(self):
        if self._cancel_evt.is_set():
            raise Cancelled("已取消")

    def _gen_step(self, input_ids):
        """talker 每生成一个 token 调一次：把本段进度折算成 0~1 交给队列进度条。

        token 数和时间两条估算取大者，估算偏保守时曲线也不会僵在 0%；
        上限压到 0.98，最后那一点留给段真正跑完。
        """
        cb = self._frac_cb
        if cb is None:
            return
        try:
            n = int(input_ids.shape[-1])
        except Exception:
            return
        if self._frac_base is None:
            self._frac_base = n
        done = max(0, n - self._frac_base)
        now = time.time()
        if now - self._frac_last < 0.15:      # 0.15s 节流：够顺滑又不刷爆界面
            return
        self._frac_last = now
        by_tok = done / float(max(1, self._frac_est_tok))
        by_time = (now - self._frac_t0) / float(max(0.5, self._frac_est_sec))
        frac = min(0.98, max(by_tok, by_time))
        try:
            cb(frac)
        except Exception:
            pass

    def _install_cancel_hook(self):
        """给 talker.generate 挂一条 StoppingCriteria，让取消能打断 token 循环。

        库的 generate_* 不接受 stopping_criteria，但最终都会走到
        self.model.talker.generate(**talker_kwargs)——那是标准 HF GenerationMixin，
        所以在这里包一层最省事，也不用改第三方库文件。
        """
        try:
            talker = getattr(getattr(self.model, "model", None), "talker", None)
            if talker is None or getattr(talker, "_qf_cancel_hooked", False):
                return
            from transformers import StoppingCriteriaList

            evt = self._cancel_evt
            orig = talker.generate
            eng = self

            class _CancelCriteria:
                def __call__(self, input_ids, scores, **kw):
                    if evt.is_set():
                        return True
                    eng._gen_step(input_ids)      # 顺带报段内进度
                    return False

            def _wrapped(*args, **kwargs):
                crit = list(kwargs.get("stopping_criteria") or [])
                crit.append(_CancelCriteria())
                kwargs["stopping_criteria"] = StoppingCriteriaList(crit)
                return orig(*args, **kwargs)

            talker.generate = _wrapped
            talker._qf_cancel_hooked = True
            log("取消钩子已挂载（stopping_criteria）")
        except Exception:
            log("取消钩子挂载失败（不影响生成）：\n" + traceback.format_exc())

    def unload(self, note: Optional[Callable[[str], None]] = None) -> bool:
        if self.model is None:
            return True
        if self._generating:
            log("拒绝释放模型：正在生成中")
            if note:
                note("正在生成，等这次结束再释放显存")
            return False
        prev = self.mode
        self.model = None
        self.mode = None
        self.dtype_name = ""
        self.attn = ""
        import gc
        gc.collect()
        try:
            t = self.torch
            if t.cuda.is_available():
                t.cuda.empty_cache()
                t.cuda.ipc_collect()
        except Exception:
            pass
        log(f"已释放模型：{prev}")
        if note:
            note(f"已释放 {prev} 模型，显存清零")
        return True

    def load(self, mode: str, note: Optional[Callable[[str], None]] = None):
        """按需加载；同模式直接复用。"""
        if self.model is not None and self.mode == mode:
            return self.model

        if self.mode and self.mode != mode:
            log(f"切换模型 {self.mode} -> {mode}，先释放显存")
            self.unload()

        path = model_path(mode)
        if path is None:
            raise ValueError(f"未知模式：{mode}")
        if not (path / "config.json").exists():
            raise FileNotFoundError(
                f"模型文件缺失：{path}\n请把 Qwen3-TTS 模型文件夹放回 models 目录，名称可以自定义。")

        if note:
            note(f"正在加载「{mode}」模型…（首次约 10~30 秒）")

        t0 = time.time()
        torch = self.torch
        from qwen_tts import Qwen3TTSModel

        use_cuda = torch.cuda.is_available() and os.environ.get("QWENTTS_DEVICE", "").lower() != "cpu"
        dtype = torch.float32
        if use_cuda:
            try:
                free_b, _total_b = torch.cuda.mem_get_info()
                free_gb = free_b / 1024 ** 3
                if free_gb < 3.4:
                    raise RuntimeError(
                        f"显存不足：当前仅剩 {free_gb:.1f} GB，加载 1.7B 模型至少需要约 4 GB。\n"
                        "请先关闭其他占用显存的程序（例如仍在运行的旧 WebUI、视频/绘图软件），"
                        "或点左侧「释放显存」后再试。")
            except RuntimeError:
                raise
            except Exception:
                pass
            dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16

        # FlashAttention 2 的内核只覆盖 Ampere(8.0) 及更新的架构。
        # 老卡（10/16/20 系）能 import 成功，但一生成就抛
        # "FlashAttention only supports Ampere GPUs or newer"，所以这里按算力判断，
        # 不再只看 import 是否成功。
        attn = "sdpa"
        if use_cuda:
            try:
                cap = tuple(torch.cuda.get_device_capability(0))
            except Exception:
                cap = (0, 0)
            if cap >= (8, 0):
                try:
                    import flash_attn  # noqa: F401
                    attn = "flash_attention_2"
                except Exception:
                    attn = "sdpa"
            else:
                log(f"显卡算力 {cap[0]}.{cap[1]} 低于 Ampere(8.0)，跳过 FlashAttention，使用 sdpa")

        log(f"加载 {mode} | dtype={dtype} | attn={attn} | cuda={use_cuda}")
        self.model = Qwen3TTSModel.from_pretrained(
            str(path),
            device_map="cuda" if use_cuda else "cpu",
            attn_implementation=attn,
            dtype=dtype,
            local_files_only=True,
        )
        self.mode = mode
        self.dtype_name = str(dtype).replace("torch.", "")
        self.attn = attn
        self.load_seconds = time.time() - t0
        self._install_cancel_hook()
        log(f"{mode} 加载完成，用时 {self.load_seconds:.1f}s")
        if note:
            note(f"「{mode}」模型就绪（{self.dtype_name} / {attn} / {self.load_seconds:.1f}s）")
        return self.model

    # --- 生成---
    def _gen_kwargs(self, params: dict) -> dict:
        mapping = {
            "temperature": float,
            "top_p": float,
            "top_k": int,
            "repetition_penalty": float,
            "max_new_tokens": int,
            # 副声码器（sub-talker）采样：决定气息、齿音、音质细节的随机性。
            # 12Hz qwen3-tts-tokenizer-v2 才吃这几个参数，主模型是 25Hz 时会被忽略。
            "subtalker_temperature": float,
            "subtalker_top_p": float,
            "subtalker_top_k": int,
        }
        out = {"do_sample": True}
        for k, cast in mapping.items():
            v = params.get(k)
            if v is not None:
                try:
                    out[k] = cast(v)
                except (TypeError, ValueError):
                    pass
        return out

    def generate(self, mode: str, payload: dict, params: dict,
                 note: Optional[Callable[[str], None]] = None,
                 seed: Optional[int] = None,
                 progress: Optional[Callable[[int, int], None]] = None,
                 frac: Optional[Callable[[int, int, float], None]] = None,
                 ) -> tuple[np.ndarray, int]:
        """对外入口：加一把“正在推理”的锁，防止界面在推理途中释放模型导致原生崩溃。

        frac(i, n, f)：第 i/n 段的段内进度 f(0~1)，由 talker 每步生成回调给出，
        队列页的进度条靠它做出真正的实时百分比。
        """
        if self._generating:
            raise RuntimeError("上一次生成还没结束，请稍候。")
        # 先换模型再上锁：切模式时 load() 要释放旧模型，上了锁就释放不掉（会双份占显存）
        self.load(mode, note)
        self._generating = True
        self._cancel_evt.clear()      # 上一次的取消标记不能带到这一次
        try:
            return self._generate_impl(mode, payload, params, note, seed=seed,
                                       progress=progress, frac=frac)
        finally:
            self._frac_cb = None
            self._generating = False

    def generate_candidates(self, mode: str, payload: dict, params: dict, count: int = 1,
                            base_seed: int = 0,
                            note: Optional[Callable[[str], None]] = None) -> list[dict]:
        """一次出多张候选：种子从 base_seed 起逐张 +1。

        模型只加载一次、只留一路推理（_generating 全程为 True），
        返回 [{audio, sr, seed, audio_sec, gen_sec}, ...]，采用由界面决定。
        """
        if self._generating:
            raise RuntimeError("上一次生成还没结束，请稍候。")
        count = max(1, min(8, int(count or 1)))
        # 同上：先切模型（可能要释放显存），再置推理守卫
        self.load(mode, note)
        self._generating = True
        out: list[dict] = []
        try:
            base = int(base_seed or 0)
            if base <= 0:
                base = int.from_bytes(os.urandom(4), "big") % 2147483647 + 1
            for i in range(count):
                seed = (base + i) % 2147483647 or 1
                if note and count > 1:
                    note(f"第 {i + 1}/{count} 张候选（种子 {seed}）…")
                audio, sr = self._generate_impl(mode, payload, params, note, seed=seed)
                out.append({
                    "audio": audio, "sr": sr, "seed": seed,
                    "audio_sec": len(audio) / float(sr or 1),
                    "gen_sec": getattr(self, "last_seconds", 0.0),
                })
                if note and count > 1:
                    note(f"已完成 {i + 1}/{count} 张")
            return out
        finally:
            self._generating = False

    def solidify(self, lib, wav_path: str, spoken_text: str, name: str, desc: str,
                 lang: str, seed: int, source: str, quality: str = "icl"):
        """把一次满意的生成结果固化成「我的音色」。

        只做三件事：音频入库（复制）、写 voice.json（带种子与来源）、
        把 prompt.pt 的路径预期留给第一次调用时自动落盘——固化本身不加载
        Base 模型，不会打断当前模式，也不会白占 10~30 秒。
        """
        import json as _json

        sample = lib.add_audio(wav_path)
        sample.text = (spoken_text or "")[:500]
        head = f"种子 {seed} · {source}" if seed else source
        full_desc = (head + " ｜ " + (desc or "")).strip()
        voice = lib.create(name, full_desc, lang, [sample], main=sample.file)

        # 额外字段（Voice 类不认识的键会被忽略，但会原样保留在 json 里）
        f = Path(voice.folder) / "voice.json"
        try:
            data = _json.loads(f.read_text(encoding="utf-8"))
            data.update({"seed": int(seed or 0), "source": source, "quality": quality})
            f.write_text(_json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            log("固化附加信息写入失败：\n" + traceback.format_exc())
        log(f"已固化为我的音色：{name}（种子 {seed}，{source}）")
        return voice

    def _clone_prompt(self, ref_wav: str, ref_text: str, x_vector_only: bool,
                      cache_path: Optional[Path] = None):
        """克隆提示只算一次（参考音频编码 + 说话人向量），分段时反复复用。

        既保证各段音色出自同一份参考特征、少跳动，也省掉 N-1 次参考编码。
        cache_path 指向 voice 目录时，特征会落盘成 prompt.pt：下次用这个声音
        直接读盘，不用再编码参考音频（这就是「固化音色」省时间的那一半）。
        """
        key = (str(ref_wav), ref_text or "", bool(x_vector_only))
        hit = self._prompt_cache.get(key)
        if hit is not None:
            return hit

        # 1) 有落盘特征就校验后用，校验不过就重建（参考文本 / 模式变了必须重算）
        if cache_path is not None and Path(cache_path).exists():
            try:
                import hashlib
                import json as _json
                import torch
                from qwen_tts.inference.qwen3_tts_model import VoiceClonePromptItem

                meta_f = Path(cache_path).with_suffix(".meta.json")
                meta = {}
                if meta_f.exists():
                    meta = _json.loads(meta_f.read_text(encoding="utf-8"))
                want = {
                    "x_vector_only": bool(x_vector_only),
                    "ref_text": (ref_text or ""),
                    "ref_hash": self._file_hash(ref_wav),
                }
                stale = [k for k in want if meta.get(k) != want[k]]
                if stale:
                    log(f"固化的声音特征与当前设置不一致（{','.join(stale)}），重新编码")
                else:
                    blob = torch.load(str(cache_path), map_location="cpu", weights_only=False)
                    item = VoiceClonePromptItem(
                        ref_code=blob.get("ref_code"),
                        ref_spk_embedding=blob.get("ref_spk_embedding"),
                        x_vector_only_mode=bool(blob.get("x_vector_only_mode")),
                        icl_mode=bool(blob.get("icl_mode")),
                        ref_text=blob.get("ref_text"),
                    )
                    prompt = [item]
                    self._prompt_cache.clear()
                    self._prompt_cache[key] = prompt
                    log(f"读取已固化的声音特征：{cache_path}")
                    return prompt
            except Exception:
                log("声音特征读取失败，改为重新编码：\n" + traceback.format_exc())

        # 2) 现算
        prompt = self.model.create_voice_clone_prompt(
            ref_audio=str(ref_wav),
            ref_text=(ref_text or None),
            x_vector_only_mode=bool(x_vector_only),
        )
        self._prompt_cache.clear()
        self._prompt_cache[key] = prompt

        # 3) 顺手落盘，下次不用再算
        if cache_path is not None and prompt:
            try:
                import json as _json
                import torch

                it = prompt[0]
                Path(cache_path).parent.mkdir(parents=True, exist_ok=True)
                torch.save({
                    "ref_code": None if it.ref_code is None else it.ref_code.detach().cpu(),
                    "ref_spk_embedding": it.ref_spk_embedding.detach().cpu(),
                    "x_vector_only_mode": bool(it.x_vector_only_mode),
                    "icl_mode": bool(it.icl_mode),
                    "ref_text": it.ref_text,
                }, str(cache_path))
                # 校验信息：换了参考文本 / 换了模式，下次必须重建而不是沿用
                Path(cache_path).with_suffix(".meta.json").write_text(_json.dumps({
                    "x_vector_only": bool(x_vector_only),
                    "ref_text": (ref_text or ""),
                    "ref_hash": self._file_hash(ref_wav),
                }, ensure_ascii=False, indent=2), encoding="utf-8")
                log(f"声音特征已固化：{cache_path}")
            except Exception:
                log("声音特征落盘失败（不影响本次生成）：\n" + traceback.format_exc())
        return prompt

    @staticmethod
    def _file_hash(path) -> str:
        """参考音频内容指纹，用来判断固化特征是否还对得上这段音频。"""
        import hashlib

        h = hashlib.sha1()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        return h.hexdigest()[:16]

    @staticmethod
    def _voice_quality(vid) -> str:
        """读固化时选的质量档（icl / xvector），读不到就当 icl。"""
        import json as _json

        f = STUDIO_DIR / "voices" / str(vid) / "voice.json"
        try:
            return str(_json.loads(f.read_text(encoding="utf-8")).get("quality") or "icl")
        except Exception:
            return "icl"

    def _seg_kwargs(self, kwargs: dict, seg: str) -> dict:
        """按这一段的预估时长算 token 预算，不再让所有段共用 4096。"""
        out = dict(kwargs)
        cap = int(out.get("max_new_tokens") or 4096)
        want = int(estimate_seconds(seg) * 13 * 1.45) + 96
        out["max_new_tokens"] = int(min(cap, max(256, want)))
        return out

    def _arm_frac(self, i: int, n: int, seg_text: str, frac):
        """本段开跑：挂好段内进度回调与预算，进度条从这一段的 0% 开始走。"""
        self._frac_base = None
        self._frac_last = 0.0
        self._frac_t0 = time.time()
        est_audio = estimate_seconds(seg_text)
        self._frac_est_tok = max(16, int(est_audio * _TOK_PER_SEC))
        self._frac_est_sec = max(1.0, est_audio * _GEN_RTF)
        self._frac_cb = (lambda f: frac(i, n, f)) if frac else None

    def _synth(self, mode: str, text: str, payload: dict, kwargs: dict, prompt) -> tuple[np.ndarray, int]:
        language = payload.get("language") or "Auto"
        # 情绪拼进 instruct：声音设计 / 精品音色两个模型有这个通道
        instruct = merge_instruct(payload.get("instruct") or "",
                                  payload.get("emotion") or "",
                                  payload.get("emotion_strength", 2))
        if mode == "声音设计":
            wavs, sr = self.model.generate_voice_design(
                text=text, language=language,
                instruct=instruct,
                **kwargs,
            )
        elif mode == "语音克隆":
            wavs, sr = self.model.generate_voice_clone(
                text=text, language=language,
                voice_clone_prompt=prompt,
                **kwargs,
            )
        elif mode == "精品音色":
            wavs, sr = self.model.generate_custom_voice(
                text=text, language=language,
                speaker=payload.get("speaker") or "Vivian",
                instruct=(instruct or None),
                **kwargs,
            )
        else:
            raise ValueError(f"未知模式：{mode}")
        if not wavs:
            raise RuntimeError("模型没有返回音频，请重试或调整文本。")
        return np.asarray(wavs[0], dtype=np.float32).reshape(-1), int(sr)

    def _generate_impl(self, mode: str, payload: dict, params: dict,
                       note: Optional[Callable[[str], None]] = None,
                       seed: Optional[int] = None,
                       progress: Optional[Callable[[int, int], None]] = None,
                       frac: Optional[Callable[[int, int, float], None]] = None,
                       ) -> tuple[np.ndarray, int]:
        self.load(mode, note)
        # 种子必须在任何采样发生之前灌进去；None / 0 = 随机，但会把实际种子记下来
        self.last_seed = _apply_seed(seed)
        kwargs = self._gen_kwargs(params)
        text = (payload.get("text") or "").strip()
        if not text:
            raise ValueError("文本为空，请输入要合成的文字。")

        t0 = time.time()
        self._check_cancel()

        # 克隆提示一次性建好，所有段共用同一个 prompt
        prompt = None
        if mode == "语音克隆":
            ref_path = payload.get("ref_audio")
            if not ref_path:
                raise ValueError("请先选择或录制一段参考音频。")
            ref_wav = normalize_ref_audio(ref_path)
            ref_text = (payload.get("ref_text") or "").strip()
            # 显式开关优先；没给才按「有没有参考文本」隐式判断
            xv = payload.get("x_vector_only")
            x_vector_only = (not ref_text) if xv is None else bool(xv)
            if x_vector_only:
                ref_text = ""
            cache_file = None
            vid = payload.get("voice_id")
            if vid:
                # ICL / x-vector 各存一份，来回切也不会互相覆盖、反复重算
                cache_file = STUDIO_DIR / "voices" / str(vid) / (
                    "prompt_xv.pt" if x_vector_only else "prompt_icl.pt")
                # 固化时选的「质量档」在这里生效：x-vector 档只取音色向量，不用参考文本
                if self._voice_quality(vid) == "xvector" and not x_vector_only:
                    x_vector_only = True
                    ref_text = ""
                    cache_file = STUDIO_DIR / "voices" / str(vid) / "prompt_xv.pt"
            log(f"克隆模式：{'零样本 x-vector' if x_vector_only else 'ICL 高质量'} | 参考音频 {ref_wav}")
            if note:
                note("正在提取参考音频特征…")
            prompt = self._clone_prompt(ref_wav, ref_text, x_vector_only, cache_file)

        # 长文本 → 分段
        try:
            chunk_on = bool(self.cfg.get("chunk_enabled", True))
            chunk_chars = int(self.cfg.get("chunk_chars", 120) or 120)
            threshold = int(self.cfg.get("chunk_threshold", 150) or 150)
            # 自然度决定段间停顿（payload 显式给的优先，其次配置，最后旧默认 250ms）
            gap_ms = int(payload.get("seg_gap_ms")
                         or self.cfg.get("seg_gap_ms", 250) or 0)
        except Exception:
            chunk_on, chunk_chars, threshold, gap_ms = True, 120, 150, 250

        segs = split_text(text, chunk_chars) if (chunk_on and len(text) > threshold) else [text]
        if not segs:
            segs = [text]

        seg_rec: list = []      # [(文本, 该段音频秒数)]，字幕导出靠它还原每段时长
        if len(segs) == 1:
            if note:
                note("推理中…")
            if progress:
                progress(0, 1)
            self._arm_frac(0, 1, text, frac)
            audio, sr = self._synth(mode, text, payload, kwargs, prompt)
            self._check_cancel()
            seg_rec.append((text, len(audio) / float(sr or 1)))
        else:
            log(f"长文本分段：{len(text)} 字 → {len(segs)} 段（每段 ≤{chunk_chars} 字，段间 {gap_ms}ms）")
            if note:
                note(f"长文本 {len(text)} 字，分 {len(segs)} 段生成…")
            parts: list = []
            sr = 0
            for i, seg in enumerate(segs, 1):
                self._check_cancel()
                if progress:
                    progress(i - 1, len(segs))
                self._arm_frac(i - 1, len(segs), seg, frac)
                if note:
                    note(f"第 {i}/{len(segs)} 段（{len(seg)} 字）…")
                seg_kw = self._seg_kwargs(kwargs, seg)
                a, sr = self._synth(mode, seg, payload, seg_kw, prompt)
                self._check_cancel()
                if progress:
                    progress(i, len(segs))
                est = estimate_seconds(seg)
                dur = len(a) / float(sr or 1)
                # 时长离预估太远 = 这段大概率崩了（吞字 / 拖长 / 语言乱串）
                if a.size == 0 or dur < est * 0.45 or dur > est * 2.6:
                    log(f"第 {i} 段时长异常 {dur:.1f}s（预估 {est:.1f}s），降随机性重生成")
                    retry = dict(seg_kw)
                    retry["temperature"] = max(0.3, float(retry.get("temperature", 0.9)) * 0.8)
                    retry["repetition_penalty"] = min(
                        1.5, float(retry.get("repetition_penalty", 1.05)) + 0.08)
                    try:
                        b, sr2 = self._synth(mode, seg, payload, retry, prompt)
                        bdur = len(b) / float(sr2 or 1)
                        if b.size and abs(bdur - est) < abs(dur - est):
                            a, sr = b, sr2
                            log(f"第 {i} 段重生成成功：{dur:.1f}s → {bdur:.1f}s")
                    except Exception as e:
                        log(f"第 {i} 段重生成失败，沿用原结果：{e}")
                parts.append(a)
                seg_rec.append((seg, len(a) / float(sr or 1)))
            audio = concat_audio(parts, int(sr), gap_ms=gap_ms)

        audio = np.asarray(audio, dtype=np.float32).reshape(-1)

        # 语速：变速不变调，放在归一化之前做（拉伸会改变峰值）
        speed = payload.get("speed")
        try:
            speed = float(speed if speed is not None else 1.0)
        except (TypeError, ValueError):
            speed = 1.0
        if abs(speed - 1.0) >= 0.01:
            before = len(audio) / float(sr or 1)
            audio = apply_speed(audio, speed)
            log(f"语速 {speed:.2f}×：{before:.2f}s → {len(audio) / float(sr or 1):.2f}s")

        # 整体峰值归一到 -1 dBFS，拼接与重生成都可能在接缝处冲高
        peak = float(np.max(np.abs(audio))) if audio.size else 0.0
        if peak > 0.891:
            audio = (audio * (0.891 / peak)).astype(np.float32)

        self.last_seconds = time.time() - t0

        # 每段的时间轴（语速会整体压缩，字幕跟着一起缩，才不会声画不对）
        rate = speed if abs(speed - 1.0) >= 0.01 else 1.0
        gap_sec = (gap_ms / 1000.0) / rate if len(seg_rec) > 1 else 0.0
        t = 0.0
        timeline = []
        for txt, sec in seg_rec:
            dur = sec / rate
            timeline.append({"text": txt, "start": round(t, 3), "dur": round(dur, 3)})
            t += dur + gap_sec
        self.last_segments = timeline

        if note:
            note(f"生成完成，用时 {self.last_seconds:.1f}s / 音频 {len(audio) / float(sr):.1f}s")
        log(f"生成完成 mode={mode} 用时={self.last_seconds:.1f}s 采样率={sr} "
            f"时长={len(audio)/float(sr):.2f}s 段数={len(segs)}")
        return audio, int(sr)

    # --- 保存/导出 ---
    @staticmethod
    def save_wav(audio: np.ndarray, sr: int, out_dir: str, mode: str, tag: str = "") -> str:
        import soundfile as sf
        d = Path(out_dir)
        d.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        base = f"{stamp}_{mode}" + (f"_{tag}" if tag else "")
        path = d / f"{base}.wav"
        i = 2
        while path.exists():
            path = d / f"{base}_{i}.wav"
            i += 1
        sf.write(str(path), np.clip(audio, -1.0, 1.0), sr, subtype="PCM_16")
        return str(path)

    @staticmethod
    def export_mp3(wav_path: str, bitrate: str = "320k") -> str:
        """老接口保留：把现成的 wav 转 MP3（内部走真 ffmpeg）。"""
        src = Path(wav_path)
        return export_audio_file(str(src), str(src.with_suffix("")), "mp3", bitrate=bitrate)


# ---------------------------------------------------------------- 导出（真音质）
# 模型原生就是 24 kHz / 单声道。这里做的是「怎么把这段 24k 音频交付出去」：
#   位深（24/16）、无损压缩（FLAC）、有损码率（MP3 走 libmp3lame 真 320k）、
#   采样率（只解决播放器兼容，不会变出细节）、响度（ffmpeg loudnorm 两遍法，真 EBU R128）。
EXPORT_FORMATS = [
    ("wav24", "WAV 24-bit", "无损保真，个别二创平台不吃 24bit 时才换 16bit"),
    ("wav16", "WAV 16-bit", "兼容性最好，体积是 24bit 的三分之二"),
    ("flac24", "FLAC 24-bit", "无损压缩，体积约一半，剪辑软件都认"),
    ("mp3", "MP3", "通用格式；码率越高越接近原始，320k 是能听的上限"),
]
MP3_BITRATES = [("320k", "320 kbps"), ("256k", "256 kbps"), ("192k", "192 kbps")]
SAMPLE_RATES = [(0, "24 kHz 原生"), (44100, "44.1 kHz"), (48000, "48 kHz")]
LOUDNESS_PRESETS = [("off", "原样（不动响度）"), ("-16", "播客 −16 LUFS"),
                    ("-14", "视频 −14 LUFS"), ("-23", "广播 −23 LUFS")]
PEAK_PRESETS = [(-1.0, "−1 dBTP"), (-2.0, "−2 dBTP")]

_EXT = {"wav24": ".wav", "wav16": ".wav", "flac24": ".flac", "mp3": ".mp3"}


def find_ffmpeg() -> Optional[str]:
    """找一个能用的 ffmpeg：优先工程 bin\\，其次环境变量、常见安装位置、PATH。"""
    cands = []
    env = os.environ.get("QWENTTS_FFMPEG")
    if env:
        cands.append(Path(env))
    cands += [FFMPEG,
              Path(r"C:\Users\hu\tools\ffmpeg\bin\ffmpeg.exe"),
              Path(r"C:\Program Files\ffmpeg\bin\ffmpeg.exe")]
    for c in cands:
        try:
            if c.exists() and c.stat().st_size > 0:
                return str(c)
        except OSError:
            pass
    try:
        from shutil import which

        return which("ffmpeg")
    except Exception:
        return None


def ffmpeg_path() -> Optional[str]:
    """带缓存：一次导出不会反复找。"""
    global _FFMPEG_CACHE
    if _FFMPEG_CACHE is None:
        _FFMPEG_CACHE = find_ffmpeg() or ""
    return _FFMPEG_CACHE or None


_FFMPEG_CACHE = None


def estimate_export_bytes(sec: float, fmt: str, sr: int, bitrate: str = "320k") -> int:
    """估算成品体积，给导出面板显示「约 x MB」用。"""
    sec = max(0.0, float(sec or 0))
    try:
        kbps = int(str(bitrate).rstrip("k"))
    except ValueError:
        kbps = 320
    if fmt == "mp3":
        return int(sec * kbps * 1000 / 8)
    if fmt == "wav16":
        return int(sec * sr * 2)
    if fmt == "flac24":
        return int(sec * sr * 3 * 0.55)      # 语音内容 FLAC 一般压到 5~6 成
    return int(sec * sr * 3)


def _loudnorm_pass1(ff: str, src: str, target_i: float, tp: float) -> dict:
    """第一遍：只测，不改文件，把实测值取回来给第二遍线性化用。"""
    cmd = [ff, "-hide_banner", "-nostats", "-i", src,
           "-af", f"loudnorm=I={target_i}:TP={tp}:LRA=11:print_format=json",
           "-f", "null", "-"]
    p = _run_hidden(cmd, timeout=300)
    text = (p.stderr or "") + (p.stdout or "")
    i = text.rfind("{")
    j = text.rfind("}")
    if i < 0 or j <= i:
        raise RuntimeError("响度测量失败：ffmpeg 没有返回测量数据")
    data = json.loads(text[i:j + 1])
    if not data.get("input_i") or float(data["input_i"]) < -60:
        raise RuntimeError("这段音频太安静，无法测量响度，已按原样输出")
    return data


def _resample_local(audio: np.ndarray, sr: int, target: int) -> np.ndarray:
    """没有 ffmpeg 时的兜底重采样（soxr 品质，librosa 自带）。"""
    if not target or target == sr:
        return audio
    try:
        import librosa

        out = librosa.resample(np.asarray(audio, dtype=np.float32),
                               orig_sr=int(sr), target_sr=int(target),
                               res_type="soxr_hq")
        return np.asarray(out, dtype=np.float32).reshape(-1)
    except Exception as e:
        log(f"重采样失败，保持原生采样率：{e}")
        return audio


def export_audio(audio: np.ndarray, sr: int, out_dir, base_name: str,
                 fmt: str = "wav24", bitrate: str = "320k", sample_rate: int = 0,
                 loudness: str = "off", peak_db: float = -1.0,
                 note: Optional[Callable[[str], None]] = None) -> str:
    """把一段音频按「格式 + 采样率 + 响度 + 峰值」导出成成品文件，返回路径。

    - WAV/FLAC 且不动采样率与响度：直接 soundfile 写，不经过 ffmpeg（最快最稳）。
    - 需要 MP3 / 重采样 / 响度归一：走 ffmpeg；找不到 ffmpeg 时降级并如实提示。
    """
    import soundfile as sf

    d = Path(out_dir)
    d.mkdir(parents=True, exist_ok=True)
    ext = _EXT.get(fmt, ".wav")
    name = re.sub(r'[\\/:*?"<>|]+', "_", (base_name or "audio").strip()) or "audio"
    path = d / f"{name}{ext}"
    k = 2
    while path.exists():
        path = d / f"{name}_{k}{ext}"
        k += 1

    data = np.clip(np.asarray(audio, dtype=np.float32).reshape(-1), -1.0, 1.0)
    subtypes = {"wav24": "PCM_24", "wav16": "PCM_16", "flac24": "PCM_24"}
    want_sr = int(sample_rate or 0)
    # MP3 的硬限制：MPEG-2 LSF（≤24 kHz）单声道最高只有 160 kbps，
    # 24 kHz 下写 320k 会被编码器静默压到 160k。要高码率必须先把采样率升到 44.1 kHz。
    if fmt == "mp3":
        try:
            kbps = int(str(bitrate).rstrip("k"))
        except ValueError:
            kbps = 320
        if kbps > 160 and int(sr) < 32000 and not want_sr:
            want_sr = 44100
            if note:
                note("MP3 高码率需要 44.1 kHz：24 kHz 的 MP3 上限只有 160 kbps，已自动升采样")
    need_resample = bool(want_sr and want_sr != int(sr))
    need_loud = str(loudness or "off") not in ("off", "", "0")
    ff = ffmpeg_path()

    # ① 纯写盘：不加响度、不动采样率、不是 MP3
    if fmt in subtypes and not need_loud and not need_resample:
        sf.write(str(path), data, int(sr), subtype=subtypes[fmt])
        return str(path)

    # ② 没有 ffmpeg：本地重采样后写盘，响度只能放弃（并如实说清楚）
    if ff is None:
        if need_loud and note:
            note("没找到 ffmpeg，响度归一已跳过（放一个 ffmpeg.exe 到 bin\\ 即可启用）")
        data2 = _resample_local(data, int(sr), want_sr)
        out_sr = want_sr or int(sr)
        if fmt == "mp3":
            try:
                sf.write(str(path), data2, int(out_sr), format="MP3")
                if note:
                    note("没有 ffmpeg，MP3 走内置编码器，码率约 96 kbps（明显低于 320k）")
                return str(path)
            except Exception as e:
                raise RuntimeError(f"MP3 导出失败：{e}（把 ffmpeg.exe 放到 bin\\ 就能导出真 320k）")
        sf.write(str(path), data2, int(out_sr), subtype=subtypes.get(fmt, "PCM_24"))
        return str(path)

    # ③ 走 ffmpeg：先落一个临时 24bit wav，再按需滤镜 + 编码
    tmp = Path(tempfile.mkdtemp(prefix="qwenTTS_export_")) / "src.wav"
    try:
        sf.write(str(tmp), data, int(sr), subtype="PCM_24")
        filters = []
        if need_loud:
            meas = _loudnorm_pass1(ff, str(tmp), float(loudness), float(peak_db))
            filters.append(
                f"loudnorm=I={float(loudness)}:TP={float(peak_db)}:LRA=11"
                f":measured_I={meas['input_i']}:measured_LRA={meas['input_lra']}"
                f":measured_TP={meas['input_tp']}:measured_thresh={meas['input_thresh']}"
                f":offset={meas.get('target_offset', 0)}:linear=true:print_format=summary")
        if need_resample or need_loud:
            # loudnorm 内部会升到 192 kHz，必须在链路最后把采样率拉回来，
            # 否则成品是 192k（体积直接三倍，播放器还可能不认）。
            # 注意别用 resampler=soxr：gyan.dev 这份 ffmpeg 没编 soxr，开了就零字节输出。
            filters.append(f"aresample={want_sr or int(sr)}")
        cmd = [ff, "-y", "-hide_banner", "-nostats", "-i", str(tmp)]
        if filters:
            cmd += ["-af", ",".join(filters)]
        if fmt == "mp3":
            cmd += ["-c:a", "libmp3lame", "-b:a", str(bitrate)]
        elif fmt == "flac24":
            cmd += ["-c:a", "flac", "-sample_fmt", "s32", "-compression_level", "5"]
        elif fmt == "wav16":
            cmd += ["-c:a", "pcm_s16le"]
        else:
            cmd += ["-c:a", "pcm_s24le"]
        cmd += [str(path)]
        p = _run_hidden(cmd, timeout=600)
        if not path.exists() or path.stat().st_size == 0:
            raise RuntimeError(f"导出失败：{(p.stderr or '')[-400:]}")
        return str(path)
    finally:
        try:
            tmp.unlink()
            tmp.parent.rmdir()
        except OSError:
            pass


def export_audio_file(src_wav: str, dst_base: str, fmt: str = "mp3",
                      bitrate: str = "320k", sample_rate: int = 0,
                      loudness: str = "off", peak_db: float = -1.0) -> str:
    """把已有 wav 文件转成目标格式（作品库里的「转 MP3」用）。"""
    import soundfile as sf

    data, sr = sf.read(str(src_wav), always_2d=False)
    return export_audio(data, int(sr), str(Path(dst_base).parent),
                        Path(dst_base).name, fmt=fmt, bitrate=bitrate,
                        sample_rate=sample_rate, loudness=loudness, peak_db=peak_db)


# ---------------------------------------------------------------- 字幕（SRT / VTT）
# 分段合成天生就有「第几段 + 每段多长」，把它写成时间轴就是字幕，
# 不用再听一遍音频去对时间。语速已经在 last_segments 里折进去了。
_CUE_BREAK = "，。！？；：、,.!?;:…）)」』】 \n"


def _split_cue(text: str, max_chars: int = 26) -> list:
    """把一段长文按标点切成不超过 max_chars 的小句（字幕屏太长的行不好读）。"""
    out, cur = [], ""
    for ch in text:
        cur += ch
        if ch in _CUE_BREAK and len(cur) >= max(8, max_chars * 0.5):
            out.append(cur.strip())
            cur = ""
        elif len(cur) >= max_chars:
            out.append(cur.strip())
            cur = ""
    if cur.strip():
        out.append(cur.strip())
    out = [p for p in out if p]
    return out or [text.strip()]


def build_cues(segments: list, max_chars: int = 26) -> list:
    """[{text,start,dur}] → [(起, 止, 文本)]，按时长按字数比例切。"""
    cues = []
    for seg in segments or []:
        txt = (seg.get("text") or "").strip()
        if not txt:
            continue
        try:
            start = float(seg.get("start") or 0.0)
            dur = float(seg.get("dur") or 0.0)
        except (TypeError, ValueError):
            start, dur = 0.0, 0.0
        if dur <= 0:
            dur = max(0.6, len(txt) / 4.6)
        pieces = _split_cue(txt, max_chars) if len(txt) > max_chars else [txt]
        total = sum(len(p) for p in pieces) or 1
        t = start
        for p in pieces:
            d = max(0.35, dur * len(p) / total)
            cues.append((t, t + d, p))
            t += dur * len(p) / total
    return cues


def _ts(sec: float, sep: str = ",") -> str:
    sec = max(0.0, float(sec or 0.0))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    if ms >= 1000:
        ms = 999
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{ms:03d}"


def build_srt(segments: list, max_chars: int = 26) -> str:
    lines = []
    for i, (a, b, txt) in enumerate(build_cues(segments, max_chars), 1):
        lines.append(str(i))
        lines.append(f"{_ts(a)} --> {_ts(b)}")
        lines.append(txt)
        lines.append("")
    return "\n".join(lines)


def build_vtt(segments: list, max_chars: int = 26) -> str:
    lines = ["WEBVTT", ""]
    for a, b, txt in build_cues(segments, max_chars):
        lines.append(f"{_ts(a, '.')} --> {_ts(b, '.')}")
        lines.append(txt)
        lines.append("")
    return "\n".join(lines)


def write_subtitle(path: str, segments: list, fmt: str = "srt") -> str:
    """写到 path（后缀按 fmt 纠正），返回真实写入的路径。"""
    p = Path(path)
    if p.suffix.lower() != "." + fmt:
        p = p.with_suffix("." + fmt)
    p.parent.mkdir(parents=True, exist_ok=True)
    body = build_vtt(segments) if fmt.lower() == "vtt" else build_srt(segments)
    p.write_text(body, encoding="utf-8-sig")     # 带 BOM，剪映/PR 导入不乱码
    return str(p)


def one_cue(text: str, dur: float) -> list:
    """没有分段信息时（老作品 / 单页生成）拿整段文本兜一条字幕。"""
    t = (text or "").strip()
    d = float(dur or 0.0)
    if d <= 0:                      # 时长探不到就按中文语速估，别写出 0 秒字幕
        d = max(0.6, len(t) / 4.6)
    return [{"text": t, "start": 0.0, "dur": d}]


if __name__ == "__main__":
    # 命令行自测：加载精品音色模型生成一小段
    eng = Engine()
    wav, sr = eng.generate("精品音色", {"text": "你好，这是 Qwen3-TTS 桌面版的自检音频。", "language": "Chinese",
                                     "speaker": "Vivian"}, {"temperature": 0.9})
    out = eng.save_wav(wav, sr, str(ROOT / "outputs"), "自检")
    print("OK", out, sr, f"{len(wav)/sr:.2f}s")
