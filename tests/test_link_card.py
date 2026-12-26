# -*- coding: utf-8 -*-
"""fxjm 預覽卡片（cogs/link_card.py）：JM 自己畫社群預覽，底部是「<圖示> fxjm · 時間」。

全部離線：預覽頁與 API 回應都是假的（照 2026-12-16 實測各服務的格式寫）。
"""
import asyncio
import json
from types import SimpleNamespace

import discord
import pytest

from cogs import fixlink, link_card
from tests.test_manual_preview import TWEET, _cog, _Interaction, _run

FACEBED_PAGE = """<html><head>
<meta property="og:title" content="王小明 • 某某社團"/>
<meta property="og:description" content="#徵學生 第一行&#10;第二行 &amp; 更多"/>
<meta property="og:site_name" content="facebed by pi.kt ⌚ 2026/12/16 00:33:38 UTC+07 😂 👍 863 • 💬 174 • 🔁 65"/>
<meta property="og:url" content="https://www.facebook.com/groups/1/posts/2"/>
<meta property="og:image" content="https://scontent.example/a.jpg"/>
<meta property="og:image" content="https://scontent.example/b.jpg"/>
<meta name="theme-color" content="#0866ff"/>
</head></html>"""

TIKTOK_PAGE = """<meta property="og:site_name" content="fxTikTok"/>
<meta property="og:title" content="某人 (@someone)"/>
<meta property="og:description" content="影片說明"/>
<meta property="og:image" content="https://tnktok.com/cover.jpg"/>
<meta property="og:video" content="https://tnktok.com/generate/video/1.mp4"/>"""

IG_PAGE = """<meta property="og:site_name" content="OGInstagram"/>
<meta property="og:title" content="IG 帳號 (@ig)"/>
<meta property="og:description" content="❤️ 10  💬 2  內文"/>
<meta property="og:image" content="https://oginstagram.com/offload/X/1?thumbnail=1"/>
<meta property="article:published_time" content="2026-12-01T14:28:54Z"/>
<link rel="alternate" type="application/activity+json" href="https://oginstagram.com/p/X">"""
IG_AP = {"type": "Note", "attachment": [
    {"type": "Document", "mediaType": "image/jpeg", "url": "https://oginstagram.com/offload/X/1"},
    {"type": "Document", "mediaType": "video/mp4", "url": {"href": "https://oginstagram.com/offload/X/2"}},
]}

PTT_PAGE = """<meta property="og:title" content="[閒聊] 標題"/>
<meta property="og:description" content="內文"/>
<meta property="og:image" content="https://i.example/1.jpg"/>
<meta property="og:site_name" content="PTT"/>
<meta property="og:article:published_time" content="2026-12-01T23:56:53.000Z"/>
<meta property="og:article:author" content="someone (暱稱)"/>"""

PIXIV_PAGE = """<meta property="og:site_name" content="https://github.com/thelaao/phixiv" />
<meta property="og:title" content="作品 by (@畫師)" />
<meta property="og:description" content="說明 #R-18, #標籤" />
<meta property="og:image" content="https://phixiv.net/i/img.jpg" />"""

BILI_PAGE = """<meta property="og:site_name" content="BiliFix / vxbilibili.com 📺33.3萬 👍9985"/>
<meta property="og:title" content="影片標題"/>
<meta property="og:description" content="-"/>
<meta property="og:image" content=""/>
<meta property="og:video" content="https://media.vxbilibili.com/video/BV1/1"/>"""

FXTWITTER_JSON = {"code": 200, "tweet": {
    "text": "Hello world", "author": {"name": "Some One", "screen_name": "someone",
                                     "avatar_url": "https://pbs.twimg.com/a.jpg"},
    "replies": 1, "retweets": 2, "likes": 3000, "views": 45000,
    "created_timestamp": 1797356914, "possibly_sensitive": True,
    "translation": {"text": "哈囉世界", "source_lang": "en", "target_lang": "zh-tw",
                    "source_lang_en": "English"},
    "media": {"all": [{"type": "photo", "url": "https://pbs.twimg.com/1.jpg"},
                      {"type": "video", "url": "https://video.twimg.com/2.mp4"}]},
}}


def _card(platform="facebook", **kw):
    base = dict(platform=platform, label="Facebook", original="https://www.facebook.com/share/p/1/",
                fixed="https://facebed.com/share/p/1/")
    base.update(kw)
    return link_card.Card(**base)


# ─────────────── 解析 ───────────────
def test_facebed_page_card():
    c = link_card.card_from_page("facebook", "Facebook", "o", "f", FACEBED_PAGE)
    assert c.author == "王小明 • 某某社團"
    assert c.text == "#徵學生 第一行\n第二行 & 更多"
    assert c.subtitle == ""                                       # 品牌與時間都拿掉
    assert c.stats == [("😂👍", "863"), ("💬", "174"), ("🔁", "65")]
    assert c.timestamp == 1797356018                             # 2026/12/16 00:33:38 UTC+07
    assert c.media == [("https://scontent.example/a.jpg", False), ("https://scontent.example/b.jpg", False)]
    assert c.color == 0x0866FF and c.sensitive is False


def test_video_page_uses_video_not_cover():
    c = link_card.card_from_page("tiktok", "TikTok", "o", "f", TIKTOK_PAGE)
    assert c.media == [("https://tnktok.com/generate/video/1.mp4", True)]
    assert c.subtitle == "" and c.color == link_card.PLATFORM_COLORS["tiktok"]


def test_activity_json_gives_all_attachments():
    c = link_card.card_from_page("instagram", "Instagram", "o", "f", IG_PAGE, IG_AP)
    assert c.media == [("https://oginstagram.com/offload/X/1", False), ("https://oginstagram.com/offload/X/2", True)]
    assert c.timestamp == 1796135334
    assert c.stats == [("❤️", "10"), ("💬", "2")] and c.text == "內文"     # 開頭的統計抽出來
    assert link_card.parse_page(IG_PAGE)[1] == "https://oginstagram.com/p/X"


def test_ptt_author_and_time():
    c = link_card.card_from_page("ptt", "PTT", "o", "f", PTT_PAGE)
    assert c.author == "[閒聊] 標題" and c.subtitle == "someone (暱稱)"
    assert c.timestamp == 1796169413


def test_pixiv_r18_is_spoilered_and_bilibili_dash_is_empty():
    assert link_card.card_from_page("pixiv", "Pixiv", "o", "f", PIXIV_PAGE).sensitive is True
    bili = link_card.card_from_page("bilibili", "Bilibili", "o", "f", BILI_PAGE)
    assert bili.text == "" and bili.subtitle == ""
    assert bili.stats == [("📺", "33.3萬"), ("👍", "9,985")]
    assert bili.media == [("https://media.vxbilibili.com/video/BV1/1", True)]


def test_fxtwitter_api_card_uses_translation():
    c = link_card.card_from_fxtwitter(TWEET, "https://fxtwitter.com/someone/status/1/zh-tw", FXTWITTER_JSON)
    assert c.author == "Some One (@someone)" and c.avatar == "https://pbs.twimg.com/a.jpg"
    assert c.text == "哈囉世界" and c.translated_from == "English"
    assert c.stats == [("💬", "1"), ("🔁", "2"), ("❤️", "3,000"), ("👁️", "45K")]
    assert c.media == [("https://pbs.twimg.com/1.jpg", False), ("https://video.twimg.com/2.mp4", True)]
    assert c.sensitive is True and c.timestamp == 1797356914 and c.label == "X"
    assert link_card.card_from_fxtwitter(TWEET, "f", {"code": 404}) is None


@pytest.mark.parametrize("original, fixed, expected", [
    ("https://x.com/someone/status/123", "https://fxtwitter.com/someone/status/123/zh-tw?s=46",
     "https://api.fxtwitter.com/someone/status/123/zh-tw"),
    ("https://twitter.com/i/web/status/123", "https://fxtwitter.com/i/web/status/123",
     "https://api.fxtwitter.com/i/status/123"),
    ("https://x.com/someone", "https://fxtwitter.com/someone", None),
])
def test_fxtwitter_api_url(original, fixed, expected):
    assert link_card._fxtwitter_api_url(original, fixed) == expected


# ─────────────── 畫卡片 ───────────────
def _flat(components):
    for comp in components:
        yield comp
        yield from _flat(comp.get("components") or [])
        if comp.get("accessory"):
            yield comp["accessory"]


def _view(cards, **kw):
    async def go():
        return link_card.build_card_view(cards, **kw)
    return asyncio.run(go())


def test_card_layout():
    card = link_card.card_from_fxtwitter(TWEET, "https://fxtwitter.com/x", FXTWITTER_JSON)
    view = _view([card], tag_emoji="<:fxjm:9>", source_jump="https://discord.com/channels/1/2/3")
    assert not (not view.is_finished() and view.is_dispatchable())     # 不會存進 ViewStore
    comps = view.to_components()
    assert comps[0]["type"] == 10 and comps[0]["content"] == "-# ↪ https://discord.com/channels/1/2/3"
    container = comps[1]
    assert container["type"] == 17 and container["accent_color"] == link_card.PLATFORM_COLORS["twitter"]
    flat = list(_flat(container["components"]))
    texts = [c["content"] for c in flat if c["type"] == 10]
    assert texts[0] == "**Some One (@someone)**"
    assert any(c["type"] == 11 and c["media"]["url"] == "https://pbs.twimg.com/a.jpg" for c in flat)   # 頭像
    assert texts[1] == "哈囉世界\n-# 🌐 翻譯自英文\n💬 **1**　🔁 **2**　❤️ **3,000**　👁️ **45K**"
    gallery = next(c for c in flat if c["type"] == 12)
    assert [i["media"]["url"] for i in gallery["items"]] == ["https://pbs.twimg.com/1.jpg", "https://video.twimg.com/2.mp4"]
    assert all(i["spoiler"] for i in gallery["items"])                 # 敏感內容加遮罩
    assert texts[-1] == "-# <:fxjm:9> fxjm · <t:1797356914:f>"
    buttons = [c for c in flat if c["type"] == 2]
    assert buttons[0]["style"] == 5 and buttons[0]["label"] == "X" and buttons[0]["url"] == TWEET
    assert buttons[1]["label"] == "fxjm" and buttons[1]["disabled"] is True and buttons[1]["style"] == 2


def test_card_without_emoji_time_or_avatar_and_long_url():
    long = "https://www.facebook.com/share/p/1/?" + "x" * 600
    card = _card(original=long, author="作者", text="內文")
    flat = list(_flat(_view([card]).to_components()))
    texts = [c["content"] for c in flat if c["type"] == 10]
    assert texts[-1] == "-# fxjm"
    assert not any(c["type"] in (11, 12, 9) for c in flat)              # 沒頭像、沒媒體
    assert next(c for c in flat if c["type"] == 2)["url"] == "https://www.facebook.com/share/p/1/"


def test_three_long_cards_fit_discord_text_limit():
    cards = [_card(author="作" * 500, subtitle="統" * 500, text="字" * 5000) for _ in range(3)]
    flat = list(_flat(_view(cards, tag_emoji="<:fxjm:9>").to_components()))
    assert sum(len(c["content"]) for c in flat if c["type"] == 10) <= 4000
    assert len(flat) <= 40


def test_markdown_in_post_is_escaped():
    flat = list(_flat(_view([_card(author="**粗**", text="# 標題 @everyone")]).to_components()))
    texts = [c["content"] for c in flat if c["type"] == 10]
    assert texts[0] == "**\\*\\*粗\\*\\***" and texts[1].startswith("\\# 標題")


# ─────────────── 媒體載入失敗 ───────────────
def _message_from_view(view, states):
    """把 view 的 payload 加上 Discord 回填的 loading_state，轉回 discord.py 的元件物件。"""
    payload = view.to_components()
    it = iter(states)
    for comp in _flat(payload):
        if comp["type"] == 12:
            for item in comp["items"]:
                item["media"]["loading_state"] = next(it)
    from discord.components import _component_factory
    return SimpleNamespace(components=[_component_factory(c) for c in payload])


def test_prune_failed_media():
    cards = [_card(media=[("https://a/1.jpg", False), ("https://a/2.mp4", True)], author="A"),
             _card(author="B"),
             _card(media=[("https://c/1.jpg", False)], author="C")]
    msg = _message_from_view(_view(cards), [2, 3, 2])
    assert link_card.prune_failed_media(cards, msg) is True
    assert cards[0].media == [("https://a/1.jpg", False)] and cards[0].media_failed
    assert cards[2].media == [("https://c/1.jpg", False)] and not cards[2].media_failed
    texts = [c["content"] for c in _flat(_view(cards).to_components()) if c["type"] == 10]
    assert any("載入失敗" in t and "https://facebed.com/share/p/1/" in t for t in texts)
    ok = [_card(media=[("https://a/1.jpg", False)])]
    assert link_card.prune_failed_media(ok, _message_from_view(_view(ok), [2])) is False


# ─────────────── 抓資料 ───────────────
class _Content:
    def __init__(self, body: bytes):
        self.body = body

    async def iter_chunked(self, n):
        for i in range(0, len(self.body), 7):                  # 故意切成很多小段
            yield self.body[i:i + 7]


class _Resp:
    def __init__(self, status, body):
        self.status, self.content = status, _Content(body.encode())

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False


class _Session:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, headers=None, allow_redirects=True):
        self.calls.append((url, headers))
        status, body = self.pages.get(url, (404, ""))
        return _Resp(status, body)


@pytest.mark.real_cards
def test_fetch_card_reads_whole_page_and_activity_json():
    session = _Session({
        "https://oginstagram.com/p/X/": (200, IG_PAGE),
        "https://oginstagram.com/p/X": (200, json.dumps(IG_AP)),
    })
    card = asyncio.run(link_card.fetch_card(session, "https://www.instagram.com/p/X/",
                                            "https://oginstagram.com/p/X/", "instagram", "Instagram"))
    assert card.author == "IG 帳號 (@ig)" and len(card.media) == 2
    assert session.calls[1][1]["Accept"] == "application/activity+json"


@pytest.mark.real_cards
def test_fetch_card_twitter_api_then_fallback():
    api = "https://api.fxtwitter.com/someone/status/1234567890/zh-tw"
    session = _Session({api: (200, json.dumps(FXTWITTER_JSON))})
    card = asyncio.run(link_card.fetch_card(session, TWEET, "https://fxtwitter.com/someone/status/1234567890/zh-tw",
                                            "twitter", "X"))
    assert card.text == "哈囉世界"
    assert session.calls[0][1]["User-Agent"] == link_card.API_UA        # 不用 Discordbot（否則沒有翻譯）
    # API 說 404（作者刪文）→ DEAD，不再去抓預覽頁
    gone = _Session({})
    assert asyncio.run(link_card.fetch_card(gone, TWEET, "https://fxtwitter.com/x", "twitter", "X")) is link_card.DEAD
    assert len(gone.calls) == 1


@pytest.mark.real_cards
def test_fetch_cards_is_all_or_nothing(monkeypatch):
    async def fake(session, original, fixed, key, label):
        if "bad" in original:
            return None
        if "gone" in original:
            return link_card.DEAD
        return _card(platform=key, original=original)
    monkeypatch.setattr(link_card, "fetch_card", fake)
    good = ("https://x.com/a/status/1", "https://fxtwitter.com/a/status/1", "twitter", False)
    bad = ("https://x.com/bad/status/2", "https://fxtwitter.com/bad/status/2", "twitter", False)
    gone = ("https://x.com/gone/status/3", "https://fxtwitter.com/gone/status/3", "twitter", False)
    run = lambda fixes: asyncio.run(link_card.fetch_cards(fixes, {}))   # noqa: E731
    assert len(run([good]).cards) == 1 and run([good]).dead == []
    assert run([good, bad]).cards is None
    both = run([good, gone])
    assert len(both.cards) == 1 and both.dead == [gone[0]]
    only_gone = run([gone])
    assert only_gone.cards is None and only_gone.dead == [gone[0]]
    assert run([good] * (link_card.MAX_CARDS + 1)).cards is None


# ─────────────── 接到 fixlink ───────────────
def _fake_cards(monkeypatch, cards, dead=()):
    async def fake(fixes, labels):
        return link_card.CardBatch(cards=cards, dead=list(dead))
    monkeypatch.setattr(link_card, "fetch_cards", fake)


def test_manual_preview_sends_card(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    _fake_cards(monkeypatch, [_card(author="作者", text="內文", media=[("https://a/1.jpg", False)])])
    cog, it = _cog(), _Interaction()
    loaded = _message_from_view(_view([_card(media=[("https://a/1.jpg", False)])]), [2])
    it.original_response = lambda: _resolved(loaded)
    message = SimpleNamespace(id=333, content=f"看 {TWEET}")
    _run(cog, cog.fix_message_menu(it, message))
    assert len(it.views) == 1 and it.edits[0][0] is None                # 卡片不帶 content
    view = it.views[0]
    assert isinstance(view, discord.ui.LayoutView)
    comps = view.to_components()
    assert comps[0]["content"] == "-# ↪ https://discord.com/channels/111/222/333"
    assert it.edits[0][1].everyone is False


async def _resolved(value):
    return value


def test_manual_preview_falls_back_when_card_rejected(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    _fake_cards(monkeypatch, [_card(author="作者")])

    class _Rejecting(_Interaction):
        async def edit_original_response(self, content=None, allowed_mentions=None, view=None):
            if isinstance(view, discord.ui.LayoutView):
                raise discord.HTTPException(SimpleNamespace(status=400, reason="Bad Request"), "invalid")
            await super().edit_original_response(content, allowed_mentions, view)

    cog, it = _cog(), _Rejecting(embeds=[object()])
    _run(cog, cog.manual_fix(it, TWEET))
    assert len(it.edits) == 1 and "fxtwitter.com" in it.edits[0][0]    # 退回原本的做法
    assert it.views[0].children[0].label == "fxjm"


def test_auto_fix_sends_card_and_prunes_failed_media(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    cards = [_card(author="作者", media=[("https://a/1.mp4", True)])]
    _fake_cards(monkeypatch, cards)
    cog = _cog()
    cog._last_channel_handled, cog._channel_cooldown, cog._no_perm_logged = {}, 5.0, {}
    replies, edits = [], []
    channel = SimpleNamespace(id=9, name="聊天")
    sent_view = {}

    async def fetch_message(_mid):
        return _message_from_view(sent_view["v"], [3])                  # Discord 抓不到這支影片

    async def edit(**kwargs):
        edits.append(kwargs)
    channel.fetch_message = fetch_message

    async def reply(content=None, **kwargs):
        replies.append((content, kwargs))
        sent_view["v"] = kwargs["view"]
        return SimpleNamespace(id=10, channel=channel, edit=edit)

    message = SimpleNamespace(author=SimpleNamespace(bot=False, name="t", id=1), content=f"看 {TWEET}",
                              guild=None, channel=channel, reply=reply)
    _run(cog, cog.on_message(message))
    assert len(replies) == 1 and replies[0][0] is None
    assert isinstance(replies[0][1]["view"], discord.ui.LayoutView)
    assert len(edits) == 1                                              # 影片拿掉、改成連結
    texts = [c["content"] for c in _flat(edits[0]["view"].to_components()) if c["type"] == 10]
    assert any("載入失敗" in t for t in texts)


# ─────────────── 統計列與內文長度（使用者 2026-12-16：FxTwitter 那種統計樣式、不要全部顯示） ───────────────
@pytest.mark.parametrize("raw, expected", [
    ("582", "582"), ("9,457", "9,457"), ("10400", "10.4K"), ("384921", "384.9K"),
    ("1234567", "1.2M"), ("33.3萬", "33.3萬"), ("12K", "12K"),
])
def test_compact_number(raw, expected):
    assert link_card.compact_number(raw) == expected


def test_split_stats_keeps_reddit_info():
    stats, rest = link_card.split_stats("u/someone on r/csgo - ⬆️ 739 | 💬 18")
    assert stats == [("⬆️", "739"), ("💬", "18")] and rest == "u/someone on r/csgo"


def test_threads_trailing_stats_are_moved_out_of_text():
    page = """<meta property="og:title" content="@a (@a)"/>
<meta property="og:description" content="⤴️ 正在回覆 @b&#10;&#10;內容&#10;&#10;❤️ 2   💬 0   🔄 0   ✈️ 13"/>"""
    c = link_card.card_from_page("threads", "Threads", "o", "f", page)
    assert c.text == "⤴️ 正在回覆 @b\n\n內容"
    assert c.stats == [("❤️", "2"), ("💬", "0"), ("🔄", "0"), ("✈️", "13")]


def test_text_numbers_without_emoji_are_not_stats():
    page = """<meta property="og:title" content="t"/>
<meta property="og:description" content="我有 2 個 💬 問題"/>"""
    c = link_card.card_from_page("ptt", "PTT", "o", "f", page)
    assert c.stats == [] and c.text == "我有 2 個 💬 問題"


def test_summary_card_skips_avatar_og_image_for_threads():
    page = """<meta property="og:title" content="Andre (@andre.dev.33)"/>
<meta property="og:description" content="純文字貼文內容&#10;&#10;❤️ 103   💬 60   🔄 1   ✈️ 14"/>
<meta name="twitter:card" content="summary" />
<meta property="og:image" content="https://scontent.example/avatar.jpg" />"""
    c = link_card.card_from_page("threads", "Threads", "o", "f", page)
    assert c.media == []
    assert c.avatar is None
    assert c.author == "Andre (@andre.dev.33)"
    assert c.text == "純文字貼文內容"
    assert c.stats == [("❤️", "103"), ("💬", "60"), ("🔄", "1"), ("✈️", "14")]
    flat = list(_flat(_view([c]).to_components()))
    assert not any(comp["type"] in (11, 12) for comp in flat)


def test_summary_card_skips_avatar_og_image_for_bluesky():
    page = """<meta property="og:title" content="Bluesky (@bsky.app)"/>
<meta property="og:description" content="hello"/>
<meta property="twitter:card" content="summary"/>
<meta property="og:image" content="https://cdn.bsky.app/img/avatar/plain/did:plc:x/y"/>"""
    c = link_card.card_from_page("bluesky", "Bluesky", "o", "f", page)
    assert c.media == []
    assert c.avatar is None


def test_summary_large_image_keeps_og_image_for_threads():
    page = """<meta property="og:title" content="Andre (@andre.dev.33)"/>
<meta property="og:description" content="有圖貼文"/>
<meta name="twitter:card" content="summary_large_image" />
<meta property="og:image" content="https://scontent.example/photo.jpg" />"""
    c = link_card.card_from_page("threads", "Threads", "o", "f", page)
    assert c.media == [("https://scontent.example/photo.jpg", False)]


def test_summary_card_still_keeps_video_and_ap_attachments():
    video_page = """<meta property="og:title" content="作者"/>
<meta name="twitter:card" content="summary"/>
<meta property="og:image" content="https://scontent.example/avatar.jpg"/>
<meta property="og:video" content="https://scontent.example/clip.mp4"/>"""
    vc = link_card.card_from_page("threads", "Threads", "o", "f", video_page)
    assert vc.media == [("https://scontent.example/clip.mp4", True)]

    ap_page = """<meta property="og:title" content="作者"/>
<meta name="twitter:card" content="summary"/>
<meta property="og:image" content="https://scontent.example/avatar.jpg"/>"""
    ap_json = {"type": "Note", "attachment": [
        {"type": "Document", "mediaType": "image/jpeg", "url": "https://scontent.example/att.jpg"},
    ]}
    ac = link_card.card_from_page("threads", "Threads", "o", "f", ap_page, ap_json)
    assert ac.media == [("https://scontent.example/att.jpg", False)]


def test_long_text_is_shortened_without_blank_lines():
    assert link_card.shorten_text("a\n\n\nb\nc\nd\ne\nf", 200, 5) == "a\nb\nc\nd\ne…"
    assert link_card.shorten_text("短", 200, 5) == "短"
    assert link_card.shorten_text("字" * 300, 200, 5) == "字" * 199 + "…"
    card = _card(author="A", text="\n\n".join(f"第{i}行" for i in range(20)),
                 stats=[("👍", "1"), ("💬", "2")])
    texts = [c["content"] for c in _flat(_view([card]).to_components()) if c["type"] == 10]
    assert texts[1] == "第0行\n第1行\n第2行\n第3行\n第4行…\n👍 **1**　💬 **2**"


# ─────────────── 預覽服務說「不存在」：不修、保留原本的預覽（2026-12-16 刪文推特被畫成錯誤卡片） ───────────────
def _metas(title, desc="", image=""):
    page = f'<meta property="og:title" content="{title}"/><meta property="og:description" content="{desc}"/>'
    if image:
        page += f'<meta property="og:image" content="{image}"/>'
    return link_card.parse_page(page)[0]


@pytest.mark.parametrize("title, desc, image, expected", [
    ("FxTwitter", "Sorry, that post doesn&#39;t exist :(", "", True),
    ("vxTwitter / fixvx", "Failed to scan your link! private/suspended account, deleted tweet", "", True),
    ("Log in or sign up to view", "See posts, photos and more on Facebook.", "", True),   # facebed 備用卡片
    ("", "", "", True),
    ("", "", "https://a/1.jpg", False),
    ("FxTwitter", "正常的貼文內容", "", False),
    ("某人 (@someone)", "這篇被 deleted 了嗎？", "", False),     # 一般標題不看內文關鍵字
])
def test_is_error_page(title, desc, image, expected):
    assert link_card.is_error_page(_metas(title, desc, image)) is expected


@pytest.mark.real_cards
def test_error_page_and_404_are_dead_but_server_error_is_not():
    err = '<meta property="og:title" content="OGInstagram"/><meta property="og:description" content="Post not found"/>'
    assert asyncio.run(link_card.fetch_card(_Session({"https://og/p/1": (200, err)}), "o", "https://og/p/1",
                                            "instagram", "Instagram")) is link_card.DEAD
    assert asyncio.run(link_card.fetch_card(_Session({}), "o", "https://og/p/1", "instagram", "Instagram")) is link_card.DEAD
    assert asyncio.run(link_card.fetch_card(_Session({"https://og/p/1": (502, "")}), "o", "https://og/p/1",
                                            "instagram", "Instagram")) is None


def _auto_message(content, replies, edits):
    channel = SimpleNamespace(id=9, name="聊天")

    async def reply(content=None, **kwargs):
        replies.append((content, kwargs))

        async def edit_reply(**_kw):
            return None
        return SimpleNamespace(id=10, channel=channel, edit=edit_reply)

    async def edit(**kwargs):
        edits.append(kwargs)

    async def fetch_message(_mid):
        return SimpleNamespace(embeds=[object()], components=[])
    channel.fetch_message = fetch_message
    return SimpleNamespace(author=SimpleNamespace(bot=False, name="t", id=1), content=content,
                           guild=None, channel=channel, reply=reply, edit=edit)


def _auto_cog():
    cog = _cog()
    cog._last_channel_handled, cog._channel_cooldown, cog._no_perm_logged = {}, 5.0, {}
    return cog


def _in_guild(msg):
    """讓測試訊息在伺服器裡、而且機器人有管理訊息權限（會隱藏原訊息預覽的情況）。"""
    perms = SimpleNamespace(manage_messages=True, send_messages=True, send_messages_in_threads=True,
                            read_message_history=True, embed_links=True)
    msg.guild = SimpleNamespace(name="測試伺服器", id=5, me=object())
    msg.channel.permissions_for = lambda _me: perms
    return msg


def test_dead_note_wording():
    assert fixlink.dead_note(1, False) == "-# ⚠️ 抓不到這篇的預覽：可能已刪除、設為私人，或只有登入才看得到"
    assert fixlink.dead_note(2, False).startswith("-# ⚠️ 抓不到這 2 篇的預覽：")
    assert fixlink.dead_note(1, True).startswith("-# ⚠️ 另外 1 篇抓不到預覽：")


def test_auto_fix_dead_post_gets_one_line_note(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    _fake_cards(monkeypatch, None, dead=[TWEET])
    replies, edits = [], []
    cog = _auto_cog()
    _run(cog, cog.on_message(_in_guild(_auto_message(f"看 {TWEET}", replies, edits))))
    assert [r[0] for r in replies] == [fixlink.dead_note(1, False)]
    assert replies[0][1].get("view") is None and replies[0][1]["mention_author"] is False
    assert edits == []                            # 原訊息的預覽沒有被藏起來


def test_auto_fix_control_suppresses_when_nothing_dead(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    _fake_cards(monkeypatch, None)
    replies, edits = [], []
    cog = _auto_cog()
    _run(cog, cog.on_message(_in_guild(_auto_message(f"看 {TWEET}", replies, edits))))
    assert edits[0] == {"suppress": True}         # 對照組：同樣的設定下，正常連結會隱藏原預覽
    assert "抓不到" not in replies[0][0]


def test_auto_fix_mixed_text_reply_has_note_and_keeps_preview(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    alive = "https://x.com/other/status/42"
    _fake_cards(monkeypatch, None, dead=[TWEET])  # 另一個連結抓不到卡片 → 原本的貼法
    replies, edits = [], []
    cog = _auto_cog()
    _run(cog, cog.on_message(_in_guild(_auto_message(f"{TWEET} 和 {alive}", replies, edits))))
    assert len(replies) == 1
    content = replies[0][0]
    assert "fxtwitter.com/other/status/42" in content and "1234567890" not in content
    assert content.endswith("\n" + fixlink.dead_note(1, True))
    assert edits == []


def test_auto_fix_mixed_card_has_note(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    alive = "https://x.com/other/status/42"
    _fake_cards(monkeypatch, [_card(author="作者", text="內文")], dead=[TWEET])
    replies, edits = [], []
    cog = _auto_cog()
    _run(cog, cog.on_message(_in_guild(_auto_message(f"{TWEET} 和 {alive}", replies, edits))))
    view = replies[0][1]["view"]
    assert isinstance(view, discord.ui.LayoutView) and replies[0][0] is None
    assert view.children[-1].content == fixlink.dead_note(1, True)
    assert edits == []


def test_card_view_note_is_last():
    assert _view([_card()]).children[-1].__class__ is discord.ui.Container
    async def build():
        return link_card.build_card_view([_card()], "", None, "-# 備註")
    view = asyncio.run(build())
    assert isinstance(view.children[-1], discord.ui.TextDisplay) and view.children[-1].content == "-# 備註"


def test_manual_mixed_card_has_note(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    _fake_cards(monkeypatch, [_card(author="作者")], dead=[TWEET])
    cog, it = _cog(), _Interaction()
    loaded = _message_from_view(_view([_card()]), [])
    it.original_response = lambda: _resolved(loaded)
    _run(cog, cog.manual_fix(it, f"{TWEET} https://x.com/other/status/42"))
    assert it.views[0].children[-1].content == fixlink.dead_note(1, True)


def test_manual_preview_posts_original_link_when_dead(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    _fake_cards(monkeypatch, None, dead=[TWEET])
    cog, it = _cog(), _Interaction(embeds=[object()])
    _run(cog, cog.manual_fix(it, TWEET))
    assert len(it.edits) == 1
    content = it.edits[0][0]
    assert content.startswith(fixlink.MANUAL_DEAD_NOTE) and f"\n{TWEET}" in content
    assert f"<{TWEET}>" not in content            # 不包 <>，讓 Discord 展開原站預覽


def test_each_card_gets_its_own_custom_id():
    """同一則訊息的 custom_id 重複會被 Discord 整則退回（2026-12-17 正式環境發生過兩次）。"""
    def ids(count):
        async def build():
            return link_card.build_card_view([_card() for _ in range(count)]).to_components()
        found = []

        def walk(node):
            if isinstance(node, dict):
                if node.get("custom_id"):
                    found.append(node["custom_id"])
                for value in node.values():
                    walk(value)
            elif isinstance(node, list):
                for value in node:
                    walk(value)
        walk(asyncio.run(build()))
        return found

    assert ids(1) == [link_card.TAG_CUSTOM_ID]
    many = ids(4)
    assert len(many) == 4 and len(set(many)) == 4
