# -*- coding: utf-8 -*-
"""
停止紀錄 (exit_log.py) — 讓 bot.log 分得出機器人是怎麼停的
---------------------------------------------------------
2026-12-19 JM 關機了 7 個多小時，bot.log 停在一筆普通紀錄，沒有錯誤、沒有停止訊息，
面板的主控台輸出也被清掉了，事後完全分不出是被主機停掉、被硬砍，還是程式自己結束。

做法：
  1. 停止當下留一行「🛑 [停止紀錄] …」：收到停止訊號（SIGTERM）、正常結束、
     每日重啟、程式錯誤崩潰，各自寫明。
  2. 每分鐘把「還活著」寫進 run_state.json。被硬砍（主機斷電、記憶體不足、強制停止）時
     程式來不及留話，所以改由下次開機看這個檔，補一行「上次最後活到幾點、沒有留下停止紀錄」。

這是診斷用的輔助功能：任何一步失敗都只能略過，絕對不能影響機器人啟動或停止。
"""
import datetime
import json
import os
import signal
import sys
import threading
import time

from logger_config import log

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
STATE_PATH = os.path.join(BASE_DIR, "run_state.json")
LOG_PATH = "bot.log"          # 與 logger_config 相同（相對於工作目錄）
HEARTBEAT_SECONDS = 60
TAIWAN = datetime.timezone(datetime.timedelta(hours=8))

_lock = threading.RLock()     # 訊號處理函式可能打斷正在存檔的主執行緒，所以要可重入
_state: dict = {}             # 空的代表還沒 start()，此時 mark() 什麼都不做


def _tw(ts: float) -> str:
    return datetime.datetime.fromtimestamp(ts, TAIWAN).strftime("%Y-%m-%d %H:%M:%S")


def _duration(seconds: float) -> str:
    minutes = int(max(0, seconds) // 60)
    if minutes < 1:
        return "不到 1 分鐘"
    if minutes < 60:
        return f"{minutes} 分鐘"
    return f"{minutes // 60} 小時 {minutes % 60} 分鐘"


def _rss_mb():
    """目前用掉的記憶體（MB）；讀不到就回 None（例如 Windows 本機）。"""
    try:
        with open("/proc/self/statm", encoding="ascii") as f:
            pages = int(f.read().split()[1])
        return round(pages * os.sysconf("SC_PAGE_SIZE") / 1048576, 1)
    except Exception:
        return None


def _save() -> None:
    try:
        tmp = STATE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_state, f, ensure_ascii=False)
        os.replace(tmp, STATE_PATH)
    except Exception:
        pass


def _write_line(message: str) -> None:
    """不經過 logging、直接接在 bot.log 後面。

    訊號處理函式會打斷正在執行的程式碼：如果剛好打斷 logging 寫檔，再呼叫一次 logging
    會丟出 reentrant call 錯誤，那行就沒了。os.write 沒有這個問題。
    """
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    data = f"[{stamp}] [WARNING] {message}\n".encode("utf-8")
    try:
        fd = os.open(LOG_PATH, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
    except OSError:
        pass
    try:
        os.write(2, data)
    except OSError:
        pass


def describe_previous(prev, now: float) -> str:
    """把上一次執行留下的狀態寫成一句話（開機時記進 log）。"""
    if not isinstance(prev, dict) or not isinstance(prev.get("alive"), (int, float)):
        return "沒有上一次的執行紀錄（第一次啟用）"
    ended = prev.get("ended")
    if ended:
        ended_at = prev.get("ended_at") or prev["alive"]
        return f"上次停止：台灣時間 {_tw(ended_at)}｜原因：{ended}｜停了 {_duration(now - ended_at)}"
    rss = prev.get("rss_mb")
    memory = f"、當時記憶體 {rss} MB" if rss else ""
    return (
        f"上次沒有留下停止紀錄：最後活到台灣時間 {_tw(prev['alive'])}（誤差 1 分鐘內{memory}），"
        f"停了 {_duration(now - prev['alive'])}。代表是被硬砍的（主機重開或斷電、記憶體不足、面板強制停止）"
    )


def mark(reason: str, announce: bool = True) -> None:
    """記下這次為什麼停。只認第一次：重啟流程最後也會走到「正常結束」，不能蓋掉真正的原因。"""
    try:
        with _lock:
            if not _state or _state.get("ended"):
                return
            _state["ended"] = reason
            _state["ended_at"] = time.time()
            _save()
        if announce:
            log.warning(f"🛑 [停止紀錄] {reason}")
    except Exception:
        pass


def _on_sigterm(signum, frame) -> None:
    reason = "收到停止訊號 SIGTERM（主機或面板要求關閉，不是程式錯誤）"
    if not _state.get("ended"):
        _write_line(f"🛑 [停止紀錄] {reason}")
        mark(reason, announce=False)
    # 記完就照原本的方式結束（跟沒裝這個處理函式時一樣），不改變面板看到的結果
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    os.kill(os.getpid(), signal.SIGTERM)


def _heartbeat() -> None:
    while True:
        time.sleep(HEARTBEAT_SECONDS)
        with _lock:
            if _state.get("ended"):
                return
            _state["alive"] = time.time()
            _state["rss_mb"] = _rss_mb()
            _save()


def start() -> None:
    """在 bot.run() 之前呼叫一次：回報上次怎麼停的，並開始記錄這一次。"""
    try:
        now = time.time()
        try:
            with open(STATE_PATH, encoding="utf-8") as f:
                prev = json.load(f)
        except (OSError, ValueError):
            prev = None
        message = f"🧾 [停止紀錄] {describe_previous(prev, now)}"
        if isinstance(prev, dict) and prev.get("alive") and not prev.get("ended"):
            log.warning(message)
        else:
            log.info(message)

        with _lock:
            _state.clear()
            _state.update(pid=os.getpid(), started=now, alive=now, rss_mb=_rss_mb())
            _save()
        if sys.platform != "win32":
            signal.signal(signal.SIGTERM, _on_sigterm)
        threading.Thread(target=_heartbeat, name="exit-log-heartbeat", daemon=True).start()
    except Exception as e:
        log.warning(f"⚠️ [停止紀錄] 啟用失敗（不影響機器人）：{type(e).__name__}: {e}")
