# -*- coding: utf-8 -*-
"""2026-12-16 的優化：抖音同時下載上限、修復連結缺權限時安靜略過。"""
import asyncio
import logging
from types import SimpleNamespace

from cogs import douyin, fixlink


# ── 抖音：全域同時下載上限 ─────────────────────────────────────
def test_douyin_downloads_are_capped():
    async def scenario():
        client = douyin.DouyinClient()
        running = {"now": 0, "max": 0}

        async def fake_download(uri, referer, limit):
            running["now"] += 1
            running["max"] = max(running["max"], running["now"])
            await asyncio.sleep(0.05)
            running["now"] -= 1
            return None

        client._download_video = fake_download
        total = douyin.DOWNLOAD_CONCURRENCY + douyin.DOWNLOAD_QUEUE_LIMIT
        tasks = [asyncio.create_task(client.download_video(str(i), "", 1)) for i in range(total)]
        await asyncio.sleep(0)                      # 讓全部任務進到號誌前
        busy_when_full = client.download_busy()
        await asyncio.gather(*tasks)
        return running["max"], busy_when_full, client.download_busy(), client._dl_pending

    peak, busy_full, busy_after, pending_after = asyncio.run(scenario())
    assert peak == douyin.DOWNLOAD_CONCURRENCY
    assert busy_full is True              # 排隊滿了，下一支只送封面
    assert busy_after is False
    assert pending_after == 0


def test_douyin_pending_count_recovers_after_error():
    async def scenario():
        client = douyin.DouyinClient()

        async def boom(uri, referer, limit):
            raise RuntimeError("network")

        client._download_video = boom
        try:
            await client.download_video("1", "", 1)
        except RuntimeError:
            pass
        return client._dl_pending

    assert asyncio.run(scenario()) == 0


# ── 修復連結：缺權限就不動 ────────────────────────────────────
def _perms(**overrides):
    base = dict(send_messages=True, send_messages_in_threads=True,
                read_message_history=True, embed_links=True)
    base.update(overrides)
    return SimpleNamespace(**base)


def _channel(perms, cid=1, name="聊天"):
    return SimpleNamespace(id=cid, name=name, permissions_for=lambda _me: perms)


def test_missing_reply_perms():
    me = object()
    assert fixlink.missing_reply_perms(_channel(_perms()), me) == []
    assert fixlink.missing_reply_perms(_channel(_perms(embed_links=False)), me) == ["嵌入連結"]
    missing = fixlink.missing_reply_perms(
        _channel(_perms(send_messages=False, read_message_history=False)), me)
    assert missing == ["傳送訊息", "讀取訊息歷史"]


def test_no_permission_channel_is_skipped_and_logged_once():
    cog = fixlink.FixLinkCog.__new__(fixlink.FixLinkCog)
    cog._no_perm_logged = {}
    guild = SimpleNamespace(me=object(), name="測試伺服器")
    msg = SimpleNamespace(guild=guild, channel=_channel(_perms(send_messages=False)))

    seen = []

    class _Capture(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())

    handler = _Capture()
    fixlink.log.addHandler(handler)
    try:
        results = [cog._can_fix_here(msg) for _ in range(5)]
    finally:
        fixlink.log.removeHandler(handler)

    assert results == [False] * 5
    assert len([m for m in seen if "缺少權限" in m]) == 1


def test_channel_with_permissions_is_allowed():
    cog = fixlink.FixLinkCog.__new__(fixlink.FixLinkCog)
    cog._no_perm_logged = {}
    guild = SimpleNamespace(me=object(), name="測試伺服器")
    assert cog._can_fix_here(SimpleNamespace(guild=guild, channel=_channel(_perms()))) is True
    assert cog._can_fix_here(SimpleNamespace(guild=None, channel=None)) is True   # 私訊
