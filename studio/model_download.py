# -*- coding: utf-8 -*-
"""模型在线下载：多条线路、自动测速、断点续传、取消下载。

设计目标与拾音成字的 GPU 组件下载保持一致：
- 线路可切换，切换时保留已经下载的 ``.part`` 文件；
- Range 续传，断网/取消后下次继续；
- 下载线程与界面分离，进度、速度、剩余时间实时回传；
- 下载完成后再做完整模型校验，避免把半成品标记成已安装。
"""
from __future__ import annotations

import os
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional
from urllib.parse import quote, urlparse

import requests
from PySide6.QtCore import QThread, Signal

ROOT = Path(__file__).resolve().parent.parent
MODELS_ROOT = ROOT / "models"
LOG_FILE = ROOT / "studio" / "model_download.log"

# 三个官方仓库；目录名只作为下载目标，不影响已有模型识别
REPOS = {
    "声音设计": "Qwen/Qwen3-TTS-12Hz-1.7B-VoiceDesign",
    "语音克隆": "Qwen/Qwen3-TTS-12Hz-1.7B-Base",
    "精品音色": "Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice",
}
TARGETS = {
    "声音设计": "Qwen3-TTS-12Hz-1.7B-VoiceDesign",
    "语音克隆": "Qwen3-TTS-12Hz-1.7B-Base",
    "精品音色": "Qwen3-TTS-12Hz-1.7B-CustomVoice",
}

# 同一个模型的文件在三个站点都有；魔搭和 HF 镜像都支持 Range。
SOURCES = [
    {"name": "官方主站", "kind": "hf", "base": "https://huggingface.co"},
    {"name": "HF 镜像", "kind": "hf", "base": "https://hf-mirror.com"},
    {"name": "魔搭 ModelScope", "kind": "ms", "base": "https://modelscope.cn"},
]

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 8
TRIES = 4
PROBE_SECONDS = 2.5
PROBE_BYTES = 2 * 1024 ** 2
CHUNK = 256 * 1024
UA = "Qwen3-TTS-Studio/2.2"


# ----------------------------------------------------------------- 工具
def log(text: str):
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {text.rstrip()}\n")
    except Exception:
        pass


def fmt_bytes(n: float) -> str:
    n = max(0.0, float(n or 0))
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.2f} {unit}"
        n /= 1024
    return f"{n:.2f} GB"


def fmt_speed(bps: float) -> str:
    bps = max(0.0, float(bps or 0))
    if bps >= 1024 ** 2:
        return f"{bps / 1024 ** 2:.1f} MB/s"
    if bps >= 1024:
        return f"{bps / 1024:.0f} KB/s"
    return f"{bps:.0f} B/s"


def fmt_eta(sec: float) -> str:
    sec = int(max(0, sec or 0))
    if sec >= 3600:
        return f"{sec // 3600} 小时 {sec % 3600 // 60} 分"
    if sec >= 60:
        return f"{sec // 60} 分 {sec % 60} 秒"
    return f"{sec} 秒"


def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": UA})
    return s


def _source_url(source: dict, repo: str, file_path: str) -> str:
    path = quote(file_path, safe="/")
    repo_q = quote(repo, safe="/")
    if source["kind"] == "ms":
        return f"{source['base']}/models/{repo_q}/resolve/master/{path}"
    return f"{source['base']}/{repo_q}/resolve/main/{path}"


def _clean_files(raw: list) -> list:
    out = []
    for item in raw or []:
        path = str(item.get("path") or item.get("Path")
                   or item.get("rfilename") or "").strip()
        if not path or path in (".gitattributes", "README.md"):
            continue
        if "/" in path and path.split("/")[0] in (".git",):
            continue
        size = int(item.get("size") or item.get("Size") or 0)
        if size <= 0:
            continue
        out.append({"path": path, "size": size})
    # 大文件优先下载，进度条更快进入实质下载阶段
    out.sort(key=lambda x: (-x["size"], x["path"]))
    return out


def list_files(repo: str, session: Optional[requests.Session] = None) -> list:
    """读取模型文件清单；优先用魔搭的递归清单（带真实体积）。

    HF 镜像的 API 不返回体积，作为备用时逐个 HEAD 补体积。
    """
    s = session or _session()
    # 魔搭
    try:
        u = (f"https://modelscope.cn/api/v1/models/"
             f"{quote(repo, safe='/')}/repo/files")
        r = s.get(u, params={"Revision": "master", "Recursive": "True"},
                  timeout=(CONNECT_TIMEOUT, 20))
        r.raise_for_status()
        raw = ((r.json() or {}).get("Data") or {}).get("Files") or []
        files = _clean_files([x for x in raw if x.get("Type") == "blob"])
        if files:
            return files
    except Exception as e:
        log(f"魔搭清单读取失败：{e}")

    # HF 镜像备用
    try:
        u = f"https://hf-mirror.com/api/models/{quote(repo, safe='/')}"
        r = s.get(u, timeout=(CONNECT_TIMEOUT, 20))
        r.raise_for_status()
        siblings = (r.json() or {}).get("siblings") or []
        out = []
        for item in siblings:
            path = str(item.get("rfilename") or "").strip()
            if not path or path in (".gitattributes", "README.md"):
                continue
            try:
                h = s.head(_source_url({"kind": "hf", "base": "https://hf-mirror.com"},
                                       repo, path), allow_redirects=True,
                           timeout=(CONNECT_TIMEOUT, 12))
                size = int(h.headers.get("Content-Length") or 0)
            except Exception:
                size = 0
            if size > 0:
                out.append({"path": path, "size": size})
        return _clean_files(out)
    except Exception as e:
        log(f"HF 镜像清单读取失败：{e}")
    return []


def target_path(mode: str) -> Path:
    return MODELS_ROOT / TARGETS.get(mode, mode)


# ----------------------------------------------------------------- 下载
class _Cancelled(Exception):
    pass


class _Switched(Exception):
    pass


class ModelDownloadWorker(QThread):
    """下载一个完整模型；同一时间只允许一个实例运行。"""

    progress = Signal(object)
    stage = Signal(str, str)
    done = Signal(bool, str)

    def __init__(self, mode: str, parent=None):
        super().__init__(parent)
        self.mode = mode
        self.repo = REPOS.get(mode)
        self.target = target_path(mode)
        self._files: list = []
        self._total = 0
        self._done = 0
        self._done_files = 0
        self._cur_path = ""
        self._sources: list = []          # [(name, source, mbps)]
        self._src = 0
        self._switch_to: Optional[int] = None
        self._pending: Optional[int] = None
        self._cancel = False
        self._last_t = 0.0
        self._last_got = 0
        self._speed = 0.0
        self._last_emit = 0.0
        self._session: Optional[requests.Session] = None

    # ---------------------------------------------------------- 状态
    def source_list(self) -> list:
        if self._sources:
            return [(n, u, m) for n, u, m in self._sources]
        return [(s["name"], "", 0.0) for s in SOURCES]

    def cur_source(self) -> str:
        idx = self._pending if self._pending is not None else self._src
        if self._sources and 0 <= idx < len(self._sources):
            return self._sources[idx][0]
        return ""

    def switch_source(self, idx: int):
        """界面点击线路：下载线程在下一个数据块处断开，再用 Range 续传。"""
        self._pending = max(0, int(idx))
        self._switch_to = self._pending

    def cancel(self):
        self._cancel = True

    def _apply_switch(self) -> bool:
        if self._switch_to is None or not self._sources:
            return False
        idx = self._switch_to % len(self._sources)
        self._switch_to = None
        self._pending = None
        if idx == self._src:
            return False
        self._src = idx
        self._speed = 0.0
        name = self._sources[idx][0]
        log(f"切换线路 → {name}")
        self.stage.emit("download", f"已切到「{name}」，正在续传…")
        self._emit(force=True)
        return True

    def _rotate_source(self):
        if len(self._sources) < 2:
            return
        self._src = (self._src + 1) % len(self._sources)
        self._speed = 0.0
        name = self._sources[self._src][0]
        log(f"自动换线 → {name}")
        self.stage.emit("download", f"这条线路出错，自动换到「{name}」…")

    def _emit(self, force: bool = False):
        now = time.time()
        if not force and now - self._last_emit < 0.25:
            return
        self._last_emit = now
        got = min(self._total, self._done)
        if self._last_t:
            dt = max(0.05, now - self._last_t)
            inst = max(0.0, (got - self._last_got) / dt)
            self._speed = inst if inst > 0 else 0.0
        self._last_t = now
        self._last_got = got
        pct = int(got * 100 / self._total) if self._total else 0
        eta = (self._total - got) / self._speed if self._speed > 0 else 0
        self.progress.emit({
            "pct": max(0, min(99, pct)) if got < self._total else 100,
            "got": got,
            "total": self._total,
            "speed": self._speed,
            "eta": eta,
            "done_files": self._done_files,
            "total_files": len(self._files),
            "path": self._cur_path,
            "src": self.cur_source(),
            "stage": "download",
        })

    # ---------------------------------------------------------- 测速
    def _probe(self):
        if not self._files:
            return
        big = max(self._files, key=lambda x: x["size"])
        candidates = []
        for s in SOURCES:
            candidates.append((s, _source_url(s, self.repo, big["path"])))

        def one(item):
            source, url = item
            sess = _session()
            t0 = time.time()
            got = 0
            try:
                r = sess.get(url, stream=True, timeout=(6, 10),
                             headers={"Range": f"bytes=0-{PROBE_BYTES - 1}"})
                if r.status_code not in (200, 206):
                    r.close()
                    return source, 0.0
                for chunk in r.iter_content(128 * 1024):
                    got += len(chunk)
                    if got >= PROBE_BYTES or time.time() - t0 >= PROBE_SECONDS:
                        break
                r.close()
            except Exception:
                return source, 0.0
            finally:
                try:
                    sess.close()
                except Exception:
                    pass
            return source, got / max(0.05, time.time() - t0) / 1024 / 1024

        self.stage.emit("probe", "正在测速，挑最快的下载线路…")
        try:
            with ThreadPoolExecutor(max_workers=len(candidates)) as ex:
                result = list(ex.map(one, candidates))
        except Exception as e:
            log(f"线路测速失败：{e}")
            result = [(s, 0.0) for s, _ in candidates]
        result.sort(key=lambda x: -x[1])
        self._sources = [(s["name"], s, mbps) for s, mbps in result]
        self._src = 0
        best = self._sources[0]
        log("测速：" + "，".join(f"{n}={m:.2f}MB/s" for n, _s, m in self._sources))
        self.stage.emit("download", f"已选最快线路「{best[0]}」，开始下载（速度以进度条为准）")
        self._pending = None

    # ---------------------------------------------------------- 下载
    def _part_path(self, dest: Path) -> Path:
        return dest.with_name(dest.name + ".part")

    def _download_one(self, session: requests.Session, item: dict):
        rel = item["path"]
        need = int(item["size"])
        dest = self.target / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = self._part_path(dest)
        self._cur_path = rel

        if dest.exists():
            if dest.stat().st_size == need:
                self._done += need
                self._emit(force=True)
                return
            try:
                dest.unlink()
            except Exception:
                pass

        have = part.stat().st_size if part.exists() else 0
        if have > need:
            try:
                part.unlink()
            except Exception:
                pass
            have = 0
        if have >= need:
            try:
                os.replace(part, dest)
                self._done += need
                self._emit(force=True)
                return
            except Exception:
                pass

        base_done = self._done
        tries = 0
        attempts = 0
        max_attempts = max(1, TRIES * max(1, len(self._sources)))
        while True:
            if self._cancel:
                raise _Cancelled()
            if self._apply_switch():
                continue
            attempts += 1
            if attempts > max_attempts:
                raise RuntimeError(f"{rel} 连续重试仍然失败")
            have = part.stat().st_size if part.exists() else 0
            self._speed = 0.0
            self._last_t = time.time()
            self._last_got = base_done + have
            self._emit(force=True)
            source = self._sources[self._src][1] if self._sources else SOURCES[0]
            url = _source_url(source, self.repo, rel)
            headers = {"Range": f"bytes={have}-"} if have else {}
            try:
                r = session.get(url, stream=True, timeout=(CONNECT_TIMEOUT, READ_TIMEOUT),
                                headers=headers)
                if have and r.status_code == 200:
                    # 这条线路不支持 Range，只能从头下；删掉 part 重新开始
                    r.close()
                    try:
                        part.unlink()
                    except Exception:
                        pass
                    have = 0
                    continue
                if r.status_code == 416:
                    r.close()
                    if part.exists() and part.stat().st_size == need:
                        os.replace(part, dest)
                        self._done += need
                        self._emit(force=True)
                        return
                    try:
                        part.unlink()
                    except Exception:
                        pass
                    continue
                if r.status_code not in (200, 206):
                    r.close()
                    raise RuntimeError(f"HTTP {r.status_code}")

                written = 0
                mode = "ab" if have else "wb"
                try:
                    with open(part, mode) as f:
                        for chunk in r.iter_content(CHUNK):
                            if self._cancel:
                                raise _Cancelled()
                            if self._switch_to is not None:
                                raise _Switched()
                            if not chunk:
                                continue
                            f.write(chunk)
                            written += len(chunk)
                            self._done = base_done + have + written
                            self._emit()
                            if self._done >= self._total:
                                break
                finally:
                    try:
                        r.close()
                    except Exception:
                        pass

                if part.exists() and part.stat().st_size >= need:
                    try:
                        os.replace(part, dest)
                    except Exception:
                        # 文件被占用时保留 part，下次继续
                        raise
                    self._done = base_done + need
                    self._emit(force=True)
                    return
                # 连接提前结束，按断点重试
                raise RuntimeError("连接提前结束，准备续传")
            except _Cancelled:
                raise
            except _Switched:
                continue
            except Exception as e:
                tries += 1
                log(f"下载 {rel} 失败（{tries}/{TRIES}）：{e}")
                self._speed = 0.0
                self._done = base_done + (part.stat().st_size if part.exists() else 0)
                self._emit(force=True)
                if tries >= TRIES:
                    self._rotate_source()
                    tries = 0
                time.sleep(1.0)

    def _download_all(self):
        for idx, item in enumerate(self._files):
            if self._cancel:
                raise _Cancelled()
            self._done_files = idx
            self._emit(force=True)
            self.stage.emit("download",
                            f"正在下载 {idx + 1}/{len(self._files)} · {item['path']}")
            self._download_one(self._session, item)
            self._done_files = idx + 1
            self._emit(force=True)

    def run(self):
        try:
            if not self.repo:
                self.done.emit(False, "未知模型类型")
                return
            self._session = _session()
            self._files = list_files(self.repo, self._session)
            if not self._files:
                self.done.emit(False, "没有拿到模型文件清单，请检查网络后重试")
                return
            self._total = sum(x["size"] for x in self._files)
            self._probe()
            self._download_all()
            from .engine import model_ready_at
            if not model_ready_at(self.target):
                raise RuntimeError("下载完成但校验未通过：请检查 config.json / safetensors / speech_tokenizer")
            self._done = self._total
            self._done_files = len(self._files)
            self.progress.emit({
                "pct": 100, "got": self._total, "total": self._total,
                "speed": 0, "eta": 0, "done_files": self._done_files,
                "total_files": len(self._files), "src": self.cur_source(),
                "stage": "done",
            })
            self.done.emit(True, f"「{self.mode}」模型下载完成，已可以使用")
        except _Cancelled:
            self.done.emit(False, "已取消下载，已下载的部分已保留，下次可以继续")
        except Exception as e:
            log(traceback.format_exc())
            self.done.emit(False, f"下载失败：{e}")
        finally:
            try:
                if self._session:
                    self._session.close()
            except Exception:
                pass
