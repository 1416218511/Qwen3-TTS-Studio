# -*- coding: utf-8 -*-
"""声音预设库：把「参考音频 + 参考文本 + 语言」存成可复用的声音。

关键约定（2026-12-08 与用户确认）：
1. 导入即复制：音频一律复制进库，源文件之后被删、被移动都不影响预设可用；
2. 内容寻址：库内样本按 SHA1 命名，同一段音频在多条声音里只存一份；
3. 删除声音时回收没人引用的样本文件，不留垃圾。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import time
import uuid
from pathlib import Path
from typing import Optional

from .engine import STUDIO_DIR, log, probe_duration

LIB_ROOT = STUDIO_DIR / "voices"
BLOB_DIR = LIB_ROOT / "_samples"
MAX_SEC = 180          # 超过就当异常输入拒掉
AUDIO_EXTS = (".wav", ".mp3", ".flac", ".m4a", ".ogg", ".opus", ".aac", ".wma", ".webm")

# 合成语言（界面下拉与声音档案共用一份，避免两处对不上）
SPEECH_LANGS = [
    ("自动识别", "Auto"), ("中文", "Chinese"), ("英语", "English"), ("日语", "Japanese"),
    ("韩语", "Korean"), ("德语", "German"), ("法语", "French"), ("俄语", "Russian"),
    ("葡萄牙语", "Portuguese"), ("西班牙语", "Spanish"), ("意大利语", "Italian"),
]


# ---------------------------------------------------------------- 基础
def _sha1(path: Path) -> str:
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _fmt(sec: float) -> str:
    sec = max(0.0, float(sec or 0))
    return f"{int(sec // 60):02d}:{int(sec % 60):02d}"


def _clean(text: str, limit: int) -> str:
    text = "".join(ch for ch in str(text or "") if ch == "\n" or ch >= " ").strip()
    return text[:limit]


# ---------------------------------------------------------------- 数据对象
class Sample:
    """一条参考音频样本。file 是库内文件名（内容哈希 + 扩展名）。"""

    def __init__(self, file: str, text: str = "", sec: float = 0.0):
        self.file = file
        self.text = text
        self.sec = float(sec or 0)

    def to_dict(self) -> dict:
        return {"file": self.file, "text": self.text, "sec": round(self.sec, 2)}

    @property
    def dur_text(self) -> str:
        return _fmt(self.sec)


class Voice:
    """一个声音预设：名称 + 描述 + 语言 + 若干样本 + 主样本。"""

    def __init__(self, data: dict, folder: Path, blob_dir: Path):
        self.id: str = data["id"]
        self.name: str = data.get("name", "")
        self.desc: str = data.get("desc", "")
        self.lang: str = data.get("lang", "Auto")
        self.folder = folder
        self.blob_dir = blob_dir
        self.created = float(data.get("created", 0))
        self.updated = float(data.get("updated", self.created))
        # 固化附加信息：来源模式 / 采样种子 / 质量档（老的档案可能没有）
        self.source: str = str(data.get("source") or "")
        try:
            self.seed = int(data.get("seed") or 0)
        except (TypeError, ValueError):
            self.seed = 0
        self.quality: str = str(data.get("quality") or "")
        self.samples = [Sample(s.get("file", ""), s.get("text", ""), s.get("sec", 0))
                        for s in data.get("samples", []) if s.get("file")]
        self.main = data.get("main") or (self.samples[0].file if self.samples else "")

    # --- 取用 ---
    def path_of(self, file: str) -> Path:
        return self.blob_dir / file

    @property
    def main_sample(self) -> Optional[Sample]:
        for s in self.samples:
            if s.file == self.main:
                return s
        return self.samples[0] if self.samples else None

    @property
    def main_path(self) -> Optional[str]:
        s = self.main_sample
        if not s:
            return None
        p = self.path_of(s.file)
        return str(p) if p.exists() else None

    @property
    def main_text(self) -> str:
        s = self.main_sample
        return s.text if s else ""

    @property
    def total_sec(self) -> float:
        return sum(s.sec for s in self.samples)

    @property
    def meta_text(self) -> str:
        s = self.main_sample
        return f"{s.dur_text if s else '00:00'} · {len(self.samples)} 个样本"

    def brief(self) -> str:
        """卡片上的一句话说明：没写描述就退回样本信息。"""
        return self.desc.strip() or (self.main_sample.text.strip()[:28] if self.main_sample else "")

    def to_dict(self) -> dict:
        d = {"id": self.id, "name": self.name, "desc": self.desc, "lang": self.lang,
             "created": self.created, "updated": self.updated, "main": self.main,
             "samples": [s.to_dict() for s in self.samples]}
        # 编辑后不能把固化的来源/种子/质量档弄丢
        if self.source:
            d["source"] = self.source
        if self.seed:
            d["seed"] = self.seed
        if self.quality:
            d["quality"] = self.quality
        return d


# ---------------------------------------------------------------- 库
class VoiceLib:
    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root else LIB_ROOT
        self.blob_dir = self.root / "_samples"
        self.root.mkdir(parents=True, exist_ok=True)
        self.blob_dir.mkdir(parents=True, exist_ok=True)

    # --- 读 ---
    def all(self) -> list[Voice]:
        out: list[Voice] = []
        for d in self.root.iterdir():
            if d.is_dir() and d.name != "_samples":
                v = self.get(d.name)
                if v:
                    out.append(v)
        out.sort(key=lambda v: v.updated, reverse=True)
        return out

    def get(self, vid: str) -> Optional[Voice]:
        f = self.root / vid / "voice.json"
        if not f.exists():
            return None
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            log(f"声音档案损坏，已跳过：{f}")
            return None
        data.setdefault("id", vid)
        v = Voice(data, self.root / vid, self.blob_dir)
        return v if v.samples else None

    # --- 写 ---
    def add_audio(self, src: str) -> Sample:
        """把外部音频复制进库（内容寻址，同内容只存一份）。"""
        p = Path(src)
        if not p.exists():
            raise ValueError("文件不存在")
        ext = p.suffix.lower()
        if ext not in AUDIO_EXTS:
            raise ValueError("格式不支持，请用 wav / mp3 / flac / m4a")
        sec = probe_duration(str(p))
        if sec <= 0:
            raise ValueError("这个音频无法解析，换一个文件试试")
        if sec > MAX_SEC:
            raise ValueError(f"音频太长（{sec:.0f} 秒），请截成 3~15 秒的一段")

        name = _sha1(p) + ext
        dst = self.blob_dir / name
        if not dst.exists() or dst.stat().st_size == 0:
            tmp = dst.with_suffix(dst.suffix + ".part")
            shutil.copy2(p, tmp)
            os.replace(tmp, dst)
        return Sample(name, "", sec)

    def ensure_sample(self, file: str) -> bool:
        p = self.blob_dir / file
        return p.exists() and p.stat().st_size > 0

    def create(self, name: str, desc: str, lang: str, samples: list[Sample],
               main: str = "") -> Voice:
        name = _clean(name, 40)
        if not name:
            raise ValueError("名称不能为空")
        if not samples:
            raise ValueError("至少需要一条参考音频样本")
        vid = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]
        folder = self.root / vid
        folder.mkdir(parents=True, exist_ok=True)
        now = time.time()
        data = {"id": vid, "name": name, "desc": _clean(desc, 200), "lang": lang or "Auto",
                "created": now, "updated": now,
                "main": main or samples[0].file,
                "samples": [s.to_dict() for s in samples]}
        self._write(folder, data)
        return Voice(data, folder, self.blob_dir)

    def update(self, v: Voice, name: str, desc: str, lang: str,
               samples: list[Sample], main: str = "") -> Voice:
        name = _clean(name, 40)
        if not name:
            raise ValueError("名称不能为空")
        if not samples:
            raise ValueError("至少需要一条参考音频样本")
        data = v.to_dict()
        data.update({"name": name, "desc": _clean(desc, 200), "lang": lang or "Auto",
                     "updated": time.time(), "main": main or samples[0].file,
                     "samples": [s.to_dict() for s in samples]})
        self._write(v.folder, data)
        self._gc()
        return Voice(data, v.folder, self.blob_dir)

    def delete(self, vid: str) -> None:
        folder = self.root / vid
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
        self._gc()

    def _write(self, folder: Path, data: dict) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        f = folder / "voice.json"
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, f)

    # --- 回收没人用的样本 ---
    def _referenced(self) -> set[str]:
        used: set[str] = set()
        for d in self.root.iterdir():
            if not d.is_dir() or d.name == "_samples":
                continue
            f = d / "voice.json"
            if not f.exists():
                continue
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
            except Exception:
                continue
            for s in data.get("samples", []):
                if s.get("file"):
                    used.add(s["file"])
        return used

    def _gc(self) -> None:
        used = self._referenced()
        for f in self.blob_dir.iterdir():
            if f.is_file() and f.name not in used:
                try:
                    f.unlink()
                except Exception:
                    pass
