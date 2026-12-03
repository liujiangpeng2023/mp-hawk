"""FastAPI 应用（单机客户端版）：API 路由 + 内嵌前端

相对服务器版的差异（2026-12 桌面化改造）：
- 删除登录/会话/口令哈希：本机单用户，打开即用
- 删除多租户：users / user_feeds / owner_id 不再参与可见性过滤
- 删除开放 API（/open/v1、api_keys、api_logs）与用户管理接口
- 数据目录改到用户目录（%APPDATA%\\mp-hawk），不再写安装目录
- 新增扫码登录端点（见 login_flow）

保留原样：
- 采集调度、自适应排期、风控口径（worker.py / weread.py 未改动）
- 文章、日志、队列、设置、推送、快照、CSV 导出
- SPA 兜底与路径穿越防护
"""

from __future__ import annotations

import csv
import io
import json
import logging
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from . import VERSION, db, login_flow, paths, weread
from .notify import KINDS
from .worker import feed_gap_seconds, worker

DIST_DIR = paths.dist_dir()
ALLOWED_SHORT_HOSTS = {"mp.weixin.qq.com", "www.mp.weixin.qq.com", "wap.qq.com"}

# 单机固定用户：所有请求视为本机所有者
LOCAL_USER = {"id": 0, "username": "本机", "role": "admin"}

log = logging.getLogger("mp-hawk")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    _ensure_local_cookie_pool()
    worker.start()
    yield


app = FastAPI(title="mp-hawk", lifespan=lifespan, docs_url=None, redoc_url=None,
              openapi_url=None)

_client = weread.WereadClient()


def _ensure_local_cookie_pool():
    """老库迁移：服务器版的用户私有 Cookie（owner_id>0）在单机版统一归本机。"""
    try:
        n = db.exn("UPDATE cookies SET owner_id=0 WHERE owner_id!=0")
        if n:
            log.info("已把 %d 个用户私有 Cookie 归并到本机", n)
    except Exception as e:
        log.warning("Cookie 归属归并失败（忽略）: %s", e)


async def _read_json(request: Request) -> dict:
    try:
        body = await request.json()
        return body if isinstance(body, dict) else {}
    except Exception:
        raise HTTPException(400, "参数错误")


# ---------------- 身份（单机占位，前端路由守卫仍依赖 /api/me） ----------------

@app.get("/api/me")
async def me():
    return {"user": LOCAL_USER["username"], "role": LOCAL_USER["role"]}


@app.get("/api/app/info")
async def app_info():
    return {
        "version": VERSION,
        "data_dir": str(paths.data_dir()),
        "db_path": str(paths.db_path()),
        "worker_running": worker.running,
        "logged_in": login_flow.is_logged_in(),
    }


# ---------------- 公众号 ----------------

@app.get("/api/feeds")
async def feeds():
    rows = db.q("""
        SELECT f.id, f.book_id, f.name, f.avatar, f.last_review_id, f.last_collect_at,
          f.last_status, f.fail_reason, f.created_at, f.next_due_at, f.created_by,
          (SELECT COUNT(*) FROM articles a WHERE a.feed_id=f.id) article_count,
          (SELECT title FROM articles a WHERE a.feed_id=f.id ORDER BY a.id DESC LIMIT 1) last_title
          FROM feeds f ORDER BY f.id""")
    return {"feeds": rows}


@app.post("/api/feeds")
async def feed_add(request: Request):
    body = await _read_json(request)
    text, name = body.get("input", ""), body.get("name", "")
    try:
        book_id, li = weread.normalize_book_id(text)
    except weread.ShortLinkError as e:
        # SSRF 防护：只展开微信域名的短链
        from urllib.parse import urlparse
        host = (urlparse(e.url).hostname or "").lower()
        if host not in ALLOWED_SHORT_HOSTS:
            raise HTTPException(400, "只支持微信公众号文章链接（mp.weixin.qq.com）")
        try:
            page = await run_in_threadpool(_client.expand_short, e.url)
        except Exception:
            raise HTTPException(400, "短链展开失败，请粘贴完整链接")
        biz = weread.extract_biz_from_html(page.decode("utf-8", "replace"))
        if not biz:
            raise HTTPException(400, "短链页面未解析到 __biz，请换完整链接")
        try:
            book_id = weread.biz_to_book_id(biz)
        except ValueError as ee:
            raise HTTPException(400, f"biz 换算失败：{ee}")
        li = weread.LinkInfo(original_url=e.url, biz=biz, book_id=book_id)
    except ValueError as e:
        raise HTTPException(400, str(e))

    # 公众号名不预填：cover.title 是最新文章标题不是号名，等首采从正文页 nickname 回填
    try:
        fid = db.ex("INSERT INTO feeds(book_id,name,link_info,created_by) VALUES(?,?,?,0)",
                    (book_id, name, json.dumps({
                        "source": li.source, "original_url": li.original_url,
                        "biz": li.biz, "book_id": book_id,
                        "parse_status": "success"}, ensure_ascii=False)))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "该公众号已添加")
    worker.enqueue(fid, manual=True)
    return {"id": fid, "book_id": book_id, "name": name}


@app.delete("/api/feeds/{feed_id}")
async def feed_del(feed_id: int):
    if not db.q1("SELECT 1 FROM feeds WHERE id=?", (feed_id,)):
        raise HTTPException(404, "不存在")
    db.ex("DELETE FROM user_feeds WHERE feed_id=?", (feed_id,))
    db.ex("DELETE FROM webhooks WHERE feed_id=?", (feed_id,))
    db.ex("DELETE FROM articles WHERE feed_id=?", (feed_id,))
    db.ex("DELETE FROM collect_logs WHERE feed_id=?", (feed_id,))
    db.ex("DELETE FROM feeds WHERE id=?", (feed_id,))
    return {"ok": True}


@app.post("/api/feeds/{feed_id}/collect")
async def feed_collect(feed_id: int):
    if not db.q1("SELECT 1 FROM feeds WHERE id=?", (feed_id,)):
        raise HTTPException(404, "不存在")
    if not worker.enqueue(feed_id, manual=True):
        raise HTTPException(429, "队列已满，请稍后再试")
    return {"ok": True, "queued": True}


# ---------------- 文章 ----------------

def _like_escape(s: str) -> str:
    return s.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")


def _article_cond(feed_id: str, q: str, restricted: str) -> tuple[list[str], list]:
    cond, args = ["1=1"], []
    if feed_id:
        try:
            fid = int(feed_id)
        except ValueError:
            raise HTTPException(400, "feed_id 参数错误")
        cond.append("a.feed_id=?")
        args.append(fid)
    if q:
        kw = f"%{_like_escape(q)}%"
        cond.append("(a.title LIKE ? ESCAPE '\\' OR f.name LIKE ? ESCAPE '\\')")
        args.extend([kw, kw])
    if restricted == "1":
        cond.append("a.restricted=1")
    return cond, args


@app.get("/api/articles")
async def articles(page: int = 1, feed_id: str = "", q: str = "", restricted: str = ""):
    page = max(1, page)
    size = 20
    cond, args = _article_cond(feed_id, q, restricted)
    where = " AND ".join(cond)
    total = db.q1(f"SELECT COUNT(*) n FROM articles a JOIN feeds f ON f.id=a.feed_id "
                  f"WHERE {where}", tuple(args))["n"]
    rows = db.q(f"""SELECT a.id, a.feed_id, f.name feed_name, a.title, a.url, a.cover,
        a.published_at, a.collected_at, a.restricted, f.last_collect_at,
        a.read_num, a.like_num, a.source
        FROM articles a JOIN feeds f ON f.id=a.feed_id WHERE {where}
        ORDER BY a.id DESC LIMIT ? OFFSET ?""", tuple(args) + (size, (page - 1) * size))
    for r in rows:
        r["restricted"] = bool(r["restricted"])
    return {"total": total, "page": page, "size": size, "items": rows}


@app.get("/api/articles/export")
async def articles_export(feed_id: str = "", q: str = "", restricted: str = ""):
    """按当前筛选条件导出 CSV（全量，上限 5000 行）。"""
    cond, args = _article_cond(feed_id, q, restricted)
    rows = db.q(f"""SELECT a.id, f.name feed_name, a.title, a.published_at, a.collected_at,
        a.restricted, a.url FROM articles a JOIN feeds f ON f.id=a.feed_id
        WHERE {" AND ".join(cond)} ORDER BY a.id DESC LIMIT 5000""", tuple(args))

    def gen():
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["ID", "公众号", "标题", "发布时间", "采集时间", "受限", "原文链接"])
        for r in rows:
            w.writerow([r["id"], r["feed_name"], r["title"], r["published_at"],
                        r["collected_at"], "是" if r["restricted"] else "否", r["url"]])
        yield "\ufeff" + buf.getvalue()

    return StreamingResponse(gen(), media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=articles.csv"})


@app.get("/api/articles/{aid}")
async def article_one(aid: int):
    row = db.q1("SELECT id, url, feed_id, title, restricted, content_html "
                "FROM articles WHERE id=?", (aid,))
    if not row:
        raise HTTPException(404, "不存在")
    return {"id": row["id"], "url": row["url"], "title": row["title"],
            "restricted": row["restricted"], "content_html": row["content_html"]}


@app.get("/api/articles/{aid}/snapshot", response_class=HTMLResponse)
async def snapshot(aid: int):
    row = db.q1("SELECT title, content_html, feed_id FROM articles WHERE id=?", (aid,))
    if not row:
        raise HTTPException(404, "not found")
    html = weread.wrap_snapshot(row["title"], row["content_html"])
    # CSP 双保险：即使清洗被绕过，脚本也不执行
    return Response(html, media_type="text/html; charset=utf-8",
                    headers={"Content-Security-Policy":
                             "default-src 'none'; img-src https: http: data:; "
                             "style-src 'unsafe-inline'; frame-ancestors 'self'"})


# ---------------- 日志 ----------------

@app.get("/api/logs")
async def logs(page: int = 1, status: str = "", feed_id: str = "",
               q: str = "", date: str = ""):
    page = max(1, page)
    size = 30
    cond, args = ["1=1"], []
    if status:
        cond.append("l.status=?")
        args.append(status)
    if feed_id:
        cond.append("l.feed_id=?")
        args.append(feed_id)
    if q:
        cond.append("l.message LIKE ? ESCAPE '\\'")
        args.append(f"%{_like_escape(q)}%")
    if date:
        cond.append("date(l.created_at)=?")
        args.append(date)
    where = " AND ".join(cond)
    total = db.q1(f"SELECT COUNT(*) n FROM collect_logs l WHERE {where}", tuple(args))["n"]
    rows = db.q(f"""SELECT l.id, l.feed_id, COALESCE(f.name,'') feed_name, l.status,
        l.message, l.created_at FROM collect_logs l LEFT JOIN feeds f ON f.id=l.feed_id
        WHERE {where} ORDER BY l.id DESC LIMIT ? OFFSET ?""",
        tuple(args) + (size, (page - 1) * size))
    return {"total": total, "page": page, "size": size, "items": rows}


# ---------------- Cookie（单机：全部归本机） ----------------

def _cookie_rows() -> list[dict]:
    return db.q("""SELECT id, name, status, cooldown_until, last_ok_at, last_err,
        substr(value,1,12)||'…' masked FROM cookies ORDER BY id""")


@app.get("/api/cookies")
async def cookies():
    return {"cookies": _cookie_rows(), "logged_in": login_flow.is_logged_in()}


@app.post("/api/cookies")
async def cookie_add(request: Request):
    """手动粘贴兜底入口（扫码不可用时使用）。"""
    body = await _read_json(request)
    name, value = body.get("name", ""), body.get("value", "")
    value = value.strip()
    if value.lower().startswith("cookie:"):
        value = value[7:].strip()
    if "wr_" not in value:
        raise HTTPException(400, "Cookie 格式不对：应从 weread.qq.com 请求头复制，含 wr_vid 等字段")
    try:
        await run_in_threadpool(_client.cover, value, login_flow.PROBE_BOOK_ID)
    except weread.RiskError as e:
        raise HTTPException(400, f"Cookie 无效或已过期（{e.code}），请重新扫码")
    except Exception:
        raise HTTPException(400, "验活失败：网络错误或 Cookie 无效")
    if not name:
        name = f"cookie-{int(time.time()) % 100000}"
    cid = db.ex("INSERT INTO cookies(name,value,last_ok_at,owner_id) "
                "VALUES(?,?,datetime('now','localtime'),0)", (name, value))
    return {"id": cid}


@app.delete("/api/cookies/{cid}")
async def cookie_del(cid: int):
    if db.exn("DELETE FROM cookies WHERE id=?", (cid,)) == 0:
        raise HTTPException(404, "不存在")
    return {"ok": True}


# ---------------- 扫码登录（客户端专属） ----------------

@app.post("/api/cookies/scan")
async def cookie_scan():
    return login_flow.start_scan()


@app.get("/api/cookies/scan/status")
async def cookie_scan_status():
    return login_flow.status()


@app.post("/api/cookies/scan/cancel")
async def cookie_scan_cancel():
    return login_flow.cancel_scan()


# ---------------- 推送 ----------------

@app.get("/api/webhooks")
async def webhooks():
    rows = db.q("""SELECT w.id, w.owner_id, w.feed_id, COALESCE(f.name,'全部公众号') feed_name,
        w.kind, w.url, w.enabled, w.last_ok_at, w.last_err FROM webhooks w
        LEFT JOIN feeds f ON f.id=w.feed_id ORDER BY w.id""")
    return {"webhooks": rows}


@app.post("/api/webhooks")
async def webhook_add(request: Request):
    body = await _read_json(request)
    kind, url = body.get("kind", ""), body.get("url", "").strip()
    secret = body.get("secret", "").strip()
    feed_id = body.get("feed_id", 0)
    if kind not in KINDS:
        raise HTTPException(400, "未知推送类型")
    if not url.startswith("https://"):
        raise HTTPException(400, "webhook 地址必须 https://")
    try:
        feed_id = int(feed_id)
    except (ValueError, TypeError):
        raise HTTPException(400, "feed_id 参数错误")
    if feed_id and not db.q1("SELECT 1 FROM feeds WHERE id=?", (feed_id,)):
        raise HTTPException(404, "公众号不存在")
    db.ex("INSERT INTO webhooks(owner_id,feed_id,kind,url,secret) VALUES(0,?,?,?,?)",
          (feed_id, kind, url, secret))
    return {"ok": True}


@app.delete("/api/webhooks/{hid}")
async def webhook_del(hid: int):
    if db.exn("DELETE FROM webhooks WHERE id=?", (hid,)) == 0:
        raise HTTPException(404, "不存在")
    return {"ok": True}


# ---------------- 设置与状态 ----------------

@app.get("/api/settings")
async def settings():
    rows = db.q("SELECT key, value FROM settings WHERE key IN "
                "('interval_minutes','jitter_minutes','feed_gap_seconds','inner_gap_seconds')")
    return {r["key"]: r["value"] for r in rows}


@app.put("/api/settings")
async def settings_put(request: Request):
    body = await _read_json(request)
    for key, lo, hi in (("interval_minutes", 30, 10080), ("jitter_minutes", 0, 15),
                        ("feed_gap_seconds", 30, 3600), ("inner_gap_seconds", 2, 60)):
        if key in body:
            try:
                n = int(body[key])
            except (ValueError, TypeError):
                raise HTTPException(400, f"{key} 必须是数字")
            if not lo <= n <= hi:
                extra = "（风控红线）" if key in ("interval_minutes", "feed_gap_seconds",
                                                "inner_gap_seconds") else ""
                raise HTTPException(400, f"{key} 取值范围 {lo}~{hi}{extra}")
            db.set_setting(key, str(n))
    return {"ok": True}


@app.get("/api/status")
async def status():
    ok = db.q1("SELECT COUNT(*) n FROM cookies WHERE status!='disabled' "
               "AND (cooldown_until='' OR cooldown_until<=datetime('now','localtime'))")["n"]
    allc = db.q1("SELECT COUNT(*) n FROM cookies WHERE status!='disabled'")["n"]
    today_new = db.q1("SELECT COUNT(*) n FROM articles "
                      "WHERE date(collected_at)=date('now','localtime')")["n"]
    latest = db.q("""SELECT a.id, a.title, f.name feed_name, a.collected_at, a.restricted
        FROM articles a JOIN feeds f ON f.id=a.feed_id
        ORDER BY a.id DESC LIMIT 5""")
    for r in latest:
        r["restricted"] = bool(r["restricted"])
    unhealthy = db.q("""SELECT f.id, f.name, f.last_status, f.fail_reason
        FROM feeds f WHERE f.last_status IN ('fail','risk')
        AND f.last_collect_at > datetime('now','localtime','-1 day') LIMIT 8""")
    rows = db.q("""SELECT date(collected_at) d, COUNT(*) n FROM articles
        WHERE date(collected_at) >= date('now','localtime','-6 days')
        GROUP BY d""")
    got = {r["d"]: r["n"] for r in rows}
    trend = []
    for i in range(6, -1, -1):
        day = (datetime.now() - timedelta(days=i)).strftime("%Y-%m-%d")
        trend.append({"date": day, "count": got.get(day, 0)})

    api_health = []
    cover_ok = db.q1("SELECT 1 FROM collect_logs WHERE status IN ('new','skip') "
                     "AND created_at > datetime('now','localtime','-1 day') LIMIT 1")
    api_health.append({"api": "cover", "label": "最新篇 (mp/cover)",
                       "ok": bool(cover_ok),
                       "note": "增量采集主通道" if cover_ok else "24h 无成功记录"})
    content_ok = db.q1("SELECT 1 FROM articles WHERE content_html!='' "
                       "AND collected_at > datetime('now','localtime','-1 day') LIMIT 1")
    api_health.append({"api": "content", "label": "正文 (mp/content)",
                       "ok": bool(content_ok),
                       "note": "正文抓取通道" if content_ok else "24h 无正文入库"})
    return {
        "running": worker.running, "queue": worker.queue_len(),
        "last_round_finished_at": db.get_setting("last_round_finished_at", ""),
        "interval_minutes": db.get_setting("interval_minutes", "60"),
        "cookies_ok": ok, "cookies_all": allc,
        "today_new": today_new,
        "latest_articles": latest,
        "unhealthy_feeds": unhealthy,
        "trend_7d": trend,
        "api_health": api_health,
        "next_round": worker.next_round_info(),
    }


@app.get("/api/collect_activity")
async def collect_activity():
    """采集频率可视化：近 1h 按分钟 / 近 24h 按小时。

    只统计真实采集动作（new/skip/fail/risk/restricted），
    排除 round（轮次/续期/回填总结）与 sched（排期计划）调度噪音。
    """
    activity_states = "('new','skip','fail','risk','restricted')"
    rows = db.q(f"""SELECT strftime('%H:%M', created_at) m, COUNT(*) n
        FROM collect_logs WHERE status IN {activity_states}
        AND created_at > datetime('now','localtime','-1 hour')
        GROUP BY m""")
    got = {r["m"]: r["n"] for r in rows}
    minute = []
    now = datetime.now()
    for i in range(59, -1, -1):
        key = (now - timedelta(minutes=i)).strftime("%H:%M")
        minute.append({"label": key, "count": got.get(key, 0)})

    rows = db.q(f"""SELECT strftime('%m-%d %H', created_at) h, COUNT(*) n
        FROM collect_logs WHERE status IN {activity_states}
        AND created_at > datetime('now','localtime','-24 hours')
        GROUP BY h""")
    got = {r["h"]: r["n"] for r in rows}
    hour = []
    for i in range(23, -1, -1):
        key = (now - timedelta(hours=i)).strftime("%m-%d %H")
        hour.append({"label": key, "count": got.get(key, 0)})
    return {"minute": minute, "hour": hour}


@app.get("/api/queue")
async def queue_view():
    tasks = worker.queue_snapshot()
    names = {f["id"]: (f["name"] or "（未回填）") for f in db.q("SELECT id,name FROM feeds")}
    items = []
    now = datetime.now()
    for i, t in enumerate(tasks):
        if t["state"] == "running":
            est = "执行中（开始于 " + t["started_at"][-8:-3] + "）"
        else:
            eta = now + timedelta(seconds=feed_gap_seconds() * i)
            est = "~" + eta.strftime("%H:%M")
        items.append({"feed_id": t["feed_id"], "feed_name": names.get(t["feed_id"], "?"),
                      "manual": t["manual"], "state": t["state"], "eta": est,
                      "kind": "manual" if t["manual"] else "auto"})
    upcoming = [{"id": f["id"], "name": f["name"] or "（未命名）",
                 "next_due_at": f["next_due_at"], "last_status": f["last_status"]}
                for f in db.q("SELECT id,name,next_due_at,last_status FROM feeds "
                              "WHERE next_due_at!='' ORDER BY next_due_at")]
    hourly = [dict(r) for r in db.q(
        "SELECT strftime('%H', created_at) h, COUNT(*) n FROM collect_logs "
        "WHERE created_at>=datetime('now','localtime','-24 hours') "
        "AND status IN ('new','skip','restricted') GROUP BY h")]
    return {"now": now.strftime("%Y-%m-%d %H:%M:%S"),
            "running": worker.running, "queue": worker.queue_len(),
            "next_round": worker.next_round_info(), "items": items,
            "upcoming": upcoming, "hourly": hourly}


# ---------------- 前端（SPA fallback，防路径穿越） ----------------

def _spa_index() -> str:
    f = DIST_DIR / "index.html"
    if not f.is_file():
        raise RuntimeError(f"前端未构建：缺少 {f}，请先 cd frontend && npm run build")
    return f.read_text(encoding="utf-8")


@app.get("/", response_class=HTMLResponse)
async def index():
    return HTMLResponse(_spa_index(), headers=_spa_headers())


@app.get("/{path:path}")
async def spa_fallback(path: str):
    # API 路径不走 SPA 兜底：拼错的接口要返回 404 JSON，不能用 200+HTML 掩盖
    if path.startswith("api/"):
        return JSONResponse({"error": "not found"}, status_code=404)
    # 静态文件只在 dist/ 内查；resolve 后必须仍在 dist/ 内，否则回落 index.html
    try:
        f = (DIST_DIR / path).resolve()
        f.relative_to(DIST_DIR.resolve())
        if f.is_file():
            headers = {"Cache-Control": "public, max-age=31536000, immutable"} \
                if path.startswith("assets/") else {"Cache-Control": "no-cache"}
            headers["X-Content-Type-Options"] = "nosniff"
            return Response(f.read_bytes(), media_type=_mime(path), headers=headers)
    except (ValueError, OSError):
        pass
    # hash 路由 SPA：非入口路径归一，由前端路由守卫重新分发
    return RedirectResponse("/", status_code=302)


def _spa_headers() -> dict:
    return {
        "Cache-Control": "no-cache",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'self'; img-src https: http: data:; "
                                   "style-src 'self' 'unsafe-inline'; script-src 'self'; "
                                   "connect-src 'self'; frame-ancestors 'self'",
    }


def _mime(path: str) -> str:
    if path.endswith((".html", ".htm")):
        return "text/html; charset=utf-8"
    if path.endswith(".js"):
        return "application/javascript"
    if path.endswith(".mjs"):
        return "text/javascript"
    if path.endswith(".css"):
        return "text/css"
    if path.endswith(".png"):
        return "image/png"
    if path.endswith((".jpg", ".jpeg")):
        return "image/jpeg"
    if path.endswith(".webp"):
        return "image/webp"
    if path.endswith(".svg"):
        return "image/svg+xml"
    if path.endswith(".ico"):
        return "image/x-icon"
    if path.endswith((".json", ".map")):
        return "application/json"
    if path.endswith(".woff"):
        return "font/woff"
    if path.endswith(".woff2"):
        return "font/woff2"
    if path.endswith(".ttf"):
        return "font/ttf"
    if path.endswith(".txt"):
        return "text/plain; charset=utf-8"
    return "application/octet-stream"


# 统一错误格式：{"error": "..."} 前端直接读
@app.exception_handler(HTTPException)
async def http_exc_handler(request, exc):
    return JSONResponse({"error": exc.detail}, status_code=exc.status_code)
