# -*- coding: utf-8 -*-
"""修復連結（fixlink）與抖音預覽（douyin）：使用者「藏起來」的連結不可以被 bot 貼出來。

Discord 裡 ||暴雷||、`程式碼`、```區塊```、<不要預覽> 都是使用者刻意隱藏或不想展開的連結；
以前 bot 會把它們修好再貼一次，等於替使用者把暴雷公開。一般連結仍然要照常修復。
"""
import pytest

from cogs import douyin, fixlink

ALL_ON = {k: True for k in fixlink.PLATFORMS}


@pytest.mark.parametrize(
    "message, expected",
    [
        ("看這個 https://x.com/a/status/1 好笑", 1),
        ("https://x.com/a/status/1，超好笑", 1),          # 全形標點緊接在網址後面
        ("https://www.instagram.com/p/ABC123/", 1),
        ("https://www.ptt.cc/bbs/Gossiping/M.1700000000.A.123.html", 1),
        ("||https://x.com/a/status/1||", 0),
        ("暴雷 || 劇情 https://x.com/a/status/1 結局 ||", 0),
        ("`https://x.com/a/status/1`", 0),
        ("```\nhttps://x.com/a/status/1\n```", 0),
        ("<https://x.com/a/status/1>", 0),
        ("||https://x.com/a/status/1|| 然後 https://x.com/b/status/2", 1),
    ],
)
def test_fixlink_skips_hidden_links(message, expected):
    fixes = fixlink._find_and_fix_links_sync(message, ALL_ON)
    assert len(fixes) == expected
    for _original, fixed, _platform, _translate in fixes:
        assert "|" not in fixed and "`" not in fixed


@pytest.mark.parametrize(
    "message, expected",
    [
        ("https://v.douyin.com/abcDEF12/ 看", 1),
        ("||https://v.douyin.com/abcDEF12/||", 0),
        ("`https://www.douyin.com/video/7300000000000000000`", 0),
        ("<https://www.douyin.com/video/7300000000000000000>", 0),
        ("https://www.douyin.com/video/7300000000000000000 和 ||https://v.douyin.com/zzz/||", 1),
    ],
)
def test_douyin_skips_hidden_links(message, expected):
    assert len(douyin.find_douyin_links(message)) == expected
