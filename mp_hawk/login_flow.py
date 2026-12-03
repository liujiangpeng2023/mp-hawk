"""扫码登录微信读书：客户端内弹窗扫码，自动抓取 Cookie 入库。

设计要点：
- 只在 GUI 运行态可用（pywebview 已 start）。无 GUI 时调用返回明确错误，不崩进程。
- Cookie 提取三路兜底：get_cookies() → document.cookie → 用户手动粘贴
- 拿到 wr_vid + wr_skey 才判定登录成功（其余 cookie 只是附属）
- 入库前做一次 cover 验活，避免把半登录态写进库让 worker 反复失败
- 全流程放后台线程，HTTP 端点只负责触发与查状态
"""

from __future__ import annotations

import threading
import time
from typing import Any

from . import db, weread

# 探针号：任意公开大号即可，只用于验证 Cookie 是否可用
PROBE_BOOK_ID = "MP_WXS_3949607775"
COOKIE_NAME = "微信读书账号"
SCAN_TIMEOUT = 300.0          # 用户扫码最长等待 5 分钟
POLL_INTERVAL = 2.0

_lock = threading.Lock()
_state: dict[str, Any] = {
    "status": "idle",        # idle | running | success | error | cancelled | timeout
    "message": "",
    "cookie_id": 0,
    "started_at": 0.0,
    "finished_at": 0.0,
}


def status() -> dict[str, Any]:
    with _lock:
        return dict(_state)


def _set(**kw: Any) -> None:
    with _lock:
        _state.update(kw)


def start_scan() -> dict[str, Any]:
    """触发扫码。重复调用不会开第二个窗口。"""
    with _lock:
        if _state["status"] == "running":
            return dict(_state)
        _state.update(status="running", message="请在弹出窗口中扫码登录",
                      cookie_id=0, started_at=time.time(), finished_at=0.0)
    threading.Thread(target=_scan_worker, daemon=True, name="cookie-scan").start()
    return status()


def cancel_scan() -> dict[str, Any]:
    with _lock:
        if _state["status"] == "running":
            _state.update(status="cancelled", message="已取消",
                          finished_at=time.time())
    return status()


def is_logged_in() -> bool:
    """库里是否已有可用 Cookie。"""
    return db.q1(
        "SELECT 1 FROM cookies WHERE status!='disabled' "
        "AND (cooldown_until='' OR cooldown_until<=datetime('now','localtime')) LIMIT 1"
    ) is not None


# ---------------- 内部实现 ----------------

def _scan_worker() -> None:
    try:
        import webview  # 延迟导入：无 GUI 环境下不拖慢后端启动
    except Exception as e:
        _set(status="error", message=f"界面组件不可用：{e}", finished_at=time.time())
        return

    win = None
    closed = threading.Event()
    try:
        win = webview.create_window(
            "登录微信读书", "https://weread.qq.com/",
            width=480, height=760, resizable=True, on_top=True,
        )
        try:
            win.events.closed += lambda: closed.set()
        except Exception:
            pass

        deadline = time.time() + SCAN_TIMEOUT
        cookie_str = ""
        while time.time() < deadline:
            if closed.is_set():
                _set(status="cancelled", message="窗口已关闭，未完成登录",
                     finished_at=time.time())
                return
            time.sleep(POLL_INTERVAL)
            ck = _read_cookie(win)
            if "wr_vid" in ck and "wr_skey" in ck:
                cookie_str = "; ".join(f"{k}={v}" for k, v in ck.items())
                break

        if not cookie_str:
            _set(status="timeout", message="等待超时，请重新扫码", finished_at=time.time())
            return

        _set(message="登录成功，正在验证账号…")
        ok, msg = _save_cookie(cookie_str)
        _set(status="success" if ok else "error", message=msg,
             cookie_id=_state.get("cookie_id", 0), finished_at=time.time())
    except Exception as e:
        _set(status="error", message=f"扫码流程异常：{type(e).__name__}: {e}",
             finished_at=time.time())
    finally:
        try:
            if win is not None:
                win.destroy()
        except Exception:
            pass


def _read_cookie(win) -> dict[str, str]:
    """三路兜底读取 Cookie，返回 name->value。"""
    out: dict[str, str] = {}
    try:
        groups = win.get_cookies() or []
    except Exception:
        groups = []
    for g in groups:
        try:
            items = g.items()
        except AttributeError:
            items = getattr(g, "__dict__", {}).items()
        for k, v in items:
            val = getattr(v, "value", v)
            if k and val is not None:
                out[str(k)] = str(val)
    if out:
        return out
    # 兜底：document.cookie 只能取非 HttpOnly，聊胜于无
    try:
        raw = win.evaluate_js("document.cookie") or ""
    except Exception:
        raw = ""
    for kv in str(raw).split(";"):
        if "=" in kv:
            k, v = kv.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def _save_cookie(cookie: str) -> tuple[bool, str]:
    """验活后入库。同名记录做更新而不是堆积。"""
    client = weread.WereadClient()
    try:
        client.cover(cookie, PROBE_BOOK_ID)
    except weread.RiskError as e:
        return False, f"账号登录态无效（风控码 {e.code}），请重新扫码"
    except Exception as e:
        # 网络问题不该判死：写库但提示
        row = _upsert(cookie, note=f"未验活：{type(e).__name__}")
        _set(cookie_id=row)
        return True, "已保存，但验活未通过（网络异常），首次采集时再确认"

    cid = _upsert(cookie, note="")
    _set(cookie_id=cid)
    return True, "登录成功，Cookie 已保存"


def _upsert(cookie: str, note: str = "") -> int:
    row = db.q1("SELECT id FROM cookies WHERE name=?", (COOKIE_NAME,))
    if row:
        db.ex("UPDATE cookies SET value=?, status='active', cooldown_until='', "
              "last_ok_at=datetime('now','localtime'), last_err=?, fail_count=0 WHERE id=?",
              (cookie, note, row["id"]))
        return int(row["id"])
    return int(db.ex(
        "INSERT INTO cookies(name,value,last_ok_at,last_err,owner_id) "
        "VALUES(?,?,datetime('now','localtime'),?,0)",
        (COOKIE_NAME, cookie, note)))
