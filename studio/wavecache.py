# -*- coding: utf-8 -*-
"""音频波形峰值缓存（作品库 / 批量输出行内那条小波形用）。

行内波形要的是「一眼看出这段音频的起伏」，不是高精度数据：
每个文件按 mtime+size 记一组 0..100 的峰值（默认 160 个桶），存进 JSON。
第一次算完落盘，之后再进软件直接命中，不必为几十个 wav 反复读盘，
界面也不会卡（读盘都在 WaveWorker 后台线程里）。
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, Signal

BUCKETS = 160
CACHE_FILE = Path(__file__).resolve().parent / "wave_cache.json"

_lock = threading.Lock()
_data: Optional[dict] = None


def _norm(path) -> str:
    return os.path.abspath(str(path))


def _stat(path) -> tuple:
    try:
        st = Path(path).stat()
        return int(st.st_mtime), int(st.st_size)
    except Exception:
        return 0, 0


def _load() -> dict:
    global _data
    if _data is not None:
        return _data
    with _lock:
        if _data is not None:
            return _data
        try:
            with open(CACHE_FILE, "r", encoding="utf-8") as f:
                raw = json.load(f)
            _data = {k: v for k, v in raw.items() if isinstance(v, dict)}
        except Exception:
            _data = {}
        return _data


def cached(path) -> Optional[list]:
    """命中缓存返回峰值列表（0..100），否则 None。"""
    rec = _load().get(_norm(path))
    if not rec:
        return None
    m, s = _stat(path)
    if rec.get("m") != m or rec.get("s") != s:
        return None
    peaks = rec.get("p")
    if not isinstance(peaks, list) or not peaks:
        return None
    return peaks


def put(path, peaks) -> None:
    if not peaks:
        return
    m, s = _stat(path)
    d = _load()                      # 先取到字典再加锁：_load 自己也要拿锁，套着会死锁
    with _lock:
        d[_norm(path)] = {"m": m, "s": s,
                          "p": [int(v) for v in peaks]}


def save() -> None:
    d = _load()
    if not d:
        return
    try:
        tmp = CACHE_FILE.with_suffix(".json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(d, f, ensure_ascii=False)
        os.replace(tmp, CACHE_FILE)
    except Exception:
        pass


def prune(keep_paths) -> None:
    """删掉已经不存在的文件记录（先取键快照，后台线程还在写）。"""
    alive = {_norm(p) for p in keep_paths}
    d = _load()
    with _lock:
        keys = list(d.keys())
    dead = [k for k in keys if k not in alive and not os.path.exists(k)]
    if dead:
        with _lock:
            for k in dead:
                d.pop(k, None)
        save()


def compute(path, buckets: int = BUCKETS) -> Optional[list]:
    """读一遍音频，压成 buckets 个峰值（每桶取绝对值最大，归一到 0..100）。"""
    try:
        import numpy as np
        import soundfile as sf
        data, _sr = sf.read(str(path), dtype="float32", always_2d=True)
        if data.size == 0:
            return None
        mono = np.abs(data.mean(axis=1) if data.shape[1] > 1 else data[:, 0])
        n = max(8, int(buckets))
        if len(mono) < n:
            arr = np.zeros(n, dtype=np.float32)
            arr[:len(mono)] = mono
        else:
            step = max(1, len(mono) // n)
            arr = mono[: step * n].reshape(n, step).max(axis=1)
        peak = float(arr.max()) or 1.0
        return [int(round(float(v) / peak * 100.0)) for v in arr]
    except Exception:
        return None


def get(path, buckets: int = BUCKETS) -> Optional[list]:
    """缓存优先；没有就算一次并落盘。切线程调用请用 WaveWorker。"""
    peaks = cached(path)
    if peaks:
        return peaks
    peaks = compute(path, buckets)
    if peaks:
        put(path, peaks)
        save()
    return peaks


class WaveWorker(QThread):
    """后台把一批音频算成峰值，算好一个发一个，界面先显示占位。"""

    one = Signal(str, object)          # path, list[int]

    def __init__(self, paths, parent=None):
        super().__init__(parent)
        self.paths = [str(p) for p in paths]

    def run(self):
        dirty = False
        for p in self.paths:
            if self.isInterruptionRequested():
                break
            peaks = cached(p)
            if not peaks:
                peaks = compute(p)
                if peaks:
                    put(p, peaks)
                    dirty = True
            if peaks:
                self.one.emit(p, peaks)
        if dirty:
            save()
