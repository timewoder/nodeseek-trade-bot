"""NodeSeek 交易区 RSS 和 Telegram Bot API。仅使用 Python 标准库。"""
import html
import json
import logging
import re
import unicodedata
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from http.client import HTTPException


RSS = "https://rss.nodeseek.com/"
CST = timezone(timedelta(hours=8))
MAX_SIZE = 2 * 1024 * 1024
TG_TYPES = {"group": "群组", "supergroup": "超级群组", "channel": "频道"}


class Problem(Exception):
    def __init__(self, message, retry=0, code=0):
        super().__init__(message)
        self.retry = retry
        self.code = code


class NoRedirect(urllib.request.HTTPRedirectHandler):
    # Telegram Token 只发给 api.telegram.org，不跟随重定向。
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


OPEN = urllib.request.build_opener(NoRedirect())


def request(req, label):
    """返回状态、响应头和有限长度的字节。屏蔽可能包含 Token 的原始异常。"""
    try:
        try:
            reply = OPEN.open(req, timeout=15)
        except urllib.error.HTTPError as e:
            reply = e
        with reply:
            raw = reply.read(MAX_SIZE + 1)
            if len(raw) > MAX_SIZE:
                raise Problem(f"{label} 响应超过 2 MiB / Response exceeds 2 MiB")
            return reply.code, reply.headers, raw
    except (OSError, HTTPException, ValueError) as e:
        raise Problem(f"{label} 连接失败，检查网络、DNS 和系统时间 / Connection failed. Check network, DNS and clock（{type(e).__name__}）") from None


def clean(s, limit=400):
    # 防止控制符、多行标题或双向文本控制字符改变通知及终端布局。
    s = " ".join(str(s).split())
    s = "".join(c for c in s if unicodedata.category(c) not in ("Cc", "Cs", "Cf") or c == "\u200d")
    return s if len(s) <= limit else s[:limit - 1] + "…"


@dataclass(frozen=True)
class Post:
    pid: int
    title: str
    author: str
    stamp: int
    trade: bool

    @property
    def url(self):
        return f"https://www.nodeseek.com/post-{self.pid}-1"

    @property
    def time(self):
        return datetime.fromtimestamp(self.stamp, CST).strftime("%Y-%m-%d %H:%M:%S")

    def message(self):
        return (f"<i>NodeSeek 🚀</i>\n\n标题: {html.escape(self.title, quote=False)}\n"
                f"作者: {html.escape(self.author, quote=False)}\n时间: {self.time}\n\n"
                f'链接: <a href="{self.url}">{self.url}</a>')


def parse(raw):
    if b'<!DOCTYPE' in raw.upper() or b'\0' in raw:
        raise Problem("RSS 含有不支持的 XML 声明或编码 / Unsupported RSS encoding or XML declaration")
    try:
        tree = ET.fromstring(raw)
    except (ET.ParseError, LookupError, ValueError):
        raise Problem("RSS 没有返回有效的 XML，请检查网络或稍后重试 / Invalid RSS response. Check network or retry later") from None
    items = tree.findall("./channel/item")
    if not items:
        raise Problem("RSS 暂无条目，保留原有进度 / Empty RSS feed. Progress retained")
    posts = {}
    for item in items:
        categories = {clean(c.text or "").casefold() for c in item.findall("category")} - {""}
        props = {c.tag.rsplit("}", 1)[-1]: clean(c.text or "") for c in item}
        link = props.get("link", "")
        m = re.fullmatch(r"https?://(?:www\.)?nodeseek\.com/post-([1-9][0-9]{0,16})"
                         r"(?:-[0-9]+)?/?(?:[?#].*)?", link, re.I)
        if not m or not props.get("title") or not categories:
            logging.warning("跳过缺少版块、标题或有效原帖链接的条目")
            continue
        pid = int(m[1])
        try:
            dt = parsedate_to_datetime(props["pubDate"])
            if not dt.tzinfo:
                raise ValueError
            stamp = int(dt.timestamp())
            datetime.fromtimestamp(stamp, CST)
        except (ValueError, OverflowError, OSError, TypeError, KeyError, IndexError):
            logging.warning("帖子 %s 的发布时间无效，暂时跳过", pid)
            continue
        author = props.get("creator") or props.get("author") or "未知"
        p = Post(pid, props["title"], clean(author, 100), stamp, bool(categories & {"trade", "交易", "交易区"}))
        if p.trade or pid not in posts:
            posts[pid] = p
    if not posts:
        raise Problem("没有可解析的 NodeSeek 条目，未更新进度 / No valid posts. Progress retained")
    return sorted(posts.values(), key=lambda p: (p.stamp, p.pid))


def fetch(headers=None):
    req = urllib.request.Request(RSS, headers={
        "User-Agent": "NodeSeekTradeBot/1.1 (RSS reader)",
        "Accept": "application/rss+xml, application/xml, text/xml",
        **(headers or {})})
    status, hdr, raw = request(req, "NodeSeek RSS")
    if status == 304 and headers:
        return None, headers
    if status != 200:
        wait = hdr.get("Retry-After", "")
        raise Problem(f"NodeSeek RSS 返回 HTTP {status}", int(wait) if re.fullmatch(r"[0-9]{1,8}", wait) else 0, status)
    cond = {}
    for a, b in (("ETag", "If-None-Match"), ("Last-Modified", "If-Modified-Since")):
        if hdr.get(a) and hdr[a].isascii() and hdr[a].isprintable():
            cond[b] = hdr[a]
    return parse(raw), cond


class Telegram:
    def __init__(self, token):
        if not isinstance(token, str) or not re.fullmatch(r"[1-9][0-9]{3,19}:[A-Za-z0-9_-]{20,120}", token):
            raise Problem("Token 格式不正确，请在 @BotFather 复制完整的机器人 Token / Copy the full token from @BotFather")
        self.token = token

    def call(self, method, **data):
        req = urllib.request.Request(
            "https://api.telegram.org/bot" + self.token + "/" + method,
            data=json.dumps(data).encode(), headers={"Content-Type": "application/json"})
        status, _, raw = request(req, "Telegram")
        try:
            response = json.loads(raw)
        except (ValueError, UnicodeError):
            response = {}
        if not isinstance(response, dict):
            response = {}
        if status == 200 and response.get("ok") and "result" in response:
            return response["result"]
        code = response.get("error_code") or status
        params = response.get("parameters") or {}
        wait = params.get("retry_after", 0)
        hints = {400: "请检查目标 ID、机器人是否已加入及发言权限 / Check chat ID, membership and permissions", 401: "Token 无效或已撤销 / Invalid or revoked token",
                 403: "机器人不在目标中或没有发言权限 / Bot missing or cannot post", 404: "请检查 Token / Check the token",
                 409: "此机器人已配置 Webhook 或有另一个程序在获取消息，请使用专用机器人 / Updates in use. Use a dedicated bot",
                 429: "发送过快，稍后重试 / Rate limited. Retry later"}
        hint = hints.get(code, "请求失败，请稍后重试 / Request failed. Retry later")
        if params.get("migrate_to_chat_id"):
            hint = "群组已升级，请重新配置新群 ID / Group upgraded. Set the new chat ID " + str(params["migrate_to_chat_id"])
        raise Problem(f"Telegram {code} · {hint}", wait if isinstance(wait, int) else 0, code)

    def send(self, chat_id, text, url=None, silent=False):
        preview = ({"url": url, "prefer_small_media": True, "show_above_text": False}
                   if url else {"is_disabled": True})
        return self.call("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML",
                         link_preview_options=preview, disable_notification=silent)

    def discover(self):
        # 不设置 offset，不确认或清空消息。绑定以终端确认的数字 ID 为准。
        if self.call("getWebhookInfo").get("url"):
            raise Problem("已有 Webhook。请直接填 @频道名、数字 ID，或使用专用机器人 / Webhook active. Enter @username or ID directly")
        updates = self.call("getUpdates", timeout=0, limit=100)
        chats = {}
        for u in updates:
            for key in ("my_chat_member", "channel_post", "message", "edited_channel_post"):
                ch = (u.get(key) or {}).get("chat") or {}
                if ch.get("type") in TG_TYPES and ch.get("id", 0) < 0:
                    chats[ch["id"]] = ch
        return list(chats.values())[::-1]

    def verify(self, ref, bot_id):
        ch = self.call("getChat", chat_id=ref)
        if ch.get("type") not in TG_TYPES or ch.get("id", 0) >= 0:
            raise Problem("请选择 Telegram 频道或群组 / Select a channel or group")
        me = self.call("getChatMember", chat_id=ch["id"], user_id=bot_id)
        status = me.get("status")
        admin = status in ("administrator", "creator")
        if ch["type"] == "channel":
            if not admin or not me.get("can_post_messages"):
                raise Problem("请先将机器人设为频道管理员，并打开「发布消息」 / Grant the bot admin and Post Messages rights")
        elif not admin:
            rights = me if status == "restricted" else ch.get("permissions", {})
            if status not in ("member", "restricted") or not rights.get("can_send_messages", True):
                raise Problem("请让机器人加入该群并允许发送文字消息 / Add the bot and allow text messages")
            if status == "restricted" and not me.get("is_member"):
                raise Problem("请先把机器人加入群组 / Add the bot to this group first")
            if not rights.get("can_add_web_page_previews", True):
                print("提示：群权限关闭了网页预览，文字和链接仍可发送。 / Previews disabled. Text and links still work.")
        return ch
