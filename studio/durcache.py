# -*- coding: utf-8 -*-
"""音频时长缓存。

作品库原来每刷新一次，就为每个文件调一次 ffprobe（一次 0.3~0.5 秒），
十几个成品就能把界面卡五六秒。这里把时长存成 JSON，只在文件大小/修改时间
变化时才重新探测，并且在后台线程里探测，界面先显示占位符。
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Optional

CACHE_FILE = Path(__file__).resolve().parent / "dur_cache.json"

_lock = threading.Lock()
_data: Optional[dict] = None


def _norm(path) -> str:
    return os.path.abspath(str(path))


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


def _stat(path) -> tuple:
    try:
        st = Path(path).stat()
        return int(st.st_mtime), int(st.st_size)
    except Exception:
        return 0, 0


def cached(path) -> Optional[float]:
    """命中缓存返回秒数，否则 None。"""
    rec = _load().get(_norm(path))
    if not rec:
        return None
    m, s = _stat(path)
    if rec.get("m") != m or rec.get("s") != s:
        return None
    try:
        return float(rec.get("d"))
    except Exception:
        return None


def put(path, seconds: float) -> None:
    if not seconds or seconds <= 0:
        return
    m, s = _stat(path)
    d = _load()
    with _lock:
        d[_norm(path)] = {"m": m, "s": s, "d": round(float(seconds), 3)}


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
    """删掉已经不存在的文件记录，防止缓存无限增长。

    注意：后台探测线程也在往里写，所以先加锁取一份键快照再筛，
    不能直接迭代原字典（会 RuntimeError: dictionary changed size）。
    """
    alive = {_norm(p) for p in keep_paths}
    d = _load()
    with _lock:
        keys = list(d.keys())
    dead = [k for k in keys if k not in alive and not os.path.exists(k)]
    if dead:
        with _lock:
            for k in dead:
                d.pop(k, None)
