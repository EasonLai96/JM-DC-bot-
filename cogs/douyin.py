# -*- coding: utf-8 -*-
"""抖音連結預覽（cogs/douyin.py）

抖音沒有像 fxtwitter / oginstagram 那樣的公開「修復網域」—— 抖音網頁本身也不輸出
og 標籤，所以 Discord 爬蟲抓不到任何預覽。這裡改成 bot 自己解析，再回一張 embed 卡片。

解析方式參考 AstrBot 插件 Zhalslar/astrbot_plugin_parser（core/parsers/douyin）：
  1. 向 ttwid.bytedance.com 註冊匿名 ttwid cookie（不需要登入，也不需要 a_bogus 簽名）
  2. 帶 ttwid 打開手機分享頁 www.iesdouyin.com/share/{video|note}/<id>/，
     從 window._ROUTER_DATA 取出作者、內文、統計、封面、影片 uri
  3. 影片走 aweme.snssdk.com/aweme/v1/play/?video_id=<uri>&ratio=<畫質> 取得無浮水印 mp4
2026-10-14 在本機實測：短連結、/video/ 連結皆可解析；已刪除／私人作品回 filter_list。

行為：
  * 預設開啟，管理員可用 /douyin_settings 關閉（存成獨立 json，不碰 fixlink 的設定檔）。
  * 同頻道 5 秒節流、每則訊息最多處理 3 個抖音連結。
  * 影片 ≤ 上傳上限就直接當附件上傳（直連幾小時後會失效，所以不能只貼直連）；
    太大或下載失敗就只送封面卡片。
  * 解析失敗（已刪除、私人、抖音改版、IP 被擋）一律安靜略過，只記 log，不回錯誤訊息。
"""
import asyncio
import datetime
import io
import json
import os
import re
import time
from typing import Optional

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

try:
    from logger_config import log
except ImportError:  # 本機測試時沒有 logger_config
    import logging
    log = logging.getLogger("douyin")

SETTINGS_PATH = os.path.join(os.path.dirname(__file__), "douyin_settings.json")

IOS_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
BASE_HEADERS = {"User-Agent": IOS_UA, "Accept-Language": "zh-CN,zh;q=0.9"}

TTWID_REGISTER_URL = "https://ttwid.bytedance.com/ttwid/union/register/"
TTWID_PAYLOAD = {
    "region": "cn", "aid": 1768, "needFid": False,
    "service": "www.iesdouyin.com", "union": True, "fid": "",
}
TTWID_TTL = 6 * 3600          # 匿名 ttwid 定期重新註冊，避免過期後整批解析失敗
PLAY_URL = "https://aweme.snssdk.com/aweme/v1/play/?video_id={uri}&ratio={ratio}"
PLAY_RATIOS = ("720p", "540p", "360p")   # 由高到低試，挑第一個塞得進上傳上限的

MAX_LINKS_PER_MESSAGE = 3
CHANNEL_COOLDOWN = 5.0
DOWNLOAD_HARD_CAP = 50 * 1024 * 1024     # 無論伺服器上限多大，最多下載 50MB
# 🆕 2026-12-16：全域同時下載上限。影片整支下載到記憶體（最多 50MB），原本只有「同頻道 5 秒」
#    的節流，170 個伺服器同時貼連結就會一起下載；JM 主機只有 1GB，10/15 才出過 OOM。
DOWNLOAD_CONCURRENCY = 2                 # 同時最多下載幾支
DOWNLOAD_QUEUE_LIMIT = 4                 # 再多幾支可以排隊；更多就只送封面卡片
DESC_LIMIT = 300

# 訊息中的抖音連結（只吃 ASCII 網址本體，遇到中文／全形標點就停）
_URL_RE = re.compile(r"https?://[A-Za-z0-9.\-]*douyin\.com/[A-Za-z0-9_\-./?=&%#:]*", re.I)
_TRAILING = ".,;:!?)]}>'\""
# 從網址取出作品 id 與類型
_ID_PATTERNS = [
    re.compile(r"(?:www\.)?douyin\.com/(?P<ty>video|note)/(?P<vid>\d{10,20})"),
    re.compile(r"iesdouyin\.com/share/(?P<ty>video|note|slides)/(?P<vid>\d{10,20})"),
    re.compile(r"m\.douyin\.com/share/(?P<ty>video|note|slides)/(?P<vid>\d{10,20})"),
    re.compile(r"jingxuan\.douyin\.com/m/(?P<ty>video|note|slides)/(?P<vid>\d{10,20})"),
    re.compile(r"douyin\.com/.*?[?&]modal_id=(?P<vid>\d{10,20})"),
]
_SHORT_RE = re.compile(r"^https?://(?:v|jx)\.douyin\.com/[A-Za-z0-9_\-]+/?", re.I)
_ROUTER_RE = re.compile(r"window\._ROUTER_DATA\s*=\s*(.*?)</script>", re.S)


class DouyinError(Exception):
    """可預期的解析失敗（已刪除、私人、改版、被擋），呼叫端安靜略過。"""


# 🛠️ 2026-12-15 修「暴雷被破解」：包在 ||…|| 裡的抖音連結，舊版會把影片不帶暴雷直接
# 上傳到頻道。比照 fixlink：暴雷、程式碼 `…`、<網址>（不要預覽）裡的連結一律不處理。
_PROTECTED_SPAN_RE = re.compile(r"\|\|.+?\|\||```.*?```|`[^`\n]+`", re.S)


def find_douyin_links(content: str) -> list:
    seen, out = set(), []
    content = content or ""
    protected = [m.span() for m in _PROTECTED_SPAN_RE.finditer(content)]
    for m in _URL_RE.finditer(content):
        start = m.start()
        if any(p_start <= start < p_end for p_start, p_end in protected):
            continue
        if start > 0 and content[start - 1] == "<":
            continue
        url = m.group(0).rstrip(_TRAILING)
        if url not in seen:
            seen.add(url)
            out.append(url)
    return out[:MAX_LINKS_PER_MESSAGE]


def extract_id(url: str):
    """回傳 (類型, 作品 id)；短連結或無法辨識回 None。"""
    for pat in _ID_PATTERNS:
        m = pat.search(url)
        if m:
            ty = m.groupdict().get("ty") or "video"
            return ("note" if ty == "slides" else ty), m.group("vid")
    return None


def _fmt_count(n) -> str:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return "-"
    if n >= 100_000_000:
        return f"{n / 100_000_000:.1f}億"
    if n >= 10_000:
        return f"{n / 10_000:.1f}萬"
    return f"{n:,}"


def _first(lst):
    return lst[0] if lst else None


class DouyinClient:
    """負責 ttwid、分享頁解析、影片下載。單一 aiohttp session 共用。"""

    def __init__(self):
        self.session: Optional[aiohttp.ClientSession] = None
        self._ttwid_at = 0.0
        self._ttwid_lock = asyncio.Lock()
        self._dl_sem = asyncio.Semaphore(DOWNLOAD_CONCURRENCY)
        self._dl_pending = 0          # 正在下載 + 排隊中的數量

    def download_busy(self) -> bool:
        """下載排隊已滿（這支就不要下載了，只送封面）。"""
        return self._dl_pending >= DOWNLOAD_CONCURRENCY + DOWNLOAD_QUEUE_LIMIT

    async def _get_session(self) -> aiohttp.ClientSession:
        if self.session is None or self.session.closed:
            self.session = aiohttp.ClientSession(
                cookie_jar=aiohttp.CookieJar(unsafe=True),
                timeout=aiohttp.ClientTimeout(total=25),
                headers=BASE_HEADERS,
            )
            self._ttwid_at = 0.0
        return self.session

    async def close(self):
        if self.session and not self.session.closed:
            await self.session.close()

    async def ensure_ttwid(self, force: bool = False):
        async with self._ttwid_lock:
            if not force and time.monotonic() - self._ttwid_at < TTWID_TTL:
                return
            s = await self._get_session()
            try:
                async with s.post(TTWID_REGISTER_URL, json=TTWID_PAYLOAD,
                                  headers={"Referer": "https://www.iesdouyin.com/"}) as r:
                    if r.status >= 400:
                        raise DouyinError(f"ttwid register HTTP {r.status}")
                    body = await r.json(content_type=None)
                cb = (body or {}).get("redirect_url")
                if cb:
                    async with s.get(cb, allow_redirects=False) as r:
                        if r.status >= 400:
                            raise DouyinError(f"ttwid callback HTTP {r.status}")
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
                raise DouyinError(f"ttwid 註冊失敗：{e!r}") from e
            if not any(c.key == "ttwid" for c in s.cookie_jar):
                raise DouyinError("ttwid 註冊沒有拿到 cookie")
            self._ttwid_at = time.monotonic()

    async def resolve_short(self, url: str):
        s = await self._get_session()
        try:
            async with s.get(url, allow_redirects=False) as r:
                loc = r.headers.get("Location", "")
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            raise DouyinError(f"短連結轉址失敗：{e!r}") from e
        found = extract_id(loc) or (
            ("video", m.group(1)) if (m := re.search(r"/(\d{15,20})(?:[/?]|$)", loc)) else None
        )
        if not found:
            raise DouyinError(f"短連結轉址後無法辨識作品 id：{loc[:120]!r}")
        return found

    async def fetch_item(self, ty: str, vid: str) -> dict:
        await self.ensure_ttwid()
        s = await self._get_session()
        url = f"https://www.iesdouyin.com/share/{ty}/{vid}/"
        for attempt in (1, 2):
            try:
                async with s.get(url, allow_redirects=False) as r:
                    status = r.status
                    html = await r.text()
            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                raise DouyinError(f"分享頁請求失敗：{e!r}") from e
            if status != 200:
                raise DouyinError(f"分享頁 HTTP {status}")
            m = _ROUTER_RE.search(html)
            if not m:
                if attempt == 1:          # ttwid 可能過期，重新註冊再試一次
                    await self.ensure_ttwid(force=True)
                    continue
                raise DouyinError("分享頁沒有 _ROUTER_DATA（可能改版或被擋）")
            try:
                data = json.loads(m.group(1).strip())
            except ValueError as e:
                raise DouyinError("_ROUTER_DATA 不是合法 JSON") from e
            loader = data.get("loaderData") or {}
            page = loader.get("video_(id)/page") or loader.get("note_(id)/page") or {}
            info = page.get("videoInfoRes") or {}
            items = info.get("item_list") or []
            if items:
                return items[0]
            reason = _first(info.get("filter_list") or []) or {}
            reason = reason.get("filter_reason") or reason.get("detail_msg")
            if attempt == 1 and not reason:
                await self.ensure_ttwid(force=True)
                continue
            raise DouyinError(f"作品不可用：{reason or '沒有 item_list'}")
        raise DouyinError("解析失敗")

    async def download_video(self, uri: str, referer: str, limit: int):
        """依畫質由高到低，下載第一個不超過 limit 的版本；都太大回 None。

        全部的下載共用一個號誌，同時最多 DOWNLOAD_CONCURRENCY 支。
        """
        self._dl_pending += 1
        try:
            async with self._dl_sem:
                return await self._download_video(uri, referer, limit)
        finally:
            self._dl_pending -= 1

    async def _download_video(self, uri: str, referer: str, limit: int):
        s = await self._get_session()
        limit = min(limit, DOWNLOAD_HARD_CAP)
        for ratio in PLAY_RATIOS:
            url = PLAY_URL.format(uri=uri, ratio=ratio)
            try:
                async with s.get(url, headers={"Referer": referer},
                                 timeout=aiohttp.ClientTimeout(total=90)) as r:
                    if r.status >= 400:
                        continue
                    size = int(r.headers.get("Content-Length") or 0)
                    if size and size > limit:
                        continue
                    buf = io.BytesIO()
                    async for chunk in r.content.iter_chunked(256 * 1024):
                        buf.write(chunk)
                        if buf.tell() > limit:
                            break
                    else:
                        if buf.tell() > 0:
                            buf.seek(0)
                            return buf, ratio
            except (aiohttp.ClientError, asyncio.TimeoutError):
                continue
        return None


def build_embed(item: dict, source_url: str) -> discord.Embed:
    author = (item.get("author") or {}).get("nickname") or "抖音使用者"
    desc = (item.get("desc") or "").strip() or "（無內文）"
    if len(desc) > DESC_LIMIT:
        desc = desc[:DESC_LIMIT] + "…"
    stats = item.get("statistics") or {}
    video = item.get("video") or {}
    images = item.get("images") or []

    embed = discord.Embed(
        description=discord.utils.escape_markdown(desc),
        url=source_url,
        color=0xFE2C55,
    )
    embed.set_author(
        name=f"{author}（抖音）",
        url=source_url,
        icon_url=_first(((item.get("author") or {}).get("avatar_thumb") or {}).get("url_list") or []),
    )
    footer = f"❤️ {_fmt_count(stats.get('digg_count'))}　💬 {_fmt_count(stats.get('comment_count'))}"
    if stats.get("share_count") is not None:
        footer += f"　↗️ {_fmt_count(stats.get('share_count'))}"
    if images:
        footer += f"　🖼️ {len(images)} 張圖"
    elif video.get("duration"):
        secs = int(video["duration"]) // 1000
        footer += f"　⏱️ {secs // 60}:{secs % 60:02d}"
    embed.set_footer(text=footer)

    picture = None
    if images:
        picture = _first((images[0] or {}).get("url_list") or [])
    if not picture:
        picture = _first((video.get("cover") or {}).get("url_list") or [])
    if picture:
        embed.set_image(url=picture)
    if item.get("create_time"):
        try:
            embed.timestamp = datetime.datetime.fromtimestamp(int(item["create_time"]), tz=datetime.timezone.utc)
        except (TypeError, ValueError, OSError):
            pass
    return embed


def load_settings() -> dict:
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        log.error(f"❌ [抖音預覽] 設定檔損毀，以預設值（開啟）繼續：{e!r}")
        return {}


def save_settings(data: dict) -> None:
    tmp = SETTINGS_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, SETTINGS_PATH)
    except OSError as e:
        log.error(f"❌ [抖音預覽] 寫入設定檔失敗：{e!r}")


class DouyinCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.client = DouyinClient()
        self.settings = load_settings()
        self._last_channel: dict = {}
        self._tasks: set = set()

    async def cog_unload(self):
        for t in list(self._tasks):
            t.cancel()
        await self.client.close()

    def _enabled(self, guild_id: Optional[int]) -> bool:
        if guild_id is None:
            return True
        return bool(self.settings.get(str(guild_id), {}).get("enabled", True))

    def _allow_channel(self, channel_id: int) -> bool:
        now = time.monotonic()
        if now - self._last_channel.get(channel_id, 0.0) < CHANNEL_COOLDOWN:
            return False
        self._last_channel[channel_id] = now
        if len(self._last_channel) > 5000:
            cutoff = now - CHANNEL_COOLDOWN
            for cid in [c for c, t in self._last_channel.items() if t < cutoff]:
                self._last_channel.pop(cid, None)
        return True

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.content:
            return
        if "douyin.com" not in message.content.lower():
            return
        if re.search(r"(?<![A-Za-z0-9_])fxignore(?![A-Za-z0-9_])", message.content, re.I):
            return
        if not self._enabled(message.guild.id if message.guild else None):
            return
        links = find_douyin_links(message.content)
        if not links or not self._allow_channel(message.channel.id):
            return
        task = asyncio.create_task(self._handle(message, links))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _handle(self, message: discord.Message, links: list):
        guild_name = message.guild.name if message.guild else "私訊"
        limit = message.guild.filesize_limit if message.guild else 10 * 1024 * 1024
        limit = max(1, limit - 256 * 1024)   # 預留 multipart 開銷
        for link in links:
            try:
                found = extract_id(link)
                if not found and _SHORT_RE.match(link):
                    found = await self.client.resolve_short(link)
                if not found:
                    continue
                ty, vid = found
                item = await self.client.fetch_item(ty, vid)
                canonical = f"https://www.douyin.com/{'note' if ty == 'note' else 'video'}/{vid}"
                embed = build_embed(item, canonical)

                file = None
                video_note = ""
                uri = ((item.get("video") or {}).get("play_addr") or {}).get("uri")
                if uri and not item.get("images") and self.client.download_busy():
                    video_note = "下載排隊已滿，僅顯示封面"
                elif uri and not item.get("images"):
                    got = await self.client.download_video(
                        uri, f"https://www.iesdouyin.com/share/video/{vid}/", limit)
                    if got:
                        buf, ratio = got
                        file = discord.File(buf, filename=f"douyin_{vid}.mp4")
                        video_note = ratio
                    else:
                        video_note = "影片過大，僅顯示封面"

                kwargs = dict(embed=embed, mention_author=False,
                              allowed_mentions=discord.AllowedMentions.none())
                if file:
                    kwargs["file"] = file
                try:
                    await message.reply(**kwargs)
                except discord.HTTPException as e:
                    if file and e.status == 413:          # 上傳太大，退回只送卡片
                        kwargs.pop("file", None)
                        await message.reply(**kwargs)
                        video_note = "上傳過大，僅顯示封面"
                    else:
                        raise

                if message.guild and message.channel.permissions_for(message.guild.me).manage_messages:
                    try:
                        await message.edit(suppress=True)
                    except discord.HTTPException:
                        pass

                log.info(
                    f"🎵 [抖音預覽] 伺服器: [{guild_name}] | 使用者: {message.author.name}({message.author.id}) "
                    f"| {link} → {vid}" + (f" | 影片: {video_note}" if video_note else "")
                )
            except DouyinError as e:
                log.info(f"🎵 [抖音預覽] 略過 {link}：{e}")
            except (discord.Forbidden, discord.HTTPException) as e:
                log.warning(f"⚠️ [抖音預覽] 無法回覆 #{getattr(message.channel, 'name', '?')}：{e!r}")
                return
            except Exception:
                log.exception(f"❌ [抖音預覽] 處理 {link} 時發生未預期錯誤")

    @app_commands.command(name="douyin_settings", description="開關本伺服器的抖音連結預覽")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(enabled="開啟或關閉抖音連結預覽")
    async def douyin_settings(self, interaction: discord.Interaction, enabled: bool):
        self.settings.setdefault(str(interaction.guild_id), {})["enabled"] = enabled
        save_settings(self.settings)
        await interaction.response.send_message(
            f"✅ 本伺服器的抖音連結預覽已{'開啟' if enabled else '關閉'}。", ephemeral=True)

    async def cog_app_command_error(self, interaction: discord.Interaction,
                                    error: app_commands.AppCommandError):
        msg = ("❌ 你需要「管理伺服器」權限才能使用這個指令。"
               if isinstance(error, app_commands.MissingPermissions)
               else "❌ 指令執行時發生未預期錯誤，請稍後再試。")
        if not isinstance(error, app_commands.MissingPermissions):
            log.error(f"❌ [抖音預覽] 指令錯誤：{error!r}")
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except discord.HTTPException:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(DouyinCog(bot))
