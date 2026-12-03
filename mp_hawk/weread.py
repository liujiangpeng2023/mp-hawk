"""微信读书客户端：cover 最新一篇 + content 正文 + 链接标准化 + 分类处置"""

from __future__ import annotations

import base64
import json
import re
import threading
import time
from dataclasses import dataclass, field

import httpx

BASE = "https://weread.qq.com"
COVER_API = BASE + "/api/mp/cover"
CONTENT_API = BASE + "/web/mp/content"
ARTICLES_API = BASE + "/web/mp/articles"   # 已停用：历史列表接口风控风险高，当前版本不调用
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36")

RISK_CODES = {-2010, -2012, -2041}


class RiskError(Exception):
    """风控/认证错误（调用方按码处置，禁止重试循环）"""

    def __init__(self, code: int, msg: str = ""):
        self.code = code
        super().__init__(f"weread 风控码 {code}: {msg}")


@dataclass
class CoverResult:
    review_id: str
    title: str = ""
    cover: str = ""
    pub_at: str = ""   # 最新一篇发布时间（createTime 秒级时间戳换算，日志展示用）


@dataclass
class LinkInfo:
    source: str = "wechat_mp"
    original_url: str = ""
    biz: str = ""
    mid: str = ""
    idx: str = ""
    sn: str = ""
    book_id: str = ""
    parse_status: str = "success"
    error: str = ""


REDIR_OK_HOSTS = {"mp.weixin.qq.com", "www.mp.weixin.qq.com", "weread.qq.com",
                   "www.weread.qq.com"}


class WereadClient:
    def __init__(self):
        self.hc = httpx.Client(
            timeout=30,
            follow_redirects=False,   # 手动逐跳跟随，防重定向绕过到任意主机
            headers=_browser_headers(),
        )
        self._last_req_at = 0.0          # 客户端级全局节流底座
        self._min_gap = 3.0              # 任意两次出站请求最小间隔（秒）
        self._gap_lock = threading.Lock()

    def _throttle(self):
        """全局节流：无论调用来源（worker 队列/接口验活/短链展开），
        任意两次 weread.qq.com 出站请求间隔不小于 _min_gap。
        worker 内部已有更长的业务级间隔，这里是兜底。"""
        with self._gap_lock:
            wait = self._min_gap - (time.time() - self._last_req_at)
            if wait > 0:
                time.sleep(wait)
            self._last_req_at = time.time()

    def cover(self, cookie: str, book_id: str) -> CoverResult:
        self._throttle()
        r = self.hc.get(COVER_API, params={"bookId": book_id},
                        headers={"Cookie": cookie})
        if r.status_code != 200:
            raise RuntimeError(f"cover HTTP {r.status_code}")
        data = r.json()
        err = data.get("errCode") or data.get("errcode") or 0
        if err in RISK_CODES:
            raise RiskError(err, data.get("errMsg", ""))
        if err:
            raise RuntimeError(f"cover errCode {err}: {data.get('errMsg','')}")
        inner = data.get("data") if isinstance(data.get("data"), dict) else data
        rid = inner.get("reviewId", "")
        if not rid:
            raise RuntimeError("cover 响应无 reviewId")
        pub_at = ""
        ct = inner.get("createTime") or inner.get("publishTime")
        if isinstance(ct, (int, float)) and ct > 0:
            from datetime import datetime
            pub_at = datetime.fromtimestamp(int(ct)).strftime("%Y-%m-%d %H:%M")
        elif isinstance(ct, str) and ct[:10].isdigit():
            from datetime import datetime
            pub_at = datetime.fromtimestamp(int(ct[:10])).strftime("%Y-%m-%d %H:%M")
        return CoverResult(
            review_id=rid,
            title=inner.get("title", ""),
            cover=inner.get("cover") or inner.get("coverImg", ""),
            pub_at=pub_at,
        )

    def content(self, cookie: str, review_id: str) -> bytes:
        self._throttle()
        r = self.hc.get(CONTENT_API, params={"reviewId": review_id},
                        headers={"Cookie": cookie})
        if r.status_code != 200:
            raise RuntimeError(f"content HTTP {r.status_code}")
        body = r.content[: 4 << 20]  # 限 4MB
        # 正文接口出错时返回 JSON（如 70 字节 errCode=-2012 登录超时），不是 HTML
        s = body[:200].lstrip()
        if s.startswith(b"{"):
            try:
                data = json.loads(body.decode("utf-8", "replace"))
            except ValueError:
                data = {}
            err = data.get("errCode") or data.get("errcode") or 0
            if err in RISK_CODES:
                raise RiskError(err, data.get("errMsg", ""))
            if err:
                raise RuntimeError(f"content errCode {err}: {data.get('errMsg','')}")
        return body

    def refresh(self, cookie: str) -> str:
        """POST /web/login/renewal 续期：新 wr_skey 在响应 set-cookie 里。
        返回原串 = 没续上（Cookie 已过期，需人工重新扫码）。"""
        self._throttle()
        payloads = ({"rq": "%2Fweb%2Fbook%2Fread", "ql": False},
                    {"rq": "%2Fweb%2Fbook%2Fread", "ql": True},
                    {"rq": "%2Fweb%2Fbook%2Fread"})
        for payload in payloads:
            try:
                r = self.hc.post(BASE + "/web/login/renewal",
                                 headers={"Cookie": cookie,
                                          "Content-Type": "application/json"},
                                 content=json.dumps(payload, separators=(",", ":")).encode())
            except Exception:
                continue
            if r.status_code != 200:
                continue
            set_cookies = r.headers.get_list("set-cookie")
            parts: dict[str, str] = {}
            for sc in set_cookies:
                kv = sc.split(";", 1)[0].strip()
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    parts[k.strip()] = v.strip()
            if "wr_skey" in parts:
                # 合并：新下发的覆盖旧值，其余保留
                old = {}
                for kv in cookie.split(";"):
                    if "=" in kv:
                        k, v = kv.split("=", 1)
                        old[k.strip()] = v.strip()
                old.update(parts)
                return "; ".join(f"{k}={v}" for k, v in old.items())
        return cookie

    def expand_short(self, short_url: str, max_hops: int = 5) -> bytes:
        self._throttle()
        url = short_url
        for _ in range(max_hops):
            r = self.hc.get(url)
            if r.status_code not in (301, 302, 303, 307, 308):
                return r.content[: 1 << 20]  # 读满 1MB 才不漏 var biz
            url = r.headers.get("location", "")
            if not url:
                return r.content[: 1 << 20]
            host = httpx.URL(url).host
            if host not in REDIR_OK_HOSTS:
                raise RuntimeError(f"重定向跳转到非微信域: {host}")
        raise RuntimeError("重定向次数过多")


def _browser_headers() -> dict:
    return {
        "User-Agent": UA,
        "Referer": "https://mp.weixin.qq.com/",
        "Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9",
    }


# ---------------- 链接标准化 ----------------

RE_LINK = re.compile(r"https?://[^\s\"'<>,。「」]+")
RE_BIZ_VAR = re.compile(r"var\s+biz\s*=\s*[\"']([^\"']+)[\"']")           # 最可信
RE_BIZ_JSON = re.compile(r"[\"']__biz[\"']\s*:\s*[\"']([^\"']+)[\"']")
RE_BIZ_ASSIGN = re.compile(r"[\"']__biz[\"']\s*=\s*[\"']([^\"']+)[\"']")
RE_BIZ_QUERY = re.compile(r"__biz=([A-Za-z0-9+/=%]+)")
RE_MID = re.compile(r"[?&]mid=([0-9]+)")
RE_IDX = re.compile(r"[?&]idx=([0-9]+)")
RE_SN = re.compile(r"[?&]sn=([0-9a-f]+)")

INVALID_BIZ = {"", "biz", "undefined", "null", "none"}


def normalize_biz(raw: str) -> str:
    b = raw.strip()
    if "%" in b:
        try:
            b = urllib_unquote(b)
        except Exception:
            pass
    b = b.strip()
    if len(b) % 4:
        b += "=" * (4 - len(b) % 4)
    return b


def urllib_unquote(s: str) -> str:
    import urllib.parse
    return urllib.parse.unquote(s)


def valid_biz(b: str) -> bool:
    if b.lower() in INVALID_BIZ:
        return False
    if any(c in b for c in "+ \t"):
        return False
    return bool(re.fullmatch(r"[A-Za-z0-9_=/%-]+", b))


def biz_to_book_id(biz: str) -> str:
    norm = normalize_biz(biz)
    clean = norm.rstrip("=")
    if len(clean) % 4 == 2:
        clean += "=="
    elif len(clean) % 4 == 3:
        clean += "="
    try:
        raw = base64.b64decode(clean).decode("utf-8", "replace")
    except Exception as e:
        raise ValueError(f"biz base64 解码失败: {e}")
    if raw.startswith("gh_"):
        raise ValueError(f"biz 解出 gh_ 前缀（{raw}），拿不到数字 fakid，请换文章链接")
    if not raw.isdigit():
        raise ValueError(f"biz 解码结果非纯数字: {raw!r}")
    return "MP_WXS_" + raw


def extract_biz_from_html(body: str) -> str:
    """页面内多模式提取（可信度降序，取第一个有效值）"""
    for pat in (RE_BIZ_VAR, RE_BIZ_JSON, RE_BIZ_ASSIGN):
        for m in pat.finditer(body):
            biz = normalize_biz(m.group(1))
            if valid_biz(biz):
                return biz
    for m in RE_BIZ_QUERY.finditer(body):
        biz = normalize_biz(m.group(1))
        if valid_biz(biz):
            return biz
    return ""


def parse_link_text(text: str) -> LinkInfo:
    li = LinkInfo()
    m = RE_LINK.search(text or "")
    if not m:
        li.parse_status, li.error = "fail", "未找到链接"
        return li
    li.original_url = m.group(0)
    u = m.group(0)
    if "__biz=" in u:
        if mm := RE_BIZ_QUERY.search(u):
            biz = normalize_biz(mm.group(1))
            if valid_biz(biz):
                li.biz = biz
        if mm := RE_MID.search(u):
            li.mid = mm.group(1)
        if mm := RE_IDX.search(u):
            li.idx = mm.group(1)
        if mm := RE_SN.search(u):
            li.sn = mm.group(1)
        if not li.biz:
            li.parse_status, li.error = "fail", "链接中 __biz 无效"
    else:
        li.parse_status, li.error = "fail", "short_url_needs_expand"
    return li


def normalize_book_id(text: str) -> tuple[str, LinkInfo]:
    """任意输入 -> (book_id, LinkInfo)。失败抛 ValueError。"""
    text = (text or "").strip()
    if text.startswith("MP_WXS_"):
        li = LinkInfo(book_id=text)
        return text, li
    if "http" not in text and "__biz" not in text.lower():
        # 整串就是 biz
        biz = normalize_biz(text)
        if valid_biz(biz):
            try:
                bid = biz_to_book_id(biz)
                li = LinkInfo(biz=biz, book_id=bid)
                return bid, li
            except ValueError as e:
                raise ValueError(str(e))
    li = parse_link_text(text)
    if li.biz:
        try:
            li.book_id = biz_to_book_id(li.biz)
            return li.book_id, li
        except ValueError as e:
            li.parse_status, li.error = "fail", str(e)
            raise ValueError(str(e))
    if li.error == "short_url_needs_expand":
        raise ShortLinkError(li.original_url)
    raise ValueError(li.error or "无法解析输入为公众号标识")


class ShortLinkError(Exception):
    def __init__(self, url: str):
        self.url = url
        super().__init__("需要展开短链")


# ---------------- 正文分类与提取 ----------------

RESTRICTED = "restricted"
DELETED = "deleted"
SOFT_RISK = "soft_risk"
UNKNOWN = "unknown"


def classify_no_content(body: bytes, has_content: bool) -> str:
    """'没有 js_content' 不是一种错误——先判特殊页，再判体积。纯函数可离线测。"""
    if has_content:
        return ""
    s = body.decode("utf-8", "replace")
    if "微信扫一扫可打开此内容" in s or "jump_wx_qrcode_desc" in s:
        return RESTRICTED
    if "该内容已被发布者删除" in s or "此内容因违规无法查看" in s:
        return DELETED
    if "操作频繁" in s or "请稍后再试" in s:
        return SOFT_RISK
    if "环境异常" in s:
        return SOFT_RISK
    if len(body) < 8000 and "验证" in s:
        return SOFT_RISK
    return UNKNOWN


RE_JS_CONTENT = re.compile(
    r'(?s)<div[^>]*id="js_content"[^>]*>(.*?)(?:</div>\s*){0,2}(?:<script|$)')
RE_SCRIPT = re.compile(r"(?is)<script\b.*?(?:</script\s*>|$)")  # 无闭合标签也要剥
RE_EVENT = re.compile(r"""(?ix)\son[a-z]+\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]*)""")  # 含无引号属性
RE_DATA_SRC = re.compile(r'data-src="([^"]+)"')
RE_JS_URL = re.compile(r"""(?i)\shref\s*=\s*(?:"\s*javascript:[^"]*"|'\s*javascript:[^']*'|javascript:[^\s>]*)""")
RE_IFRAME = re.compile(r"(?i)<iframe\b.*?</iframe\s*>|<iframe\b[^>]*>")


def extract_content(body: bytes) -> str:
    m = RE_JS_CONTENT.search(body.decode("utf-8", "replace"))
    return m.group(1) if m else ""


def sanitize_content(html: str) -> str:
    h = RE_SCRIPT.sub("", html)
    h = RE_EVENT.sub("", h)          # on*= 无论有无引号都剥（HTML5 无引号属性合法）
    h = RE_JS_URL.sub("", h)         # javascript: 伪协议
    h = RE_IFRAME.sub("", h)         # 嵌套框架整体去掉
    h = RE_DATA_SRC.sub(r'src="\1"', h)  # 懒加载图提升 src，快照才有图
    return h.strip()


def wrap_snapshot(title: str, content_html: str) -> str:
    esc = (title.replace("&", "&amp;").replace("<", "&lt;")
           .replace(">", "&gt;").replace('"', "&#34;"))
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8">
<meta name="referrer" content="no-referrer">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{esc}</title><style>
body{{margin:0;background:#fff;font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;}}
.wx-wrap{{max-width:677px;margin:0 auto;padding:24px 16px 48px;font-size:16px;line-height:1.85;color:#333;word-break:break-word;}}
.wx-wrap img{{max-width:100%;height:auto;display:block;margin:10px auto;border-radius:4px;}}
.wx-wrap p{{margin:16px 0;}}
.wx-title{{font-size:20px;font-weight:700;margin-bottom:20px;line-height:1.5;}}
</style></head><body><div class="wx-wrap"><div class="wx-title">{esc}</div>{content_html}</div></body></html>"""


RE_PUBLISH_TIME = re.compile(r'"publish_time"\s*:\s*"?([0-9\-: T]+)')
# 实测页面无 publish_time 字段，真实发布时间是 var ct = "1794745905"（秒级时间戳）
RE_CT = re.compile(r'var\s+ct\s*=\s*"(\d{10})"')
# 公众号名：正文页的 nickname 字段（cover.title 是最新文章标题，不是公众号名！）
# 实测页面形态：var nickname = htmlDecode("广州楼市发布")——值可能包在 htmlDecode() 里
RE_NICKNAME = re.compile(r"var\s+nickname\s*=\s*(?:htmlDecode\()?[\"']([^\"']+)[\"']")
RE_NICK_JSON = re.compile(r"[\"'](?:nick_name|nickname)[\"']\s*:\s*[\"']([^\"']+)[\"']")
# 正文页里的真实原文链接（微信侧 canonical）：msg_link > og:url > 第一处 /s?完整参
RE_MSG_LINK = re.compile(r"var\s+msg_link\s*=\s*'(https?://[^']+)'")
RE_OG_URL = re.compile(r'property="og:url"\s+content="(https?://mp\.weixin\.qq\.com[^"]+)"')
RE_CANONICAL = re.compile(r'(https?://mp\.weixin\.qq\.com/s\?[^"\'<>\s]+)')


def guess_publish_time(body: bytes) -> str:
    s = body.decode("utf-8", "replace")
    if m := RE_CT.search(s):
        from datetime import datetime
        return datetime.fromtimestamp(int(m.group(1))).strftime("%Y-%m-%d %H:%M:%S")
    if m := RE_PUBLISH_TIME.search(s):
        return m.group(1).replace("T", " ")[:19]
    return time.strftime("%Y-%m-%d %H:%M:%S")


def extract_nickname(body: bytes) -> str:
    """从正文页提取公众号名（html entity 还原）"""
    s = body.decode("utf-8", "replace")
    for pat in (RE_NICKNAME, RE_NICK_JSON):
        if m := pat.search(s):
            import html as _h
            return _h.unescape(m.group(1)).strip()
    return ""


def extract_article_url(body: bytes) -> str:
    """从微信读书正文页提取微信侧真实原文链接（reviewId 尾段不是 sn，拼出来会参数错误）"""
    s = body.decode("utf-8", "replace")
    for pat in (RE_MSG_LINK, RE_OG_URL):
        if m := pat.search(s):
            return m.group(1).replace("\\x26", "&").replace("&amp;", "&")
    if m := RE_CANONICAL.search(s):
        return m.group(1)
    return ""
