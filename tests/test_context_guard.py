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


def _guard_after(path, func):
    """回傳某個指令開頭那行 guard_context 呼叫，以及緊接在後的 300 字。"""
    src = (ROOT / path).read_text(encoding="utf-8")
    i = src.index(func)
    j = src.index("guard_context(interaction", i)
    assert j - i < 400, f"{path} {func}：守衛不在函式開頭"
    return src[j:src.index(")", j) + 1], src[j:j + 360]


PREVIEWS = [("cogs/comic.py", "async def view_comic("), ("cogs/comic.py", "async def batch_view_comic("),
            ("cogs/nhentai.py", "async def nhv("), ("cogs/nhentai.py", "async def nh_batch("),
            ("cogs/nhentai_search.py", "async def random_button("),
            ("cogs/nhentai_search.py", "async def nh_search("), ("cogs/nhentai_search.py", "async def nh_random(")]


def test_adult_previews_open_outside_guild_but_always_check_nsfw():
    for path, func in PREVIEWS:
        call, following = _guard_after(path, func)
        assert "allow_outside_guild=True" in call, (path, func)
        # 放行之後一定要馬上檢查 NSFW 頻道，否則成人預覽會跑到一般頻道
        assert "is_nsfw_allowed" in following or "is_nsfw_channel" in following, (path, func)


def test_downloads_and_favorites_stay_blocked_outside_guild():
    for path, func in [("cogs/comic.py", "async def download_comic("), ("cogs/nhentai.py", "async def nh_download("),
                       ("cogs/favorites.py", "async def _nsfw_guard(")]:
        call, _ = _guard_after(path, func)
        assert "allow_outside_guild" not in call, (path, func)


def test_payload_channel_without_nsfw_flag_is_not_adult():
    """機器人不在的伺服器：頻道是 discord.py 用 interaction 附的資料建的。"""
    import discord
    guild = SimpleNamespace(id=1, me=None, get_channel=lambda i: None,
                            _resolve_channel=lambda i: None, get_thread=lambda i: None)
    base = {"id": "5", "type": 0, "name": "聊天", "position": 0}
    assert utils.is_nsfw_allowed(discord.TextChannel(state=None, guild=guild, data=base)) is False
    assert utils.is_nsfw_allowed(discord.TextChannel(state=None, guild=guild, data={**base, "nsfw": True})) is True
    thread = discord.Thread(guild=guild, state=SimpleNamespace(), data={
        "id": "7", "type": 11, "name": "討論串", "parent_id": "5", "owner_id": "1",
        "message_count": 0, "member_count": 0, "rate_limit_per_user": 0,
        "thread_metadata": {"archived": False, "auto_archive_duration": 60,
                            "archive_timestamp": "2026-01-01T00:00:00+00:00", "locked": False}})
    assert utils.is_nsfw_allowed(thread) is False      # 找不到上層頻道 → 保守拒絕


def test_random_button_edits_through_interaction_token():
    src = (ROOT / "cogs/nhentai_search.py").read_text(encoding="utf-8")
    body = src[src.index("async def random_button("):src.index("async def random_button(") + 1500]
    assert "edit_original_response" in body
    assert "interaction.message.edit(" not in body
