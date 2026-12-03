"""SQLite 访问层（sqlite3 标准库 + 逐查询连接，避免线程问题）

铁律（来自旧项目教训）：
- 所有时间用 datetime('now','localtime')，不能用 UTC 的 datetime('now')
- datetime 类型的列在 SQLite 里是 TEXT，读取时 str 即可
"""

import sqlite3
from pathlib import Path

from .paths import db_path

# 单机版：库文件落在用户数据目录（%APPDATA%\mp-hawk），不放安装目录
DB_PATH = db_path()

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL DEFAULT 'user',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    last_active TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS cookies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    value TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    cooldown_until TEXT NOT NULL DEFAULT '',
    last_ok_at TEXT NOT NULL DEFAULT '',
    last_err TEXT NOT NULL DEFAULT '',
    fail_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS feeds (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    book_id TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL DEFAULT '',
    avatar TEXT NOT NULL DEFAULT '',
    link_info TEXT NOT NULL DEFAULT '',
    last_review_id TEXT NOT NULL DEFAULT '',
    last_collect_at TEXT NOT NULL DEFAULT '',
    last_status TEXT NOT NULL DEFAULT '',
    fail_reason TEXT NOT NULL DEFAULT '',
    fail_streak INTEGER NOT NULL DEFAULT 0,
    next_due_at TEXT NOT NULL DEFAULT '',
    skip_streak INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER NOT NULL DEFAULT 0,
    backfill_status TEXT NOT NULL DEFAULT '',
    backfill_started_at TEXT NOT NULL DEFAULT '',
    backfill_finished_at TEXT NOT NULL DEFAULT '',
    last_probe_at TEXT NOT NULL DEFAULT '',
    probe_gap_min INTEGER NOT NULL DEFAULT 120,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS articles (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_id INTEGER NOT NULL,
    review_id TEXT NOT NULL UNIQUE,
    title TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    cover TEXT NOT NULL DEFAULT '',
    published_at TEXT NOT NULL DEFAULT '',
    collected_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    content_html TEXT NOT NULL DEFAULT '',
    restricted INTEGER NOT NULL DEFAULT 0,
    lag_hours REAL NOT NULL DEFAULT 0,
    read_num INTEGER NOT NULL DEFAULT 0,
    like_num INTEGER NOT NULL DEFAULT 0,
    digest TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT '',
    FOREIGN KEY(feed_id) REFERENCES feeds(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_articles_feed ON articles(feed_id, id DESC);
CREATE TABLE IF NOT EXISTS collect_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    feed_id INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_logs_feed ON collect_logs(feed_id, id DESC);
CREATE TABLE IF NOT EXISTS webhooks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_id INTEGER NOT NULL DEFAULT 0,
    feed_id INTEGER NOT NULL DEFAULT 0,
    kind TEXT NOT NULL,
    url TEXT NOT NULL,
    secret TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1,
    last_ok_at TEXT NOT NULL DEFAULT '',
    last_err TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
INSERT OR IGNORE INTO settings(key, value) VALUES ('interval_minutes', '60');
INSERT OR IGNORE INTO settings(key, value) VALUES ('jitter_minutes', '5');
CREATE TABLE IF NOT EXISTS user_feeds (
    user_id INTEGER NOT NULL,
    feed_id INTEGER NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    PRIMARY KEY (user_id, feed_id)
);
CREATE TABLE IF NOT EXISTS api_keys (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL UNIQUE,
    key_hash TEXT NOT NULL,
    prefix TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    last_used_at TEXT NOT NULL DEFAULT '',
    enabled INTEGER NOT NULL DEFAULT 1
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_api_keys_hash ON api_keys(key_hash);
CREATE TABLE IF NOT EXISTS api_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL DEFAULT 0,
    username TEXT NOT NULL DEFAULT '',
    method TEXT NOT NULL DEFAULT '',
    path TEXT NOT NULL DEFAULT '',
    status INTEGER NOT NULL DEFAULT 0,
    ip TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime'))
);
CREATE INDEX IF NOT EXISTS idx_api_logs_time ON api_logs(id DESC);
CREATE INDEX IF NOT EXISTS idx_api_logs_user ON api_logs(user_id, id DESC);
-- 触发器必须在 user_feeds/feeds/collect_logs 建表之后（新库 executescript 顺序敏感）
CREATE TRIGGER IF NOT EXISTS trg_user_feeds_pause
-- 用户自助加的号（created_by>0）在无人绑定时自动停采：置空排期并留痕
AFTER DELETE ON user_feeds
BEGIN
    UPDATE feeds SET next_due_at=''
    WHERE id=OLD.feed_id AND created_by>0
      AND next_due_at!=''
      AND NOT EXISTS (SELECT 1 FROM user_feeds WHERE feed_id=OLD.feed_id);
    INSERT INTO collect_logs(feed_id,status,message)
    SELECT id,'sched','已无人订阅，自动停采' FROM feeds
    WHERE id=OLD.feed_id AND created_by>0
      AND NOT EXISTS (SELECT 1 FROM user_feeds WHERE feed_id=OLD.feed_id);
END;
CREATE TRIGGER IF NOT EXISTS trg_user_feeds_resume
-- 重新绑定时恢复排期（仅用户自助号；管理员号的排期不由用户绑定行为驱动）
AFTER INSERT ON user_feeds
BEGIN
    UPDATE feeds SET next_due_at=datetime('now','localtime')
    WHERE id=NEW.feed_id AND created_by>0 AND next_due_at='';
END;
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA journal_mode=WAL")
    return conn


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        # 老库迁移：webhooks 补 owner_id（0=管理员全局推送）。
        # BEGIN IMMEDIATE 拿写锁防双进程并发 ALTER；重复列错误视为已迁移。
        try:
            conn.execute("BEGIN IMMEDIATE")
            cols = [r[1] for r in conn.execute("PRAGMA table_info(webhooks)")]
            if "owner_id" not in cols:
                conn.execute("ALTER TABLE webhooks ADD COLUMN owner_id INTEGER NOT NULL DEFAULT 0")
            cols = [r[1] for r in conn.execute("PRAGMA table_info(cookies)")]
            if "owner_id" not in cols:
                conn.execute("ALTER TABLE cookies ADD COLUMN owner_id INTEGER NOT NULL DEFAULT 0")
            cols = [r[1] for r in conn.execute("PRAGMA table_info(users)")]
            if "last_active" not in cols:
                conn.execute("ALTER TABLE users ADD COLUMN last_active TEXT NOT NULL DEFAULT ''")
            cols = [r[1] for r in conn.execute("PRAGMA table_info(feeds)")]
            if "fail_streak" not in cols:
                conn.execute("ALTER TABLE feeds ADD COLUMN fail_streak INTEGER NOT NULL DEFAULT 0")
            if "next_due_at" not in cols:
                conn.execute("ALTER TABLE feeds ADD COLUMN next_due_at TEXT NOT NULL DEFAULT ''")
            if "skip_streak" not in cols:
                conn.execute("ALTER TABLE feeds ADD COLUMN skip_streak INTEGER NOT NULL DEFAULT 0")
            if "created_by" not in cols:
                conn.execute("ALTER TABLE feeds ADD COLUMN created_by INTEGER NOT NULL DEFAULT 0")
            # 历史回填（/web/mp/articles）状态列 + 文章元数据列
            cols = [r[1] for r in conn.execute("PRAGMA table_info(feeds)")]
            for col, ddl in (
                ("backfill_status", "TEXT NOT NULL DEFAULT ''"),
                ("backfill_started_at", "TEXT NOT NULL DEFAULT ''"),
                ("backfill_finished_at", "TEXT NOT NULL DEFAULT ''"),
                ("last_probe_at", "TEXT NOT NULL DEFAULT ''"),
                ("probe_gap_min", "INTEGER NOT NULL DEFAULT 120"),
            ):
                if col not in cols:
                    conn.execute(f"ALTER TABLE feeds ADD COLUMN {col} {ddl}")
            acols = [r[1] for r in conn.execute("PRAGMA table_info(articles)")]
            for col, ddl in (
                ("read_num", "INTEGER NOT NULL DEFAULT 0"),
                ("like_num", "INTEGER NOT NULL DEFAULT 0"),
                ("digest", "TEXT NOT NULL DEFAULT ''"),
                ("source", "TEXT NOT NULL DEFAULT ''"),
            ):
                if col not in acols:
                    conn.execute(f"ALTER TABLE articles ADD COLUMN {col} {ddl}")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_feeds_due ON feeds(next_due_at)")
            # 触发器建库时在 SCHEMA 里，老库这里补建（幂等）。
            # 注意：不能用 executescript——它会隐式 COMMIT，打断外面的 BEGIN IMMEDIATE。
            # DROP+CREATE 保证与 SCHEMA 定义同步演进（老版本定义已上线的库）
            conn.execute("DROP TRIGGER IF EXISTS trg_user_feeds_pause")
            conn.execute("""
                CREATE TRIGGER trg_user_feeds_pause
                AFTER DELETE ON user_feeds
                BEGIN
                    UPDATE feeds SET next_due_at=''
                    WHERE id=OLD.feed_id AND created_by>0
                      AND next_due_at!=''
                      AND NOT EXISTS (SELECT 1 FROM user_feeds WHERE feed_id=OLD.feed_id);
                    INSERT INTO collect_logs(feed_id,status,message)
                    SELECT id,'sched','已无人订阅，自动停采' FROM feeds
                    WHERE id=OLD.feed_id AND created_by>0
                      AND NOT EXISTS (SELECT 1 FROM user_feeds WHERE feed_id=OLD.feed_id);
                END;
            """)
            conn.execute("DROP TRIGGER IF EXISTS trg_user_feeds_resume")
            conn.execute("""
                CREATE TRIGGER trg_user_feeds_resume
                AFTER INSERT ON user_feeds
                BEGIN
                    UPDATE feeds SET next_due_at=datetime('now','localtime')
                    WHERE id=NEW.feed_id AND created_by>0 AND next_due_at='';
                END;
            """)
            conn.execute("COMMIT")
        except sqlite3.OperationalError as e:
            if "duplicate column" not in str(e):
                raise


def q(sql: str, args: tuple = ()) -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


def q1(sql: str, args: tuple = ()) -> dict | None:
    rows = q(sql, args)
    return rows[0] if rows else None


def ex(sql: str, args: tuple = ()) -> int:
    """执行写操作，返回 lastrowid"""
    with connect() as conn:
        cur = conn.execute(sql, args)
        conn.commit()
        return cur.lastrowid


def exn(sql: str, args: tuple = ()) -> int:
    """执行写操作，返回受影响行数"""
    with connect() as conn:
        cur = conn.execute(sql, args)
        conn.commit()
        return cur.rowcount


def get_setting(key: str, default: str = "") -> str:
    row = q1("SELECT value FROM settings WHERE key=?", (key,))
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    ex("INSERT INTO settings(key,value) VALUES(?,?) "
       "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))
