# -*- coding: utf-8 -*-
"""2026-12-26 修的錯誤：第一次 /hourly、簽到換日、重複領獎／扣款、21 點逾時、/queue 與 /favorites 外洩。"""
import asyncio
import datetime
import inspect
from types import SimpleNamespace

import pytest

from cogs import casino, comic, economy, favorites, profile_store

UID = 111
TW = datetime.timezone(datetime.timedelta(hours=8))


@pytest.fixture(autouse=True)
def _temp_store(tmp_path, monkeypatch):
    """每個測試用自己的玩家資料檔，不碰真正的 profile_data/。"""
    monkeypatch.setattr(profile_store, "PROFILES_PATH", str(tmp_path / "profiles.json"))
    monkeypatch.setattr(profile_store, "GLOBAL_STORE_PATH", str(tmp_path / "global.json"))
    monkeypatch.setattr(profile_store, "BACKUP_DIR", str(tmp_path / "backups"))
    monkeypatch.setattr(profile_store, "_lock", asyncio.Lock())


class FakeInteraction:
    """記下所有送出的東西；介面只做這些指令用到的部分。"""

    def __init__(self, uid=UID, name="玩家"):
        self.user = SimpleNamespace(id=uid, display_name=name, mention=f"<@{uid}>",
                                    display_avatar=SimpleNamespace(url="https://example.com/a.png"))
        self.sent, self.edits, self.message_edits = [], [], []
        self._done = False
        outer = self

        class Response:
            def is_done(self):
                return outer._done

            async def defer(self, **_kw):
                outer._done = True

            async def send_message(self, content=None, **kw):
                outer._done = True
                outer.sent.append({"content": content, **kw})

            async def edit_message(self, **kw):
                outer._done = True
                outer.edits.append(kw)

        class Followup:
            async def send(self, content=None, **kw):
                outer.sent.append({"content": content, **kw})

        async def message_edit(**kw):
            outer.message_edits.append(kw)

        self.response, self.followup = Response(), Followup()
        self.message = SimpleNamespace(edit=message_edit)

    async def edit_original_response(self, **kw):
        self.edits.append(kw)

    def text(self):
        out = []
        for item in self.sent + self.edits:
            out.append(str(item.get("content") or ""))
            if item.get("embed") is not None:
                out.append(str(item["embed"].to_dict()))
        return "\n".join(out)


def _put(**fields):
    data = profile_store._load_raw()
    data[str(UID)] = {**profile_store._new_profile(), **fields}
    profile_store._save_raw(data)


def _get():
    return profile_store._load_raw()[str(UID)]


def _day(offset=0):
    return (datetime.datetime.now(TW).date() + datetime.timedelta(days=offset)).isoformat()


def _button(view, keyword):
    return next(c for c in view.children if keyword in (c.label or ""))


# ── /hourly：第一次就要領得到 ─────────────────────────────────
def test_first_hourly_pays_new_player():
    inter = FakeInteraction()
    asyncio.run(economy.EconomySystem(None)._hourly_impl(inter))
    assert _get()["moe_point"] > 100          # 開局 100，有領到才會變多
    assert "上限滿載" not in inter.text()      # 新人沒有「放到滿」這回事


def test_second_hourly_still_has_to_wait():
    async def scenario():
        cog = economy.EconomySystem(None)
        await cog._hourly_impl(FakeInteraction())
        before = _get()["moe_point"]
        again = FakeInteraction()
        await cog._hourly_impl(again)
        return before, again

    before, again = asyncio.run(scenario())
    assert _get()["moe_point"] == before
    assert "再等待" in again.text()


# ── /daily：台灣時間 00:00 換日 ───────────────────────────────
class _Clock(datetime.datetime):
    current = None

    @classmethod
    def now(cls, tz=None):
        return cls.current.astimezone(tz) if tz else cls.current.replace(tzinfo=None)


def _at(monkeypatch, year, month, day, hour):
    """把時間固定在台灣的某個時刻；date.today() 則照伺服器（UTC）的日期走。"""
    moment = datetime.datetime(year, month, day, hour, tzinfo=TW)
    _Clock.current = moment

    class UtcDate(datetime.date):
        @classmethod
        def today(cls):
            return moment.astimezone(datetime.timezone.utc).date()

    fake = SimpleNamespace(datetime=_Clock, date=UtcDate, timedelta=datetime.timedelta,
                           timezone=datetime.timezone)
    monkeypatch.setattr(economy, "datetime", fake)
    fun_store = getattr(economy, "fun_store", None)
    if fun_store is not None:
        monkeypatch.setattr(fun_store, "datetime", fake)


def _daily():
    inter = FakeInteraction()
    asyncio.run(economy.EconomySystem(None)._daily_impl(inter))
    return inter


def test_daily_rolls_over_at_taiwan_midnight(monkeypatch):
    _at(monkeypatch, 2027, 1, 10, 23)
    _daily()
    _at(monkeypatch, 2027, 1, 11, 1)          # 過了台灣午夜，UTC 還是同一天
    _daily()
    assert _get()["streak_days"] == 2
    assert _get()["last_daily_time"] == "2027-01-11"


def test_daily_does_not_reopen_at_8am(monkeypatch):
    _at(monkeypatch, 2027, 1, 10, 7)
    _daily()
    mp = _get()["moe_point"]
    _at(monkeypatch, 2027, 1, 10, 9)          # UTC 換日了，台灣還是同一天
    inter = _daily()
    assert _get()["moe_point"] == mp
    assert "今天已經完成簽到" in inter.text()


def test_switching_timezone_does_not_break_existing_streak(monkeypatch):
    """改版前在台灣 12/26 凌晨簽到的人，舊程式記成 12/25；隔天凌晨來簽不能算斷簽。"""
    _put(last_daily_time="2026-12-25", streak_days=30)
    _at(monkeypatch, 2026, 12, 27, 1)
    _daily()
    assert _get()["streak_days"] == 31


def test_real_gap_is_still_a_break(monkeypatch):
    _put(last_daily_time="2027-01-08", streak_days=30)
    _at(monkeypatch, 2027, 1, 10, 12)
    inter = _daily()
    assert "中斷" in inter.text()
    assert _get()["last_daily_time"] == "2027-01-08"


# ── 斷簽面板：開幾個都只能領一次 ──────────────────────────────
def _open_break_panels(cog, count):
    async def run():
        views = []
        for _ in range(count):
            inter = FakeInteraction()
            await cog._daily_impl(inter)
            views.append(inter.sent[-1]["view"])
        return views
    return run()


@pytest.mark.parametrize("together", [False, True])
def test_two_break_panels_pay_once(together):
    _put(last_daily_time=_day(-5), streak_days=10)

    async def scenario():
        cog = economy.EconomySystem(None)
        a, b = await _open_break_panels(cog, 2)
        clicks = [_button(v, "接受中斷").callback(FakeInteraction()) for v in (a, b)]
        if together:
            await asyncio.gather(*clicks)
            return _get()["moe_point"]
        await clicks[0]
        first = _get()["moe_point"]
        await clicks[1]
        assert _get()["moe_point"] == first
        return first

    # 一次簽到最多 2500，天賦暴擊只有萌力暴走流有，這裡是無業遊民
    assert 100 < asyncio.run(scenario()) <= 100 + 2500


def test_accept_then_reclaim_on_other_panel_does_not_charge():
    _put(last_daily_time=_day(-5), streak_days=10, moe_point=10**6, dimension_crystal=50)

    async def scenario():
        cog = economy.EconomySystem(None)
        a, b = await _open_break_panels(cog, 2)
        await _button(a, "接受中斷").callback(FakeInteraction())
        after = dict(_get())
        await _button(b, "補簽").callback(FakeInteraction())
        return after

    after = asyncio.run(scenario())
    assert _get() == after


def test_accept_works_after_reclaim_failed_for_lack_of_funds():
    _put(last_daily_time=_day(-5), streak_days=10, moe_point=0, dimension_crystal=0)

    async def scenario():
        cog = economy.EconomySystem(None)
        (view,) = await _open_break_panels(cog, 1)
        poor = FakeInteraction()
        await _button(view, "補簽").callback(poor)
        assert "不足" in poor.text()
        accept = FakeInteraction()
        await _button(view, "接受中斷").callback(accept)
        return accept

    accept = asyncio.run(scenario())
    assert "正在處理中" not in accept.text()
    assert _get()["streak_days"] == 1
    assert _get()["last_daily_time"] == _day()


def test_reclaim_button_restores_streak_and_signs_today():
    _put(last_daily_time=_day(-5), streak_days=10, moe_point=10**6, dimension_crystal=50)

    async def scenario():
        cog = economy.EconomySystem(None)
        (view,) = await _open_break_panels(cog, 1)
        await _button(view, "補簽").callback(FakeInteraction())

    asyncio.run(scenario())
    assert _get()["streak_days"] == 12        # 補回 1 天＋今天
    assert _get()["last_daily_time"] == _day()
    assert _get()["total_reclaims"] == 1


def test_double_reclaim_command_charges_once():
    _put(last_daily_time=_day(-5), streak_days=10, moe_point=10**6, dimension_crystal=50)

    async def scenario():
        cog = economy.EconomySystem(None)
        await asyncio.gather(*(cog.reclaim.callback(cog, FakeInteraction()) for _ in range(2)))

    asyncio.run(scenario())
    assert _get()["total_reclaims"] == 1


# ── /level_info：同一級只扣一次，也不會被舊面板降級 ────────────
def _upgrade_view(level):
    return economy.UpgradeButtonView(UID, level)


def test_two_upgrade_panels_charge_once():
    _put(moe_point=100_000, sign_level=1)

    async def scenario():
        a, b = _upgrade_view(1), _upgrade_view(1)
        await a.children[0].callback(FakeInteraction())
        after_first = _get()["moe_point"]
        late = FakeInteraction()
        await b.children[0].callback(late)
        return after_first, late

    after_first, late = asyncio.run(scenario())
    assert after_first < 100_000
    assert _get()["moe_point"] == after_first
    assert _get()["sign_level"] == 2
    assert "Lv.2" in late.text() and "/level_info" in late.text()


def test_old_panel_cannot_lower_level():
    _put(moe_point=10**7, dimension_crystal=50, sign_level=7)

    async def scenario():
        await _upgrade_view(3).children[0].callback(FakeInteraction())

    asyncio.run(scenario())
    assert _get()["sign_level"] == 7
    assert _get()["moe_point"] == 10**7


def test_execute_upgrade_refuses_wrong_level():
    _put(moe_point=10**7, dimension_crystal=50, sign_level=7)
    assert asyncio.run(profile_store.execute_upgrade(UID, 7, 10, 0)) is False
    assert asyncio.run(profile_store.execute_upgrade(UID, 8, 10, 0)) is True


# ── 21 點：逾時要看得到結果，也不能把人卡在賭局裡 ──────────────
def _start_blackjack(monkeypatch, player, dealer, extra=()):
    """照指定的牌開局。發牌是從牌堆尾端 pop，所以把要發的牌倒著放。"""
    order = list(player) + list(dealer) + list(extra)

    def rig(deck):
        deck[:] = [{"rank": r, "suit": "♠"} for r in reversed(order)]
    monkeypatch.setattr(casino.random, "shuffle", rig)
    _put(moe_point=1000)
    cog = casino.Casino(None)
    inter = FakeInteraction()

    async def run():
        await cog.casino_blackjack.callback(cog, inter, 100)
        return cog, inter, inter.sent[-1]["view"]
    return run()


@pytest.mark.parametrize("player,dealer,word,balance", [
    (("10", "9"), ("10", "8"), "玩家勝出", 1000 + 95),
    (("10", "7"), ("10", "9"), "莊家勝出", 900),
    (("10", "9"), ("10", "9"), "平手", 1000),
])
def test_blackjack_timeout_shows_result(monkeypatch, player, dealer, word, balance):
    async def scenario():
        cog, inter, view = await _start_blackjack(monkeypatch, player, dealer)
        await view.on_timeout()
        return cog, inter

    cog, inter = asyncio.run(scenario())
    assert inter.edits, "逾時後沒有更新訊息"
    assert word in inter.text() and "60 秒" in inter.text()
    assert all(b.disabled for b in inter.edits[-1]["view"].children)
    assert _get()["moe_point"] == balance
    assert UID not in cog.active_players


def test_blackjack_timeout_after_hit_edits_latest_click(monkeypatch):
    async def scenario():
        _cog, first, view = await _start_blackjack(monkeypatch, ("5", "6"), ("10", "8"), ("9",))
        click = FakeInteraction()
        await _button(view, "加牌").callback(click)
        await view.on_timeout()
        return first, click

    first, click = asyncio.run(scenario())
    assert "玩家勝出" in click.text()
    assert not first.edits


def test_blackjack_timeout_survives_deleted_message(monkeypatch):
    async def scenario():
        cog, inter, view = await _start_blackjack(monkeypatch, ("10", "9"), ("10", "8"))

        async def gone(**_kw):
            raise RuntimeError("訊息被刪了")
        inter.edit_original_response = gone
        await view.on_timeout()
        return cog

    cog = asyncio.run(scenario())
    assert UID not in cog.active_players
    assert _get()["moe_point"] == 1095


def test_blackjack_failed_edit_does_not_lock_player(monkeypatch):
    async def scenario():
        cog, _inter, view = await _start_blackjack(monkeypatch, ("10", "9"), ("10", "8"))
        click = FakeInteraction()

        async def broken(**_kw):
            raise RuntimeError("Discord 沒回應")
        click.response.edit_message = broken
        try:
            await _button(view, "停牌").callback(click)
        except RuntimeError:
            pass
        return cog

    cog = asyncio.run(scenario())
    assert UID not in cog.active_players


# ── /queue：只看得到自己的內容 ─────────────────────────────────
def test_queue_hides_other_peoples_tasks(monkeypatch):
    from config import DownloadManager
    manager = DownloadManager(max_concurrent=2)
    manager.acquire_album("900001", user_id=222, user_name="別人甲", guild_name="別的伺服器")
    manager.acquire_album("900002", user_id=UID, user_name="玩家", guild_name="這裡")
    manager.acquire_album("900003", user_id=333, user_name="別人乙", guild_name="別的伺服器")
    manager.mark_started("900001")
    manager.mark_started("900002")
    manager.update_progress("900001", title="別人的書", total=10)
    manager.update_progress("900002", title="我的書", total=10)
    monkeypatch.setattr(comic, "dl_manager", manager)

    inter = FakeInteraction()
    cog = comic.ComicCog(None)
    asyncio.run(cog.queue_status.callback(cog, inter))
    text = inter.text()
    for secret in ("別人甲", "別人乙", "別人的書", "900001", "900003"):
        assert secret not in text
    assert "我的書" in text and "900002" in text
    assert "2 / 2" in text and "**1** 個" in text     # 整體忙不忙還是看得到
    assert inter.sent[-1]["ephemeral"] is True


# ── /favorites：只能看自己的 ──────────────────────────────────
def test_favorites_only_lists_own(monkeypatch):
    asked = []

    async def fake_list(user_id, source=None):
        asked.append(user_id)
        return []

    monkeypatch.setattr(favorites.favorites_store, "list_favorites", fake_list)

    async def allow(_self, _inter):
        return True
    monkeypatch.setattr(favorites.FavoritesCog, "_nsfw_guard", allow)

    cog = favorites.FavoritesCog(None)
    names = [p.name for p in cog.favorites.parameters]
    assert names == ["來源"]
    assert "使用者" not in inspect.signature(cog.favorites.callback).parameters
    asyncio.run(cog.favorites.callback(cog, FakeInteraction()))
    assert asked == [UID]
