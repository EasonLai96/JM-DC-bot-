# -*- coding: utf-8 -*-
"""
娛樂功能共用的 JSON 儲存層（stock / fortune / soup / xiuxian / repeater / gacha）。

設計重點（吸取 profile_store 審查時發現的教訓）：
  · 讀檔失敗「絕不」當成空資料繼續 —— 先把壞檔另存成 .corrupt-<時間>，
    之後這個 store 進入唯讀保護，任何寫入都會被拒絕，避免一次寫回就清空所有人的資料。
  · 寫檔一律 tmp → flush → fsync → os.replace，容器被砍也不會留下半截 JSON。
  · 每天第一次覆蓋前留一份快照，只保留最近 BACKUP_KEEP 份。
  · edit() 在「副本」上修改，區塊內丟例外時什麼都不會寫入（交易語意）。
"""
import os
import json
import time
import copy
import shutil
import asyncio
import datetime
import contextlib

from config import current_dir
from logger_config import log

FUN_DIR = os.path.join(current_dir, "fun_data")
BACKUP_DIR = os.path.join(FUN_DIR, "backups")
BACKUP_KEEP = 7

# 台灣沒有日光節約時間，用固定 +8 不必依賴容器裡有沒有 tzdata
TW = datetime.timezone(datetime.timedelta(hours=8))


def tw_now() -> datetime.datetime:
    return datetime.datetime.now(TW)


def tw_today() -> str:
    return tw_now().strftime("%Y-%m-%d")


class StoreUnavailable(RuntimeError):
    """資料檔損毀而被鎖成唯讀；呼叫端應該回覆使用者「暫時無法使用」。"""


class JsonStore:
    def __init__(self, filename: str):
        self.filename = filename
        self.path = os.path.join(FUN_DIR, filename)
        self.lock = asyncio.Lock()
        self._data = None
        self._broken = False
        self._last_backup_day = None

    # ---------- 內部 ----------
    def _load(self) -> dict:
        if self._broken:
            raise StoreUnavailable(f"{self.filename} 先前讀取失敗，已鎖定為唯讀保護")
        if self._data is not None:
            return self._data
        if not os.path.exists(self.path):
            self._data = {}
            return self._data
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                raise ValueError("最外層不是 JSON 物件")
        except Exception as e:
            self._broken = True
            keep = f"{self.path}.corrupt-{int(time.time())}"
            try:
                shutil.copy2(self.path, keep)
            except OSError:
                keep = "（另存失敗）"
            log.error(f"❌ [FunStore] 讀取 {self.filename} 失敗，已鎖定唯讀並另存 {keep}: {e!r}")
            raise StoreUnavailable(f"{self.filename} 讀取失敗") from e
        self._data = data
        return data

    def _daily_backup(self) -> None:
        today = tw_today()
        if self._last_backup_day == today or not os.path.exists(self.path):
            return
        self._last_backup_day = today
        try:
            os.makedirs(BACKUP_DIR, exist_ok=True)
            stem = os.path.splitext(self.filename)[0]
            snap = os.path.join(BACKUP_DIR, f"{stem}-{today}.json")
            if not os.path.exists(snap):
                shutil.copy2(self.path, snap)
            olds = sorted(n for n in os.listdir(BACKUP_DIR)
                          if n.startswith(stem + "-") and n.endswith(".json"))
            for name in olds[:-BACKUP_KEEP]:
                try:
                    os.remove(os.path.join(BACKUP_DIR, name))
                except OSError:
                    pass
        except Exception as e:
            log.warning(f"⚠️ [FunStore] {self.filename} 每日快照失敗（不影響存檔）: {e!r}")

    def _save(self, data: dict) -> None:
        os.makedirs(FUN_DIR, exist_ok=True)
        self._daily_backup()
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    # ---------- 對外 API ----------
    @contextlib.asynccontextmanager
    async def edit(self):
        """async with store.edit() as data: ...  區塊正常結束才寫檔。"""
        async with self.lock:
            work = copy.deepcopy(self._load())
            yield work
            self._save(work)
            self._data = work

    async def read(self) -> dict:
        """回傳整份資料的深拷貝（唯讀用途）。"""
        async with self.lock:
            return copy.deepcopy(self._load())


async def reply_store_error(interaction) -> None:
    """統一的「資料檔暫時無法使用」回覆。"""
    text = "⚠️ 這個功能的資料檔暫時無法讀取，已自動保護起來避免資料遺失，請通知開發者。"
    try:
        if interaction.response.is_done():
            await interaction.followup.send(text, ephemeral=True)
        else:
            await interaction.response.send_message(text, ephemeral=True)
    except Exception:
        pass
