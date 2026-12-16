# -*- coding: utf-8 -*-
"""修復訊息底下的「fxjm」標籤（2026-12-16 使用者要求）。

標籤是一顆灰色、停用的按鈕（Discord 只有元件會排在預覽下面）。自動修復與手動預覽都要有；
而且送出前已經 stop()，discord.py 不會把它存進 ViewStore（不會每則訊息在記憶體留一份）。
"""
import asyncio
from types import SimpleNamespace

import discord

from cogs import fixlink
from tests.test_manual_preview import TWEET, _cog, _Interaction, _run


def _tag_payload(view):
    rows = view.to_components()
    assert len(rows) == 1 and len(rows[0]["components"]) == 1
    return rows[0]["components"][0]


def test_tag_view_is_a_disabled_grey_label_and_not_stored():
    async def go():
        view = fixlink.fix_tag_view()
        button = _tag_payload(view)
        assert button["label"] == "fxjm"
        assert button["disabled"] is True
        assert button["style"] == discord.ButtonStyle.secondary.value
        # 與 discord.py 送訊息時判斷「要不要存進 ViewStore」的條件相同
        assert not (view and not view.is_finished() and view.is_dispatchable())
    asyncio.run(go())


def test_manual_preview_carries_tag_and_fallback_keeps_it(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    cog, it = _cog(), _Interaction(embeds=[])             # 沒預覽 → 會再改一次成原始連結
    _run(cog, cog.manual_fix(it, TWEET))
    assert len(it.views) == 2
    assert _tag_payload(it.views[0])["label"] == "fxjm"
    assert it.views[1] is None                            # 不傳 view＝Discord 保留原本的標籤


def test_auto_fix_reply_carries_tag(monkeypatch):
    monkeypatch.setattr(fixlink, "EMBED_CHECK_DELAY", 0)
    cog = _cog()
    cog._last_channel_handled = {}
    cog._channel_cooldown = 5.0
    cog._no_perm_logged = {}

    replies = []
    channel = SimpleNamespace(id=9, name="聊天")

    async def fetch_message(_mid):
        return SimpleNamespace(embeds=[object()])         # 預覽有生出來 → 不撤回
    channel.fetch_message = fetch_message

    async def reply(content, **kwargs):
        replies.append((content, kwargs))
        return SimpleNamespace(id=10, channel=channel)

    message = SimpleNamespace(
        author=SimpleNamespace(bot=False, name="tester", id=1),
        content=f"看 {TWEET}", guild=None, channel=channel, reply=reply,
    )
    _run(cog, cog.on_message(message))
    assert len(replies) == 1
    content, kwargs = replies[0]
    assert "fxtwitter.com" in content
    assert _tag_payload(kwargs["view"])["label"] == "fxjm"
