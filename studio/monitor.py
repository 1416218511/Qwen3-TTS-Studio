# -*- coding: utf-8 -*-
"""后台显存监视线程。

原来用 QTimer 每 5 秒在界面线程里直接起一次 nvidia-smi 进程，单次几百毫秒、
卡的时候几秒，界面就跟着顿。现在查询放在独立线程里，界面只接收结果。
"""
from __future__ import annotations

import threading
from typing import Optional

from PySide6.QtCore import QThread, Signal

from .engine import gpu_info_refresh, log

LATEST: Optional[dict] = None
_LOCK = threading.Lock()


def latest() -> Optional[dict]:
    """最近一次查询结果（没有就返回 None）。"""
    with _LOCK:
        return dict(LATEST) if LATEST else None


class GpuMonitor(QThread):
    updated = Signal(dict)

    def __init__(self, interval: float = 6.0, parent=None):
        super().__init__(parent)
        self._interval = float(interval)
        self._stop = threading.Event()
        self._wake = threading.Event()

    def kick(self):
        """请求立刻刷新一次（例如刚释放完显存）。"""
        self._wake.set()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def run(self):
        global LATEST
        while not self._stop.is_set():
            try:
                info = gpu_info_refresh()
            except Exception as e:
                log(f"显存查询失败：{e}")
                info = {"name": "GPU", "total": 0.0, "used": 0.0, "available": False}
            with _LOCK:
                LATEST = dict(info)
            self.updated.emit(dict(info))
            self._wake.wait(self._interval)
            self._wake.clear()
