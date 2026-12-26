# -*- coding: utf-8 -*-
"""exit_log：停止當下留紀錄、被硬砍時下次開機補紀錄。

真的開一個子程序跑 asyncio 迴圈，再用訊號把它停掉，看 bot.log 寫了什麼。
"""
import json
import os
import signal
import subprocess
import sys
import textwrap
import time
from pathlib import Path

import pytest

import exit_log

ROOT = Path(__file__).resolve().parents[1]
NOW = 1_766_000_000.0
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Windows 沒有 SIGTERM／SIGKILL 的行為")


# ── 開機時怎麼描述上一次 ──────────────────────────────────────
def test_first_run():
    assert "第一次啟用" in exit_log.describe_previous(None, NOW)
    assert "第一次啟用" in exit_log.describe_previous({"alive": "壞掉"}, NOW)


def test_previous_with_reason():
    text = exit_log.describe_previous(
        {"alive": NOW - 200, "ended": "自動重啟：每日定時重啟", "ended_at": NOW - 180}, NOW)
    assert "自動重啟：每日定時重啟" in text and "停了 3 分鐘" in text


def test_previous_killed_silently():
    text = exit_log.describe_previous({"alive": NOW - 7 * 3600 - 600, "rss_mb": 142.0}, NOW)
    assert "沒有留下停止紀錄" in text and "7 小時 10 分鐘" in text and "142.0 MB" in text


def test_times_are_taiwan():
    assert exit_log._tw(0) == "1970-01-01 08:00:00"


# ── mark() ───────────────────────────────────────────────────
@pytest.fixture
def running(monkeypatch, tmp_path):
    monkeypatch.setattr(exit_log, "STATE_PATH", str(tmp_path / "run_state.json"))
    exit_log._state.clear()
    exit_log._state.update(pid=1, started=NOW, alive=NOW)
    yield tmp_path / "run_state.json"
    exit_log._state.clear()


def test_mark_keeps_first_reason(running):
    exit_log.mark("自動重啟：測試", announce=False)
    exit_log.mark("正常結束")
    assert json.loads(running.read_text(encoding="utf-8"))["ended"] == "自動重啟：測試"


def test_mark_before_start_does_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(exit_log, "STATE_PATH", str(tmp_path / "run_state.json"))
    exit_log._state.clear()
    exit_log.mark("不該寫")
    assert not (tmp_path / "run_state.json").exists()


def test_unwritable_state_never_raises(monkeypatch, tmp_path, running):
    monkeypatch.setattr(exit_log, "STATE_PATH", str(tmp_path / "沒有這個資料夾" / "x.json"))
    exit_log.mark("寫不進去也不能炸")


# ── 真的把程序停掉 ────────────────────────────────────────────
CHILD = textwrap.dedent("""
    import asyncio, sys
    sys.path.insert(0, {root!r})
    import exit_log
    exit_log.STATE_PATH = "run_state.json"
    exit_log.HEARTBEAT_SECONDS = 0.2
    exit_log.start()

    async def main():
        print("ready", flush=True)
        await asyncio.sleep({seconds})

    try:
        asyncio.run(main())
    except KeyboardInterrupt:      # discord.py 的 bot.run() 也是這樣收尾
        pass
    exit_log.mark("正常結束（測試）")
""")


def run_child(cwd, sig=None, seconds=30):
    code = CHILD.format(root=str(ROOT), seconds=seconds)
    proc = subprocess.Popen([sys.executable, "-c", code], cwd=cwd, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, env={**os.environ, "PYTHONUTF8": "1"})
    try:
        assert proc.stdout.readline().strip() == b"ready"
        if sig is not None:
            time.sleep(0.6)
            proc.send_signal(sig)
        return proc.wait(timeout=20), (Path(cwd) / "bot.log").read_text(encoding="utf-8")
    finally:
        proc.kill()
        proc.stdout.close()


def test_normal_end_then_next_boot_reports_it(tmp_path):
    code, text = run_child(tmp_path, seconds=0.1)
    assert code == 0 and "🛑 [停止紀錄] 正常結束（測試）" in text
    _, text = run_child(tmp_path, seconds=0.1)
    assert "上次停止" in text and "原因：正常結束（測試）" in text


@posix_only
def test_sigterm_is_logged_and_still_kills(tmp_path):
    code, text = run_child(tmp_path, signal.SIGTERM)
    assert code == -signal.SIGTERM, "停止方式要跟沒裝處理函式時一樣"
    assert text.count("收到停止訊號 SIGTERM") == 1
    _, text = run_child(tmp_path, seconds=0.1)
    assert "上次停止" in text and "原因：收到停止訊號 SIGTERM" in text


@posix_only
def test_sigint_still_ends_cleanly(tmp_path):
    code, text = run_child(tmp_path, signal.SIGINT)
    assert code == 0 and "正常結束（測試）" in text


@posix_only
def test_sigkill_is_reported_on_next_boot(tmp_path):
    code, text = run_child(tmp_path, signal.SIGKILL)
    assert code == -signal.SIGKILL and "🛑" not in text
    _, text = run_child(tmp_path, seconds=0.1)
    assert "上次沒有留下停止紀錄" in text and "[WARNING]" in text
