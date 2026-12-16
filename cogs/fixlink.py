# -*- coding: utf-8 -*-
import asyncio
import json
import os
import re
import time
from urllib.parse import urlparse

import discord
from discord import app_commands
from discord.ext import commands
from logger_config import log

from cogs import link_card

SETTINGS_PATH = os.path.join(os.path.dirname(__file__), "fixlink_settings.json")

# 送出修復訊息後，等待這麼多秒讓 Discord 的連結爬蟲把 embed 抓回來
EMBED_CHECK_DELAY = 30

# 預設翻譯目標語言（FixTweetBot 是跟隨互動者的 locale，這裡固定為 zh-TW 繁體中文）
DEFAULT_LANG = "zh-tw"

# 每個平台的顯示名稱 + 對應的 (regex, fixer_domain) 規則
#
# 🆕 translatable：該平台的 fixer 是否支援「在網址尾端接語言碼」來翻譯貼文。
#    這是翻譯功能的核心開關 —— **實測只有 fxtwitter 與 fxbsky 支援**，其餘 fixer
#    接了語言碼會直接壞掉（實測：vxreddit 的 /zh-TW 回 "Invalid post path"、
#    phixiv 回 500、tnktok 回 404）。所以只有這兩個平台會被加上語言碼。
#
# 🆕 translation_fixer：翻譯開啟時要改用的 fixer 網域。目前只有 Bluesky 需要 ——
#    原本用的 bskyx.app（第三方 VixBluesky）不支援語言碼，必須換成 FxEmbed 官方的
#    fxbsky.app 才有翻譯。翻譯關閉時仍走原本的 bskyx.app，維持 121 台伺服器
#    現有的預覽外觀不變。
PLATFORMS = {
    "twitter": {
        "label": "Twitter / X",
        "rules": [
            (r'https?://(?:www\.)?(?:twitter\.com|x\.com)(/.+)', 'https://fxtwitter.com'),
        ],
        "translatable": True,
    },
    "tiktok": {
        "label": "TikTok",
        "rules": [
            (r'https?://(?:www\.)?tiktok\.com(/.+)', 'https://tnktok.com'),
            (r'https?://vm\.tiktok\.com(/.+)', 'https://vm.tnktok.com'),
        ],
    },
    "reddit": {
        "label": "Reddit",
        "rules": [
            (r'https?://(?:www\.)?reddit\.com(/.+)', 'https://vxreddit.com'),
            (r'https?://(?:www\.)?redd\.it(/.+)', 'https://vxreddit.com'),
        ],
    },
    "bilibili": {
        "label": "Bilibili",
        "rules": [
            # 🛠️ 2026-10-15：只改寫影片頁（/video/...）。01:59 有人貼
            #    bilibili.com/toy/fx-simple/index.html 這種非影片頁也被改寫 → 必定沒有 embed → 撤回。
            (r'https?://(?:www\.)?bilibili\.com(/video/.+)', 'https://vxbilibili.com'),
            # 🛠️ 2026-10-15：b23 短連結改回 vxb23.tv。10/14 換成 fxbilibili.seria.moe 後
            #    正式環境 3 次有 2 次「偵測不到 embed → 自動撤回」（10/15 08:58、09:06）；
            #    vxb23.tv 從 9/24 起 128 次只撤回 5 次（約 4%）。fxbilibili 用 Discordbot UA
            #    直接抓 HTML 是正常的，Discord 端卻生不出預覽，原因未明，先換回穩定的。
            (r'https?://b23\.tv(/.+)', 'https://vxb23.tv'),
        ],
    },
    "pixiv": {
        "label": "Pixiv",
        "rules": [
            (r'https?://(?:www\.)?pixiv\.net(/.+)', 'https://phixiv.net'),
        ],
    },
    "bluesky": {
        "label": "Bluesky",
        "rules": [
            (r'https?://bsky\.app(/.+)', 'https://bskyx.app'),
        ],
        "translatable": True,
        "translation_fixer": 'https://fxbsky.app',
    },
    # 🆕 Instagram：只改寫貼文／Reels／IGTV／分享連結（個人主頁等其他頁面維持原樣）。
    #    2026-10-13 實測：kkinstagram 504、ddinstagram 網域已失效、vxinstagram 401、
    #    instagramez TLS 中斷；oginstagram 對 /p/、/reel/、/reels/、帶 ?igsh=、帶帳號路徑
    #    的公開貼文都能回傳標題、內文與縮圖。私人或已刪除貼文抓不到 embed 時，
    #    _verify_embed_or_cleanup 會照原本流程把修復訊息收回。
    "instagram": {
        "label": "Instagram",
        "rules": [
            (r'https?://(?:www\.)?instagram\.com(/(?:[A-Za-z0-9_.]+/)?(?:p|reels?|tv|share)/.+)',
             'https://oginstagram.com'),
        ],
    },
    "threads": {
        "label": "Threads",
        "rules": [
            (r'https?://(?:www\.)?(?:threads\.net|threads\.com)(/.+)', 'https://fzthreads.com'),
        ],
    },
    # 🆕 2026-12-16 Facebook：使用者回報 facebook.com/share/p/... 在 Discord 沒有預覽。
    #    facebed.com（GitHub facebed/facebed，持續維護）用 Discordbot UA 實測：分享連結、
    #    帶 ?mibextid= 的分享連結、社團貼文網址都回傳作者、全文與圖片；一般瀏覽器點進去
    #    會 302 回 Facebook 原文。只改寫貼文類網址（分享、社團／粉專貼文、Reels、影片、
    #    相片、相簿、permalink／story），個人頁、粉專首頁、Marketplace 等維持原樣。
    #    注意：facebed 抓不到（私人社團、已刪除）時回的是「Log in or sign up to view」卡片，
    #    不是沒有 embed，所以 30 秒檢查不會把這種情形撤回。fb.watch 短網址 facebed 不認，不改寫。
    "facebook": {
        "label": "Facebook",
        "rules": [
            (r'https?://(?:www\.|m\.|web\.|mbasic\.)?facebook\.com'
             r'(/(?:share/|reel/|videos/|watch/?\?|story\.php\?|permalink\.php\?'
             r'|photo(?:\.php)?/?\?|media/set/?\?|groups/[^/?#]+/(?:posts|permalink)/'
             r'|[A-Za-z0-9._-]+/(?:posts|videos|photos)/).+)',
             'https://facebed.com'),
        ],
    },
    # 🆕 PTT：只改寫文章頁（/bbs/<看板>/M.xxx.A.xxx.html），看板列表等其他頁面維持原樣。
    #    PTT 原站雖有 og:title／og:description，但沒有圖片、作者與時間；八卦板等 18 禁看板的
    #    內文要先通過「已滿 18 歲」頁。fxptt（seriaati/fxptt）2026-10-14 用 Stock、Gossiping
    #    當天真實文章實測：標題、內文、作者、發文時間都有，文中有圖時還會帶大圖。
    "ptt": {
        "label": "PTT",
        "rules": [
            (r'https?://(?:www\.)?ptt\.cc(/bbs/[A-Za-z0-9_-]+/M\.\d+\.A\.[A-Za-z0-9]+\.html)',
             'https://fxptt.seria.moe'),
        ],
    },
}

DEFAULT_ENABLED = {key: True for key in PLATFORMS}

# 支援翻譯的平台（給設定面板用）
TRANSLATABLE_PLATFORMS = [key for key, cfg in PLATFORMS.items() if cfg.get("translatable")]


# ──────────────────────────────────────────────────────────────
# 語言碼處理（與 FxEmbed 的 normalizeLanguage 對齊）
# ──────────────────────────────────────────────────────────────

# 領頭的 ISO 語言 token：`en`、`zh-tw`、`zh-hant`
_LANG_TOKEN_RE = re.compile(r'^[a-z]{2,3}(?:-[a-z]{2,4})?')

# 使用者輸入的別名 → FxEmbed 認得的代碼
_LANG_ALIASES = {
    "zh": "zh-cn",
    "cn": "zh-cn",
    "zh-hans": "zh-cn",
    "tw": "zh-tw",
    "hk": "zh-tw",
    "zh-hk": "zh-tw",
    "zh-mo": "zh-tw",
    "zh-hant": "zh-tw",
    "jp": "ja",
    "kr": "ko",
    "ua": "uk",
}


def normalize_lang(value) -> str:
    """把使用者輸入的語言碼正規化成 fixer 認得的形式。

    與 FxEmbed 的 normalizeLanguage 行為一致（含 Discord 暴雷標記 `||` 會黏在網址
    尾巴的情形），並額外對映 tw/hk → zh-tw、jp → ja 這類常見寫法。無法解析時
    回傳空字串，交由呼叫端決定 fallback。
    """
    if not isinstance(value, str):
        return ""
    text = value.strip().lower().replace('|', '')
    token = _LANG_TOKEN_RE.match(text)
    if not token:
        return ""
    code = token.group(0)
    return _LANG_ALIASES.get(code, code)


def is_valid_lang(value) -> bool:
    """使用者輸入的語言碼是否可用（2 字母 ISO 639-1，可帶地區碼）。"""
    return bool(normalize_lang(value))


def _append_lang(url: str, lang: str) -> str:
    """把語言碼接到網址路徑尾端，且**必須在 query / fragment 之前**。

    FxEmbed 的路由是 `/:handle/status/:id/:language`，語言碼是路徑的最後一段；
    若直接接在 `?s=20` 之後（`.../status/1?s=20/zh-tw`）會被當成 query 值，
    翻譯不會生效。所以要先切開 query / fragment 再插。
    """
    for sep in ('?', '#'):
        idx = url.find(sep)
        if idx != -1:
            return url[:idx].rstrip('/') + '/' + lang + url[idx:]
    return url.rstrip('/') + '/' + lang


def load_settings() -> dict:
    if not os.path.exists(SETTINGS_PATH):
        return {}
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (json.JSONDecodeError, OSError) as e:
        # 🛠️ 修復：原本壞檔只回 {} —— 那等於「121 台伺服器的設定被靜默重設為全開」，
        # 而且 bot.log 不會留下任何一行，維運端完全不知道發生過什麼事。
        log.error(f"❌ [修復連結] 設定檔損毀，將以預設值（全開）繼續運作：{SETTINGS_PATH} | {e!r}")
        return {}


def save_settings(data: dict) -> None:
    """原子寫入設定檔。

    🛠️ 修復：原本是 `open(...,'w')` 直接覆寫 —— 容器在寫入過程中被砍（Pterodactyl 很常
    發生）就會留下半截 JSON，下次啟動 `load_settings()` 回 {} → 121 台伺服器的平台設定
    被靜默重設為全開。改用 tempfile + os.replace（與 profile_store._save_raw 相同做法）。
    """
    tmp_path = SETTINGS_PATH + ".tmp"
    try:
        with open(tmp_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp_path, SETTINGS_PATH)
    except OSError as e:
        log.error(f"❌ [修復連結] 寫入設定檔失敗（本次變更不會保存）：{e!r}")


def get_guild_settings(all_settings: dict, guild_id: int) -> dict:
    """回傳該伺服器的平台開關設定，沒設定過的平台預設為開啟"""
    guild_conf = all_settings.get(str(guild_id), {})
    return {key: guild_conf.get(key, True) for key in PLATFORMS}


def get_translation_settings(all_settings: dict, guild_id: int) -> tuple:
    """回傳 (各平台翻譯開關, 目標語言)。

    🆕 預設全部開啟（使用者指定）：121 台伺服器升級後立刻就有翻譯，不想用的伺服器
    自己打 `/settings` 關掉。已存在 fixlink_settings.json 的舊設定不受影響 ——
    翻譯是**新增的 key**（`twitter_tr` / `bluesky_tr` / `lang`），舊檔裡沒有這些 key
    就套用預設值。
    """
    guild_conf = all_settings.get(str(guild_id), {})
    translation = {key: bool(guild_conf.get(f"{key}_tr", True)) for key in TRANSLATABLE_PLATFORMS}
    lang = normalize_lang(guild_conf.get("lang")) or DEFAULT_LANG
    return translation, lang


def label_from_url(url: str) -> str:
    host = urlparse(url).netloc.split(':')[0]
    parts = host.split('.')
    if parts and parts[0] == 'www':
        parts = parts[1:]
    name = parts[0] if parts else host
    return name.capitalize()


# 緊貼在網址尾巴、但不屬於網址的字元（中英標點都要處理）
_TRAILING_JUNK = "。，、；：！？）」』】》〉….,;:!?)]}>'\""

# 網址讀到這裡就該停：空白、`<>"`、以及中日韓文字與全形標點。
# 🛠️ 修復：原本的 `[^\s<>"]+` 只排除空白與 `<>"`，所以「看這個 https://x.com/a/b，超好笑」
# 會把「，超好笑」整串一起吃進網址（中文句子不會在標點後加空格！）→ 改寫成死連結
# → 30 秒後偵測不到 embed → bot 自己把訊息撤回，使用者兩邊都看不到東西。
# 這些社群平台的網址本體只會用到 ASCII，所以直接排除 CJK 區段最乾淨。
_URL_CHARS = r'^\s<>"|`\u3000-\u303f\uff00-\uffef\u4e00-\u9fff\u3400-\u4dbf'
_URL_RE = re.compile(r'https?://[^' + _URL_CHARS + r']+')

# \ud83d\udee0\ufe0f 2026-12-15 \u4fee\u300c\u66b4\u96f7\u88ab\u7834\u89e3\u300d\uff1a`||https://x.com/a/status/1||` \u820a\u7248\u6703\u88ab\u6293\u6210
# `https://x.com/a/status/1||` \u518d\u6539\u5beb\u6210 `https://fxtwitter.com/a/status/1||/zh-tw`\u2014\u2014
# bot \u7684\u56de\u8986\u6c92\u6709\u66b4\u96f7\u906e\u7f69\uff0cNSFW \u9810\u89bd\u76f4\u63a5\u5728\u4e00\u822c\u983b\u9053\u9732\u51fa\u4f86\uff0c\u7db2\u5740\u672c\u8eab\u4e5f\u58de\u6389\u3002
# \u4e0a\u9762\u5df2\u628a `|` \u8207\u53cd\u5f15\u865f\u6392\u9664\u5728\u7db2\u5740\u5b57\u5143\u5916\uff1b\u9019\u88e1\u518d\u628a\u4f7f\u7528\u8005\u300c\u523b\u610f\u85cf\u8d77\u4f86\u300d\u7684\u9023\u7d50\u6574\u500b\u7565\u904e\uff1a
#   \u66b4\u96f7 ||\u2026||\u3001\u884c\u5167\uff0f\u5340\u584a\u7a0b\u5f0f\u78bc `\u2026`\uff0f```\u2026```\u3001\u4ee5\u53ca <\u7db2\u5740>\uff08Discord \u7684\u300c\u4e0d\u8981\u9810\u89bd\u300d\u5beb\u6cd5\uff09\u3002
_PROTECTED_SPAN_RE = re.compile(r'\|\|.+?\|\||```.*?```|`[^`\n]+`', re.S)


def _visible_urls(content: str):
    """\u56de\u50b3\u8a0a\u606f\u4e2d\u6c92\u88ab\u85cf\u8d77\u4f86\u7684\u539f\u59cb\u7db2\u5740\u5b57\u4e32\uff08\u9806\u5e8f\u540c\u51fa\u73fe\u9806\u5e8f\uff09\u3002"""
    if not content:
        return []
    protected = [m.span() for m in _PROTECTED_SPAN_RE.finditer(content)]
    urls = []
    for m in _URL_RE.finditer(content):
        start = m.start()
        if any(p_start <= start < p_end for p_start, p_end in protected):
            continue
        if start > 0 and content[start - 1] == '<':
            continue
        urls.append(m.group(0))
    return urls


# ──────────────────────────────────────────────────────────────
# B 站短連結（b23.tv）自行解析
# ──────────────────────────────────────────────────────────────
# 🛠️ 2026-11-13：手機 App 分享出來的 b23 短連結有兩種型態。一種解析後是
#    `bilibili.com/video/BV...`，另一種（story／圖文分享）解析成
#    `bilibili.com/zh-Hant/video/BV...` —— 多了 `/zh-Hant/` 這種語系前綴。
#
#    上游 seriaati/fxBilibili 在 2026-11-03 才修掉這個 bug：
#        舊 regex  bilibili.com/video/(\w+)              ← 不認 /zh-Hant/
#        新 regex  bilibili.com/(?:[\w-]+/)?video/(\w+)
#    在對方部署新版之前，vxb23.tv 遇到帶語系前綴的短連結會解析失敗、退回 B 站
#    原站，Discord 就生不出影片預覽（實測 b23.tv/8smHuDi）。
#
#    對策：bot 這邊自己跟一次轉址、用「認得語系前綴」的 regex 抽 BV 號，直接
#    改寫成已經驗證可用的 `vxbilibili.com/video/<BV>/`，不依賴 vxb23.tv 的舊解析。
#    這樣不論對方何時部署，B 站預覽都不會斷。
_B23_RE = re.compile(r'https?://(?:www\.)?b23\.tv/([A-Za-z0-9]+)')

# 解析出來的網址可能是這幾種（語系前綴可有可無，`m.` / `www.` 都算）
_BILI_BVID_RE = re.compile(
    r'https?://(?:www\.|m\.)?bilibili\.com/(?:[A-Za-z-]+/)?video/(BV[0-9A-Za-z]+)'
)

# 解析短連結的逾時（秒）。這裡在 on_message 熱路徑上，寧可放棄也不要卡住訊息處理。
_B23_RESOLVE_TIMEOUT = 4.0


def _resolve_b23_blocking(url: str) -> str:
    """用標準庫跟一次轉址（給沒有 aiohttp 的環境用，跑在執行緒裡）。"""
    import urllib.request

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None  # 不自動跟隨，讓 302 以 HTTPError 形式冒出

    opener = urllib.request.build_opener(_NoRedirect)
    req = urllib.request.Request(
        url, headers={'User-Agent': 'Mozilla/5.0 (compatible; Discordbot/2.0)'}
    )
    try:
        resp = opener.open(req, timeout=_B23_RESOLVE_TIMEOUT)
        return resp.headers.get('Location') or ''
    except urllib.error.HTTPError as e:
        # 3xx 會被轉成 HTTPError，Location 就是我們要的
        return e.headers.get('Location') or ''


async def resolve_b23(url: str) -> str:
    """把 `b23.tv` 短連結解析成 B 站真正網址；失敗時回傳空字串。

    只跟一次轉址就夠 —— b23.tv 是 302 直接跳到完整網址（buvid 等參數會夾帶在
    query 裡，不影響 BV 號抽取）。任何例外都吞掉：解析失敗不該讓整則訊息不被修復，
    只是退回原本的 vxb23.tv 行為。
    """
    try:
        import aiohttp
    except ImportError:
        aiohttp = None

    try:
        if aiohttp is not None:
            timeout = aiohttp.ClientTimeout(total=_B23_RESOLVE_TIMEOUT)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.get(
                    url,
                    allow_redirects=False,   # 只要第一跳，自己解讀
                    headers={'User-Agent': 'Mozilla/5.0 (compatible; Discordbot/2.0)'},
                ) as resp:
                    return resp.headers.get('Location') or ''
        # 沒有 aiohttp：退回標準庫，但要丟到執行緒裡才不會卡住 event loop
        return await asyncio.to_thread(_resolve_b23_blocking, url)
    except Exception as e:  # noqa: BLE001 - 解析失敗一律不放行，走原路徑
        log.warning(f"⚠️ [修復連結] b23 短連結解析失敗（改用原網域）: {url} | {e!r}")
        return ''


def _bvid_from_resolved(resolved: str) -> str:
    """從解析出來的 B 站網址抽 BV 號；認不出（番劇／課程／直播等）回傳空字串。"""
    if not resolved:
        return ''
    m = _BILI_BVID_RE.search(resolved)
    return m.group(1) if m else ''


def _clean_url(url: str) -> str:
    """去掉 regex 多抓到的尾端標點（英國標點的情形，例如 `https://x.com/a/b).`）。"""
    return url.rstrip(_TRAILING_JUNK)


# markdown 連結目標 `[標籤](目標)` 裡不能出現的字元（會提前關掉連結、讓整段變成純文字）
_MD_TARGET_ESCAPES = {'(': '%28', ')': '%29', ' ': '%20', '<': '%3C', '>': '%3E'}


def _safe_link_target(url: str) -> str:
    """把會破壞 markdown 連結語法的字元做百分比編碼。

    🛠️ 修復：使用者可控的網址會被放進 `[標籤](網址)` 的目標位置。若網址含 `)`，
    例如 `https://x.com/a)b`，Discord 會在第一個 `)` 就把連結收掉，畫面上
    剩下的 `b)` 變成裸露文字 —— 標籤看起來像壞掉。百分比編碼後目標不變（伺服器
    端會解碼回同一個路徑）但語法不會被破壞。
    """
    return ''.join(_MD_TARGET_ESCAPES.get(ch, ch) for ch in url)


def _find_and_fix_links_sync(content: str, enabled: dict, translation: dict = None,
                             lang: str = DEFAULT_LANG, b23_resolved: dict = None):
    """`find_and_fix_links` 的同步核心（解析好的 b23 對照表由外面先備好）。

    :param b23_resolved: {原始短連結: 解析出的 B 站網址}。有對應且抽得到 BV 號時，
                         直接改寫成 `vxbilibili.com/video/<BV>/`，不走 vxb23.tv。
    """
    translation = translation or {}
    lang = normalize_lang(lang) or DEFAULT_LANG
    b23_resolved = b23_resolved or {}
    results = []
    urls = _visible_urls(content)
    for raw_url in urls:
        url = _clean_url(raw_url)
        if not url:
            continue
        for key, platform in PLATFORMS.items():
            if not enabled.get(key, True):
                continue
            for pattern, fixer_domain in platform["rules"]:
                match = re.match(pattern, url)
                if match:
                    # 🛠️ b23 短連結優先走自己解析的結果（見 resolve_b23 的說明）
                    if _B23_RE.match(url):
                        bvid = _bvid_from_resolved(b23_resolved.get(url, ''))
                        if bvid:
                            results.append((url, f"https://vxbilibili.com/video/{bvid}/", key, False))
                            break
                    # 🆕 翻譯：只有 fixer 真的支援語言碼的平台才加（見 PLATFORMS 的說明）
                    translate_this = bool(
                        platform.get("translatable") and translation.get(key, False)
                    )
                    if translate_this:
                        # 翻譯開啟時改用支援翻譯的 fixer（目前只有 Bluesky 需要換）
                        fixer_domain = platform.get("translation_fixer", fixer_domain)
                    fixed = (fixer_domain + match.group(1)).rstrip('&?')
                    if translate_this:
                        fixed = _append_lang(fixed, lang)
                    results.append((url, fixed, key, translate_this))
                    break
            else:
                continue
            break
    return results


async def find_and_fix_links(content: str, enabled: dict, translation: dict = None,
                             lang: str = DEFAULT_LANG):
    """找出可修復的連結並產生修復後的網址（async 版，會先解析 b23 短連結）。

    :param content: 訊息內容
    :param enabled: 各平台是否開啟修復（`get_guild_settings` 的結果）
    :param translation: 🆕 各平台是否開啟翻譯（`get_translation_settings` 的第一項）。
                        預設 None＝全部不翻譯，行為與加入本功能前完全相同。
    :param lang: 🆕 翻譯目標語言（已正規化，例如 `zh-tw`）
    :return: [(原始網址, 修復後網址, 平台 key, 是否翻譯), ...]
    """
    # 只有訊息裡真的有 b23 短連結、且 B 站修復有開，才花一次網路請求
    b23_candidates = []
    if enabled.get("bilibili", True):
        for raw_url in _visible_urls(content):
            url = _clean_url(raw_url)
            if url and _B23_RE.match(url):
                b23_candidates.append(url)

    resolved = {}
    if b23_candidates:
        # 一次解析所有短連結（去重後並行），任何一個失敗都只是退回 vxb23.tv
        uniq = list(dict.fromkeys(b23_candidates))
        targets = await asyncio.gather(*(resolve_b23(u) for u in uniq))
        resolved = {u: t for u, t in zip(uniq, targets) if t}

    return _find_and_fix_links_sync(content, enabled, translation, lang, resolved)


class PlatformSelect(discord.ui.Select):
    def __init__(self, guild_id: int, all_settings: dict):
        self.guild_id = guild_id
        self.all_settings = all_settings
        enabled = get_guild_settings(all_settings, guild_id)

        options = [
            discord.SelectOption(
                label=platform["label"],
                value=key,
                default=enabled[key],
            )
            for key, platform in PLATFORMS.items()
        ]

        super().__init__(
            placeholder="選擇要開啟修復的平台",
            min_values=0,
            max_values=len(options),
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        selected = set(self.values)
        guild_conf = self.all_settings.setdefault(str(self.guild_id), {})
        for key in PLATFORMS:
            guild_conf[key] = key in selected
        save_settings(self.all_settings)

        # 重新整理選項的預設勾選狀態，讓面板顯示最新結果
        for option in self.options:
            option.default = option.value in selected

        enabled_labels = [PLATFORMS[k]["label"] for k in PLATFORMS if k in selected]
        desc = "、".join(enabled_labels) if enabled_labels else "（全部關閉）"
        translation, lang = get_translation_settings(self.all_settings, self.guild_id)
        tr_labels = [PLATFORMS[k]["label"] for k in TRANSLATABLE_PLATFORMS if translation[k]]

        await interaction.response.edit_message(
            content=(
                f"✅ 已更新本伺服器的修復連結設定！\n目前開啟：{desc}\n"
                f"翻譯：{'、'.join(tr_labels) + f'（→ {lang}）' if tr_labels else '（全部關閉）'}"
            ),
            view=self.view,
        )


class TranslationSelect(discord.ui.Select):
    """🆕 選擇要開啟翻譯的平台（只列出 fixer 真的支援翻譯的平台）。"""

    def __init__(self, guild_id: int, all_settings: dict):
        self.guild_id = guild_id
        self.all_settings = all_settings
        translation, _lang = get_translation_settings(all_settings, guild_id)

        options = [
            discord.SelectOption(
                label=PLATFORMS[key]["label"],
                value=key,
                default=translation[key],
                description="翻譯成繁體中文（zh-tw）",
            )
            for key in TRANSLATABLE_PLATFORMS
        ]

        super().__init__(
            placeholder="選擇要開啟翻譯的平台",
            min_values=0,
            max_values=len(options),
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        selected = set(self.values)
        guild_conf = self.all_settings.setdefault(str(self.guild_id), {})
        for key in TRANSLATABLE_PLATFORMS:
            guild_conf[f"{key}_tr"] = key in selected
        save_settings(self.all_settings)

        for option in self.options:
            option.default = option.value in selected

        _translation, lang = get_translation_settings(self.all_settings, self.guild_id)
        labels = [PLATFORMS[k]["label"] for k in TRANSLATABLE_PLATFORMS if k in selected]
        desc = "、".join(labels) if labels else "（全部關閉）"

        await interaction.response.edit_message(
            content=f"✅ 已更新翻譯設定！\n翻譯平台：{desc}\n目標語言：{lang}",
            view=self.view,
        )


class LangModal(discord.ui.Modal):
    """🆕 編輯翻譯目標語言。

    與 FixTweetBot 的 TranslationModal 相同設計：輸入 2 字母 ISO 639-1 語言代碼。
    本專案額外接受 `zh-TW` 這種帶地區碼的寫法（FxEmbed 支援）。
    """

    def __init__(self, guild_id: int, all_settings: dict):
        super().__init__(title="編輯翻譯語言", timeout=180)
        self.guild_id = guild_id
        self.all_settings = all_settings
        _translation, lang = get_translation_settings(all_settings, guild_id)
        self.add_item(discord.ui.TextInput(
            label="翻譯語言",
            placeholder="輸入 2 字母 ISO 語言代碼（例：zh-TW、ja、en）",
            custom_id="lang",
            default=lang,
            max_length=16,
        ))

    async def on_submit(self, interaction: discord.Interaction):
        raw = str(self.children[0]).strip()
        code = normalize_lang(raw)
        if not code:
            await interaction.response.send_message(
                f"❌ `{discord.utils.escape_markdown(raw)}` 不是有效的語言代碼。\n"
                "請輸入 2 字母 ISO 639-1 代碼（例：`zh-TW`、`zh-CN`、`ja`、`en`、`ko`）。\n"
                "語言代碼列表：<https://en.wikipedia.org/wiki/List_of_ISO_639_language_codes#Table>",
                ephemeral=True,
                delete_after=15,
            )
            return

        guild_conf = self.all_settings.setdefault(str(self.guild_id), {})
        guild_conf["lang"] = code
        save_settings(self.all_settings)

        await interaction.response.send_message(
            f"✅ 翻譯目標語言已設為 `{code}`。\n"
            "（下一次張貼連結時生效；已貼出的舊訊息不會變更）",
            ephemeral=True,
            delete_after=15,
        )


class LangButton(discord.ui.Button):
    def __init__(self, guild_id: int, all_settings: dict):
        translation, lang = get_translation_settings(all_settings, guild_id)
        enabled_any = any(translation.values())
        super().__init__(
            label=f"編輯翻譯語言（目前 {lang}）",
            style=discord.ButtonStyle.secondary,
            disabled=not enabled_any,
        )
        self.guild_id = guild_id
        self.all_settings = all_settings

    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(LangModal(self.guild_id, self.all_settings))


class SettingsView(discord.ui.View):
    def __init__(self, guild_id: int, all_settings: dict):
        super().__init__(timeout=180)
        self.add_item(PlatformSelect(guild_id, all_settings))
        # 🆕 翻譯相關控制項（只有 fixer 支援翻譯的平台會出現）
        if TRANSLATABLE_PLATFORMS:
            self.add_item(TranslationSelect(guild_id, all_settings))
            self.add_item(LangButton(guild_id, all_settings))


# 🆕 2026-12-16：回覆修復訊息前先看權限，缺了就安靜略過。
#    原本是先壓掉預覽、回覆被 403 拒絕再還原，每次都記一行警告（伺服器日誌 9/24–12/15 共 14 次
#    Missing Permissions）。少了「嵌入連結」時更糟：回覆送得出去，但永遠生不出預覽，
#    30 秒後又被自己撤回。
_NO_PERM_LOG_INTERVAL = 6 * 3600   # 同一個頻道缺權限，幾秒內只記一次


def missing_reply_perms(channel, me) -> list:
    """回傳在這個頻道貼修復連結還缺哪些權限（空清單代表都有）。"""
    perms = channel.permissions_for(me)
    in_thread = isinstance(channel, discord.Thread)
    missing = []
    if not (perms.send_messages_in_threads if in_thread else perms.send_messages):
        missing.append("在討論串傳送訊息" if in_thread else "傳送訊息")
    if not perms.read_message_history:
        missing.append("讀取訊息歷史")     # 回覆（reply）一定要有
    if not perms.embed_links:
        missing.append("嵌入連結")         # 沒有的話修復連結生不出預覽
    return missing


def build_fix_reply(fixes) -> str:
    """把修復結果排成 `[X](<原始>) • [Fxtwitter](修復)`，一行一個連結（自動與手動共用）。

    🛠️ 修復（markdown 注入）：URL 是使用者可控的字串，直接串進訊息可以注入
    **粗體**、||暴雷||、``` 等 markdown（例如網址結尾是 ``` 會把整則回覆變成
    code block → embed 生不出來 → 30 秒後 bot 又自己把訊息刪掉）。
    🛠️ 修復（H1 的第二條觸發路徑）：超過 2000 字會讓訊息被 HTTP 400 拒絕。
    實測 679 字含 40 個短連結就會組出 2559 字（換成真實推文網址約 15 個連結就爆）。
    """
    lines = [
        f"[{discord.utils.escape_markdown(label_from_url(original))}](<{original}>) • "
        f"[{discord.utils.escape_markdown(label_from_url(fixed))}]({_safe_link_target(fixed)})"
        for original, fixed, _key, _tr in fixes
    ]
    reply = '\n'.join(lines)
    if len(reply) > 1900:
        reply = reply[:1899] + "…"
    return reply


# 🆕 2026-12-16 修復訊息底下的「fxjm」標籤（使用者要求）
FIX_TAG_LABEL = "fxjm"


def fix_tag_view() -> discord.ui.View:
    """修復訊息底下那顆灰色、不能按的「fxjm」標籤（自動與手動共用）。

    用按鈕是因為 Discord 只有元件會排在預覽（embed）下面，訊息文字永遠在 embed 上面。
    送出前先 stop()：discord.py 不會把「已結束」的 View 存進 ViewStore —— 停用的按鈕沒有
    互動要處理，存了只會讓每則修復訊息在記憶體裡多留一份，直到重啟。
    必須在 event loop 裡呼叫（View 沒有 loop 時 stop() 不會生效）。
    """
    view = discord.ui.View(timeout=None)
    view.add_item(link_card.tag_button())
    view.stop()
    return view


_DEAD_REASON = "可能已刪除、設為私人，或只有登入才看得到"


def dead_note(dead_count: int, has_alive: bool) -> str:
    """預覽服務說「不存在」的連結，回覆裡放的一行小字（使用者 2026-12-16 要求：不要完全不回）。"""
    if has_alive:
        return f"-# ⚠️ 另外 {dead_count} 篇抓不到預覽：{_DEAD_REASON}"
    which = "這篇" if dead_count == 1 else f"這 {dead_count} 篇"
    return f"-# ⚠️ 抓不到{which}的預覽：{_DEAD_REASON}"


# 平台 key → 顯示名稱（卡片底部按鈕用）
_PLATFORM_LABELS = {key: cfg["label"] for key, cfg in PLATFORMS.items()}
# fxjm 卡片底部那個小圖示：機器人的應用程式表情（沒有就用機器人頭像建一個）
TAG_EMOJI_NAME = "fxjm"


# ──────────────────────────────────────────────────────────────
# 🆕 2026-12-16 手動預覽：`/fixlink` 與訊息右鍵「修復連結預覽」
# ──────────────────────────────────────────────────────────────
# 為什麼：自動修復靠 on_message，機器人必須在那個伺服器裡才收得到訊息。JM 開了使用者安裝，
# 使用者在沒邀請 JM 的伺服器也叫得出 JM 的指令，而指令的回覆走 interaction token，
# 不需要機器人在伺服器裡 —— 所以這兩個入口讓使用者在那種伺服器「直接貼出預覽」，
# 不用再把連結複製回有裝 JM 的伺服器。（使用者 2026-12-16 提出的需求）
# 手動是使用者明確要求的，所以不看伺服器的平台開關，全部平台都修；翻譯照伺服器設定（沒設定＝預設）。
SUPPORTED_LABELS = "、".join(p["label"] for p in PLATFORMS.values())
MANUAL_COOLDOWN = 5.0                     # 同一個人幾秒內只能用一次
MANUAL_FAIL_NOTE = "⚠️ 預覽服務暫時抓不到，改貼原始連結："
MANUAL_DEAD_NOTE = "⚠️ 抓不到這篇的預覽（可能已刪除、設為私人，或只有登入才看得到），改貼原始連結："
FIX_MENU_NAME = "修復連結預覽"


def _context_label(interaction) -> str:
    guild = getattr(interaction, "guild", None)
    if guild is not None and getattr(guild, "name", ""):
        return guild.name
    return "未加入的伺服器" if getattr(interaction, "guild_id", None) else "私訊"


def _jump_url(interaction, message) -> str:
    """右鍵來源訊息的連結。自己組：機器人不在的伺服器裡，Message.guild 可能是空的，
    discord.py 的 jump_url 會變成私訊格式（@me）的錯誤連結。"""
    guild_part = getattr(interaction, "guild_id", None) or "@me"
    return f"https://discord.com/channels/{guild_part}/{interaction.channel_id}/{message.id}"


class FixLinkCog(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self.settings = load_settings()
        # 🆕 節流與背景任務管理（原本完全沒有，見 on_message 的說明）
        self._last_channel_handled: dict = {}
        self._verify_tasks: set = set()
        self._channel_cooldown = 5.0     # 同一頻道幾秒內只處理一次
        self._no_perm_logged: dict = {}  # 頻道 id → 上次記錄「缺權限」的時間
        self._manual_last: dict = {}     # 使用者 id → 上次手動預覽的時間
        # 右鍵選單不能寫成 cog 裡的裝飾器（discord.py 的限制），要自己建、自己掛上指令樹
        self._fix_menu = app_commands.ContextMenu(name=FIX_MENU_NAME, callback=self.fix_message_menu)
        self.bot.tree.add_command(self._fix_menu, override=True)

    async def cog_load(self):
        self._tag_emoji = ""
        self._emoji_task = asyncio.create_task(self._ensure_tag_emoji())

    async def cog_unload(self):
        self.bot.tree.remove_command(self._fix_menu.name, type=self._fix_menu.type)
        task = getattr(self, "_emoji_task", None)
        if task is not None and not task.done():
            task.cancel()

    async def _ensure_tag_emoji(self) -> None:
        """準備卡片底部「fxjm」前面的小圖示（應用程式表情，任何伺服器都顯示得出來）。
        失敗不影響功能：卡片底部只顯示文字 fxjm。"""
        try:
            await self.bot.wait_until_ready()
            emojis = await self.bot.fetch_application_emojis()
            emoji = next((e for e in emojis if e.name == TAG_EMOJI_NAME), None)
            if emoji is None:
                image = await self.bot.user.display_avatar.with_static_format("png").with_size(128).read()
                emoji = await self.bot.create_application_emoji(name=TAG_EMOJI_NAME, image=image)
                log.info("🆕 [修復連結] 已用機器人頭像建立 fxjm 圖示（應用程式表情）")
            self._tag_emoji = str(emoji)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.warning(f"⚠️ [修復連結] fxjm 圖示準備失敗（卡片底部只顯示文字）: {e!r}")

    def _card_view(self, cards, source_jump=None, note=None):
        return link_card.build_card_view(cards, getattr(self, "_tag_emoji", ""), source_jump, note)

    async def _verify_card_media(self, cards, fetch, edit, where: str, source_jump=None, note=None) -> None:
        """卡片送出 30 秒後檢查：Discord 抓不到的圖片／影片拿掉，改放「到預覽頁看」的連結。"""
        await asyncio.sleep(EMBED_CHECK_DELAY)
        try:
            msg = await fetch()
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return
        if not link_card.prune_failed_media(cards, msg):
            return
        try:
            await edit(view=self._card_view(cards, source_jump, note))
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return
        log.info(f"🔗 [修復連結] 預覽卡片有圖片／影片載入失敗，已改成連結 | 伺服器: [{where}]")

    @staticmethod
    def _drop_dead(fixes, dead, where: str):
        """拿掉預覽服務說「不存在」的連結（已刪除、私人、限制級）。

        🛠️ 2026-12-16：作者刪掉的推文，FxTwitter 回「Sorry, that post doesn't exist」，
        舊流程照樣把原訊息的預覽藏起來、換成錯誤卡片 —— 但 Discord 對原連結還留著快取的預覽，
        使用者反映「原本看得到的現在不能了」。這種連結不修，只回一行小字說明（見 dead_note）。"""
        for original in dead:
            log.info(f"🔗 [修復連結] 預覽服務說這篇不存在（已刪除／私人／限制級），不修復 | 伺服器: [{where}] | 原始: {original}")
        return [f for f in fixes if f[0] not in dead] if dead else fixes

    def _start_task(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._verify_tasks.add(task)
        task.add_done_callback(self._verify_tasks.discard)

    def _can_fix_here(self, message: discord.Message) -> bool:
        """伺服器頻道缺權限時回傳 False，並且每個頻道 6 小時內只記一次 log。"""
        guild = message.guild
        if guild is None or guild.me is None:
            return True
        try:
            missing = missing_reply_perms(message.channel, guild.me)
        except Exception:  # noqa: BLE001 - 權限算不出來就照舊嘗試，失敗會在 reply 那邊被接住
            return True
        if not missing:
            return True
        now = time.monotonic()
        cid = message.channel.id
        if now - self._no_perm_logged.get(cid, -_NO_PERM_LOG_INTERVAL) >= _NO_PERM_LOG_INTERVAL:
            self._no_perm_logged[cid] = now
            log.info(
                f"🔗 [修復連結] #{getattr(message.channel, 'name', '?')}（{guild.name}）缺少權限："
                f"{'、'.join(missing)}，略過修復（6 小時內不再記錄）"
            )
        return False

    def _allow_channel(self, channel_id: int) -> bool:
        """同一頻道在 _channel_cooldown 秒內只處理一次。

        🛠️ 修復（DoS）：原本每則含連結的訊息都會做 1 次 edit + 1 次 reply，30 秒後再
        1 次 fetch（+delete+edit），完全沒有節流。121 個伺服器規模下，一波洗頻
        （20 msg/s）就是 100+ req/s，超過 bot 的全域 50 req/s；discord.py 遇到全域 429
        會用 _global_over 擋住**所有**請求，其他 cog 的指令會一起被延遲。
        """
        now = time.monotonic()
        last = self._last_channel_handled.get(channel_id, 0.0)
        if now - last < self._channel_cooldown:
            return False
        self._last_channel_handled[channel_id] = now
        # 防呆：這個 dict 不該無上限成長
        if len(self._last_channel_handled) > 5000:
            cutoff = now - self._channel_cooldown
            for cid in [c for c, t in self._last_channel_handled.items() if t < cutoff]:
                self._last_channel_handled.pop(cid, None)
        return True

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot:
            return

        if not message.content:
            return

        # 🛠️ 修復：原本是子字串比對 `'fxignore' in content.lower()`，任何人只要在訊息
        # 任何位置打出這串字（包含引用別人的字、或單字裡意外包含）就能讓訊息不被修復。
        # 改成獨立的詞判定（前後不能緊接英數字）。
        if re.search(r'(?<![A-Za-z0-9_])fxignore(?![A-Za-z0-9_])', message.content, re.I):
            return

        if message.guild:
            enabled = get_guild_settings(self.settings, message.guild.id)
            # 🆕 翻譯設定（預設全開，見 get_translation_settings 的說明）
            translation, lang = get_translation_settings(self.settings, message.guild.id)
        else:
            enabled = DEFAULT_ENABLED
            translation, lang = {}, DEFAULT_LANG

        fixes = await find_and_fix_links(message.content, enabled, translation, lang)
        if not fixes:
            return

        # 🆕 缺權限就不動（見 missing_reply_perms 的說明）
        if not self._can_fix_here(message):
            return

        # 🆕 節流（見 _allow_channel 的說明）
        if not self._allow_channel(message.channel.id):
            return

        # 🆕 fxjm 卡片（見 cogs/link_card.py）：JM 自己畫預覽；抓不到資料就用原本的做法
        batch = await link_card.fetch_cards(fixes, _PLATFORM_LABELS)
        where = message.guild.name if message.guild else "私訊"
        fixes = self._drop_dead(fixes, batch.dead, where)
        note = dead_note(len(batch.dead), bool(fixes)) if batch.dead else None
        if not fixes:
            # 全部都「不存在」：只回一行小字，原訊息不動（Discord 原本的預覽可能是快取，留著）
            try:
                await message.reply(note, mention_author=False, allowed_mentions=discord.AllowedMentions.none())
            except (discord.Forbidden, discord.HTTPException) as e:
                log.warning(f"⚠️ [修復連結] 無法在 #{getattr(message.channel, 'name', '?')} 回覆說明: {e!r}")
            return
        cards = batch.cards
        # markdown 注入與 2000 字上限的處理見 build_fix_reply
        reply = build_fix_reply(fixes) + (f"\n{note}" if note else "")

        suppressed = False
        try:
            # 有「不存在」的連結時不隱藏原訊息的預覽：那篇只剩 Discord 原本的預覽看得到
            if not batch.dead and message.channel.permissions_for(message.guild.me).manage_messages:
                await message.edit(suppress=True)
                suppressed = True
        except (AttributeError, discord.Forbidden, discord.HTTPException):
            pass  # 沒有 Manage Messages 權限（或非伺服器訊息）→ 不壓抑預覽，但仍可貼修復連結

        # 🛠️ 修復（H1，已在正式環境炸過 3 次）：這是全檔唯一沒有 try/except 的 Discord API
        # 呼叫，而 suppress 已經先執行了、清理任務還沒建立 —— 一旦它拋 Forbidden（bot.log
        # 的 403 / 50013，堆疊都停在原本的下一行），使用者的訊息就會**永久**停在「embed
        # 被隱藏且不會還原」的狀態。這裡失敗時立刻把 suppress 還原。
        try:
            reply_msg = None
            if cards:
                try:
                    reply_msg = await message.reply(
                        view=self._card_view(cards, note=note),
                        mention_author=False,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                except discord.Forbidden:
                    raise
                except discord.HTTPException as e:
                    log.warning(f"⚠️ [修復連結] 預覽卡片送不出去，改用原本的預覽: {e!r}")
                    cards = None
            if reply_msg is None:
                reply_msg = await message.reply(
                    reply,
                    mention_author=False,
                    # 🛡️ 不解析任何提及：回覆內容是由使用者可控的 URL 組出來的
                    allowed_mentions=discord.AllowedMentions.none(),
                    view=fix_tag_view(),
                )
        except (discord.Forbidden, discord.HTTPException) as e:
            log.warning(
                f"⚠️ [修復連結] 無法在 #{getattr(message.channel, 'name', '?')} 回覆修復訊息"
                f"（已自動撤回壓抑）: {e!r}"
            )
            if suppressed:
                try:
                    await message.edit(suppress=False)
                except (discord.Forbidden, discord.HTTPException):
                    pass
            return

        for original, fixed, _key, translated in fixes:
            log.info(
                f"🔗 [修復連結] 伺服器: [{message.guild.name if message.guild else '私訊'}] "
                f"| 使用者: {message.author.name}({message.author.id}) "
                f"| 原始: {original} → 修復: {fixed}"
                + (f" | 🌐 翻譯: {lang}" if translated else "")
                + (" | 🃏 卡片" if cards else "")
            )

        # 🆕 集中保存背景任務的參照（原本是射後不理，無法取消也無法觀察）
        if cards:
            self._start_task(self._verify_card_media(
                cards, lambda: reply_msg.channel.fetch_message(reply_msg.id), reply_msg.edit, where, note=note,
            ))
        else:
            self._start_task(self._verify_embed_or_cleanup(message, reply_msg))

    async def _verify_embed_or_cleanup(self, original_message: discord.Message, reply_message: discord.Message):
        """等一下，確認修復訊息真的有生出 embed；沒有的話代表修復服務掛了，
        就把自己發的訊息刪掉，並把原始訊息的預覽還原回來，避免使用者兩邊都看不到東西。"""
        await asyncio.sleep(EMBED_CHECK_DELAY)

        try:
            fresh_reply = await reply_message.channel.fetch_message(reply_message.id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return

        if fresh_reply.embeds:
            return  # 有預覽，修復成功，不用管它

        # 沒有任何 embed 冒出來，判定修復失敗
        try:
            await fresh_reply.delete()
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

        try:
            await original_message.edit(suppress=False)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

        log.info(
            f"🔗 [修復連結] 偵測不到 embed，判定修復失敗並自動撤回 | 訊息: {original_message.jump_url}"
        )

    # ──────────────── 🆕 手動預覽（沒邀請 JM 的伺服器也能用） ────────────────
    def _manual_throttled(self, user_id: int) -> float:
        """還要等幾秒；0 代表可以用（並記下這次的時間）。"""
        now = time.monotonic()
        wait = MANUAL_COOLDOWN - (now - self._manual_last.get(user_id, -MANUAL_COOLDOWN))
        if wait > 0:
            return wait
        self._manual_last[user_id] = now
        if len(self._manual_last) > 5000:      # 防呆：不要無上限成長
            cutoff = now - MANUAL_COOLDOWN
            for uid in [u for u, t in self._manual_last.items() if t < cutoff]:
                self._manual_last.pop(uid, None)
        return 0.0

    async def manual_fix(self, interaction: discord.Interaction, content: str, source=None) -> None:
        """`/fixlink` 與右鍵選單共用：找出連結 → 直接在頻道貼出可預覽的版本。

        全程只用 interaction 的回覆（response／edit_original_response），
        機器人不在那個伺服器也送得出去；不碰 channel.send、message.edit。
        """
        translation, lang = get_translation_settings(self.settings, interaction.guild_id or 0)

        # 先用不連網的版本判斷「有沒有可修的連結」，沒有就馬上回（互動要在 3 秒內回應）
        if not _find_and_fix_links_sync(content or "", DEFAULT_ENABLED, translation, lang):
            await interaction.response.send_message(
                f"❌ 找不到可以修復的連結。\n支援：{SUPPORTED_LABELS}", ephemeral=True
            )
            return

        wait = self._manual_throttled(interaction.user.id)
        if wait:
            await interaction.response.send_message(f"⏳ 請等 {wait:.0f} 秒再用一次。", ephemeral=True)
            return

        # b23 短連結要連網解析（最多 4 秒），先 defer 再慢慢做
        await interaction.response.defer()
        fixes = await find_and_fix_links(content, DEFAULT_ENABLED, translation, lang)
        jump = _jump_url(interaction, source) if source is not None else None
        # 🆕 fxjm 卡片（見 cogs/link_card.py）；抓不到資料或送不出去就用原本的做法
        batch = await link_card.fetch_cards(fixes, _PLATFORM_LABELS)
        fixes = self._drop_dead(fixes, batch.dead, _context_label(interaction))
        if not fixes:
            # 全部都「不存在」：改貼原始連結（不包 <>），讓 Discord 自己展開原站的預覽
            note = MANUAL_DEAD_NOTE + "\n" + "\n".join(batch.dead)
            if jump:
                note = f"-# ↪ {jump}\n{note}"
            await interaction.edit_original_response(
                content=note[:1990], allowed_mentions=discord.AllowedMentions.none(), view=fix_tag_view()
            )
            return
        note = dead_note(len(batch.dead), True) if batch.dead else None
        cards = batch.cards
        if cards:
            try:
                await interaction.edit_original_response(
                    view=self._card_view(cards, jump, note), allowed_mentions=discord.AllowedMentions.none()
                )
            except discord.HTTPException as e:
                log.warning(f"⚠️ [修復連結] 預覽卡片送不出去，改用原本的預覽: {e!r}")
                cards = None
        if not cards:
            reply = build_fix_reply(fixes) + (f"\n{note}" if note else "")
            if jump:
                reply = f"-# ↪ {jump}\n{reply}"
            await interaction.edit_original_response(
                content=reply, allowed_mentions=discord.AllowedMentions.none(), view=fix_tag_view()
            )

        where = _context_label(interaction)
        for original, fixed, _key, translated in fixes:
            log.info(
                f"🔗 [修復連結] 手動{'（右鍵）' if source is not None else '（/fixlink）'} 伺服器: [{where}] "
                f"| 使用者: {interaction.user.name}({interaction.user.id}) "
                f"| 原始: {original} → 修復: {fixed}"
                + (f" | 🌐 翻譯: {lang}" if translated else "")
                + (" | 🃏 卡片" if cards else "")
            )

        if cards:
            self._start_task(self._verify_card_media(
                cards, interaction.original_response, interaction.edit_original_response, where, jump, note,
            ))
        else:
            self._start_task(self._verify_manual_embed(interaction, fixes, source))

    async def _verify_manual_embed(self, interaction: discord.Interaction, fixes, source=None) -> None:
        """跟自動修復一樣等 30 秒確認預覽有生出來；沒有就把訊息改成原始連結
        （讓 Discord 至少顯示原站的預覽），而不是刪掉 —— 這是使用者自己叫出來的訊息。"""
        await asyncio.sleep(EMBED_CHECK_DELAY)
        try:
            msg = await interaction.original_response()
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return
        if msg.embeds:
            return
        fallback = MANUAL_FAIL_NOTE + "\n" + "\n".join(original for original, _f, _k, _t in fixes)
        if source is not None:
            fallback = f"-# ↪ {_jump_url(interaction, source)}\n{fallback}"
        try:
            await interaction.edit_original_response(
                content=fallback[:1990], allowed_mentions=discord.AllowedMentions.none()
            )
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            return
        log.info(f"🔗 [修復連結] 手動預覽偵測不到 embed，已改貼原始連結 | 伺服器: [{_context_label(interaction)}]")

    @app_commands.command(
        name="fixlink",
        description="把 X、Threads、B站、IG 等社群連結貼成預覽（沒邀請 JM 的伺服器也能用）",
    )
    @app_commands.describe(連結="貼上社群連結，可以一次貼多個")
    async def fixlink_command(self, interaction: discord.Interaction, 連結: str):
        await self.manual_fix(interaction, 連結)

    async def fix_message_menu(self, interaction: discord.Interaction, message: discord.Message):
        """訊息右鍵 →「應用程式」→「修復連結預覽」：不用複製，直接替那則訊息貼出預覽。"""
        await self.manual_fix(interaction, message.content, source=message)

    @app_commands.command(name="settings", description="設定要修復的連結平台")
    # 讓一般使用者看不到這個指令（122 個伺服器的 / 列表都能少一項）。
    # ⚠️ 這只是「預設隱藏」的提示，伺服器管理員仍可自行開放；真正擋住執行的
    #    是下面那個 has_permissions 檢查，兩者都要留（縱深防禦）。
    # ⚠️ 必須用裝飾器形式 —— app_commands.command() 不接受 default_permissions 參數
    #    （實測會噴 TypeError: command() got an unexpected keyword argument）。
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.guild_only()
    @app_commands.checks.has_permissions(manage_guild=True)
    async def settings_command(self, interaction: discord.Interaction):
        enabled = get_guild_settings(self.settings, interaction.guild_id)
        enabled_labels = [platform["label"] for key, platform in PLATFORMS.items() if enabled[key]]
        desc = "、".join(enabled_labels) if enabled_labels else "（全部關閉）"

        translation, lang = get_translation_settings(self.settings, interaction.guild_id)
        tr_labels = [PLATFORMS[k]["label"] for k in TRANSLATABLE_PLATFORMS if translation[k]]
        tr_desc = f"{'、'.join(tr_labels)}（→ {lang}）" if tr_labels else "（全部關閉）"

        view = SettingsView(interaction.guild_id, self.settings)
        await interaction.response.send_message(
            content=(
                f"目前開啟修復：{desc}\n"
                f"目前開啟翻譯：{tr_desc}\n\n"
                "・**修復平台**：選擇哪些平台的連結要改寫成可正常顯示預覽的版本\n"
                "・**翻譯平台**：選擇哪些平台的貼文要自動翻譯（只支援 Twitter/X 與 Bluesky）\n"
                "・**編輯翻譯語言**：修改翻譯的目標語言（預設 zh-TW 繁體中文）"
            ),
            view=view,
            ephemeral=True,
        )

    @settings_command.error
    async def settings_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        if isinstance(error, app_commands.MissingPermissions):
            await interaction.response.send_message(
                "❌ 你需要「管理伺服器」權限才能使用這個指令。", ephemeral=True
            )
        else:
            log.error(f"/settings 指令發生錯誤: {error}")
            if interaction.response.is_done():
                await interaction.followup.send("❌ 發生未預期的錯誤。", ephemeral=True)
            else:
                await interaction.response.send_message("❌ 發生未預期的錯誤。", ephemeral=True)


async def setup(bot):
    await bot.add_cog(FixLinkCog(bot))
