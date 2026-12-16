# -*- coding: utf-8 -*-
"""
📈 次元股市（虛構股票，24 小時全年無休，MP 結算）

· 10 家二次元虛構公司，每 TICK_SECONDS（5 分鐘）價格隨機跳動一次。
· 價格模型刻意設計成「公平賭局」（martingale）：每一步的期望漲跌幅剛好是 0，
  所以沒有任何看線、抄底、追高的策略能「穩賺」，扣掉手續費與稅之後長期期望值為負，
  不會變成印 MP 的機器；但短期波動很大，選對時機還是能大賺。
    一般跳動：價格 × exp(σ·z − σ²/2)        （z ~ N(0,1)，期望值 = 1）
    新聞事件：機率 EVENT_PROB，各一半機率 ×(1+m) 或 ×(1−m)（期望值 = 1）
    股票分割：價格 > 面額 × 25 → 1 拆 10，持股 ×10，總市值不變
    破產下市：價格 < 面額 ÷ 25 → 持股歸零，公司以面額重新上市
· 價格是「惰性更新」：有人查詢或交易時才補算經過的 tick（bot 停機期間最多補 3 天），
  所以不需要背景排程，重啟也不會遺失行情。
· 交易成本：手續費 0.1425%（最低 1 MP）；賣出另收交易稅 0.3%。費用注入全服發電廠。
· 帳本與行情都在 fun_data/stock.json，扣款／入帳走 profile_store 的原子 API。
"""
import math
import time
import random
import asyncio
import datetime

import discord
from discord import app_commands
from discord.ext import commands

from . import profile_store
from .fun_store import JsonStore, StoreUnavailable, reply_store_error, TW
from logger_config import log
from utils import guard_context

STORE = JsonStore("stock.json")

FXWEB_URL = "https://easonlai96.github.io/fxweb/"


def fxweb_view() -> discord.ui.View:
    """看盤訊息下方的導流按鈕：連到槓桿交易練習場網頁遊戲。"""
    v = discord.ui.View(timeout=None)
    v.add_item(discord.ui.Button(label="想練真的槓桿交易？試玩交易練習場", emoji="📈", url=FXWEB_URL))
    return v

TICK_SECONDS = 300
TICKS_PER_DAY = 86400 // TICK_SECONDS
HISTORY_KEEP = TICKS_PER_DAY            # 保留 24 小時走勢
MAX_CATCHUP = TICKS_PER_DAY * 3
EVENT_PROB = 0.0015                     # 每檔每 tick → 平均每檔每天約 0.43 則新聞
EVENT_RANGE = (0.06, 0.18)
SPLIT_AT = 25.0
DELIST_AT = 1 / 25.0
SPLIT_RATIO = 10
NEWS_KEEP = 30

FEE_RATE = 0.001425
TAX_RATE = 0.003
MAX_POSITIONS = 10
MAX_SHARES_PER_ORDER = 1_000_000_000

# code, 名稱, 產業, 面額(初始價), 每 tick 波動 σ（日波動約 σ×17）
COMPANIES = [
    ("MOE", "萌萌重工", "重工業", 120.0, 0.0018),
    ("NEKO", "喵喵物流", "物流", 80.0, 0.0022),
    ("RAME", "拉麵大王食品", "食品", 35.0, 0.0016),
    ("MAGI", "魔法少女保險", "金融", 60.0, 0.0020),
    ("OTKU", "宅宅電商", "電商", 210.0, 0.0028),
    ("IDOL", "偶像大師娛樂", "娛樂", 260.0, 0.0032),
    ("MECH", "機動戰艦造船", "軍工", 880.0, 0.0026),
    ("DRGN", "龍族能源", "能源", 520.0, 0.0034),
    ("ISEK", "異世界轉生旅行社", "觀光", 45.0, 0.0042),
    ("GACH", "歐皇抽卡遊戲", "遊戲", 150.0, 0.0048),
]
CO = {c[0]: {"code": c[0], "name": c[1], "sector": c[2], "base": c[3], "sigma": c[4]} for c in COMPANIES}

GOOD_NEWS = [
    "{name} 官宣新作動畫第二季！", "{name} 與人氣 VTuber 聯名，商品秒殺", "{name} 季度財報大幅優於預期",
    "{name} 拿下異世界王國政府大單", "{name} 社長直播抽卡一發入魂 SSR", "{name} 新產品在 Comiket 排隊三公里",
    "{name} 獲得勇者小隊獨家贊助", "{name} 宣布員工全員加薪，士氣大振",
]
BAD_NEWS = [
    "{name} 被爆加班過度導致作畫崩壞", "{name} 新產品宣布延期三個月", "{name} 社長在社群上失言炎上",
    "{name} 伺服器大當機，玩家暴怒", "{name} 遭到魔王軍駭客攻擊", "{name} 核心工程師被異世界召喚離職",
    "{name} 主力商品被發現是盜版", "{name} 倉庫被哥吉拉踩扁",
]

_SPARK = "▁▂▃▄▅▆▇█"


# ==================== 行情模型（純函式，方便測試） ====================

def tw_day_of(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, TW).strftime("%Y-%m-%d")


def _new_stock(code: str, ts: float) -> dict:
    p = CO[code]["base"]
    return {"price": p, "open": p, "open_day": tw_day_of(ts), "hist": [p], "gen": 1}


def init_market(now: float) -> dict:
    tick = int(now // TICK_SECONDS)
    return {"tick": tick, "stocks": {c: _new_stock(c, now) for c in CO}, "news": []}


def advance(data: dict, now: float, rng: random.Random = random) -> bool:
    """把行情補算到 now；回傳是否有變動。data = 整份 store（含 market 與 accounts）。"""
    m = data.get("market")
    if not m:
        data["market"] = init_market(now)
        return True
    for code in CO:                                    # 之後新增公司時自動上市
        if code not in m["stocks"]:
            m["stocks"][code] = _new_stock(code, now)
    target = int(now // TICK_SECONDS)
    n = target - m["tick"]
    if n <= 0:
        return False
    start = target - min(n, MAX_CATCHUP)
    accounts = data.setdefault("accounts", {})
    for tick_no in range(start + 1, target + 1):
        ts = tick_no * TICK_SECONDS
        day = tw_day_of(ts)
        for code, info in CO.items():
            s = m["stocks"][code]
            if s["open_day"] != day:
                s["open"], s["open_day"] = s["price"], day
            sig = info["sigma"]
            price = s["price"] * math.exp(rng.gauss(0.0, sig) - sig * sig / 2)
            if rng.random() < EVENT_PROB:
                mag = rng.uniform(*EVENT_RANGE)
                up = rng.random() < 0.5
                price *= (1 + mag) if up else (1 - mag)
                tmpl = rng.choice(GOOD_NEWS if up else BAD_NEWS)
                m["news"].append({"ts": ts, "code": code, "pct": round(mag * 100 if up else -mag * 100, 1),
                                  "text": tmpl.format(name=info["name"])})
            base = info["base"]
            if price >= base * SPLIT_AT:
                _split(m, accounts, code, ts)
                price /= SPLIT_RATIO
            elif price <= base * DELIST_AT:
                _delist(m, accounts, code, ts)
                price = base
            s["price"] = round(price, 4)
            s["hist"].append(s["price"])
            if len(s["hist"]) > HISTORY_KEEP:
                del s["hist"][:-HISTORY_KEEP]
    m["tick"] = target
    if len(m["news"]) > NEWS_KEEP:
        del m["news"][:-NEWS_KEEP]
    return True


def _split(m: dict, accounts: dict, code: str, ts: float) -> None:
    s = m["stocks"][code]
    s["hist"] = [round(p / SPLIT_RATIO, 4) for p in s["hist"]]
    s["open"] = round(s["open"] / SPLIT_RATIO, 4)
    for acct in accounts.values():
        pos = acct.get("positions", {}).get(code)
        if pos:
            pos["shares"] *= SPLIT_RATIO                  # 成本不變，總市值不變
    m["news"].append({"ts": ts, "code": code, "pct": 0, "kind": "split",
                      "text": f"📈 {CO[code]['name']} 股價太高，1 拆 {SPLIT_RATIO} 股票分割（持股 ×{SPLIT_RATIO}，總市值不變）"})


def _delist(m: dict, accounts: dict, code: str, ts: float) -> None:
    s = m["stocks"][code]
    for acct in accounts.values():
        pos = acct.get("positions", {}).pop(code, None)
        if pos:
            acct["realized"] = acct.get("realized", 0) - pos["cost"]
    base = CO[code]["base"]
    s.update(hist=[base], open=base, gen=s.get("gen", 1) + 1)
    m["news"].append({"ts": ts, "code": code, "pct": -100, "kind": "delist",
                      "text": f"💀 {CO[code]['name']} 宣布破產下市！持股全數歸零，公司以面額 {base:g} 重新上市"})


def find_company(text: str):
    t = (text or "").strip()
    if not t:
        return None
    up = t.upper()
    if up in CO:
        return up
    exact = [c for c, i in CO.items() if t == i["name"]]
    if exact:
        return exact[0]
    part = [c for c, i in CO.items() if t in i["name"]]
    return part[0] if len(part) == 1 else None          # 模糊比對有多個結果時不猜，請使用者講清楚


def calc_buy(price: float, shares: int) -> tuple:
    gross = int(round(price * shares))
    fee = max(1, int(gross * FEE_RATE))
    return gross, fee, gross + fee


def calc_sell(price: float, shares: int) -> tuple:
    gross = int(round(price * shares))
    fee = max(1, int(gross * FEE_RATE)) if gross > 0 else 0
    tax = int(gross * TAX_RATE)
    return gross, fee, tax, max(0, gross - fee - tax)


def sparkline(values: list, width: int = 24) -> str:
    if not values:
        return ""
    if len(values) > width:
        step = len(values) / width
        values = [values[min(len(values) - 1, int(i * step))] for i in range(width)] + [values[-1]]
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        return _SPARK[3] * len(values)
    return "".join(_SPARK[min(7, int((v - lo) / (hi - lo) * 8))] for v in values)


def fmt_price(p: float) -> str:
    return f"{p:,.2f}"


def fmt_signed(n: float) -> str:
    return f"+{n:,.0f}" if n >= 0 else f"{n:,.0f}"


def day_change(s: dict) -> tuple:
    chg = s["price"] - s["open"]
    return chg, (chg / s["open"] * 100) if s["open"] else 0.0


def valuate(market: dict, acct: dict) -> tuple:
    """回傳 (rows, 總市值(扣費後), 總成本)。"""
    rows, mv, cost = [], 0, 0
    for code, p in acct.get("positions", {}).items():
        s = market["stocks"].get(code)
        if not s or code not in CO:
            continue
        net = calc_sell(s["price"], p["shares"])[3]
        rows.append((code, p, s["price"], net))
        mv += net
        cost += p["cost"]
    return rows, mv, cost


# ==================== Cog ====================

class StockMarket(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._user_locks: dict = {}

    def _lock(self, uid: int) -> asyncio.Lock:
        lock = self._user_locks.get(uid)
        if lock is None:
            if len(self._user_locks) > 2000:
                for k in [k for k, v in self._user_locks.items() if not v.locked()]:
                    self._user_locks.pop(k, None)
            lock = self._user_locks[uid] = asyncio.Lock()
        return lock

    async def snapshot(self) -> dict:
        """回傳最新行情＋帳本的副本（必要時先補算 tick 並存檔）。"""
        data = await STORE.read()
        m = data.get("market")
        if not m or int(time.time() // TICK_SECONDS) > m["tick"] or any(c not in m["stocks"] for c in CO):
            async with STORE.edit() as d:
                advance(d, time.time())
            data = await STORE.read()
        return data

    async def _inject_tax(self, amount: int):
        if amount <= 0:
            return
        try:
            async with profile_store._lock:
                g = profile_store._load_global()
                g["total_contributed"] = g.get("total_contributed", 0) + amount
                if g["total_contributed"] >= profile_store.PP_TARGET:
                    g["total_contributed"] %= profile_store.PP_TARGET
                    g["buff_end_time"] = time.time() + 86400
                profile_store._save_global(g)
        except Exception as e:
            log.warning(f"⚠️ [股市] 發電廠注入失敗（不影響交易）: {e!r}")

    async def _bad_code(self, interaction: discord.Interaction, text: str):
        names = "、".join(f"`{c}` {i['name']}" for c, i in CO.items())
        await interaction.followup.send(f"❌ 找不到「{text[:30]}」。可交易的公司：\n{names}", ephemeral=True)

    # ---------------- 指令 ----------------
    @app_commands.command(name="stock_quote", description="看次元股市行情（不填 = 全市場看板）")
    @app_commands.describe(股票="公司代號或名稱，例如 MOE、萌萌重工")
    async def stock_quote(self, interaction: discord.Interaction, 股票: str = None):
        if await guard_context(interaction, allow_outside_guild=True):
            return
        await interaction.response.defer()
        try:
            data = await self.snapshot()
        except StoreUnavailable:
            await reply_store_error(interaction)
            return
        m = data["market"]
        next_tick = (m["tick"] + 1) * TICK_SECONDS
        if not 股票:
            lines = []
            for code, info in CO.items():
                s = m["stocks"][code]
                chg, pct = day_change(s)
                arrow = "🔺" if chg > 0 else "🔻" if chg < 0 else "➖"
                lines.append(f"{arrow} `{code:<4}` **{info['name']}**　{fmt_price(s['price'])}　({pct:+.2f}%)\n"
                             f"　`{sparkline(s['hist'], 20)}`")
            e = discord.Embed(title="📊 次元股市看板（24 小時交易）", description="\n".join(lines), color=0x5865F2)
            e.set_footer(text="漲跌幅以台灣時間 00:00 為基準｜/stock_quote <代號> 看詳情｜/stock_news 看新聞")
            e.add_field(name="⏱️ 下次跳價", value=f"<t:{next_tick}:R>")
            await interaction.followup.send(embed=e, view=fxweb_view())
            return
        code = find_company(股票)
        if not code:
            await self._bad_code(interaction, 股票)
            return
        info, s = CO[code], m["stocks"][code]
        chg, pct = day_change(s)
        color = discord.Color.red() if chg > 0 else discord.Color.green() if chg < 0 else discord.Color.light_grey()
        arrow = "🔺" if chg > 0 else "🔻" if chg < 0 else "➖"
        e = discord.Embed(title=f"📈 {info['name']}（{code}）・{info['sector']}",
                          description=f"## {fmt_price(s['price'])} MP　{arrow} {chg:+.2f}（{pct:+.2f}%）\n"
                                      f"`{sparkline(s['hist'], 30)}`",
                          color=color)
        h = s["hist"]
        e.add_field(name="今日開盤", value=fmt_price(s["open"]))
        e.add_field(name="24h 最高", value=fmt_price(max(h)))
        e.add_field(name="24h 最低", value=fmt_price(min(h)))
        e.add_field(name="日波動", value=f"約 ±{info['sigma'] * math.sqrt(TICKS_PER_DAY) * 100:.1f}%")
        e.add_field(name="面額", value=f"{info['base']:g}")
        e.add_field(name="下次跳價", value=f"<t:{next_tick}:R>")
        recent = [n for n in m["news"] if n["code"] == code][-3:]
        if recent:
            e.add_field(name="📰 近期新聞",
                        value="\n".join(f"<t:{int(n['ts'])}:R> {n['text']}" for n in reversed(recent)), inline=False)
        e.set_footer(text=f"股價 > 面額×{SPLIT_AT:g} 自動 1 拆 {SPLIT_RATIO}｜< 面額÷{1 / DELIST_AT:g} 破產下市")
        await interaction.followup.send(embed=e, view=fxweb_view())

    @app_commands.command(name="stock_buy", description="用 MP 買進次元股票（24 小時可交易）")
    @app_commands.describe(股票="公司代號或名稱", 股數="要買幾股")
    async def stock_buy(self, interaction: discord.Interaction, 股票: str,
                        股數: app_commands.Range[int, 1, MAX_SHARES_PER_ORDER]):
        if await guard_context(interaction, allow_outside_guild=True):
            return
        await interaction.response.defer()
        code = find_company(股票)
        if not code:
            await self._bad_code(interaction, 股票)
            return
        uid = interaction.user.id
        result, spent = None, 0
        async with self._lock(uid):
            try:
                async with STORE.edit() as d:
                    advance(d, time.time())
                    price = d["market"]["stocks"][code]["price"]
                    gross, fee, total = calc_buy(price, 股數)
                    acct = d.setdefault("accounts", {}).setdefault(
                        str(uid), {"positions": {}, "realized": 0, "fees": 0, "trades": 0})
                    if code not in acct["positions"] and len(acct["positions"]) >= MAX_POSITIONS:
                        result = ("limit",)
                    else:
                        ok, prof = await profile_store.try_spend(uid, mp_cost=total)
                        if not ok:
                            result = ("poor", prof.get("moe_point", 0), total, fee)
                        else:
                            spent = total
                            pos = acct["positions"].setdefault(code, {"shares": 0, "cost": 0})
                            pos["shares"] += 股數
                            pos["cost"] += total
                            acct["fees"] = acct.get("fees", 0) + fee
                            acct["trades"] = acct.get("trades", 0) + 1
                            result = ("ok", price, gross, fee, total)
            except StoreUnavailable:
                if spent:
                    await profile_store.add_mp(uid, spent)
                await reply_store_error(interaction)
                return
            except Exception as e:
                if spent:
                    await profile_store.add_mp(uid, spent)
                    log.error(f"❌ [股市] 買進記帳失敗，已退款 {spent} MP 給 {uid}: {e!r}")
                raise

        name = CO[code]["name"]
        if result[0] == "limit":
            await interaction.followup.send(f"❌ 最多同時持有 {MAX_POSITIONS} 檔，請先賣掉一些。")
            return
        if result[0] == "poor":
            _, have, total, fee = result
            await interaction.followup.send(f"❌ MP 不足！買 {股數:,} 股 {name} 需要 `{total:,}` MP"
                                            f"（含手續費 {fee:,}），你目前有 `{have:,}` MP。")
            return
        _, price, gross, fee, total = result
        await self._inject_tax(fee)
        log.info(f"📈 [股市] {interaction.user}({uid}) 買進 {code} x{股數} @ {price} 共 {total} MP")
        e = discord.Embed(title="✅ 買進成交", color=discord.Color.red(),
                          description=f"**{name}（{code}）** {股數:,} 股 @ `{fmt_price(price)}`")
        e.add_field(name="成交金額", value=f"{gross:,} MP")
        e.add_field(name="手續費", value=f"{fee:,} MP")
        e.add_field(name="總扣款", value=f"**{total:,} MP**")
        e.set_footer(text="手續費已注入全服發電廠 ⚡｜/stock_portfolio 看持股")
        await interaction.followup.send(embed=e)

    @app_commands.command(name="stock_sell", description="賣出持有的次元股票")
    @app_commands.describe(股票="公司代號或名稱", 股數="要賣幾股（不填 = 全部賣出）")
    async def stock_sell(self, interaction: discord.Interaction, 股票: str,
                         股數: app_commands.Range[int, 1, MAX_SHARES_PER_ORDER] = None):
        if await guard_context(interaction, allow_outside_guild=True):
            return
        await interaction.response.defer()
        code = find_company(股票)
        if not code:
            await self._bad_code(interaction, 股票)
            return
        uid = interaction.user.id
        async with self._lock(uid):
            try:
                async with STORE.edit() as d:
                    advance(d, time.time())
                    price = d["market"]["stocks"][code]["price"]
                    acct = d.get("accounts", {}).get(str(uid))
                    pos = (acct or {}).get("positions", {}).get(code)
                    if not pos:
                        result = ("none",)
                    elif 股數 and 股數 > pos["shares"]:
                        result = ("over", pos["shares"])
                    else:
                        qty = 股數 or pos["shares"]
                        gross, fee, tax, net = calc_sell(price, qty)
                        cost_part = int(round(pos["cost"] * qty / pos["shares"]))
                        pos["shares"] -= qty
                        pos["cost"] -= cost_part
                        if pos["shares"] <= 0:
                            del acct["positions"][code]
                        pnl = net - cost_part
                        acct["realized"] = acct.get("realized", 0) + pnl
                        acct["fees"] = acct.get("fees", 0) + fee + tax
                        acct["trades"] = acct.get("trades", 0) + 1
                        result = ("ok", price, qty, gross, fee + tax, net, pnl)
            except StoreUnavailable:
                await reply_store_error(interaction)
                return
            if result[0] == "ok":
                await profile_store.add_mp(uid, result[5])

        name = CO[code]["name"]
        if result[0] == "none":
            await interaction.followup.send(f"❌ 你沒有持有 {name}（{code}）。")
            return
        if result[0] == "over":
            await interaction.followup.send(f"❌ 你只持有 {result[1]:,} 股 {name}。")
            return
        _, price, qty, gross, costs, net, pnl = result
        await self._inject_tax(costs)
        log.info(f"📉 [股市] {interaction.user}({uid}) 賣出 {code} x{qty} @ {price} 入帳 {net} 損益 {pnl}")
        e = discord.Embed(title="✅ 賣出成交", color=discord.Color.red() if pnl >= 0 else discord.Color.green(),
                          description=f"**{name}（{code}）** {qty:,} 股 @ `{fmt_price(price)}`")
        e.add_field(name="成交金額", value=f"{gross:,} MP")
        e.add_field(name="手續費＋交易稅", value=f"{costs:,} MP")
        e.add_field(name="實際入帳", value=f"**{net:,} MP**")
        e.add_field(name="本筆損益", value=f"**{fmt_signed(pnl)} MP**", inline=False)
        e.set_footer(text="費用已注入全服發電廠 ⚡")
        await interaction.followup.send(embed=e)

    @stock_quote.autocomplete("股票")
    @stock_buy.autocomplete("股票")
    @stock_sell.autocomplete("股票")
    async def _code_autocomplete(self, interaction: discord.Interaction, current: str):
        cur = (current or "").strip().upper()
        return [app_commands.Choice(name=f"{c} {i['name']}", value=c)
                for c, i in CO.items() if not cur or cur in c or current.strip() in i["name"]][:25]

    @app_commands.command(name="stock_portfolio", description="看自己（或別人）的持股與損益")
    @app_commands.describe(玩家="要查看的玩家（預設自己）")
    async def stock_portfolio(self, interaction: discord.Interaction, 玩家: discord.User = None):
        if await guard_context(interaction, allow_outside_guild=True):
            return
        await interaction.response.defer()
        target = 玩家 or interaction.user
        try:
            data = await self.snapshot()
        except StoreUnavailable:
            await reply_store_error(interaction)
            return
        acct = data.get("accounts", {}).get(str(target.id))
        if not acct or not acct.get("positions"):
            extra = f"（累計已實現損益 {fmt_signed(acct.get('realized', 0))} MP）" if acct else ""
            await interaction.followup.send(f"📭 {target.display_name} 目前沒有持股。{extra}\n💡 用 `/stock_buy` 開始投資！")
            return
        rows, mv, cost = valuate(data["market"], acct)
        unreal = mv - cost
        lines = []
        for code, p, price, net in sorted(rows, key=lambda r: -r[3]):
            pnl = net - p["cost"]
            pct = pnl / p["cost"] * 100 if p["cost"] else 0
            mark = "🔺" if pnl > 0 else "🔻" if pnl < 0 else "➖"
            lines.append(f"{mark} **{CO[code]['name']}**（{code}）{p['shares']:,} 股 @ {fmt_price(price)}\n"
                         f"　市值 {net:,}｜損益 {fmt_signed(pnl)}（{pct:+.1f}%）")
        e = discord.Embed(title=f"💼 {target.display_name} 的投資組合", description="\n".join(lines)[:4000],
                          color=discord.Color.red() if unreal >= 0 else discord.Color.green())
        e.add_field(name="總市值（扣費後）", value=f"{mv:,} MP")
        e.add_field(name="未實現損益", value=f"{fmt_signed(unreal)} MP")
        e.add_field(name="已實現損益", value=f"{fmt_signed(acct.get('realized', 0))} MP")
        e.set_footer(text=f"交易 {acct.get('trades', 0)} 次｜累計手續費與稅 {acct.get('fees', 0):,} MP")
        await interaction.followup.send(embed=e)

    @app_commands.command(name="stock_rank", description="股神排行榜（已實現＋未實現損益）")
    async def stock_rank(self, interaction: discord.Interaction):
        if await guard_context(interaction, allow_outside_guild=True):
            return
        await interaction.response.defer()
        try:
            data = await self.snapshot()
        except StoreUnavailable:
            await reply_store_error(interaction)
            return
        scored = []
        for uid, acct in data.get("accounts", {}).items():
            if acct.get("trades", 0) <= 0:
                continue
            _, mv, cost = valuate(data["market"], acct)
            scored.append((acct.get("realized", 0) + mv - cost, uid, acct))
        if not scored:
            await interaction.followup.send("📭 還沒有人炒過股，用 `/stock_buy` 搶頭香！")
            return
        scored.sort(key=lambda x: -x[0])
        medals = ["🥇", "🥈", "🥉"]
        lines = []
        for i, (pnl, uid, acct) in enumerate(scored[:10]):
            user = self.bot.get_user(int(uid))
            name = user.display_name if user else f"玩家 …{uid[-4:]}"
            lines.append(f"{medals[i] if i < 3 else f'`#{i + 1}`'} **{name}**　{fmt_signed(pnl)} MP"
                         f"（{len(acct.get('positions', {}))} 檔持股）")
        me = next((i for i, (_, uid, _) in enumerate(scored) if uid == str(interaction.user.id)), None)
        e = discord.Embed(title="🏆 股神排行榜", description="\n".join(lines), color=discord.Color.gold())
        e.set_footer(text=(f"你的排名：第 {me + 1} 名｜" if me is not None else "") + "損益已扣除手續費與稅")
        await interaction.followup.send(embed=e)

    @app_commands.command(name="stock_news", description="次元股市最新新聞")
    async def stock_news(self, interaction: discord.Interaction):
        if await guard_context(interaction, allow_outside_guild=True):
            return
        await interaction.response.defer()
        try:
            data = await self.snapshot()
        except StoreUnavailable:
            await reply_store_error(interaction)
            return
        news = data["market"]["news"][-10:]
        if not news:
            await interaction.followup.send("📰 目前風平浪靜，還沒有新聞。")
            return
        lines = []
        for n in reversed(news):
            tag = "" if n.get("kind") else (f"🔺{n['pct']:+.1f}%" if n["pct"] > 0 else f"🔻{n['pct']:+.1f}%")
            lines.append(f"<t:{int(n['ts'])}:R>　{n['text']}　{tag}")
        e = discord.Embed(title="📰 次元財經快報", description="\n".join(lines), color=0xF1C40F)
        await interaction.followup.send(embed=e)

    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        log.error(f"❌ [股市] 指令錯誤 /{getattr(interaction.command, 'name', '?')}: {error!r}")
        msg = "❌ 指令執行時發生未預期錯誤，請稍後再試。"
        try:
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)
        except discord.HTTPException:
            pass


async def setup(bot: commands.Bot):
    await bot.add_cog(StockMarket(bot))
