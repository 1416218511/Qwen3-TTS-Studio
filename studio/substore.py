# -*- coding: utf-8 -*-
"""字幕存档：把每篇成品的字幕单独收在输出目录下的「字幕」文件夹里。

为什么要有它：作品库的「按文案搜索」以前是回查 queue.json 里那条任务的 text，
一在批量任务里把任务删掉，文案就跟着没了，音频还在却搜不到。

所以现在每次出成品都顺手写一份 `<输出目录>/字幕/<音频同名>.srt`：
- 音频照旧平铺在输出目录，字幕不混进去
- 作品库只列根目录的 *.wav，这个子文件夹天然不会出现在列表里
- 队列项被删了也照样能按文案搜到、能导出字幕（读这份存档）

同时兼容没有存档的老作品：读不到就返回空，调用方自己回退。
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

SRT_SUBDIR = "字幕"

_TIME = re.compile(
    r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{1,3})")


def srt_dir(output_dir) -> Path:
    return Path(str(output_dir)) / SRT_SUBDIR


def srt_path_for(audio_path, output_dir=None) -> Path:
    """成品对应的存档字幕路径：默认放在音频所在目录的「字幕」子文件夹。"""
    p = Path(str(audio_path))
    base = Path(str(output_dir)) if output_dir else p.parent
    return base / SRT_SUBDIR / (p.stem + ".srt")


def archive_srt(audio_path, segments, text: str = "", dur: float = 0.0,
                output_dir=None) -> str:
    """把这篇的字幕写进「字幕」文件夹（同名覆盖），返回写入路径；没内容就不写。"""
    from .engine import one_cue, write_subtitle      # 延迟导入，避开模块循环

    segs = [dict(s) for s in (segments or [])]
    if not any((s.get("text") or "").strip() for s in segs):
        segs = one_cue(text, dur)
    if not any((s.get("text") or "").strip() for s in segs):
        return ""
    try:
        return write_subtitle(str(srt_path_for(audio_path, output_dir)), segs, "srt")
    except Exception:
        return ""


_CACHE: dict = {}      # srt 路径 -> (mtime, size, 正文)


def _stat_key(p: Path):
    try:
        st = p.stat()
        return (st.st_mtime, st.st_size)
    except OSError:
        return (0.0, -1)


def read_text(audio_or_srt_path, output_dir=None) -> str:
    """读成品的存档字幕正文（剥掉序号与时间码），带 mtime 缓存，搜索时不必反复读盘。"""
    p = Path(str(audio_or_srt_path))
    if p.suffix.lower() != ".srt":
        p = srt_path_for(p, output_dir)
    key = str(p)
    stamp = _stat_key(p)
    hit = _CACHE.get(key)
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        raw = p.read_text(encoding="utf-8-sig")
    except OSError:
        _CACHE[key] = (stamp, "")
        return ""
    out = []
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.isdigit() or "-->" in s:
            continue
        if out:
            # 中英混排：上一行末尾和这一行开头都是字母数字时补一个空格，别把词粘死
            a, b = out[-1][-1:], s[:1]
            if a.isascii() and b.isascii() and (a.isalnum() or a in ",.!?;:") and b.isalnum():
                out.append(" ")
        out.append(s)
    txt = "".join(out)
    _CACHE[key] = (stamp, txt)
    return txt


def _sec(h, m, s, ms) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms.ljust(3, "0")) / 1000.0


def parse_segments(audio_or_srt_path, output_dir=None) -> list:
    """把存档 srt 解析回分段轴 [{text, start, dur}]，供「导出字幕」复用。"""
    p = Path(str(audio_or_srt_path))
    if p.suffix.lower() != ".srt":
        p = srt_path_for(p, output_dir)
    try:
        raw = p.read_text(encoding="utf-8-sig")
    except OSError:
        return []
    segs, cur, buf = [], None, []
    for line in raw.splitlines() + [""]:
        s = line.strip()
        m = _TIME.search(s)
        if m:
            if cur is not None:
                txt = "".join(buf).strip()
                if txt:
                    segs.append(dict(text=txt, start=cur[0], dur=max(0.05, cur[1] - cur[0])))
            start = _sec(*m.group(1, 2, 3, 4))
            end = _sec(*m.group(5, 6, 7, 8))
            cur, buf = (start, end), []
            continue
        if cur is None:
            continue                    # 序号行 / 空行
        if not s:
            txt = "".join(buf).strip()
            if txt:
                segs.append(dict(text=txt, start=cur[0], dur=max(0.05, cur[1] - cur[0])))
            cur, buf = None, []
            continue
        buf.append(s)
    return segs


def text_for(audio_path, output_dir=None) -> str:
    return read_text(audio_path, output_dir)


def segments_for(audio_path, output_dir=None) -> list:
    return parse_segments(audio_path, output_dir)


def backfill(output_dir, jobs, overwrite: bool = False) -> tuple:
    """把队列里还能查到文案的成品，一次性补写出存档字幕。返回 (补了, 跳过, 失败)。"""
    made = skipped = failed = 0
    for d in jobs or []:
        path = (d or {}).get("path") or ""
        text = (d or {}).get("text") or ""
        segs = (d or {}).get("segments") or []
        if not path or not Path(path).exists():
            continue
        target = srt_path_for(path, output_dir)
        if target.exists() and not overwrite:
            skipped += 1
            continue
        if not (text.strip() or segs):
            skipped += 1
            continue
        dur = 0.0
        try:
            dur = float((d or {}).get("audio_sec") or 0.0)
        except (TypeError, ValueError):
            dur = 0.0
        out = archive_srt(path, segs, text, dur, output_dir)
        if out:
            made += 1
        else:
            failed += 1
    return made, skipped, failed


def has_srt(audio_path, output_dir=None) -> bool:
    return srt_path_for(audio_path, output_dir).exists()


def list_orphans(output_dir) -> list:
    """字幕目录里没有对应音频的 srt（只用于排查，不在界面上展示）。"""
    d = srt_dir(output_dir)
    if not d.is_dir():
        return []
    stems = {p.stem for p in Path(str(output_dir)).glob("*.wav")}
    return [p for p in sorted(d.glob("*.srt")) if p.stem not in stems]
