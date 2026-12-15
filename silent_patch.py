# -*- coding: utf-8 -*-
"""全域「靜音發言」（silent_patch.py）

讓這台 bot 送出的**所有新訊息**預設帶 silent=True（Discord 的 @silent，
SUPPRESS_NOTIFICATIONS 旗標）：訊息照常顯示，但不會推播通知、不會讓手機響。

做法是在啟動時包裝 discord.py 的三個發送入口，而不是逐一修改 195 個呼叫點：
  * abc.Messageable.send            —— channel.send / message.reply / ctx.send / DM
  * InteractionResponse.send_message —— 斜線指令的第一則回覆
  * Webhook.send                     —— interaction.followup.send 與 webhook 訊息
呼叫端若明確傳 silent=False，仍以呼叫端為準（只是改預設值）。

注意：silent 只作用在「新訊息」。編輯既有訊息（edit / edit_message）本來就不會推播，
不需要也不能設定 silent。
"""
import functools

import discord
from discord import abc as discord_abc
from discord.interactions import InteractionResponse
from discord.webhook.async_ import Webhook

_PATCHED_ATTR = "__silent_default_patched__"


def _wrap(cls, name: str) -> bool:
    original = getattr(cls, name)
    if getattr(original, _PATCHED_ATTR, False):
        return False  # 已包裝過（例如模組被重新匯入），不要包兩層

    @functools.wraps(original)
    async def wrapper(*args, **kwargs):
        kwargs.setdefault("silent", True)
        return await original(*args, **kwargs)

    setattr(wrapper, _PATCHED_ATTR, True)
    setattr(cls, name, wrapper)
    return True


def apply() -> list:
    """套用全域靜音預設值，回傳這次實際包裝的方法清單。"""
    targets = [
        (discord_abc.Messageable, "send"),
        (InteractionResponse, "send_message"),
        (Webhook, "send"),
    ]
    return [f"{cls.__name__}.{name}" for cls, name in targets if _wrap(cls, name)]
