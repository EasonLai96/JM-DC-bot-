# -*- coding: utf-8 -*-
"""pytest 共用設定。

- 把專案根目錄與 cogs/ 加進 sys.path，跟正式環境一樣（help_command.py 也會加 cogs/，
  因為 comic.py → `import comic_cache`、nhentai.py → `from nhentai_cache import` 是用頂層名稱互相匯入）。
- logger_config 會在「目前工作目錄」建立 bot.log。測試期間把工作目錄換到暫存資料夾，
  避免本機跑測試時把假資料寫進真正的 bot.log。
"""
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for p in (ROOT / "cogs", ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))



def pytest_sessionstart(session):
    # ⚠️ 不能在 conftest 一載入就 chdir：pytest 會在那之後才依 testpaths 找測試，
    # 工作目錄被換掉會找不到 tests/，退回「從目前目錄遞迴掃描」而誤收 tools/ 底下的腳本。
    # sessionstart 在決定測試範圍之後、匯入測試模組（→ logger_config 建 bot.log）之前執行。
    os.chdir(tempfile.mkdtemp(prefix="jm_pytest_log_"))


def pytest_configure(config):
    config.addinivalue_line("markers", "real_cards: 使用真正的 link_card.fetch_cards（測試自己提供假網路）")


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def _no_network_link_cards(monkeypatch, request):
    """fxjm 預覽卡片會連網抓貼文資料；測試預設一律「抓不到」（走原本的預覽做法），
    要測卡片的測試加 @pytest.mark.real_cards，並自己把 fetch_card／網路換成假的。"""
    if request.node.get_closest_marker("real_cards"):
        return
    from cogs import link_card

    async def _none(*_a, **_k):
        return link_card.CardBatch()
    monkeypatch.setattr(link_card, "fetch_cards", _none)
