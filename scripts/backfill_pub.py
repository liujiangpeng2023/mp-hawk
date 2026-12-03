"""方案2回填脚本：用 /web/mp/review/single 给已采文章补 published_at + 微信真实原文链接。
按号间节流慢跑，可直接重复执行（幂等：只更新空字段）。"""
import sqlite3
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

# 桌面版数据目录在用户目录，这里复用项目内的路径解析
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mp_hawk.paths import db_path  # noqa: E402

DB = str(db_path())
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")


def main():
    dry = "--apply" not in sys.argv
    db = sqlite3.connect(DB)
    db.row_factory = sqlite3.Row
    ck = db.execute(
        "SELECT value FROM cookies WHERE status!='disabled' "
        "AND (cooldown_until='' OR cooldown_until<=datetime('now','localtime')) LIMIT 1"
    ).fetchone()
    if not ck:
        print("无可用 Cookie"); return
    ck = ck["value"]
    hc = httpx.Client(timeout=30, headers={"User-Agent": UA, "Cookie": ck},
                      follow_redirects=False)

    rows = db.execute(
        "SELECT a.id, a.review_id, a.published_at, a.url, f.book_id "
        "FROM articles a JOIN feeds f ON f.id=a.feed_id "
        "WHERE a.published_at='' OR a.url NOT LIKE 'https://mp.weixin.qq.com%' "
        "ORDER BY a.id").fetchall()
    print(f"待处理 {len(rows)} 篇（dry={dry}）")
    fixed_pub = fixed_url = skipped = 0
    last_feed = None
    for r in rows:
        rid = r["review_id"]
        try:
            resp = hc.get("https://weread.qq.com/web/mp/review/single",
                          params={"reviewId": rid})
            if resp.status_code != 200:
                print(f"  [{r['id']}] HTTP {resp.status_code}，跳过 {rid[:30]}")
                skipped += 1
                time.sleep(3)
                continue
            d = resp.json()
            err = d.get("errCode") or d.get("errcode") or 0
            if err:
                print(f"  [{r['id']}] errCode {err}，跳过")
                skipped += 1
                time.sleep(3)
                continue
            mp = (d.get("review") or {}).get("mpInfo") or {}
            doc_url = mp.get("doc_url", "")
            t = mp.get("time")
            pub = ""
            if isinstance(t, (int, float)) and t > 0:
                pub = datetime.fromtimestamp(int(t)).strftime("%Y-%m-%d %H:%M:%S")
            new_pub = r["published_at"] or pub
            new_url = r["url"] if r["url"].startswith("https://mp.weixin.qq.com") else (doc_url or r["url"])
            if dry:
                print(f"  [{r['id']}] pub={r['published_at']!r}->{new_pub!r} url={'换' if new_url!=r['url'] else '留'}")
            else:
                db.execute("UPDATE articles SET published_at=?, url=? WHERE id=?",
                           (new_pub, new_url, r["id"]))
                db.commit()
            if pub and not r["published_at"]:
                fixed_pub += 1
            if new_url != r["url"]:
                fixed_url += 1
        except Exception as e:
            print(f"  [{r['id']}] 异常 {e}")
            skipped += 1
        time.sleep(4)   # 节流：篇间 4s
    print(f"完成：补发布时间 {fixed_pub}，换真实链接 {fixed_url}，跳过 {skipped}")


if __name__ == "__main__":
    main()
