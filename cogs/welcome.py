# -*- coding: utf-8 -*-
"""
新伺服器歡迎訊息
================
機器人被邀進新伺服器時，自動發一張「怎麼用」的介紹卡。
- 優先發在系統頻道；沒有權限就找名稱像「一般／聊天／general」的頻道；都不行就放棄（不打擾）。
- 每個伺服器只會發一次（記在 fun_data/welcomed_guilds.json），被踢掉再邀回來不會重複洗版。
- 任何錯誤都只記 log，不會影響機器人其他功能。
"""
import json
import os

import discord
from discord.ext import commands

from logger_config import log

from config import current_dir

# 與經濟、股市等資料放在同一個 fun_data/ 資料夾。
STATE_FILE = os.path.join(current_dir, "fun_data", "welcomed_guilds.json")
FXWEB_URL = "https://easonlai96.github.io/fxweb/"


def _load() -> set:
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return set(int(x) for x in json.load(f))
    except FileNotFoundError:
        return set()
    except Exception as e:
        log.warning(f"[歡迎訊息] 讀取紀錄失敗，視為空白：{e}")
        return set()


def _save(ids: set) -> None:
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sorted(ids), f)
    os.replace(tmp, STATE_FILE)


def build_embed(bot: commands.Bot) -> discord.Embed:
    e = discord.Embed(
        title="👋 嗨！感謝邀請我進來",
        description="我是多功能小幫手，下面是最常用的功能。輸入 **`/help`** 可以看完整指令選單。",
        color=0x5865F2,
    )
    e.add_field(name="🔗 連結預覽修復",
                value="貼 X、Threads、IG、TikTok、B 站、Pixiv、Reddit、Bluesky、PTT 連結，我會自動換成看得到預覽的版本。\n管理員可用 `/settings` 逐平台開關。",
                inline=False)
    e.add_field(name="💰 簽到與經濟",
                value="`/daily` 每日簽到・`/hourly` 每小時領 MP・`/power_plant` 捐 MP 開全服 Buff・`/leaderboard` 排行榜",
                inline=False)
    e.add_field(name="📈 次元股市",
                value="`/stock_quote` 看盤・`/stock_buy` `/stock_sell` 買賣・`/stock_portfolio` 持股・`/stock_rank` 股神榜",
                inline=False)
    e.add_field(name="🎰 小遊戲",
                value="`/blackjack` 21 點・`/dice` 骰子・`/wheel` 命運輪盤",
                inline=False)
    e.add_field(name="🪪 個人檔案",
                value="`/profile` 個人檔案卡・`/set_background` 換背景・`/set_profession` 設職業",
                inline=False)
    e.add_field(name="💬 意見回饋",
                value="有問題或建議，用 `/feedback` 直接告訴開發者。",
                inline=False)
    if bot.user and bot.user.avatar:
        e.set_thumbnail(url=bot.user.avatar.url)
    e.set_footer(text="這則訊息只會出現一次")
    return e


class WelcomeView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(label="想練真的槓桿交易？試玩交易練習場",
                                        emoji="📈", url=FXWEB_URL))


def _pick_channel(guild: discord.Guild):
    me = guild.me
    def ok(ch):
        p = ch.permissions_for(me)
        return p.send_messages and p.embed_links and p.view_channel
    if guild.system_channel and ok(guild.system_channel):
        return guild.system_channel
    def score(ch):
        n = ch.name.lower()
        if any(k in n for k in ("一般", "聊天", "大廳", "general", "chat", "lobby")):
            return 0
        if any(k in n for k in ("公告", "announcement", "rule", "規則", "log")):
            return 9  # 公告／規則頻道通常不適合
        return 1
    chans = sorted((c for c in guild.text_channels if ok(c)), key=lambda c: (score(c), c.position))
    return chans[0] if chans and score(chans[0]) < 9 else None


class WelcomeCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.welcomed = _load()

    @commands.Cog.listener()
    async def on_guild_join(self, guild: discord.Guild):
        try:
            if guild.id in self.welcomed:
                log.info(f"🏠 [歡迎訊息] 重新加入 {guild.name}（{guild.id}），之前已歡迎過，略過")
                return
            ch = _pick_channel(guild)
            if ch is None:
                log.info(f"🏠 [歡迎訊息] 加入 {guild.name}（{guild.id}），找不到可發言頻道，略過")
            else:
                await ch.send(embed=build_embed(self.bot), view=WelcomeView())
                log.info(f"🏠 [歡迎訊息] 加入 {guild.name}（{guild.id}），已發送到 #{ch.name}")
            # 發不出去也記下來，避免之後權限變動時突然冒出一則舊歡迎
            self.welcomed.add(guild.id)
            _save(self.welcomed)
        except Exception as e:
            log.warning(f"🏠 [歡迎訊息] 處理 {getattr(guild, 'id', '?')} 失敗：{e}")


async def setup(bot: commands.Bot):
    cog = WelcomeCog(bot)
    # 第一次啟用時，把「現在已經在的伺服器」都標記為已歡迎，避免日後重連誤發
    if not cog.welcomed and bot.guilds:
        cog.welcomed = {g.id for g in bot.guilds}
        try:
            _save(cog.welcomed)
        except Exception as e:
            log.warning(f"[歡迎訊息] 初始化紀錄失敗：{e}")
    await bot.add_cog(cog)
