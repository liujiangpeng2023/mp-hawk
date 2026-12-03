"""群机器人推送：企业微信 / 钉钉 / 飞书（只推 标题/发布时间/链接 三项，不推正文）

审查修复（2026-11-16）：
- 成败判定 errcode OR code（原 AND 使失败被记为成功）
- 错误信息脱掉 query（钉钉签名串不入库，防重放泄露）
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
import urllib.parse

import httpx

KINDS = {"wecom": "企业微信机器人", "dingtalk": "钉钉机器人", "feishu": "飞书机器人"}


def send_text(kind: str, url: str, secret: str, text: str) -> None:
    """纯文本告警推送（系统类通知：Cookie 失效等），与文章推送同协议。"""
    now = int(time.time())
    target = url
    if kind == "wecom":
        payload = {"msgtype": "text", "text": {"content": text}}
    elif kind == "dingtalk":
        if secret:
            ts = str(now)
            mac = hmac.new(secret.encode(), f"{ts}\n{secret}".encode(), hashlib.sha256)
            sign = urllib.parse.quote_plus(base64.b64encode(mac.digest()))
            target = f"{url}{'&' if '?' in url else '?'}timestamp={ts}&sign={sign}"
        payload = {"msgtype": "text", "text": {"content": text}}
    elif kind == "feishu":
        payload = {"msg_type": "text", "content": {"text": text}}
        if secret:
            ts = str(now)
            mac = hmac.new(f"{ts}\n{secret}".encode(), digestmod=hashlib.sha256)
            payload["timestamp"] = ts
            payload["sign"] = base64.b64encode(mac.digest()).decode()
    else:
        raise ValueError(f"未知推送类型 {kind}")

    try:
        r = httpx.post(target, json=payload, timeout=10)
        r.raise_for_status()
        out = r.json()
    except httpx.HTTPError as e:
        # 只留错误类型和不含 query 的 URL，防签名泄露
        raise RuntimeError(f"{type(e).__name__}: {url.split('?')[0]}") from None
    errcode = out.get("errcode", out.get("code", 0))
    if errcode != 0:
        raise RuntimeError(f"errcode {errcode}: {out.get('errmsg', '')}")


def send(kind: str, url: str, secret: str, *, feed_name: str, title: str,
         url_art: str, published_at: str) -> None:
    text = f"【新文章】{feed_name}\n标题：{title}\n发布：{published_at or '—'}\n链接：{url_art}"
    send_text(kind, url, secret, text)
