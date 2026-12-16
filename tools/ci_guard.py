# -*- coding: utf-8 -*-
"""CI 安全檢查：repo 是公開的，憑證與玩家資料絕對不能被追蹤。

本機的 .git/hooks/pre-commit 只在「自己的電腦」上有效（hook 不會跟著 repo 走），
在 GitHub 網頁上直接改檔、或別台電腦 commit 時都擋不到。這支腳本在 CI 裡對
「所有被追蹤的檔案」做同樣的檢查，任何一項不過就讓 CI 失敗。

用法：
    python tools/ci_guard.py          # 檢查 git ls-files 列出的所有檔案
"""
from __future__ import annotations

import re
import subprocess
import sys
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# ── 1. 不准出現在 repo 裡的路徑（任何層級）────────────────────────────
FORBIDDEN_PATHS = {
    "憑證檔": ["token.env", "token.env.txt", ".env", "*.pem", "*.key", "*.p12", "*.pfx"],
    "玩家資料（含 Discord ID）": ["profile_data/*", "favorites_data/*", "fun_data/*"],
    "執行期資料": [
        "comic_cache.json", "log_channel.json", "global_feedback_channel.json",
        "feedback_settings.json", "restart_flag.json", "cogs/nhentai_download_cache.json",
        "cogs/fixlink_settings.json", "cogs/douyin_settings.json", "cogs/translate_cache.json",
    ],
    "日誌": ["bot.log", "bot.log.*"],
    "伺服器手動備份": ["*.bak-*"],
    "pip 套件／快取": [".local/*", ".cache/*"],
}

# ── 2. 內容掃描：常見憑證的「格式」────────────────────────────────────
SECRET_PATTERNS = {
    "Discord bot token": re.compile(r"\b[MNO][A-Za-z\d_-]{23,27}\.[A-Za-z\d_-]{6}\.[A-Za-z\d_-]{27,40}\b"),
    "環境變數寫死了值": re.compile(
        r"\b(DISCORD_TOKEN|PIXELDRAIN_API_KEY|NHENTAI_API_KEY)\s*=\s*['\"]?[A-Za-z0-9_.\-]{20,}"
    ),
    "nhentai API key": re.compile(r"\bnhk_[A-Za-z0-9_-]{20,}"),
    "Pterodactyl 面板金鑰": re.compile(r"\bptl[ac]_[A-Za-z0-9]{30,}"),
    "GitHub token": re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{50,})"),
    "私鑰": re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
}

BINARY_SUFFIXES = {".ttf", ".otf", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".zip", ".pdf", ".pyc", ".ico"}


def path_problem(path: str) -> str | None:
    name = path.rsplit("/", 1)[-1]
    for reason, patterns in FORBIDDEN_PATHS.items():
        for pat in patterns:
            if pat.endswith("/*"):
                # 資料夾規則：任何層級出現都算（例如 a/profile_data/x.json）
                folder = pat[:-2]
                if path.startswith(folder + "/") or f"/{folder}/" in path:
                    return reason
            elif "/" in pat:
                # 指定路徑的單一檔案（例如 cogs/translate_cache.json）
                if fnmatch(path, pat):
                    return reason
            elif fnmatch(name, pat):
                return reason
    return None


def content_problems(text: str) -> list[str]:
    return [label for label, rx in SECRET_PATTERNS.items() if rx.search(text)]


def tracked_files() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True
    ).stdout
    return [p for p in out.decode("utf-8").split("\0") if p]


def main() -> int:
    # Windows 主控台預設 cp950 印不出 emoji；CI（Linux）本來就是 UTF-8
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    problems = []
    files = tracked_files()
    for path in files:
        reason = path_problem(path)
        if reason:
            problems.append(f"{path}  ← {reason}")
            continue
        if Path(path).suffix.lower() in BINARY_SUFFIXES:
            continue
        file = ROOT / path
        if not file.is_file():
            continue
        text = file.read_text(encoding="utf-8", errors="ignore")
        for label in content_problems(text):
            problems.append(f"{path}  ← 內容含疑似「{label}」")

    if problems:
        print("🚫 安全檢查失敗：以下檔案不該出現在公開 repo：")
        for p in problems:
            print(f"  ✗ {p}")
        print("\n補救：git rm --cached <檔案>（並加進 .gitignore）；若是憑證，請立刻到對應平台作廢重發。")
        return 1
    print(f"✅ 安全檢查通過（{len(files)} 個被追蹤的檔案）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
