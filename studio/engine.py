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


def log(msg: str) -> None:
    """同时写控制台与日志文件（窗口模式下没有控制台）。"""
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        STUDIO_DIR.mkdir(parents=True, exist_ok=True)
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
    "top_p": 1.0,
    "top_k": 50,
    "repetition_penalty": 1.05,
    "max_new_tokens": 4096,
    # 长文本分段：超过 chunk_threshold 字就切成 chunk_chars 字以内逐段生成再接起来。
    # 这两个值是「每段字数」和「触发阈值」，不是总长度上限，一万字也照切。
    "chunk_enabled": True,
    "chunk_chars": 120,
    "chunk_threshold": 150,
    "seg_gap_ms": 250,
    "github_stars": "14.9K",
    "last_mode": "声音设计",
    "window": [1240, 830],
}


class Config:
    def __init__(self, path: Path = STUDIO_DIR / "config.json"):
        self.path = path
        self.data = dict(DEFAULT_CONFIG)
        self.load()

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
                 note: Optional[Callable[[str], None]] = None) -> tuple[np.ndarray, int]:
        """对外入口：加一把“正在推理”的锁，防止界面在推理途中释放模型导致原生崩溃。"""
        if self._generating:
            raise RuntimeError("上一次生成还没结束，请稍候。")
        self._generating = True
        try:
            return self._generate_impl(mode, payload, params, note)
        finally:
            self._generating = False

    def _clone_prompt(self, ref_wav: str, ref_text: str, x_vector_only: bool):
        """克隆提示只算一次（参考音频编码 + 说话人向量），分段时反复复用。

        既保证各段音色出自同一份参考特征、少跳动，也省掉 N-1 次参考编码。
        """
        key = (str(ref_wav), ref_text or "", bool(x_vector_only))
        hit = self._prompt_cache.get(key)
        if hit is not None:
            return hit
        prompt = self.model.create_voice_clone_prompt(
            ref_audio=str(ref_wav),
            ref_text=(ref_text or None),
            x_vector_only_mode=bool(x_vector_only),
        )
        self._prompt_cache.clear()
        self._prompt_cache[key] = prompt
        return prompt

    def _seg_kwargs(self, kwargs: dict, seg: str) -> dict:
        """按这一段的预估时长算 token 预算，不再让所有段共用 4096。"""
        out = dict(kwargs)
        cap = int(out.get("max_new_tokens") or 4096)
        want = int(estimate_seconds(seg) * 13 * 1.45) + 96
        out["max_new_tokens"] = int(min(cap, max(256, want)))
        return out

    def _synth(self, mode: str, text: str, payload: dict, kwargs: dict, prompt) -> tuple[np.ndarray, int]:
        language = payload.get("language") or "Auto"
        if mode == "声音设计":
            wavs, sr = self.model.generate_voice_design(
                text=text, language=language,
                instruct=(payload.get("instruct") or ""),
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
                instruct=(payload.get("instruct") or None),
                **kwargs,
            )
        else:
            raise ValueError(f"未知模式：{mode}")
        if not wavs:
            raise RuntimeError("模型没有返回音频，请重试或调整文本。")
        return np.asarray(wavs[0], dtype=np.float32).reshape(-1), int(sr)

    def _generate_impl(self, mode: str, payload: dict, params: dict,
                       note: Optional[Callable[[str], None]] = None) -> tuple[np.ndarray, int]:
        self.load(mode, note)
        kwargs = self._gen_kwargs(params)
        text = (payload.get("text") or "").strip()
        if not text:
            raise ValueError("文本为空，请输入要合成的文字。")

        t0 = time.time()

        # 克隆提示一次性建好，所有段共用同一个 prompt
        prompt = None
        if mode == "语音克隆":
            ref_path = payload.get("ref_audio")
            if not ref_path:
                raise ValueError("请先选择或录制一段参考音频。")
            ref_wav = normalize_ref_audio(ref_path)
            ref_text = (payload.get("ref_text") or "").strip()
            x_vector_only = not ref_text
            log(f"克隆模式：{'零样本 x-vector' if x_vector_only else 'ICL 高质量'} | 参考音频 {ref_wav}")
            if note:
                note("正在提取参考音频特征…")
            prompt = self._clone_prompt(ref_wav, ref_text, x_vector_only)

        # 长文本 → 分段
        try:
            chunk_on = bool(self.cfg.get("chunk_enabled", True))
            chunk_chars = int(self.cfg.get("chunk_chars", 120) or 120)
            threshold = int(self.cfg.get("chunk_threshold", 150) or 150)
            gap_ms = int(self.cfg.get("seg_gap_ms", 250) or 0)
        except Exception:
            chunk_on, chunk_chars, threshold, gap_ms = True, 120, 150, 250

        segs = split_text(text, chunk_chars) if (chunk_on and len(text) > threshold) else [text]
        if not segs:
            segs = [text]

        if len(segs) == 1:
            if note:
                note("推理中…")
            audio, sr = self._synth(mode, text, payload, kwargs, prompt)
        else:
            log(f"长文本分段：{len(text)} 字 → {len(segs)} 段（每段 ≤{chunk_chars} 字，段间 {gap_ms}ms）")
            if note:
                note(f"长文本 {len(text)} 字，分 {len(segs)} 段生成…")
            parts: list = []
            sr = 0
            for i, seg in enumerate(segs, 1):
                if note:
                    note(f"第 {i}/{len(segs)} 段（{len(seg)} 字）…")
                seg_kw = self._seg_kwargs(kwargs, seg)
                a, sr = self._synth(mode, seg, payload, seg_kw, prompt)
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
            audio = concat_audio(parts, int(sr), gap_ms=gap_ms)

        audio = np.asarray(audio, dtype=np.float32).reshape(-1)
        # 整体峰值归一到 -1 dBFS，拼接与重生成都可能在接缝处冲高
        peak = float(np.max(np.abs(audio))) if audio.size else 0.0
        if peak > 0.891:
            audio = (audio * (0.891 / peak)).astype(np.float32)

        self.last_seconds = time.time() - t0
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
    def export_mp3(wav_path: str, bitrate: str = "192k") -> str:
        src = Path(wav_path)
        dst = src.with_suffix(".mp3")
        if FFMPEG.exists():
            p = _run_hidden([str(FFMPEG), "-y", "-i", str(src), "-codec:a", "libmp3lame",
                             "-b:a", bitrate, str(dst)])
            if not dst.exists():
                raise RuntimeError(f"MP3 导出失败：{(p.stderr or '')[-400:]}")
            return str(dst)
        # 没有 ffmpeg 时用 libsndfile 直接写 MP3（soundfile 0.13 起自带 LAME 编码）
        try:
            import soundfile as sf

            data, sr = sf.read(str(src), always_2d=False)
            sf.write(str(dst), data, sr, format="MP3")
        except Exception as e:
            raise RuntimeError(f"MP3 导出失败：{e}（也可以放一个 ffmpeg.exe 到 bin\\ 里）")
        return str(dst)


if __name__ == "__main__":
    # 命令行自测：加载精品音色模型生成一小段
    eng = Engine()
    wav, sr = eng.generate("精品音色", {"text": "你好，这是 Qwen3-TTS 桌面版的自检音频。", "language": "Chinese",
                                     "speaker": "Vivian"}, {"temperature": 0.9})
    out = eng.save_wav(wav, sr, str(ROOT / "outputs"), "自检")
    print("OK", out, sr, f"{len(wav)/sr:.2f}s")
