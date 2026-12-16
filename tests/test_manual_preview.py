# -*- coding: utf-8 -*-
"""手動社群預覽：`/fixlink` 與訊息右鍵「修復連結預覽」。

2026-12-16 使用者需求：在沒邀請 JM 的伺服器也能直接貼出社群連結預覽，
不用再把連結複製回有裝 JM 的伺服器。這兩個入口只能用 interaction 回覆。
"""
import asyncio
from types import SimpleNamespace

import discord
from discord.ext import commands

from cogs import fixlink

TWEET = "https://x.com/someone/status/1234567890"


class _Response:
    def __init__(self):
        self.sent = []
        self.deferred = False

    def is_done(self):
        return self.deferred or bool(self.sent)

    async def send_message(self, text, ephemeral=False):
        self.sent.append((text, ephemeral))

    async def defer(self, **kwargs):
        self.deferred = True


class _Interaction:
    """guild_name 空字串＝機器人不在的伺服器（discord.py 建的 unavailable guild）。"""

    def __init__(self, guild_id=111, guild_name="", embeds=(), user_id=1):
        self.guild_id = guild_id
        self.guild = SimpleNamespace(name=guild_name) if guild_id else None
        self.channel_id = 222
        self.user = SimpleNamespace(id=user_id, name="tester")
        self.response = _Response()
        self.edits = []
        self.views = []
        self._embeds = list(embeds)
        # 只要碰到這兩個就代表走了「機器人身分」的路線，在機器人不在的伺服器會 403
        self.channel = SimpleNamespace(send=self._forbidden)

    async def _forbidden(self, *a, **k):
        raise AssertionError("手動預覽不能用 channel.send")

    async def edit_original_response(self, content=None, allowed_mentions=None, view=None):
        self.edits.append((content, allowed_mentions))
        self.views.append(view)

    async def original_response(self):
        return SimpleNamespace(embeds=self._embeds)


def _cog():
    cog = fixlink.FixLinkCog.__new__(fixlink.FixLinkCog)
    cog.settings = {}
    cog._manual_last = {}
    cog._verify_tasks = set()
    return cog


def _run(cog, coro):
    async def go():
        await coro
        if cog._verify_tasks:
            await asyncio.gather(*list(cog._verify_tasks))
    asyncio.run(go())


def test_no_link_replies_only_to_the_user():
    cog, it = _cog(), _Interaction()
    _run(cog, cog.manual_fix(it, "今天天氣很好 https://example.com/abc"))
    assert it.response.deferred is False and it.edits == []
    assert len(it.response.sent) == 1
    text, ephemeral = it.response.sent[0]
    assert ephemeral is True and "找不到可以修復的連結" in text and "Threads" in text


def test_outside_guild_posts_preview_through_interaction(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    cog, it = _cog(), _Interaction(embeds=[object()])     # 預覽有生出來
    _run(cog, cog.manual_fix(it, f"看這個 {TWEET}，超好笑"))
    assert it.response.deferred is True                   # 公開回覆（不是 ephemeral）
    assert len(it.edits) == 1                              # 有預覽 → 不再改
    content, mentions = it.edits[0]
    assert "https://fxtwitter.com/someone/status/1234567890/zh-tw" in content
    assert f"(<{TWEET}>)" in content                       # 原始連結包 <> 不另外展開
    assert mentions is not None and mentions.everyone is False and mentions.users is False


def test_missing_embed_falls_back_to_original_link(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    cog, it = _cog(), _Interaction(embeds=[])             # 修復服務沒回應
    _run(cog, cog.manual_fix(it, TWEET))
    assert len(it.edits) == 2
    fallback = it.edits[1][0]
    assert fallback.startswith(fixlink.MANUAL_FAIL_NOTE) and TWEET in fallback
    assert "fxtwitter" not in fallback


def test_context_menu_links_back_to_source_message(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    cog, it = _cog(), _Interaction(embeds=[object()])
    message = SimpleNamespace(id=333, content=f"大家看 {TWEET}")
    _run(cog, cog.fix_message_menu(it, message))
    content = it.edits[0][0]
    assert content.startswith("-# ↪ https://discord.com/channels/111/222/333\n")
    assert "fxtwitter.com" in content


def test_dm_source_link_uses_me():
    it = _Interaction(guild_id=None)
    assert fixlink._jump_url(it, SimpleNamespace(id=5)) == "https://discord.com/channels/@me/222/5"


def test_same_user_is_throttled(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    cog = _cog()
    first, second = _Interaction(embeds=[object()]), _Interaction(embeds=[object()])
    _run(cog, cog.manual_fix(first, TWEET))
    _run(cog, cog.manual_fix(second, TWEET))
    assert first.edits and not second.edits
    assert second.response.sent and "請等" in second.response.sent[0][0] and second.response.sent[0][1] is True


def test_reply_format_unchanged_for_auto_fix():
    fixes = [(TWEET, "https://fxtwitter.com/someone/status/1234567890", "twitter", False)]
    assert fixlink.build_fix_reply(fixes) == (
        f"[X](<{TWEET}>) • [Fxtwitter](https://fxtwitter.com/someone/status/1234567890)"
    )


def test_commands_registered_and_usable_outside_guild():
    async def load():
        bot = commands.Bot(command_prefix="!", intents=discord.Intents.default(), help_command=None)
        try:
            await bot.load_extension("cogs.fixlink")
            slash = bot.tree.get_command("fixlink")
            menu = bot.tree.get_command(fixlink.FIX_MENU_NAME, type=discord.AppCommandType.message)
            result = (slash is not None, menu is not None,
                      getattr(slash, "guild_only", False), getattr(menu, "guild_only", False))
            await bot.reload_extension("cogs.fixlink")       # 重新載入不能因右鍵選單重複註冊而失敗
            again = bot.tree.get_command(fixlink.FIX_MENU_NAME, type=discord.AppCommandType.message)
        finally:
            await bot.close()
        return result, again is not None

    (has_slash, has_menu, slash_guild_only, menu_guild_only), reloaded = asyncio.run(load())
    assert has_slash and has_menu and reloaded
    assert not slash_guild_only and not menu_guild_only
