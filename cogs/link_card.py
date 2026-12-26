# -*- coding: utf-8 -*-
"""🆕 2026-12-16 JM 自己畫的社群預覽卡片（fxjm）。

為什麼：原本的修復訊息只貼「修復網址」，預覽是 Discord 去抓 oginstagram、facebed 這些服務後
自己畫的 —— 預覽框底部那一列（例如「OGInstagram · 2026/12/06 20:33」）屬於那些服務，JM 改不到。
使用者要底部變成「fxjm · 時間」，所以改成 JM 自己抓貼文資料、用 Discord 的新版排版元件
（Components V2：Container／TextDisplay／MediaGallery）畫整張卡片：

    ┃ **作者**                         （有頭像時放右邊）
    ┃ -# 統計（按讚數、看板…）
    ┃ 內文（X 有翻譯時顯示譯文）
    ┃ [圖片／影片]
    ┃ -# <fxjm 圖示> fxjm · <發文時間>
    ┃ [Instagram ↗]  [fxjm]

資料來源：X 用 FxTwitter 的 JSON API（有翻譯、影片、敏感內容旗標）；其他平台抓修復網址的
預覽頁（og: 標籤，跟 Discord 抓的是同一份），有 activity+json 的（oginstagram）再補多張圖片。
抓不到或沒有內容時回傳 None，呼叫端退回原本「貼修復網址讓 Discord 自己展開」的做法。

這個檔案不是 cog（main.py 不會 load_extension 它），只給 cogs/fixlink.py 匯入。
"""
import asyncio
import html
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import List, Optional, Tuple

import discord

from logger_config import log

UA = "Mozilla/5.0 (compatible; Discordbot/2.0; +https://discordapp.com)"
# FxTwitter 的 JSON API 看到 Discordbot 就不附翻譯（實測），API 改用一般身分
API_UA = "Mozilla/5.0 (compatible; fxjm/1.0)"
FETCH_TIMEOUT = 8.0            # 每個請求的上限（秒）
MAX_BODY = 512 * 1024          # 預覽頁最多讀這麼多
MAX_CARDS = 3                  # 一則訊息最多幾張卡片；超過就用原本的做法
MAX_MEDIA = 4                  # 每張卡片最多幾個圖片／影片
# 內文只顯示前幾行（使用者 2026-12-16：全部顯示太佔空間），空白行一律拿掉；要看全文按原文按鈕
MAX_TEXT_SINGLE, MAX_LINES_SINGLE = 200, 5     # 一張卡片
MAX_TEXT_MULTI, MAX_LINES_MULTI = 120, 3       # 多張卡片時每張
# 「🌐 翻譯自…」的語言名稱（FxTwitter 給的是 en 或 English）
_LANG_NAMES = {
    "en": "英文", "english": "英文", "ja": "日文", "japanese": "日文", "ko": "韓文", "korean": "韓文",
    "zh": "中文", "chinese": "中文", "zh-cn": "簡體中文", "es": "西班牙文", "spanish": "西班牙文",
    "fr": "法文", "french": "法文", "de": "德文", "german": "德文", "ru": "俄文", "russian": "俄文",
    "th": "泰文", "thai": "泰文", "vi": "越南文", "vietnamese": "越南文", "id": "印尼文",
    "indonesian": "印尼文", "pt": "葡萄牙文", "portuguese": "葡萄牙文", "it": "義大利文", "italian": "義大利文",
}
TAG = "fxjm"
TAG_CUSTOM_ID = "fixlink:tag"

# 平台預設顏色（預覽頁沒有 theme-color 時用）
PLATFORM_COLORS = {
    "twitter": 0x1D9BF0, "tiktok": 0xFF0050, "reddit": 0xFF4500, "bilibili": 0x00A1D6,
    "pixiv": 0x0096FA, "bluesky": 0x1185FE, "instagram": 0xFF0069, "threads": 0x8A8A8A,
    "facebook": 0x0866FF, "ptt": 0x2B6CB0,
}
# 卡片底部按鈕上的平台名稱（「Twitter / X」太長）
BUTTON_LABELS = {"twitter": "X"}

# og:site_name 裡屬於修復服務的品牌字樣（卡片上換成 fxjm，不顯示它們）
_BRANDS = (
    "facebed by pi.kt", "BiliFix / vxbilibili.com", "https://github.com/thelaao/phixiv",
    "fxTikTok", "OGInstagram", "FzThreads", "FxTwitter", "FixupX", "FxBluesky", "VixBluesky",
    "bskyx", "phixiv", "vxreddit", "PTT",
)
_FACEBED_TIME_RE = re.compile(r"⌚\s*(\d{4})/(\d{2})/(\d{2}) (\d{2}):(\d{2}):(\d{2}) UTC([+-])(\d{2})")
_TAG_RE = re.compile(r"<(?:meta|link)\s[^>]*>", re.I)
_ATTR_RE = re.compile(r'([A-Za-z:_-]+)\s*=\s*"([^"]*)"')
_R18_RE = re.compile(r"#R-?18", re.I)
# 統計數字：「😂 👍 863」「⬆️ 739」「📺33.3萬」這種「表情＋數字」
_EMOJI = r"(?:[\u2190-\u2BFF\U0001F000-\U0001FAFF]\uFE0F?)"
_NUM = r"\d[\d,]*(?:\.\d+)?[KkMm萬億]?"
_STAT_RE = re.compile(rf"((?:{_EMOJI}\s*)+)({_NUM})")
_STAT_BLOCK = rf"(?:(?:{_EMOJI}\s*)+{_NUM}[\s•|·]*)"
_LEAD_STATS_RE = re.compile(rf"^\s*((?:{_STAT_BLOCK}){{2,}})")     # oginstagram：內文開頭「❤️ 9,457  💬 407」
_TRAIL_STATS_RE = re.compile(rf"((?:{_STAT_BLOCK}){{2,}})\s*$")    # fzthreads：內文結尾「❤️ 2  💬 0  🔄 0」
_TWEET_ID_RE = re.compile(r"/(?:([A-Za-z0-9_]{1,15})|i(?:/web)?)/status(?:es)?/(\d+)")


@dataclass
class Card:
    platform: str
    label: str                 # 按鈕上的平台名稱
    original: str              # 原始連結（按鈕連過去）
    fixed: str                 # 修復網址（媒體載入失敗時給的備用連結）
    author: str = ""
    subtitle: str = ""         # 作者下面的小字（看板、PTT 暱稱…）
    text: str = ""
    stats: List[Tuple[str, str]] = field(default_factory=list)    # [(表情, 數字)]，照 FxTwitter 的樣式排
    media: List[Tuple[str, bool]] = field(default_factory=list)   # [(網址, 是不是影片)]
    timestamp: Optional[int] = None
    avatar: Optional[str] = None
    color: Optional[int] = None
    sensitive: bool = False
    translated_from: str = ""
    media_failed: bool = False

    def is_useful(self) -> bool:
        return bool(self.author or self.text or self.media)


# ──────────────────────────── 解析 ────────────────────────────
def parse_page(page: str):
    """回傳 ([(key, value), ...] 的 meta 清單, activity+json 網址或 None)。"""
    metas, ap = [], None
    for tag in _TAG_RE.findall(page or ""):
        attrs = {k.lower(): html.unescape(v) for k, v in _ATTR_RE.findall(tag)}
        if tag[1:5].lower() == "meta":
            key = attrs.get("property") or attrs.get("name")
            if key and "content" in attrs:
                metas.append((key.lower(), attrs["content"].strip()))
        elif attrs.get("type") == "application/activity+json" and "alternate" in attrs.get("rel", ""):
            ap = attrs.get("href") or None
    return metas, ap


def _first(metas, *keys) -> str:
    for key in keys:
        for k, v in metas:
            if k == key and v:
                return v
    return ""


def _parse_iso(value: str) -> Optional[int]:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp())


def _parse_color(value: str) -> Optional[int]:
    m = re.search(r"#?([0-9A-Fa-f]{6})\b", value or "")
    return int(m.group(1), 16) if m else None


def compact_number(value: str) -> str:
    """跟 X 一樣：一萬以下加千分位（9,457），以上縮寫（10.4K、384.9K、1.2M）；「33.3萬」照舊。"""
    v = value.replace(" ", "")
    if not re.fullmatch(r"\d[\d,]*", v):
        return v
    n = int(v.replace(",", ""))
    for div, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (10_000, "K")):
        if n >= div:
            unit = 1_000 if suffix == "K" else div
            return f"{int(n / unit * 10) / 10:.1f}".rstrip("0").rstrip(".") + suffix
    return f"{n:,}"


def split_stats(text: str) -> Tuple[List[Tuple[str, str]], str]:
    """把「表情＋數字」抽成統計清單，回傳 (統計, 剩下的文字)。"""
    stats = [(re.sub(r"\s+", "", e), compact_number(n)) for e, n in _STAT_RE.findall(text or "")]
    rest = _STAT_RE.sub(" ", text or "")
    rest = re.sub(r"\s+", " ", rest).strip(" -|/•·")
    return stats, rest


def stats_line(stats) -> str:
    return "　".join(f"{emoji} **{value}**" for emoji, value in stats)


def _subtitle_from_site_name(site_name: str) -> Tuple[str, Optional[int]]:
    """把 og:site_name 裡的品牌拿掉，只留統計（👍 863 • 💬 174…）；facebed 的發文時間另外取出。"""
    ts = None
    m = _FACEBED_TIME_RE.search(site_name)
    if m:
        y, mo, d, h, mi, s, sign, off = m.groups()
        tz = timezone(timedelta(hours=int(off) * (1 if sign == "+" else -1)))
        ts = int(datetime(int(y), int(mo), int(d), int(h), int(mi), int(s), tzinfo=tz).timestamp())
        site_name = site_name[:m.start()] + site_name[m.end():]
    for brand in _BRANDS:
        site_name = site_name.replace(brand, "")
    site_name = re.sub(r"\s+", " ", site_name).strip(" -|/•·")
    return (site_name if re.search(r"\d", site_name) else ""), ts


def card_from_page(platform, label, original, fixed, page, ap_json=None) -> Card:
    """從修復服務的預覽頁（og: 標籤）組卡片；有 activity+json 就用它的附件（多張圖）。"""
    metas, _ap = parse_page(page)
    card = Card(platform=platform, label=label, original=original, fixed=fixed)
    card.author = _first(metas, "og:title", "twitter:title")
    desc = _first(metas, "og:description", "twitter:description")
    text = "" if desc.strip() in {"-", ""} else desc
    site_rest, ts = _subtitle_from_site_name(_first(metas, "og:site_name"))
    # site_name 帶統計的（facebed、vxreddit、vxbilibili）：數字放統計列，剩下的（u/x on r/csgo）當小字
    card.stats, subtitle = split_stats(site_rest)
    if not card.stats:
        # oginstagram 把統計放內文開頭、fzthreads 放結尾，抽出來
        for rx in (_LEAD_STATS_RE, _TRAIL_STATS_RE):
            m = rx.search(text)
            if m:
                card.stats = split_stats(m.group(1))[0]
                text = (text[:m.start()] + text[m.end():]).strip()
                break
    card.text = text
    author_extra = _first(metas, "og:article:author", "article:author")
    if author_extra and not author_extra.startswith("http"):
        subtitle = f"{author_extra}　{subtitle}".strip()
    card.subtitle = subtitle
    card.timestamp = ts or _parse_iso(_first(
        metas, "article:published_time", "og:article:published_time", "og:pubdate"))
    card.color = _parse_color(_first(metas, "theme-color")) or PLATFORM_COLORS.get(platform)
    # Pixiv 的 R-18 作品（標籤在內文與 og:image:alt）：圖片加暴雷遮罩
    card.sensitive = bool(_R18_RE.search(f"{desc} {_first(metas, 'og:image:alt')}"))

    media: List[Tuple[str, bool]] = []
    if isinstance(ap_json, dict):
        for att in ap_json.get("attachment") or []:
            url = att.get("url")
            url = url.get("href") if isinstance(url, dict) else url
            if isinstance(url, str) and url.startswith("http"):
                media.append((url, str(att.get("mediaType", "")).startswith("video")))
    if not media:
        video = _first(metas, "og:video:secure_url", "og:video", "twitter:player:stream")
        if video.startswith("http"):
            media.append((video, True))     # 有影片時 og:image 通常只是封面，不另外放
        elif _first(metas, "twitter:card").lower() != "summary":
            for k, v in metas:
                if k == "og:image" and v.startswith("http") and (v, False) not in media:
                    media.append((v, False))
    card.media = media[:MAX_MEDIA]
    return card


def card_from_fxtwitter(original, fixed, data) -> Optional[Card]:
    """FxTwitter JSON API（api.fxtwitter.com）→ 卡片。翻譯開著時 API 會附 translation。"""
    tweet = (data or {}).get("tweet") if isinstance(data, dict) else None
    if not isinstance(tweet, dict):
        return None
    author = tweet.get("author") or {}
    card = Card(platform="twitter", label=BUTTON_LABELS["twitter"], original=original, fixed=fixed)
    name, handle = author.get("name") or "", author.get("screen_name") or ""
    card.author = f"{name} (@{handle})" if handle else name
    card.avatar = author.get("avatar_url") or None
    text = tweet.get("text") or ""
    tr = tweet.get("translation") or {}
    if tr.get("text") and tr.get("source_lang") != tr.get("target_lang"):
        text = tr["text"]
        card.translated_from = tr.get("source_lang_en") or tr.get("source_lang") or ""
    card.text = text
    stats = [("💬", tweet.get("replies")), ("🔁", tweet.get("retweets")),
             ("❤️", tweet.get("likes")), ("👁️", tweet.get("views"))]
    card.stats = [(icon, compact_number(str(n))) for icon, n in stats if isinstance(n, int)]
    card.timestamp = tweet.get("created_timestamp") if isinstance(tweet.get("created_timestamp"), int) else None
    card.sensitive = bool(tweet.get("possibly_sensitive"))
    card.color = PLATFORM_COLORS["twitter"]
    for m in ((tweet.get("media") or {}).get("all") or [])[:MAX_MEDIA]:
        url = m.get("url")
        if isinstance(url, str) and url.startswith("http"):
            card.media.append((url, m.get("type") in {"video", "gif"}))
    return card


# ──────────────────────────── 抓資料 ────────────────────────────
async def _get(session, url, accept=None, ua=UA) -> Tuple[int, Optional[str]]:
    """回傳 (HTTP 狀態碼, 內容)；不是 200 時內容是 None。"""
    headers = {"User-Agent": ua}
    if accept:
        headers["Accept"] = accept
    async with session.get(url, headers=headers, allow_redirects=True) as resp:
        if resp.status != 200:
            return resp.status, None
        # 不能用 content.read(n)：它只回「目前到手的一段」，實測 phixiv 只讀到 687 bytes
        chunks, total = [], 0
        async for chunk in resp.content.iter_chunked(64 * 1024):
            chunks.append(chunk)
            total += len(chunk)
            if total >= MAX_BODY:
                break
        return resp.status, b"".join(chunks)[:MAX_BODY].decode("utf-8", "replace")


def _fxtwitter_api_url(original: str, fixed: str) -> Optional[str]:
    m = _TWEET_ID_RE.search(original)
    if not m:
        return None
    user = m.group(1) or "i"
    lang = re.search(r"/status/\d+/([a-z]{2,3}(?:-[a-z]{2,4})?)(?:[/?#]|$)", fixed)
    return f"https://api.fxtwitter.com/{user}/status/{m.group(2)}" + (f"/{lang.group(1)}" if lang else "")


class _Dead:
    """預覽服務明確說「這篇不存在」（已刪除、私人、限制級要登入…）。"""

    def __repr__(self):
        return "DEAD"


DEAD = _Dead()

# 修復服務的錯誤頁：標題只有服務名稱（或空白），內文是錯誤訊息
_ERROR_PAGE_TITLES = {
    "fxtwitter", "fixupx", "vxtwitter / fixvx", "vxtwitter", "fixvx", "oginstagram", "fzthreads",
    "fxtiktok", "fxbluesky", "vixbluesky", "bskyx", "phixiv", "vxreddit", "facebed", "bilifix", "",
}
_ERROR_TEXT_RE = re.compile(
    r"doesn'?t exist|does not exist|not found|failed to scan|couldn'?t find|could not find|"
    r"unavailable|private|suspended|deleted|error", re.I)


def is_error_page(metas) -> bool:
    """修復服務回的是不是「抓不到這篇」的錯誤頁（2026-12-16：已刪除的推文被畫成
    「FxTwitter / Sorry, that post doesn't exist :(」卡片，還把原本的預覽藏起來）。"""
    title = _first(metas, "og:title", "twitter:title").strip()
    if title.lower() == "log in or sign up to view":       # facebed 抓不到時的備用卡片
        return True
    if title.lower() not in _ERROR_PAGE_TITLES:
        return False
    desc = _first(metas, "og:description", "twitter:description")
    if desc:
        return bool(_ERROR_TEXT_RE.search(desc))
    # 連內文都沒有：再看有沒有圖片／影片，什麼都沒有才算錯誤頁
    return not any(v for k, v in metas if k in ("og:image", "og:video", "twitter:player:stream"))


async def fetch_card(session, original, fixed, platform, label):
    """回傳 Card；預覽服務說這篇不存在時回傳 DEAD；其他原因抓不到回傳 None。"""
    try:
        if platform == "twitter":
            api = _fxtwitter_api_url(original, fixed)
            if api:
                status, body = await _get(session, api, "application/json", ua=API_UA)
                data = json.loads(body) if body else None
                if status in (401, 404) or (isinstance(data, dict) and data.get("code") in (401, 404)):
                    return DEAD
                card = card_from_fxtwitter(original, fixed, data) if data else None
                if card and card.is_useful():
                    return card
        status, page = await _get(session, fixed)
        if status in (404, 410):
            return DEAD
        if not page:
            return None
        metas, ap_url = parse_page(page)
        if is_error_page(metas):
            return DEAD
        ap_json = None
        if ap_url and ap_url.startswith("https://"):
            try:
                _st, ap_body = await _get(session, ap_url, "application/activity+json")
                ap_json = json.loads(ap_body) if ap_body else None
            except (ValueError, asyncio.TimeoutError, OSError):
                ap_json = None
        card = card_from_page(platform, label, original, fixed, page, ap_json)
        return card if card.is_useful() else None
    except Exception as e:  # noqa: BLE001 - 抓不到就退回原本的做法，不能讓整則修復失敗
        # 服務掛掉、逾時都會走到這裡，是預期內的情況，記 info 就好
        log.info(f"🔗 [修復連結] 預覽卡片資料抓取失敗（改用原本的預覽）: {fixed} | {e!r}")
        return None


@dataclass
class CardBatch:
    cards: Optional[List[Card]] = None                    # 對應「沒被判定不存在」的連結；有一張抓不到就是 None
    dead: List[str] = field(default_factory=list)         # 預覽服務說不存在的原始連結


async def fetch_cards(fixes, labels) -> CardBatch:
    """每個修復連結各抓一張卡片。

    - 預覽服務說「不存在」的連結放進 dead：呼叫端不要修它（保留 Discord 原本的預覽）。
    - 其他連結任何一張抓不到，cards 就是 None（整則用原本的做法）。

    :param fixes: find_and_fix_links 的結果 [(原始, 修復, 平台 key, 是否翻譯), ...]
    :param labels: {平台 key: 顯示名稱}
    """
    if not fixes or len(fixes) > MAX_CARDS:
        return CardBatch()
    import aiohttp
    timeout = aiohttp.ClientTimeout(total=FETCH_TIMEOUT * 2, sock_read=FETCH_TIMEOUT)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        results = await asyncio.gather(*(
            fetch_card(session, original, fixed, key, BUTTON_LABELS.get(key, labels.get(key, key)))
            for original, fixed, key, _tr in fixes
        ))
    dead = [fix[0] for fix, r in zip(fixes, results) if r is DEAD]
    alive = [r for r in results if r is not DEAD]
    cards = alive if alive and all(isinstance(r, Card) for r in alive) else None
    return CardBatch(cards=cards, dead=dead)


# ──────────────────────────── 畫卡片 ────────────────────────────
def _clip(text: str, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit - 1].rstrip() + "…"


def shorten_text(text: str, max_chars: int, max_lines: int) -> str:
    """拿掉空白行，只留前 max_lines 行、max_chars 字；有截掉就加「…」。"""
    lines = [line.rstrip() for line in (text or "").strip().splitlines() if line.strip()]
    cut = len(lines) > max_lines
    out = "\n".join(lines[:max_lines])
    if len(out) > max_chars:
        out, cut = out[:max_chars - 1].rstrip(), True
    return out + ("…" if cut else "")


def _esc(text: str) -> str:
    return discord.utils.escape_markdown(text or "", ignore_links=True)


def tag_button(index: int = 0) -> discord.ui.Button:
    """灰色的 fxjm 標籤。同一則訊息的 custom_id 不能重複，所以第幾張卡就帶第幾號。

    🛠️ 2026-12-26：舊版每張卡都用同一個 custom_id，一則訊息貼兩個以上連結時整則被
    Discord 退回（50035 custom id cannot be duplicated），只能退回舊的預覽樣式。
    """
    return discord.ui.Button(label=TAG, style=discord.ButtonStyle.secondary,
                             disabled=True, custom_id=f"{TAG_CUSTOM_ID}:{index}" if index else TAG_CUSTOM_ID)


def build_card_view(cards: List[Card], tag_emoji: str = "", source_jump: Optional[str] = None,
                    note: Optional[str] = None):
    """把卡片排成 Components V2 的 LayoutView。必須在 event loop 裡呼叫（見 stop() 的說明）。

    :param note: 放在所有卡片下面的一行小字（例如「另外 1 篇抓不到預覽」）
    """
    view = discord.ui.LayoutView(timeout=None)
    if source_jump:
        view.add_item(discord.ui.TextDisplay(f"-# ↪ {source_jump}"))
    max_chars, max_lines = ((MAX_TEXT_SINGLE, MAX_LINES_SINGLE) if len(cards) == 1
                            else (MAX_TEXT_MULTI, MAX_LINES_MULTI))
    for index, card in enumerate(cards):
        children = []
        header = f"**{_esc(_clip(card.author, 200))}**" if card.author else ""
        if card.subtitle:
            header = f"{header}\n-# {_esc(_clip(card.subtitle, 200))}".strip()
        if header and card.avatar:
            children.append(discord.ui.Section(discord.ui.TextDisplay(header),
                                               accessory=discord.ui.Thumbnail(card.avatar)))
        elif header:
            children.append(discord.ui.TextDisplay(header))
        body = _esc(shorten_text(card.text, max_chars, max_lines)) if card.text else ""
        if body and card.translated_from:
            lang = _LANG_NAMES.get(card.translated_from.lower(), card.translated_from)
            body += f"\n-# 🌐 翻譯自{_esc(lang)}"
        if card.stats:
            # 統計列跟 FxTwitter 一樣：正常字級、數字粗體（使用者 2026-12-16 指定的樣式）
            body = f"{body}\n{stats_line(card.stats[:6])}".strip()
        if body:
            children.append(discord.ui.TextDisplay(body))
        if card.media:
            children.append(discord.ui.MediaGallery(*(
                discord.MediaGalleryItem(url, spoiler=card.sensitive) for url, _v in card.media
            )))
        if card.media_failed:
            children.append(discord.ui.TextDisplay(f"-# 🎞️ 圖片／影片載入失敗，[到預覽頁看](<{card.fixed}>)"))
        footer = f"-# {tag_emoji + ' ' if tag_emoji else ''}{TAG}"
        if card.timestamp:
            footer += f" · <t:{card.timestamp}:f>"
        children.append(discord.ui.TextDisplay(footer))
        # 按鈕網址上限 512 字：太長（追蹤參數）就去掉 query
        url = card.original if len(card.original) <= 512 else card.original.split("?", 1)[0][:512]
        children.append(discord.ui.ActionRow(
            discord.ui.Button(label=_clip(card.label, 80), url=url),
            tag_button(index),
        ))
        view.add_item(discord.ui.Container(*children, accent_colour=card.color))
    if note:
        view.add_item(discord.ui.TextDisplay(note))
    # 停用的按鈕沒有互動要處理：先 stop()，discord.py 就不會把它存進 ViewStore
    view.stop()
    return view


def prune_failed_media(cards: List[Card], message) -> bool:
    """訊息送出後，Discord 抓不到的圖片／影片（loading_state = not_found）從卡片拿掉。

    依「卡片順序 × 媒體順序」對應（訊息裡的媒體就是照 build_card_view 的順序放的）。
    有拿掉東西回傳 True，呼叫端要用 build_card_view 重畫並編輯訊息。
    """
    galleries = []

    def walk(components):
        for comp in components or []:
            if isinstance(comp, discord.MediaGalleryComponent):
                galleries.append(comp)
            walk(getattr(comp, "children", None) or getattr(comp, "components", None))

    walk(getattr(message, "components", None))
    with_media = [c for c in cards if c.media]
    if len(galleries) != len(with_media):
        return False
    changed = False
    for card, gallery in zip(with_media, galleries):
        keep = []
        for (url, is_video), item in zip(card.media, gallery.items):
            state = getattr(getattr(item, "media", None), "loading_state", None)
            if state == discord.MediaItemLoadingState.not_found:
                changed = True
                card.media_failed = True
            else:
                keep.append((url, is_video))
        card.media = keep
    return changed
