# -*- coding: utf-8 -*-
"""使用情境守衛：機器人不在的伺服器（使用者安裝）裡，NSFW 以外的指令照常執行。

2026-12-16 使用者決定「NSFW 以外的都放」：股市這類只用 interaction 回覆的指令放行，
成人指令（/jm、/jmv、/nh、/nhv、搜尋、隨機、收藏）維持擋下。
"""
import asyncio
import re
from pathlib import Path
from types import SimpleNamespace

import utils

ROOT = Path(__file__).resolve().parent.parent


class _Response:
    def __init__(self):
        self.sent = []

    def is_done(self):
        return False

    async def send_message(self, text, ephemeral=False):
        self.sent.append((text, ephemeral))


def _interaction(guild_id=123, guild_name="", can_send=True):
    perms = SimpleNamespace(view_channel=can_send, send_messages=can_send)
    guild = SimpleNamespace(name=guild_name) if guild_id else None
    return SimpleNamespace(guild_id=guild_id, guild=guild, app_permissions=perms,
                           response=_Response(), followup=None, extras={}, user=None, channel=None)


def _run(coro):
    return asyncio.run(coro)


def test_outside_guild_blocked_by_default():
    it = _interaction(guild_name="")                 # 機器人不在：guild 名稱是空的
    assert _run(utils.guard_context(it)) is True
    assert it.response.sent and it.response.sent[0][1] is True     # 只有本人看得到


def test_outside_guild_allowed_for_general_commands():
    it = _interaction(guild_name="")
    assert _run(utils.guard_context(it, allow_outside_guild=True)) is False
    assert it.response.sent == []                    # 沒有送出任何擋下訊息


def test_no_permission_still_blocked_even_when_allowed_outside():
    it = _interaction(guild_name="有機器人的伺服器", can_send=False)
    assert _run(utils.guard_context(it, allow_outside_guild=True)) is True


def test_dm_and_normal_guild_pass():
    assert _run(utils.guard_context(_interaction(guild_id=None))) is False
    assert _run(utils.guard_context(_interaction(guild_name="正常伺服器"))) is False


def _guard_calls(path):
    return re.findall(r"guard_context\(interaction(.*?)\)", (ROOT / path).read_text(encoding="utf-8"))


def test_stock_commands_open_outside_guild():
    calls = _guard_calls("cogs/stock.py")
    assert calls and all("allow_outside_guild=True" in c for c in calls)


def test_nsfw_commands_stay_blocked_outside_guild():
    for path in ["cogs/comic.py", "cogs/nhentai.py", "cogs/nhentai_search.py", "cogs/favorites.py"]:
        calls = _guard_calls(path)
        assert calls, path
        assert not any("allow_outside_guild" in c for c in calls), path
