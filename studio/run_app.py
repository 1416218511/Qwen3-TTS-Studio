# -*- coding: utf-8 -*-
"""桌面版启动入口（被 bat / QwenTTS.exe 调用）。

启动流程加固点（v1.3.1）：
1. 显式指定 PySide6 自带的 Qt 插件目录，不再依赖 Qt 默认解析；
2. 创建 QApplication 之前先预检 qwindows 平台插件能否加载，失败自动重试，
   避免 Qt 直接 abort（0xC0000409）导致窗口一闪就没了、日志里又什么都没有；
3. 启动各阶段都写 studio.log，下次再出问题能直接看到卡在哪一步。
"""
import ctypes
import importlib.util
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

LOG_FILE = ROOT / "studio" / "studio.log"

os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("MODELSCOPE_OFFLINE", "1")
os.environ.setdefault("PYTHONHTTPSVERIFY", "0")


def _log(msg: str) -> None:
    """早期日志：不能依赖 studio.engine（那会连带导入 numpy 等）。"""
    line = f"[{time.strftime('%H:%M:%S')}] {msg}"
    try:
        print(line, flush=True)
    except Exception:
        pass
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


_DLL_DIR_HANDLES = []


def _prepare_qt_plugins():
    """定位并显式设置 Qt 插件目录；返回 (插件目录, 错误说明)。"""
    try:
        import PySide6  # 导入时会注册 DLL 搜索路径，插件才能找到 Qt6*.dll
        pkg = Path(PySide6.__file__).resolve().parent
        plugins = pkg / "plugins"
    except Exception as e:
        return None, f"无法导入 PySide6：{e}"

    if not plugins.is_dir():
        return None, f"PySide6 插件目录不存在：{plugins}"

    # PySide6 自身只登记了 shiboken6 目录，插件目录里的 Qt6*.dll 依赖
    # 解析不到时会直接报“插件找不到”，这里把包目录也登记进去。
    if hasattr(os, "add_dll_directory"):
        try:
            _DLL_DIR_HANDLES.append(os.add_dll_directory(str(pkg)))
        except OSError as e:
            _log(f"启动：登记 DLL 目录失败：{e}")

    os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugins)
    _log(f"启动：Qt 插件目录={plugins}")
    return plugins, ""


def _probe_platform_plugin(plugins: Path, attempts: int = 3, delay: float = 1.5):
    """预检 platform 插件能否被加载；失败重试，返回 (是否可用, 最后错误)。"""
    dll = plugins / "platforms" / "qwindows.dll"
    if not dll.exists():
        return False, f"缺少平台插件文件：{dll}"

    last_err = ""
    for i in range(1, attempts + 1):
        try:
            ctypes.WinDLL(str(dll))
            _log(f"启动预检：Qt 平台插件加载正常（第 {i} 次）")
            return True, ""
        except OSError as e:
            last_err = str(e)
            _log(f"启动预检：Qt 平台插件第 {i} 次加载失败：{last_err}")
            if i < attempts:
                time.sleep(delay)
    return False, last_err


def _fail_box(text: str, title: str = "Qwen3-TTS Studio 启动失败") -> None:
    try:
        ctypes.windll.user32.MessageBoxW(0, text[-1200:], title, 0x10)
    except Exception:
        pass


def main() -> int:
    plugins, err = _prepare_qt_plugins()
    if plugins is None:
        _log(f"[启动失败] {err}")
        _fail_box("启动失败，未能定位界面组件。\n\n" + err + "\n\n日志：" + str(LOG_FILE))
        return 3

    ok, probe_err = _probe_platform_plugin(plugins)
    if not ok:
        _log(f"[启动失败] Qt 平台插件无法加载：{probe_err}")
        _fail_box(
            "Qt 平台插件加载失败，界面会闪退。\n\n原因：" + probe_err + "\n\n"
            "常见于杀毒软件正在扫描插件文件、或插件被隔离。可以：\n"
            "1) 稍等几秒再打开一次；\n"
            "2) 把 D:\\QwenTTS 加入杀毒软件信任区；\n"
            "3) 仍不行就从备份重新解压 runtime 目录。\n\n日志：" + str(LOG_FILE)
        )
        return 3

    _log("启动：开始创建界面")
    from studio.main import main as gui_main
    return gui_main()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        import traceback
        tb = traceback.format_exc()
        _log("[启动失败]\n" + tb)
        _fail_box(tb)
        raise
