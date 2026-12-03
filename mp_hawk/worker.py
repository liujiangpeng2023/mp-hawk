"""采集 worker：全局单消费队列 + 间隔制调度（线程实现，不阻塞事件循环）"""

from __future__ import annotations

import json
import logging
import queue
import random
import threading
import time
from datetime import datetime, timedelta

from . import db, weread
from .notify import send as notify_send
from .notify import send_text as notify_text

log = logging.getLogger("mp-hawk")

SOFT_RISK_COOLDOWN = timedelta(minutes=45)   # 限流页：只冷却 45 分钟
HARD_RISK_COOLDOWN = timedelta(hours=24)     # -2010/-2012/-2041
FEED_GAP_DEFAULT = 60                        # 号与号间隔默认 60s（可在设置里改，30~3600）
INNER_GAP_DEFAULT = 4                        # 单号内 cover->content 停顿下限默认 4s（2~60）


def feed_gap_seconds() -> int:
    try:
        n = int(db.get_setting("feed_gap_seconds", str(FEED_GAP_DEFAULT)))
    except (ValueError, TypeError):
        log.warning("feed_gap_seconds 读取失败，回落默认 %ds", FEED_GAP_DEFAULT)
        n = FEED_GAP_DEFAULT
    return max(30, min(3600, n))


def inner_gap_seconds() -> int:
    try:
        n = int(db.get_setting("inner_gap_seconds", str(INNER_GAP_DEFAULT)))
    except (ValueError, TypeError):
        log.warning("inner_gap_seconds 读取失败，回落默认 %ds", INNER_GAP_DEFAULT)
        n = INNER_GAP_DEFAULT
    return max(2, min(60, n))


def now_str() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")



# ---------------- 自适应排期：频率画像 × 时段系数 ----------------

inner_gap_seconds_orig = inner_gap_seconds

def _hour_factor(h: int) -> float:
    """时段系数：实测 95% 发文在 18-24 点。热档加密、冷档放宽。"""
    if 18 <= h < 24:
        return 0.6
    if 12 <= h < 18:
        return 0.85
    return 1.35   # 00-12 冷档（凌晨~上午）


def _feed_profile(feed_id: int, created_at: str) -> tuple[float, float, bool]:
    """返回 (rate篇/天, base_hours, 冷启动)。画像从 articles 滚动学习，不落库。"""
    now = datetime.now()
    try:
        sub_days = max(0.5, (now - datetime.strptime(created_at, "%Y-%m-%d %H:%M:%S")).total_seconds() / 86400)
    except ValueError:
        sub_days = 7.0
    score = 0.0
    for a in db.q("SELECT published_at FROM articles WHERE feed_id=? AND published_at!=''", (feed_id,)):
        try:
            p = datetime.strptime(a["published_at"][:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        age = (now - p).total_seconds() / 86400
        if age <= 7:
            score += 0.5 ** (age / 3.5)   # 半衰期 3.5 天
    window = min(7.0, sub_days)
    rate = max(score / window, 0.25)     # 下限防饿死
    collected = db.q1("SELECT COUNT(*) n FROM collect_logs WHERE feed_id=? "
                      "AND status IN ('new','skip','restricted')", (feed_id,))["n"]
    if sub_days < 3 or collected < 6:
        return rate, 3.0, True           # 冷启动：密集探
    return rate, max(2.0, min(14.0, 3.0 / (rate ** 0.85))), False


def _feed_active(feed_id: int) -> bool:
    """号是否仍在采集范围：管理员建的号永远在；用户自助号须仍有人绑定。
    停采号（退订触发器置空排期）的排期不应被采集完成路径写回，否则停采被复活。"""
    f = db.q1("SELECT created_by FROM feeds WHERE id=?", (feed_id,))
    if not f:
        return False
    if f["created_by"] == 0:
        return True
    return bool(db.q1("SELECT 1 t FROM user_feeds WHERE feed_id=?", (feed_id,)))


def _schedule_feed(feed_id: int, last_status: str):
    """采集完成时算下次到期时刻并写库；返回 (due_at, gap_hours)。"""
    feed = db.q1("SELECT created_at, skip_streak FROM feeds WHERE id=?", (feed_id,))
    if not feed:
        return "", 0.0
    rate, base, cold = _feed_profile(feed_id, feed["created_at"])
    risked = last_status == "risk"
    if last_status in ("fail", "risk"):
        base *= 1.5                      # 失败号降频，等恢复
    streak = feed["skip_streak"]
    skip_factor = min(1.6, 1.08 ** max(0, streak))   # 连续 skip 缓慢拉长
    if cold:
        skip_factor = 1.0
        hour_f = min(_hour_factor((datetime.now() + timedelta(hours=base)).hour), 1.0)   # 冷启动密集探：冷档不放宽
    else:
        # 档位按预计到期时刻取（迭代一次）：17:59 采完 base 5h，应按 23 点档算而不是 17 点档
        hour_f = _hour_factor((datetime.now() + timedelta(hours=base)).hour)
    if risked:
        hour_f = max(hour_f, 1.0)   # 风控号只放宽不缩短（含冷启动组合，否则 1.5×0.6≈0.9 变相提速）
    # clamp 放抖动后：名义上限 14h 不被 ×1.15 逃逸成 16.1h
    gap_s = max(1.5 * 3600, min(14.0 * 3600, base * hour_f * skip_factor * 3600
                                * random.uniform(0.9, 1.15)))  # 随机化去机器特征
    due = datetime.now() + timedelta(seconds=gap_s)
    due_s = due.strftime("%Y-%m-%d %H:%M:%S")
    # 停采保护：退订触发器置空排期后，采集收尾不得写回（防停采被复活）
    db.ex("UPDATE feeds SET next_due_at=? WHERE id=? AND next_due_at!=''",
          (due_s, feed_id))
    tier = {0.6: "热档×0.6", 0.85: "平档×0.85", 1.35: "冷档×1.35"}.get(hour_f) or "封顶"
    raw_s = base * hour_f * skip_factor * 3600
    jf = gap_s / raw_s if raw_s else 0.0
    clamped = abs(gap_s - 14.0*3600) < 1 or abs(gap_s - 1.5*3600) < 1   # 恰好等于边界=被 clamp 裁切
    try:
        db.ex("INSERT INTO collect_logs(feed_id,status,message) VALUES(?,'sched',?)",
              (feed_id, f"→ 下次 {due_s[11:16]}（rate {rate:.2f}/天 base {base:.1f}h {tier} skip×{skip_factor:.2f} "
                        f"抖动×{jf:.2f} 原始{raw_s/3600:.1f}h 最终{gap_s/3600:.1f}h{' 触发clamp' if clamped else ''}"
                        f"{' 冷启' if cold else ''}{' risk退避' if risked else ''} 触发:{last_status}）"))
    except Exception as e:   # 日志失败不影响排期（UPDATE 已提交）
        log.warning("sched 日志写入失败 feed=%s: %s", feed_id, e)
    return due_s, gap_s / 3600

class Worker:
    # ---- 对外 ----

    def start(self):
        self._recover_pending()   # 重启空窗修复：内存队列丢失的到期号立即恢复排期
        t1 = threading.Thread(target=self._scheduler_loop, daemon=True, name="scheduler")
        t2 = threading.Thread(target=self._consume_loop, daemon=True, name="consumer")
        t3 = threading.Thread(target=self._refresh_loop, daemon=True, name="cookie-refresh")
        t1.start(); t2.start(); t3.start()
        self._threads = [t1, t2, t3]
        log.info("worker 启动（间隔制调度 + 单消费队列 + Cookie 续期）")

    def _recover_pending(self):
        """重启时队列（内存态）丢失。enqueue 占位会把到期的号顺延到恰好 now+4h，
        重启后这类号的排期已不代表真实画像；按「排期≈now+4h 且自到期后未采集」精确识别，
        重置为随机 2~6 分钟内到期，避免最长 4h 空窗。正常排期（随机时刻）几乎不会恰好落在
        该窗口，不受影响；停采号（空排期）不适用本条件，天然排除。"""
        try:
            n = db.exn("""UPDATE feeds SET next_due_at=datetime('now','localtime',
                    '+'||CAST(abs(random()) % 5 + 2 AS TEXT)||' minutes')
                WHERE next_due_at BETWEEN datetime('now','localtime','+180 minutes')
                    AND datetime('now','localtime','+250 minutes')
                AND (last_collect_at='' OR last_collect_at<datetime('now','localtime','-30 minutes'))
                AND (created_by=0 OR EXISTS(SELECT 1 FROM user_feeds WHERE user_feeds.feed_id=feeds.id))""")
            if n:
                log.warning("重启恢复：%d 个号的上次运行占位排期被重置为立即到期", n)
        except Exception as e:
            log.warning("重启恢复失败（不影响启动）: %s", e)

    def enqueue(self, feed_id: int, manual: bool = False) -> bool:
        """入队；队列满返回 False（界面提示，不无限堆积）。
        自动任务去重：已在队列/执行中的号不重复入队，且入队后立即顺延到期时刻
        （由采集完成时的 _schedule_feed 重排为真实画像间隔）。"""
        if not manual:
            # 先占位（只顺延已到期的，不覆盖可能已更新的排期，也不复活空排期=已停采），再原子 check+put
            db.ex("UPDATE feeds SET next_due_at=datetime('now','localtime','+4 hours') "
                  "WHERE id=? AND next_due_at!='' "
                  "AND next_due_at<=datetime('now','localtime')", (feed_id,))
            with self._qlock:
                dup = (self.current and self.current.get("feed_id") == feed_id) or \
                      any(fid == feed_id for fid, _m in list(self.tasks.queue))
                if dup:
                    return True
                try:
                    self.tasks.put_nowait((feed_id, manual))
                except queue.Full:
                    return False
            return True
        try:
            self.tasks.put_nowait((feed_id, manual))
            return True
        except queue.Full:
            return False

    def queue_len(self) -> int:
        return self.tasks.qsize()

    def queue_snapshot(self) -> list[dict]:
        """队列快照（不消费）：当前执行 + 排队中的任务，按执行顺序。"""
        out = []
        with self._qlock:
            for _ in range(3):   # deque 迭代竞态重试
                try:
                    items: list[tuple] = list(self.tasks.queue)
                    break
                except RuntimeError:
                    continue
            else:
                items = []
            if self.current:
                out.append({"feed_id": self.current["feed_id"],
                            "manual": self.current["manual"], "state": "running",
                            "kind": self.current.get("kind", "collect"),
                            "started_at": self.current["started_at"]})
        for fid, manual in items:
            out.append({"feed_id": fid, "manual": manual, "state": "queued",
                        "kind": "collect", "started_at": ""})
        return out

    def _round_settings(self):
        try:
            interval = max(30, int(db.get_setting("interval_minutes", "60")))
            jitter = max(0, int(db.get_setting("jitter_minutes", "5")))
        except ValueError:
            interval, jitter = 60, 5
        return interval, jitter

    def schedule_next(self, anchor: datetime | None = None):
        """自适应模式下兼容保留（settings_put 仍调用）：无整轮锚点可排。"""
        return datetime.now()

    def next_round_info(self) -> dict:
        """最近一个到期号的时刻（供前端展示）。"""
        r = db.q1("SELECT MIN(next_due_at) m FROM feeds WHERE next_due_at!=''")
        at = (r or {}).get("m") or ""
        ready = bool(at) and at <= now_str()
        return {"at": at, "earliest": at, "latest": at, "ready": ready}

    # ---- 调度：持久化锚点（到点即开，重启不漂移）----

    def _scheduler_loop(self):
        """自适应调度：每 tick 挑 next_due_at 到期的号入队，不再有整轮概念。"""
        # 旧整轮锚点迁移：一次性清理并留痕
        if db.get_setting("next_round_at", ""):
            db.ex("DELETE FROM settings WHERE key='next_round_at'")
            db.ex("INSERT INTO collect_logs(feed_id,status,message) VALUES(0,'sched','已切换自适应调度（按号频率×时段排期）')")
            # 首次切换：给所有号立即排期（未采集过的视为到期）
            for f in db.q("SELECT id, last_collect_at FROM feeds"):
                if not f["last_collect_at"]:
                    db.ex("UPDATE feeds SET next_due_at=datetime('now','localtime') WHERE id=?", (f["id"],))
                else:
                    self._reschedule_if_due_missing(f["id"])
        time.sleep(20)
        while True:
            try:
                time.sleep(60)
                if self.queue_len() > 8:
                    continue   # 队列深时暂停补入，防堆积
                # 全池预检：无可用 Cookie 顺延 30 分钟（只推迟自动任务）
                if self._available_cookies() == 0:
                    db.ex("UPDATE feeds SET next_due_at=datetime('now','localtime','+30 minutes') "
                          "WHERE next_due_at<=datetime('now','localtime')")
                    continue
                # 兜底：空排期的号（历史数据/迁移中断）立即视为到期，防饿死（零命中不开写事务）
                # 排除已停采号：created_by>0 且无人绑定 = 用户退订后自动停采，勿复活
                if db.q1("""SELECT 1 AS x FROM feeds WHERE next_due_at=''
                    AND (created_by=0 OR EXISTS(
                        SELECT 1 FROM user_feeds WHERE user_feeds.feed_id=feeds.id)) LIMIT 1"""):
                    db.ex("""UPDATE feeds SET next_due_at=datetime('now','localtime')
                        WHERE next_due_at='' AND (created_by=0 OR EXISTS(
                        SELECT 1 FROM user_feeds WHERE user_feeds.feed_id=feeds.id))""")
                # 挑到期号入队（每 tick 最多 3 个，防瞬间排满；其余下 tick 补）
                due = db.q("SELECT id FROM feeds WHERE next_due_at!='' "
                           "AND next_due_at<=datetime('now','localtime') ORDER BY next_due_at LIMIT 3")
                for f in due:
                    self.enqueue(f["id"], manual=False)
            except Exception:
                log.exception("scheduler loop 异常")
                time.sleep(60)

    def _reschedule_if_due_missing(self, feed_id: int):
        """next_due_at 为空但已采集过（历史数据/漏写）：按画像立即补排。
        用户自助号空排期=正常停采态，不在此复活（只补管理员号/仍有人绑定的号）。"""
        if not _feed_active(feed_id):
            return
        # abs() 兜底：random() 可为负，'+-13 minutes' 会让 datetime() 返回 NULL 违反 NOT NULL
        db.ex("UPDATE feeds SET next_due_at=datetime('now','localtime','+'||"
              "CAST(abs(random()) % 20 + 5 AS TEXT)||' minutes') "
              "WHERE id=? AND next_due_at=''", (feed_id,))

    def _boot_schedule(self):
        """自适应模式下兼容保留：不再有整轮锚点。"""
        pass

    def _enqueue_round(self):
        """自适应模式下兼容保留：调度循环直接按到期号入队。"""
        pass

    # ---- 消费：串行，同一时刻只有一个采集在跑 ----

    def __init__(self):
        self.tasks: queue.Queue = queue.Queue(maxsize=200)
        self.running = False
        self.current: dict | None = None   # {"feed_id","manual","started_at"} 供队列页展示
        self._last_feed_done_at = 0.0   # 上一个号完成时刻，消费侧号间节流
        self._threads: list[threading.Thread] = []
        self.client = weread.WereadClient()
        self._sched_lock = threading.Lock()   # schedule_next/收尾重排 互斥
        self._qlock = threading.Lock()        # 队列快照 vs 消费/清队列 互斥
        self._alert_at: dict[str, float] = {}  # 告警节流表

    def _consume_loop(self):
        # 轮内累计统计（复盘行用）
        round_stats = {"new": 0, "skip": 0, "fail": 0, "restricted": 0,
                       "risk": 0, "feeds": 0, "start": 0.0, "manual_mix": False}
        while True:
            try:
                feed_id, kind = self.tasks.get()
                manual = kind is True or kind == "manual"
                # 停采检查：排队期间被退订（触发器置空排期）的用户自助号直接跳过
                if not _feed_active(feed_id):
                    db.ex("INSERT INTO collect_logs(feed_id,status,message) "
                          "VALUES(?,'skip','已无人订阅，跳过本次采集')", (feed_id,))
                    continue
                with self._qlock:
                    self.running = True
                    self.current = {"feed_id": feed_id, "manual": manual,
                                    "kind": "collect",
                                    "started_at": now_str()}
                # 消费侧号间隔兜底（唯一节流点：自动轮/手动/补采全走这里）
                wait = feed_gap_seconds() - (time.time() - self._last_feed_done_at)
                if wait > 0:
                    time.sleep(wait)
                if round_stats["start"] == 0.0:
                    round_stats["start"] = time.time()
                start = time.time()
                stats = self._run_one(feed_id)
                round_stats["feeds"] += 1
                for k in ("new", "skip", "fail", "restricted", "risk"):
                    round_stats[k] += stats.get(k, 0)
                if manual:
                    round_stats["manual_mix"] = True
                # 复盘行只在整轮最后一个任务后写（队列空 = 本轮结束）。
                # 收尾重排对手动收尾同样生效：锚点停在旧时刻会在跑完瞬间触发下一轮。
                if self.tasks.empty():
                    self._finale_round(round_stats, manual)
                    round_stats = {"new": 0, "skip": 0, "fail": 0, "restricted": 0,
                                   "risk": 0, "feeds": 0, "start": 0.0,
                                   "manual_mix": False}
            except Exception:
                log.exception("consume loop 异常")
            finally:
                self._last_feed_done_at = time.time()
                with self._qlock:
                    self.running = False
                    self.current = None

    def _finale_round(self, round_stats: dict, manual: bool):
        """轮收尾：写复盘行、记录完成时刻、以完成时刻重排下一轮锚点。
        自动轮和手动收尾统一走这里（手动跑完同样重排，防旧锚点触发叠轮）。"""
        dur = int(time.time() - round_stats["start"]) if round_stats["start"] else 0
        parts = [f"新 {round_stats['new']}", f"跳过 {round_stats['skip']}"]
        if round_stats["fail"]:
            parts.append(f"失败 {round_stats['fail']}")
        if round_stats["restricted"]:
            parts.append(f"受限 {round_stats['restricted']}")
        if round_stats["risk"]:
            parts.append(f"风控 {round_stats['risk']}")
        if round_stats["manual_mix"]:
            tag = "混合"
        elif manual:
            tag = "手动"
        else:
            tag = "本轮"
        db.ex("INSERT INTO collect_logs(feed_id,status,message) VALUES(0,'round',?)",
              (f"{tag} {round_stats['feeds']} 个号：{' / '.join(parts)} | 耗时 {dur}s",))
        db.set_setting("last_round_finished_at", now_str())
        # 以本轮完成时刻重排下一轮（持久化锚点，重启不漂移）
        self.schedule_next()

    # ---- 单号采集 ----

    # ---- Cookie 自动续期：wr_skey 约 90 分钟滚动，访问首页触发 set-cookie 续命 ----

    def _refresh_loop(self):
        # 启动先等一会儿，避开采集高峰；之后每 2 小时全量续一次
        time.sleep(300)
        while True:
            try:
                rows = db.q("SELECT id, value FROM cookies WHERE status!='disabled'")
                for r in rows:
                    # 采集进行中先避让：续期与采集叠加请求频率易触发硬风控
                    waited = 0
                    while (self.running or self.queue_len() > 0) and waited < 1800:
                        time.sleep(30); waited += 30
                    self._refresh_one(r["id"], r["value"])
                    time.sleep(random.uniform(30, 60))   # 号间停顿，别连发
            except Exception:
                log.exception("cookie refresh loop 异常")
            time.sleep(2 * 3600)

    def _renew_cookie(self, cookie_id: int, cookie_val: str) -> str | None:
        """refresh + 新 skey 入库。返回新值；没换新/请求失败返回 None。"""
        try:
            new_val = self.client.refresh(cookie_val)
        except Exception as e:
            db.ex("UPDATE cookies SET last_err=? WHERE id=?",
                  (f"续期请求失败: {e}", cookie_id))
            return None
        if new_val == cookie_val:
            return None
        db.ex("UPDATE cookies SET value=?, last_err='' WHERE id=?", (new_val, cookie_id))
        log.info("cookie#%d 续期成功（新 skey 已入库）", cookie_id)
        return new_val

    def _refresh_one(self, cookie_id: int, cookie_val: str):
        try:
            new_val = self.client.refresh(cookie_val)
        except Exception as e:
            db.ex("UPDATE cookies SET last_err=? WHERE id=?",
                  (f"续期请求失败: {e}", cookie_id))
            return
        if new_val != cookie_val:
            db.ex("UPDATE cookies SET value=?, last_err='' WHERE id=?",
                  (new_val, cookie_id))
            log.info("cookie#%d 续期成功（新 skey 已入库）", cookie_id)
            return
        # renewal 对未到期 skey 不下发新值：不能直接判死，实测 cover 验活
        f = db.q1("SELECT book_id FROM feeds LIMIT 1")
        try:
            if f:
                self.client.cover(cookie_val, f["book_id"])
                # 能用就只清错误，不写“成功”（content 侧可能仍受限）
                db.ex("UPDATE cookies SET last_err='' WHERE id=?", (cookie_id,))
                log.info("cookie#%d renewal 未换新 skey，实测仍可用", cookie_id)
                return
        except Exception as e:
            log.debug("cookie#%d cover 验活异常: %s", cookie_id, e)
        db.ex("UPDATE cookies SET last_err=? WHERE id=?",
              ("续期失败且实测不可用，需重新扫码", cookie_id))
        name = db.q1("SELECT name FROM cookies WHERE id=?", (cookie_id,))["name"]
        self._alert(f"cookie_dead_{cookie_id}",
                    f"Cookie「{name}」已失效（续期失败且不可用），请重新扫码添加")

    # ---- 系统告警：走已配置的 webhook（feed_id=0 的全局通道），带节流防轰炸 ----

    _ALERT_THROTTLE = 4 * 3600   # 同类告警最小间隔
    # Cookie 类告警 key：这些与用户的私有 Cookie 直接相关，需同步推给配了个人告警通道的用户
    _ALERT_COOKIE_KEYS = ("cookie_dead_", "hard_risk_", "no_cookie")

    def _alert(self, key: str, text: str):
        """告警推送。key 用于节流：间隔内重复的告警只记日志不再推。"""
        now = time.time()
        with self._sched_lock:
            last = self._alert_at.get(key, 0)
            if now - last < self._ALERT_THROTTLE:
                log.info("告警节流跳过 %s: %s", key, text)
                return
            self._alert_at[key] = now
        db.ex("INSERT INTO collect_logs(feed_id,status,message) VALUES(0,'fail',?)",
              (text,))
        for w in db.q("SELECT kind,url,secret FROM webhooks "
                      "WHERE enabled=1 AND feed_id=0 AND owner_id=0"):
            try:
                notify_text(w["kind"], w["url"], w["secret"], f"【mp-hawk 告警】{text}")
            except Exception as e:
                log.warning("全局告警推送失败 #%s: %s", w.get("url", "?")[:40], e)
        # Cookie 类告警：另推所有用户个人告警通道（owner>0 且 feed_id=0，即个人系统告警）
        if any(key.startswith(p) or key == p for p in self._ALERT_COOKIE_KEYS):
            for w in db.q("""SELECT w.id, w.kind, w.url, w.secret FROM webhooks w
                           WHERE w.enabled=1 AND w.owner_id>0 AND w.feed_id=0"""):
                try:
                    notify_text(w["kind"], w["url"], w["secret"],
                                f"【mp-hawk 告警】{text}")
                    db.ex("UPDATE webhooks SET last_ok_at=datetime('now','localtime'), "
                          "last_err='' WHERE id=?", (w["id"],))
                except Exception as e:
                    db.ex("UPDATE webhooks SET last_err=? WHERE id=?", (str(e), w["id"]))
                    log.warning("用户告警推送失败 webhook#%s: %s", w["id"], e)

    def _recover_login(self, feed_id: int, cookie_id: int, cookie_val: str) -> str | None:
        """-2012 即时续期：renewal 换到新 skey 则入库并返回新值，否则 None。"""
        new_val = self._renew_cookie(cookie_id, cookie_val)
        if new_val is None:
            return None
        db.ex("INSERT INTO collect_logs(feed_id,status,message) VALUES(?,'round',?)",
              (feed_id, f"Cookie#{cookie_id} 撞到 -2012 登录超时，即时续期成功，重试本篇"))
        return new_val

    def _run_with_recover(self, feed_id: int, cookie_id: int, cookie_val: str, fn):
        """执行 weread 调用 fn(cookie_val)。
        -2012（登录超时）时先即时 renewal，换到新 skey 就用新值重试一次；
        其他风控码或续不上则原样抛出，由上层按原逻辑处置。"""
        try:
            return fn(cookie_val), cookie_val
        except weread.RiskError as e:
            if e.code != -2012:
                raise
            new_val = self._recover_login(feed_id, cookie_id, cookie_val)
            if not new_val:
                raise
            return fn(new_val), new_val

    def _run_one(self, feed_id: int) -> dict:
        stats = {"new": 0, "skip": 0, "fail": 0}
        feed = db.q1("SELECT * FROM feeds WHERE id=?", (feed_id,))
        if not feed:
            return stats

        cookie_row = self._pick_cookie(feed_id)
        if not cookie_row:
            self._feed_fail(feed_id, "无可用 Cookie")
            stats["fail"] += 1
            return stats
        cookie_id, cookie_val = cookie_row["id"], cookie_row["value"]

        # 1) cover：最新一篇（-2012 时即时续期重试一次）
        try:
            cv, cookie_val = self._run_with_recover(feed_id, cookie_id, cookie_val,
                lambda c: self.client.cover(c, feed["book_id"]))
        except weread.RiskError as e:
            self._hard_risk(feed_id, cookie_id, f"cover {e}")
            return stats
        except Exception as e:
            self._feed_fail(feed_id, f"cover: {e}")
            return stats
        self._cookie_seen(cookie_id)

        # 游标判重：reviewId 没变 = 无新文
        if cv.review_id == feed["last_review_id"]:
            db.ex("UPDATE feeds SET last_status='skip', fail_reason='', fail_streak=0, "
                  "skip_streak=skip_streak+1, "
                  "last_collect_at=datetime('now','localtime') WHERE id=?", (feed_id,))
            # cover 接口不保证带发布时间；缺失时从历史列表入库的元数据补展示
            pub_at = cv.pub_at
            if not pub_at:
                r = db.q1("SELECT published_at p FROM articles WHERE review_id=? "
                          "AND published_at!='' LIMIT 1", (cv.review_id,))
                if r:
                    pub_at = r["p"][:16]
            db.ex("INSERT INTO collect_logs(feed_id,status,message) VALUES(?,'skip',?)",
                  (feed_id, f"无新文（最新仍是《{cv.title[:30]}》，发布于 {pub_at or '未知'}）"))
            _schedule_feed(feed_id, "skip")
            stats["skip"] += 1
            return stats

        # 单号内 cover->content 停顿：设定值 + 0~2s 随机抖动（默认 4s，即原 5~12 保守档收窄后的档位）
        time.sleep(random.uniform(inner_gap_seconds(), inner_gap_seconds() + 2))

        # 2) content：正文 + 分类处置（-2012 时即时续期重试一次）
        try:
            body, cookie_val = self._run_with_recover(feed_id, cookie_id, cookie_val,
                lambda c: self.client.content(c, cv.review_id))
        except weread.RiskError as e:
            self._hard_risk(feed_id, cookie_id, f"content {e}")
            return stats
        except Exception as e:
            self._feed_fail(feed_id, f"content: {e}")
            return stats
        self._cookie_ok(cookie_id)

        content_html = weread.extract_content(body)
        cls = weread.classify_no_content(body, bool(content_html))
        # 原文链接从正文页提取真实地址；提取不到时回退 weread 阅读页（至少能看）
        url = weread.extract_article_url(body) or \
            f"https://weread.qq.com/web/reader/{feed['book_id']}"
        # 公众号名回填：名字缺着或是 bookId 占位时，从正文页 nickname 提取
        # （cover.title 是最新文章标题，不能当公众号名——feed 3 曾因此存成文章标题）
        nick = weread.extract_nickname(body)
        if nick and feed["name"] in ("", feed["book_id"]):
            db.ex("UPDATE feeds SET name=? WHERE id=?", (nick, feed_id))
            feed = dict(feed, name=nick)

        if cls == weread.DELETED:
            # 不入库，只推进游标（否则每轮重试一篇永远打不开的文）
            self._advance(feed_id, cv.review_id, "deleted", "文章已删除/违规")
            stats["skip"] += 1
            return stats

        if cls == weread.RESTRICTED:
            # 受限文照常入库（标题+链接+封面），游标前进
            html = "<p>该内容受微信保护，仅限微信内查看，请点「原文链接」。</p>"
            self._insert_article(feed_id, cv.review_id, cv.title, url, cv.cover, html,
                                 None, restricted=True)
            self._advance(feed_id, cv.review_id, "restricted", "")
            db.ex("INSERT INTO collect_logs(feed_id,status,message) VALUES(?,'restricted',?)",
                  (feed_id, f"受限文（仅微信内可看）：《{cv.title}》，已收录标题与链接"))
            self._push(feed_id, feed["name"], cv.title, url, "")
            stats["new"] += 1
            stats["restricted"] = stats.get("restricted", 0) + 1
            return stats

        if cls == weread.SOFT_RISK:
            # Cookie 冷却 45 分钟；还有其他可用 Cookie 就换号继续本轮，没有才中止
            db.ex("UPDATE cookies SET status='cooldown', "
                  "cooldown_until=datetime('now','localtime','+45 minutes'), "
                  "last_err='限流验证页', fail_count=fail_count+1 WHERE id=?", (cookie_id,))
            db.ex("UPDATE feeds SET last_status='risk', fail_reason='限流验证页，Cookie 冷却 45 分钟', "
                  "last_collect_at=datetime('now','localtime') WHERE id=?", (feed_id,))
            _schedule_feed(feed_id, "risk")
            remain = self.tasks.qsize()
            rest_ok = self._available_cookies()   # 冷却刚写入，这里数的是剩余可用的
            if rest_ok > 0:
                db.ex("INSERT INTO collect_logs(feed_id,status,message) VALUES(?,'risk',?)",
                      (feed_id, f"限流验证页（Cookie#{cookie_id} 冷却 45 分钟），换下一个 Cookie 继续（剩余 {rest_ok} 个可用，队列 {remain}）"))
            else:
                db.ex("INSERT INTO collect_logs(feed_id,status,message) VALUES(?,'risk',?)",
                      (feed_id, f"限流验证页（Cookie#{cookie_id} 冷却 45 分钟），无备用 Cookie，剩余 {remain} 个号本轮中止"))
                self._alert("no_cookie", "所有 Cookie 均冷却/失效，本轮采集中止")
                # 清空本轮剩余任务（中止本轮的铁律）
                with self._qlock:
                    while not self.tasks.empty():
                        try:
                            self.tasks.get_nowait()
                        except queue.Empty:
                            break
            stats["risk"] = stats.get("risk", 0) + 1
            return stats

        if cls == weread.UNKNOWN:
            self._feed_fail(feed_id, f"页面结构未知（未找到 #js_content，{len(body)} 字节）")
            stats["fail"] += 1
            return stats

        # 正常新文
        clean = weread.sanitize_content(content_html)
        pub_at = weread.guess_publish_time(body)
        self._insert_article(feed_id, cv.review_id, cv.title, url, cv.cover, clean,
                             pub_at, restricted=False)
        self._advance(feed_id, cv.review_id, "new", "")
        db.ex("INSERT INTO collect_logs(feed_id,status,message) VALUES(?,'new',?)",
              (feed_id, f"新文《{cv.title}》发布于 {pub_at}，正文 {len(clean)//1024}KB 已入库"))
        self._push(feed_id, feed["name"], cv.title, url, pub_at)
        stats["new"] += 1
        return stats

    # ---- 内部 ----

    def _pick_cookie(self, feed_id: int = 0) -> dict | None:
        """选 Cookie：优先用绑定该公众号的普通用户的私有 Cookie（owner 专属），
        没有才落回公共池（owner_id=0）。冷却到期自动视为可用。
        铁律背景：不同用户各自的号用各自的登录态，互不挤占。"""
        usable = ("status!='disabled' AND (cooldown_until='' "
                  "OR cooldown_until<=datetime('now','localtime'))")
        # 1) 绑定该 feed 的用户，其私有可用 Cookie
        row = db.q1(f"""SELECT c.id, c.value FROM cookies c
            WHERE c.owner_id>0 AND {usable} AND c.owner_id IN
            (SELECT user_id FROM user_feeds WHERE feed_id=?)
            ORDER BY RANDOM() LIMIT 1""", (feed_id,))
        if row:
            return row
        # 2) 公共池
        return db.q1(f"""SELECT id, value FROM cookies
            WHERE owner_id=0 AND {usable} ORDER BY RANDOM() LIMIT 1""")

    def _available_cookies(self) -> int:
        """全池可用数（公共+私有），用于整轮预检与软风控换号判断。"""
        row = db.q1("SELECT COUNT(*) n FROM cookies WHERE status!='disabled' "
                    "AND (cooldown_until='' OR cooldown_until<=datetime('now','localtime'))")
        return row["n"] if row else 0

    def _cookie_seen(self, cookie_id: int):
        """cover 成功：只记最近成功时刻，不动状态/冷却/失败计数
        （cover 会话可用不代表正文会话可用，不能覆盖 content 侧风控判定）"""
        db.ex("UPDATE cookies SET last_ok_at=datetime('now','localtime') WHERE id=?",
              (cookie_id,))

    def _cookie_ok(self, cookie_id: int):
        """content 成功：完整恢复（清冷却、清失败计数）"""
        db.ex("UPDATE cookies SET last_ok_at=datetime('now','localtime'), status='active', "
              "cooldown_until='', fail_count=0 WHERE id=?", (cookie_id,))

    def _hard_risk(self, feed_id: int, cookie_id: int, msg: str):
        db.ex("UPDATE cookies SET status='cooldown', "
              "cooldown_until=datetime('now','localtime','+1440 minutes'), "
              "last_err=?, fail_count=fail_count+1 WHERE id=?", (msg, cookie_id))
        db.ex("UPDATE feeds SET last_status='risk', fail_reason=?, "
              "last_collect_at=datetime('now','localtime') WHERE id=?",
              (f"{msg}，Cookie 冷却 24h", feed_id))
        _schedule_feed(feed_id, "risk")
        db.ex("INSERT INTO collect_logs(feed_id,status,message) VALUES(?,'risk',?)",
              (feed_id, msg))
        self._alert(f"hard_risk_{cookie_id}",
                    f"触发硬风控 {msg}，Cookie 冷却 24h，检查请求频率")

    def _feed_fail(self, feed_id: int, reason: str):
        db.ex("UPDATE feeds SET last_status='fail', fail_reason=?, "
              "last_collect_at=datetime('now','localtime'), fail_streak=fail_streak+1 WHERE id=?",
              (reason, feed_id))
        db.ex("INSERT INTO collect_logs(feed_id,status,message) VALUES(?,'fail',?)",
              (feed_id, reason))
        _schedule_feed(feed_id, "fail")
        row = db.q1("SELECT fail_streak s, name FROM feeds WHERE id=?", (feed_id,))
        if row and row["s"] >= 3 and row["s"] % 3 == 0:
            self._alert(f"feed_fail_{feed_id}",
                        f"「{row['name'] or feed_id}」连续 {row['s']} 轮采集失败：{reason[:60]}")

    def _advance(self, feed_id: int, review_id: str, status: str, reason: str):
        db.ex("UPDATE feeds SET last_review_id=?, last_status=?, fail_reason='', "
              "fail_streak=0, skip_streak=0, "
              "last_collect_at=datetime('now','localtime') WHERE id=?",
              (review_id, status, feed_id))
        _schedule_feed(feed_id, status)

    def _insert_article(self, feed_id: int, review_id: str, title: str, url: str,
                        cover: str, html: str, pub_at: str | None, restricted: bool):
        lag = 0.0
        if pub_at:
            try:
                t = datetime.strptime(pub_at[:19], "%Y-%m-%d %H:%M:%S")
                lag = (datetime.now() - t).total_seconds() / 3600
            except ValueError:
                pass
        pub = pub_at or ""
        db.ex("INSERT OR IGNORE INTO articles(feed_id,review_id,title,url,cover,"
              "content_html,published_at,restricted,lag_hours) VALUES(?,?,?,?,?,?,?,?,?)",
              (feed_id, review_id, title, url, cover, html, pub, int(restricted), lag))

    def _push(self, feed_id: int, feed_name: str, title: str, url: str, pub_at: str):
        # 审查修复：SELECT 必须带 id（回写 WHERE id=? 用）；参数名 url_art（url= 与位置参数撞名）
        # owner_id=0 全局推送照旧；用户私有推送只在其绑定了该号时生效。
        # 注意：owner_id>0 且 feed_id=0 是「个人告警通道」（只收 Cookie 失效类告警），不参与文章推送。
        for w in db.q("""SELECT w.id, w.kind, w.url, w.secret, w.owner_id, w.feed_id FROM webhooks w
                      WHERE w.enabled=1 AND (w.feed_id=? OR w.feed_id=0)""",
                      (feed_id,)):
            if w["owner_id"] != 0:
                if w["feed_id"] == 0:
                    continue   # 个人告警通道：不走文章推送
                bound = db.q1(
                    "SELECT 1 t FROM user_feeds WHERE user_id=? AND feed_id=?",
                    (w["owner_id"], feed_id))
                if not bound:
                    continue   # 用户解绑了该号，其私有推送跳过
            try:
                notify_send(w["kind"], w["url"], w["secret"],
                            feed_name=feed_name, title=title,
                            url_art=url, published_at=pub_at)
                db.ex("UPDATE webhooks SET last_ok_at=datetime('now','localtime'), "
                      "last_err='' WHERE id=?", (w["id"],))
            except Exception as e:
                db.ex("UPDATE webhooks SET last_err=? WHERE id=?", (str(e), w["id"]))


worker = Worker()
