# -*- coding: utf-8 -*-
"""開機冒煙測試：main.py 要載入的每一個功能模組都必須能成功 load。

模組清單直接從 main.py 的 `cogs_to_load` 讀出來，新增 cog 時不用改這裡。
用的是「沒有登入」的 Bot 物件，不需要 Discord token，也不會連線。
（正式環境的 bot.log 裡 9/24 就出過「translate 模組找不到」導致整個功能沒載入的事。）
"""
import ast
import asyncio
from pathlib import Path

import discord
from discord.ext import commands

ROOT = Path(__file__).resolve().parents[1]


def _cogs_from_main():
    tree = ast.parse((ROOT / "main.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "cogs_to_load" for t in node.targets
        ):
            return ast.literal_eval(node.value)
    raise AssertionError("main.py 裡找不到 cogs_to_load")


def test_main_lists_cogs():
    cogs = _cogs_from_main()
    assert len(cogs) >= 10
    assert len(cogs) == len(set(cogs)), "cogs_to_load 有重複項目"


def test_every_cog_loads():
    import help_command  # noqa: F401  與正式環境相同：載入時會把 cogs/ 加進 sys.path

    async def load_all():
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)
        failures = {}
        try:
            for ext in _cogs_from_main():
                try:
                    await bot.load_extension(ext)
                except Exception as e:  # 收集全部失敗，一次回報
                    failures[ext] = f"{type(e).__name__}: {e}"
            commands_registered = [c.name for c in bot.tree.walk_commands()]
        finally:
            await bot.close()
        return failures, commands_registered

    failures, names = asyncio.run(load_all())
    assert not failures, "以下模組載入失敗：\n" + "\n".join(f"  {k}: {v}" for k, v in failures.items())
    for expected in ("jm", "jmv", "nh", "nhv"):
        assert expected in names, f"斜線指令 /{expected} 沒有註冊"
