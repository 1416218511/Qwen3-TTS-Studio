# -*- coding: utf-8 -*-
"""任务队列：把一篇篇 txt 稿子丢进来，串行跑，随时看状态、随时取消。

设计要点（2026-12-24 与用户确认）：
1. 串行：一张卡只能留一路推理，并行只会互相抢显存，所以队列严格排队跑；
2. 音色一次定、整篇沿用：添加时选一次模式 / 音色 / 语言 / 自然度，整篇都用它；
   单篇任务可以单独改（改音色），不影响别的任务；
3. 可取消：排队中的直接标记取消；正在跑的交给引擎的 stopping_criteria 中断，
   0.3 秒内停下，半截音频不会进作品库；
4. 可挂机：任务清单落 studio/queue.json，关软件后没跑完的标「已中断」，重开可重试。
"""
from __future__ import annotations

import json
import os
import time
import traceback
import uuid
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, QThread, Signal

from . import substore
from .engine import (STUDIO_DIR, Cancelled, Config, Engine, export_audio, log,
                     write_subtitle)

QUEUE_FILE = STUDIO_DIR / "queue.json"
_Q_CACHE: tuple = (None, [])      # (mtime+size, jobs) —— 成品反查用的小缓存

# 状态文案（顺序即视觉顺序）
WAITING = "等待中"
RUNNING = "推理中"
DONE = "完成"
CANCELLED = "已取消"
FAILED = "失败"
INTERRUPTED = "已中断"

MODES = ("声音设计", "精品音色", "语音克隆")


def read_text_file(path: str) -> str:
    """读 txt：UTF-8 / UTF-8-BOM / GBK 依次尝试（中文稿子多半是这三种）。"""
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="ignore")


class Job:
    """一篇稿子 = 一个任务。"""

    def __init__(self, data: dict):
        self.jid: str = data.get("jid") or uuid.uuid4().hex[:12]
        self.name: str = data.get("name") or "未命名.txt"
        self.text: str = data.get("text") or ""
        self.mode: str = data.get("mode") or "精品音色"
        self.payload: dict = dict(data.get("payload") or {})
        self.params: dict = dict(data.get("params") or {})
        self.values: dict = dict(data.get("values") or {})
        self.status: str = data.get("status") or WAITING
        self.seg_done: int = int(data.get("seg_done") or 0)
        self.seg_total: int = int(data.get("seg_total") or 0)
        self.elapsed: float = float(data.get("elapsed") or 0.0)
        # 段内平滑进度（0~1）：只活在内存里，不写进 queue.json
        self.pct: float = float(data.get("pct") or 0.0)
        self.path: str = data.get("path") or ""
        self.error: str = data.get("error") or ""
        self.created: float = float(data.get("created") or time.time())
        self.fmt: str = data.get("fmt") or "wav24"
        self.bitrate: str = data.get("bitrate") or "320k"
        self.sample_rate: int = int(data.get("sample_rate") or 0)
        self.loudness: str = data.get("loudness") or "off"
        # 分段轴（字幕用）：[{text,start,dur}]；老任务没有就是空
        self.segments: list = list(data.get("segments") or [])
        self.tries: int = int(data.get("tries") or 0)   # 已经失败过几次（自动重试用）

    # --- 展示 ---
    @property
    def chars(self) -> int:
        return len((self.text or "").strip())

    @property
    def voice_text(self) -> str:
        """副行：模式 · 音色 · 语言 · 字数。"""
        p = self.payload or {}
        if self.mode == "精品音色":
            who = p.get("speaker") or "Vivian"
        elif self.mode == "语音克隆":
            who = p.get("voice_name") or ("自定义参考音频" if p.get("ref_audio") else "未选音色")
        else:
            who = (p.get("instruct") or "默认音色").split("，")[0][:16]
        lang = p.get("language") or "Auto"
        lang_zh = {"Auto": "自动", "Chinese": "中文", "English": "英语", "Japanese": "日语",
                   "Korean": "韩语", "German": "德语", "French": "法语", "Russian": "俄语",
                   "Portuguese": "葡萄牙语", "Spanish": "西班牙语", "Italian": "意大利语"}.get(lang, lang)
        return f"{self.mode} · {who} · {lang_zh} · {self.chars} 字"

    @property
    def elapsed_text(self) -> str:
        sec = self.elapsed
        if sec <= 0:
            return "—"
        if sec < 60:
            return f"{sec:.0f}s"
        return f"{sec / 60:.1f}m"

    def estimate_sec(self) -> float:
        """按 RTF≈2.9 粗估：中文 4.2 字/秒，再乘推理倍率。"""
        return self.chars / 4.2 * 2.9

    def to_dict(self) -> dict:
        return {
            "jid": self.jid, "name": self.name, "text": self.text, "mode": self.mode,
            "payload": self.payload, "params": self.params, "values": self.values,
            "status": self.status, "seg_done": self.seg_done, "seg_total": self.seg_total,
            "elapsed": round(self.elapsed, 1), "path": self.path, "error": self.error,
            "created": self.created, "fmt": self.fmt, "bitrate": self.bitrate,
            "sample_rate": self.sample_rate, "loudness": self.loudness,
            "segments": self.segments, "tries": self.tries,
        }


class QueueWorker(QThread):
    """后台串行跑队列：一次一个任务，直到没有「等待中」为止。"""

    jobChanged = Signal(str)          # jid：状态/进度变了，界面按 id 重绘
    jobDone = Signal(str, str)        # jid, 成品路径
    jobFailed = Signal(str, str)      # jid, 错误
    jobCancelled = Signal(str)        # jid
    tokenProgress = Signal(str, float)   # jid, 0~1 段内平滑进度（只更新进度条，不重画行）
    note = Signal(str)                # 状态栏文字

    def __init__(self, engine: Engine, manager: "QueueManager"):
        super().__init__()
        self.engine = engine
        self.mgr = manager

    def run(self):
        while True:
            # 暂停的语义：正在跑的这一篇照常跑完，不再取下一篇
            if self.mgr.paused:
                self.note.emit("已暂停：当前这篇跑完后停下")
                break
            job = self.mgr.take_next()
            if job is None:
                break
            if job.status == CANCELLED:      # 排队时就被取消了，跳过
                self.jobChanged.emit(job.jid)
                continue
            self._run_one(job)
        # 注意：这里不能去清 manager.worker。QThread 还在跑的时候被 Python 回收，
        # 会直接 "Destroyed while thread is still running" 崩进程（0xC0000409）。
        # 收尾统一交给主线程的 _on_worker_finished（finished 信号里）。

    def _run_one(self, job: Job):
        job.status = RUNNING
        job.seg_done, job.seg_total = 0, 0
        job.pct = 0.0
        job.error = ""
        job.elapsed = 0.0
        t0 = time.time()
        self.jobChanged.emit(job.jid)
        self.note.emit(f"队列推理中：{job.name}（{job.chars} 字）")

        def on_seg(done: int, total: int):
            job.seg_done, job.seg_total = int(done), int(total)
            job.pct = done / float(max(1, total))
            job.elapsed = time.time() - t0
            self.jobChanged.emit(job.jid)

        def on_frac(i: int, n: int, f: float):
            """段内进度：整篇的完成度 = (跑完的段 + 本段进度) / 总段数。"""
            job.pct = min(1.0, (i + max(0.0, min(1.0, f))) / float(max(1, n)))
            self.tokenProgress.emit(job.jid, job.pct)

        def on_note(text: str):
            self.note.emit(f"{job.name} · {text}")

        try:
            payload = dict(job.payload)
            payload["text"] = job.text
            payload.setdefault("speed", job.values.get("speed", 1.0))
            payload.setdefault("seg_gap_ms", job.values.get("seg_gap_ms", 250))
            params = dict(job.params)
            audio, sr = self.engine.generate(job.mode, payload, params,
                                             note=on_note, progress=on_seg, frac=on_frac)
            job.elapsed = time.time() - t0
            # 分段轴留着：作品库导出字幕靠它，不必再听一遍对时间
            job.segments = [dict(s) for s in (getattr(self.engine, "last_segments", None) or [])]
            base = Path(job.name).stem or "配音"
            base = f"{base}_{time.strftime('%Y%m%d-%H%M%S')}"
            path = export_audio(
                audio, sr, self.mgr.config.get("output_dir"), base,
                fmt=job.fmt, bitrate=job.bitrate, sample_rate=job.sample_rate,
                loudness=job.loudness, note=on_note)
            job.path = path
            # 文案单独存档到「字幕」文件夹：以后这条队列项被删了，
            # 作品库照样能按文案搜到、也能再导出字幕（音频仍在输出目录根下，不混）
            try:
                archived = substore.archive_srt(
                    path, job.segments, job.text, len(audio) / float(sr or 1),
                    self.mgr.config.get("output_dir"))
                if archived:
                    log(f"字幕已存档：{archived}")
            except Exception as e:
                log(f"字幕存档失败（不影响成品）：{e}")
            # 设置里勾了「跑完顺手存字幕」再额外在音频旁放一份同名 srt
            if self.mgr.config.get("export_srt") and job.segments:
                try:
                    srt = write_subtitle(str(Path(path).with_suffix(".srt")), job.segments, "srt")
                    log(f"队列任务同时存了字幕：{srt}")
                except Exception as e:
                    log(f"字幕保存失败：{e}")
            job.status = DONE
            job.tries = 0
            job.seg_done = job.seg_total = max(job.seg_total, 1)
            log(f"队列任务完成：{job.name} → {path}（{job.elapsed:.1f}s）")
            self.mgr.save()
            self.jobChanged.emit(job.jid)
            self.jobDone.emit(job.jid, path)
        except Cancelled:
            job.status = CANCELLED
            job.elapsed = time.time() - t0
            log(f"队列任务已取消：{job.name}")
            self.mgr.save()
            self.jobChanged.emit(job.jid)
            self.jobCancelled.emit(job.jid)
            self.note.emit(f"已取消：{job.name}")
        except Exception as e:
            job.elapsed = time.time() - t0
            msg = str(e) or e.__class__.__name__
            low = msg.lower()
            if "out of memory" in low or "no available memory" in low:
                msg = "显存不足：先释放显存（关掉占用显存的程序）再重试"
            job.error = msg
            job.tries += 1
            log(f"队列任务失败（第 {job.tries} 次）：{job.name}：{msg}\n{traceback.format_exc()}")
            try:
                limit = int(self.mgr.config.get("queue_retry_limit", 1) or 0)
            except (TypeError, ValueError):
                limit = 1
            if job.tries <= limit:
                # 自动重试：回到等待态，worker 下一轮会再取到它（排在队首，不打断整体顺序）
                job.status = WAITING
                job.seg_done = job.seg_total = 0
                self.mgr.save()
                self.jobChanged.emit(job.jid)
                self.note.emit(f"{job.name} 第 {job.tries} 次失败，自动重试（上限 {limit} 次）")
                return
            job.status = FAILED
            self.mgr.save()
            self.jobChanged.emit(job.jid)
            self.jobFailed.emit(job.jid, msg)


class QueueManager(QObject):
    """任务清单 + 串行调度。界面只跟它打交道。"""

    changed = Signal()                # 任何任务变化（列表要重绘）
    busyChanged = Signal(bool)        # 队列正在跑（主窗口据此禁「释放显存」）
    status = Signal(str)              # 给状态栏
    jobDone = Signal(str, str)        # jid, path（主窗口据此刷新作品库）
    tokenProgress = Signal(str, float)   # jid, 0~1（转发后台的段内平滑进度）

    def __init__(self, engine: Engine, config: Config, parent=None):
        super().__init__(parent)
        self.engine = engine
        self.config = config
        self.jobs: list[Job] = []
        self.worker: Optional[QueueWorker] = None
        self.paused: bool = False       # 队列被用户暂停（当前篇跑完就停）
        self._cancel_jid: str = ""
        self._retired: list = []
        self.load()

    # --- 持久化 ---
    def load(self):
        if not QUEUE_FILE.exists():
            return
        try:
            data = json.loads(QUEUE_FILE.read_text(encoding="utf-8"))
            self.jobs = [Job(d) for d in data.get("jobs", [])]
            # 上次关软件时还在跑/排队的，现在都没有进程在推了
            for j in self.jobs:
                if j.status in (WAITING, RUNNING):
                    if j.status == RUNNING:
                        j.status = INTERRUPTED
                    else:
                        j.status = WAITING
            self.save()
        except Exception:
            log("队列文件读取失败，从空队列开始：\n" + traceback.format_exc())
            self.jobs = []

    def save(self):
        try:
            QUEUE_FILE.parent.mkdir(parents=True, exist_ok=True)
            tmp = QUEUE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps({"jobs": [j.to_dict() for j in self.jobs]},
                                      ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, QUEUE_FILE)
        except Exception:
            log("队列保存失败：\n" + traceback.format_exc())

    # --- 增删 ---
    def add(self, name: str, text: str, mode: str, payload: dict, params: dict,
            values: dict, opts: Optional[dict] = None) -> Job:
        opts = opts or {}
        job = Job({
            "name": name, "text": text, "mode": mode, "payload": payload,
            "params": params, "values": values, "status": WAITING,
            "fmt": opts.get("fmt", self.config.get("export_fmt", "wav24")),
            "bitrate": opts.get("bitrate", self.config.get("export_bitrate", "320k")),
            "sample_rate": int(opts.get("sample_rate", self.config.get("export_sr", 0)) or 0),
            "loudness": opts.get("loudness", self.config.get("export_loudness", "-16")),
        })
        self.jobs.append(job)
        self.save()
        self.changed.emit()
        return job

    def get(self, jid: str) -> Optional[Job]:
        return next((j for j in self.jobs if j.jid == jid), None)

    def remove(self, jid: str):
        job = self.get(jid)
        if job is None:
            return
        if job.status == RUNNING:
            self.cancel(jid)
        self.jobs = [j for j in self.jobs if j.jid != jid]
        self.save()
        self.changed.emit()

    def clear_done(self):
        keep = [j for j in self.jobs if j.status not in (DONE, CANCELLED)]
        removed = len(self.jobs) - len(keep)
        self.jobs = keep
        self.save()
        self.changed.emit()
        return removed

    def reorder(self, ids: list, pos: int) -> bool:
        """把 ids 这几篇整体搬到 rest 序列的第 pos 位（拖动调顺序用）。"""
        moving_ids = set(ids)
        moving = [j for j in self.jobs if j.jid in moving_ids]
        if not moving:
            return False
        rest = [j for j in self.jobs if j.jid not in moving_ids]
        pos = max(0, min(int(pos), len(rest)))
        new = rest[:pos] + moving + rest[pos:]
        if [j.jid for j in new] == [j.jid for j in self.jobs]:
            return False
        self.jobs = new
        self.save()
        self.changed.emit()
        return True

    def retry(self, jid: str):
        job = self.get(jid)
        if job is None or job.status == RUNNING:
            return
        job.status = WAITING
        job.error = ""
        job.tries = 0
        job.seg_done = job.seg_total = 0
        job.elapsed = 0.0
        self.save()
        self.changed.emit()

    def retry_failed(self) -> int:
        """一键把「失败 / 已中断」的稿子重新排进队列（手动重试不给次数限制）。"""
        n = 0
        for j in self.jobs:
            if j.status in (FAILED, INTERRUPTED):
                j.status = WAITING
                j.error = ""
                j.tries = 0
                j.seg_done = j.seg_total = 0
                j.elapsed = 0.0
                n += 1
        if n:
            self.save()
            self.changed.emit()
            self.status.emit(f"已重新排队 {n} 篇（失败/中断的）")
        else:
            self.status.emit("没有失败或中断的任务")
        return n

    def pause(self) -> bool:
        """暂停：语义是「这一篇跑完就停」，不会把半截音频留在磁盘上。"""
        if not self.running:
            self.status.emit("队列没在跑，没有可暂停的任务")
            return False
        if self.paused:
            return False
        self.paused = True
        self.save()
        self.changed.emit()
        self.status.emit("已暂停：当前这篇跑完就停下，剩下的继续排队")
        return True

    def resume(self) -> bool:
        """继续：从暂停处接着跑剩下的等待项。"""
        self.paused = False
        self.changed.emit()
        return self.start()

    # --- 调度 ---
    @property
    def running(self) -> bool:
        return self.worker is not None and self.worker.isRunning()

    def counts(self) -> dict:
        c = {WAITING: 0, RUNNING: 0, DONE: 0, FAILED: 0, CANCELLED: 0, INTERRUPTED: 0}
        for j in self.jobs:
            c[j.status] = c.get(j.status, 0) + 1
        return c

    def start(self) -> bool:
        """开始排队跑。已经在跑就不重复启动。"""
        if self.running:
            return False
        if not any(j.status == WAITING for j in self.jobs):
            self.status.emit("没有等待中的任务")
            return False
        if self.engine.generating:
            self.status.emit("正在生成中，等这次结束再开始排队")
            return False
        self.paused = False
        self.worker = QueueWorker(self.engine, self)
        self.worker.jobChanged.connect(lambda _jid: self.changed.emit())
        self.worker.jobDone.connect(self._on_done)
        self.worker.jobFailed.connect(lambda jid, msg: self.changed.emit())
        self.worker.jobCancelled.connect(lambda jid: self.changed.emit())
        self.worker.tokenProgress.connect(self.tokenProgress.emit)
        self.worker.note.connect(self.status.emit)
        self.worker.finished.connect(self._on_worker_finished)
        self.worker.start()
        self.busyChanged.emit(True)
        self.status.emit("队列已开始，串行跑（一篇跑完再跑下一篇）")
        return True

    def _on_worker_finished(self):
        """线程在主线程里收尾：先留住对象引用，再清空 worker。"""
        w = self.worker
        self.worker = None
        self._cancel_jid = ""
        self.save()
        self.changed.emit()
        self.busyChanged.emit(False)
        if self.paused:
            left = sum(1 for j in self.jobs if j.status == WAITING)
            self.status.emit(f"已暂停 · 还有 {left} 篇等待中，点「继续任务」接着跑" if left
                             else "已暂停")
        if w is not None:
            self._retired.append(w)
            w.deleteLater()
            # 只留最近两条，避免长时间挂机攒一堆线程对象
            while len(self._retired) > 2:
                self._retired.pop(0)

    def _on_done(self, jid: str, path: str):
        self.changed.emit()
        self.jobDone.emit(jid, path)

    def take_next(self) -> Optional[Job]:
        """取下一个「等待中」；顺带把被取消的排队任务跳过。"""
        for j in self.jobs:
            if j.status == WAITING:
                return j
        return None

    def cancel(self, jid: str):
        """取消：正在跑的交引擎中断，排队中的直接标记。"""
        job = self.get(jid)
        if job is None:
            return
        if job.status == RUNNING:
            self._cancel_jid = jid
            if self.engine.generating:
                self.engine.cancel()
            else:
                # 引擎刚好在换模型的空档：直接标取消，worker 下一段就会停
                job.status = CANCELLED
                self.save()
                self.changed.emit()
            self.status.emit(f"正在中断：{job.name}")
            return
        if job.status in (WAITING, FAILED, INTERRUPTED, DONE):
            job.status = CANCELLED
            job.elapsed = job.elapsed
            self.save()
            self.changed.emit()
            self.status.emit(f"已取消：{job.name}")

    def update_job_setup(self, jid: str, mode: str, payload: dict, values: dict,
                         params: Optional[dict] = None):
        """改音色：整篇沿用新的设置，只影响这一篇。

        params 传了就以它为准（重置用），否则只把自然度派生的温度同步进去，
        免得界面上改了自然度、推理时用的还是旧温度。
        """
        job = self.get(jid)
        if job is None or job.status == RUNNING:
            return
        job.mode = mode
        job.payload = dict(payload)
        job.values = dict(values)
        if params is not None:
            job.params = dict(params)
        else:
            for k in ("temperature", "subtalker_temperature"):
                if k in job.values:
                    job.params[k] = job.values[k]
        job.seg_done = job.seg_total = 0
        self.save()
        self.changed.emit()

    def total_chars(self) -> int:
        return sum(j.chars for j in self.jobs if j.status in (WAITING, RUNNING))

    def throughput(self) -> Optional[float]:
        """实测吞吐（字/秒）：拿真跑完的任务算，比固定 RTF 估算准。"""
        done = [j for j in self.jobs
                if j.status == DONE and j.elapsed > 1.0 and j.chars > 0]
        if not done:
            return None
        chars = sum(j.chars for j in done)
        secs = sum(j.elapsed for j in done)
        return chars / secs if secs > 0 else None

    def remaining_sec(self) -> float:
        left_chars = 0.0
        for j in self.jobs:
            if j.status == WAITING:
                left_chars += j.chars
            elif j.status == RUNNING:
                done = j.seg_done / j.seg_total if j.seg_total else 0
                left_chars += j.chars * max(0.0, 1.0 - done)
        if left_chars <= 0:
            return 0.0
        cps = self.throughput()
        if cps:
            # 实测吞吐 + 一点开销（换模型、存盘）
            return left_chars / cps * 1.08
        return left_chars / 4.2 * 2.9


# ---------------------------------------------------------------- 队列 ↔ 作品库
def _queue_jobs_cached() -> list:
    """读 queue.json 里的 jobs；文件没变就直接用上次的，作品库搜索不会一遍遍重新解析。"""
    global _Q_CACHE
    try:
        st = QUEUE_FILE.stat()
        key = (str(QUEUE_FILE), st.st_mtime_ns, st.st_size)
    except OSError:
        _Q_CACHE = (None, [])
        return []
    if _Q_CACHE[0] == key:
        return _Q_CACHE[1]
    try:
        data = json.loads(QUEUE_FILE.read_text(encoding="utf-8"))
        jobs = list(data.get("jobs", []))
    except Exception:
        jobs = []
    _Q_CACHE = (key, jobs)
    return jobs


def find_job_by_output(path: str) -> Optional[dict]:
    """按成品路径回查队列里那一条（作品库导字幕 / 搜稿件时用）。"""
    if not path:
        return None
    target = os.path.normcase(os.path.abspath(str(path)))
    for d in _queue_jobs_cached():
        p = d.get("path") or ""
        if p and os.path.normcase(os.path.abspath(p)) == target:
            return d
    return None


def segments_for_output(path: str) -> list:
    """成品对应的分段轴：先看队列里那条，队列项被删了就读「字幕」文件夹的存档。"""
    d = find_job_by_output(path)
    segs = list((d or {}).get("segments") or [])
    if segs:
        return segs
    return substore.segments_for(path)


def text_for_output(path: str) -> str:
    """成品的稿件正文：队列里那条还在就直接用；被删了也不要紧，读存档字幕。"""
    d = find_job_by_output(path)
    t = (d or {}).get("text") or ""
    if t.strip():
        return t
    return substore.text_for(path)


