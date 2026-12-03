"""运行时路径：开发态与 PyInstaller 打包态（onedir）统一入口。

约定：
- 只读资源（前端 dist、图标）跟着程序走；onedir 打包后在 sys._MEIPASS
- 可写数据（SQLite、日志、密钥）必须落到用户目录，不能写在安装目录，
  否则装到 Program Files 会因 UAC 虚拟化/无权限导致建库失败
- 可用环境变量 MPHAWK_DATA_DIR 覆盖数据目录（便携模式 / 测试用）
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "mp-hawk"


def is_frozen() -> bool:
    """是否为 PyInstaller 打包后的运行态。"""
    return bool(getattr(sys, "frozen", False))


def resource_dir() -> Path:
    """只读资源根目录。"""
    if is_frozen():
        base = getattr(sys, "_MEIPASS", None)
        return Path(base) if base else Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def dist_dir() -> Path:
    """前端构建产物目录。"""
    return resource_dir() / "frontend" / "dist"


def data_dir() -> Path:
    """可写数据目录，按平台取默认位置，允许环境变量覆盖。"""
    env = os.environ.get("MPHAWK_DATA_DIR", "").strip()
    if env:
        p = Path(env).expanduser()
    elif sys.platform == "win32":
        p = Path(os.environ.get("APPDATA") or Path.home()) / APP_NAME
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / APP_NAME
    else:
        p = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / APP_NAME
    p.mkdir(parents=True, exist_ok=True)
    return p


def db_path() -> Path:
    return data_dir() / "mp-hawk.db"


def log_path() -> Path:
    return data_dir() / "mp-hawk.log"


def secret_path() -> Path:
    return data_dir() / ".secret"
