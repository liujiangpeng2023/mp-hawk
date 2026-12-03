"""mp-hawk 桌面客户端入口。

流程：单实例检查 → 起本地服务（127.0.0.1 动态端口）→ 开 WebView2 窗口 → 退出清理。

为什么不用 file:// 直开 dist：
前端用相对路径请求 /api，file:// 下没有同源后端，axios 全部失效；
必须由本地 uvicorn 提供页面与接口，窗口只是这个本地服务的一个视图。
"""

from __future__ import annotations

import ctypes
import logging
import logging.handlers
import os
import socket
import sys
import threading
import time
from pathlib import Path

APP_TITLE = "公众号监听"
MUTEX_NAME = "Local\\mp-hawk-single-instance"


def _ensure_std_streams() -> None:
    """打包为窗口程序（console=False）后 sys.stdout/stderr 为 None，
    uvicorn 建 StreamHandler 时会踩到，这里兜底到 devnull。"""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            setattr(sys, name, open(os.devnull, "w", encoding="utf-8"))


def _setup_logging() -> None:
    from mp_hawk import paths
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = logging.handlers.RotatingFileHandler(
        paths.log_path(), maxBytes=2 << 20, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    if sys.stderr is not None:
        sh = logging.StreamHandler()
        sh.setFormatter(fmt)
        root.addHandler(sh)


def _msgbox(text: str, title: str = APP_TITLE, kind: int = 0x40) -> None:
    """Windows 消息框；非 Windows 退化为打印。"""
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, kind)
    except Exception:
        print(f"{title}: {text}")


def _acquire_single_instance() -> bool:
    """命名互斥体防双开：两个进程同时跑会抢同一 SQLite、双跑采集触发风控。"""
    if sys.platform != "win32":
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            if handle:
                kernel32.CloseHandle(handle)
            return False
        return True
    except Exception:
        return True


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_port(port: int, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.15)
    return False


def main() -> int:
    _ensure_std_streams()
    _setup_logging()
    log = logging.getLogger("mp-hawk.launcher")

    if not _acquire_single_instance():
        _msgbox("程序已在运行中。\n\n如需重新打开，请先在任务栏找到已打开的窗口。", APP_TITLE, 0x30)
        return 0

    from mp_hawk import paths
    if not (paths.dist_dir() / "index.html").is_file():
        _msgbox(f"前端资源缺失，无法启动。\n\n缺少：{paths.dist_dir() / 'index.html'}\n"
                f"请先在 frontend 目录执行 npm run build。", APP_TITLE, 0x10)
        return 1

    import uvicorn
    from mp_hawk.app import app

    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port,
                            log_level="warning", access_log=False, lifespan="on")
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, daemon=True, name="uvicorn").start()

    if not _wait_port(port):
        _msgbox("本地服务启动超时，请查看日志：\n" + str(paths.log_path()), APP_TITLE, 0x10)
        return 1

    log.info("本地服务就绪 http://127.0.0.1:%d/ 数据目录=%s", port, paths.data_dir())

    import webview
    webview.create_window(
        APP_TITLE, f"http://127.0.0.1:{port}/",
        width=1320, height=860, min_size=(980, 640),
        text_select=True,
    )
    try:
        webview.start()
    finally:
        server.should_exit = True
        log.info("窗口关闭，正在退出")
        # daemon 线程（采集/调度）随进程结束；WAL 保证库一致性
        time.sleep(0.2)
        logging.shutdown()
        os._exit(0)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as exc:  # 窗口程序无控制台，异常必须弹出来否则静默退出
        import traceback
        _ensure_std_streams()
        try:
            from mp_hawk import paths
            with open(paths.log_path(), "a", encoding="utf-8") as f:
                f.write("启动失败:\n" + traceback.format_exc() + "\n")
        except Exception:
            pass
        _msgbox(f"启动失败：{type(exc).__name__}: {exc}\n\n详情见日志：\n"
                f"%APPDATA%\\mp-hawk\\mp-hawk.log", APP_TITLE, 0x10)
        sys.exit(1)
