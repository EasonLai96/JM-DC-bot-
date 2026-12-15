# -*- coding: utf-8 -*-
"""tools/ci_guard.py 本身的測試：確定它真的擋得住，也不會誤擋正常檔案。

⚠️ 範例憑證一律用字串拼接產生，避免這個測試檔自己被安全檢查當成外洩。
"""
import importlib.util
from pathlib import Path

import pytest

_spec = importlib.util.spec_from_file_location(
    "ci_guard", Path(__file__).resolve().parents[1] / "tools" / "ci_guard.py"
)
ci_guard = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ci_guard)


@pytest.mark.parametrize(
    "path",
    ["token.env", "cogs/.env", "profile_data/profiles.json", "fun_data/stock.json",
     "x/fun_data/a.json", "bot.log", "bot.log.3", "main.py.bak-oom-20261015",
     ".local/lib/python3.11/site-packages/x.py", "cogs/douyin_settings.json", "id_rsa.key"],
)
def test_forbidden_paths_are_caught(path):
    assert ci_guard.path_problem(path)


@pytest.mark.parametrize(
    "path",
    ["main.py", "cogs/comic.py", "tools/term_quality.json", "assets/fonts/NotoSansTC-Bold.ttf",
     "tests/test_ci_guard.py", ".github/workflows/ci.yml", "README.md"],
)
def test_normal_paths_pass(path):
    assert ci_guard.path_problem(path) is None


@pytest.mark.parametrize(
    "text",
    [
        "TOKEN = '" + "M" + "T" * 25 + "." + "Ab12Cd" + "." + "x" * 30 + "'",
        "DISCORD_TOKEN" + "=" + "abcdefghijklmnopqrstuvwxyz123",
        "key = 'nhk" + "_" + "A" * 24 + "'",
        "ptl" + "c_" + "a1B2" * 12,
        "gh" + "p_" + "Z" * 36,
        "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
    ],
)
def test_secret_shapes_are_caught(text):
    assert ci_guard.content_problems(text)


@pytest.mark.parametrize(
    "text",
    [
        "TOKEN = os.getenv('DISCORD_TOKEN')",
        'api_key = os.getenv("PIXELDRAIN_API_KEY", "")',
        "DEV_GUILD_IDS = [1471026066339659858]",
        "https://x.com/a/status/1234567890123456789",
    ],
)
def test_normal_code_passes(text):
    assert ci_guard.content_problems(text) == []
