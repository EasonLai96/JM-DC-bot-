# -*- coding: utf-8 -*-
"""Facebook 連結預覽（2026-12-16 使用者回報 facebook.com/share/p/... 沒有預覽）。

貼文類網址改寫成 facebed.com（保留路徑與參數）；個人頁、首頁、Marketplace、fb.watch 不動。
"""
import pytest

from cogs import fixlink

ALL_ON = {k: True for k in fixlink.PLATFORMS}


@pytest.mark.parametrize(
    "url, expected",
    [
        ("https://www.facebook.com/share/p/1D2eoNSfZa/", "https://facebed.com/share/p/1D2eoNSfZa/"),
        ("https://www.facebook.com/share/p/1D2eoNSfZa/?mibextid=wwXIfr",
         "https://facebed.com/share/p/1D2eoNSfZa/?mibextid=wwXIfr"),
        ("https://m.facebook.com/share/r/1AbCdEf/", "https://facebed.com/share/r/1AbCdEf/"),
        ("https://web.facebook.com/share/v/1AbCdEf/", "https://facebed.com/share/v/1AbCdEf/"),
        ("https://facebook.com/share/1AbCdEf/", "https://facebed.com/share/1AbCdEf/"),
        ("https://www.facebook.com/groups/261947777780256/posts/2127661054542243/",
         "https://facebed.com/groups/261947777780256/posts/2127661054542243/"),
        ("https://www.facebook.com/groups/some.group/permalink/123/",
         "https://facebed.com/groups/some.group/permalink/123/"),
        ("https://www.facebook.com/some.page/posts/pfbid0abc", "https://facebed.com/some.page/posts/pfbid0abc"),
        ("https://www.facebook.com/some.page/videos/123/", "https://facebed.com/some.page/videos/123/"),
        ("https://www.facebook.com/some.page/photos/a.1/2/", "https://facebed.com/some.page/photos/a.1/2/"),
        ("https://www.facebook.com/reel/123456789", "https://facebed.com/reel/123456789"),
        ("https://www.facebook.com/watch/?v=123", "https://facebed.com/watch/?v=123"),
        ("https://www.facebook.com/watch?v=123", "https://facebed.com/watch?v=123"),
        ("https://www.facebook.com/permalink.php?story_fbid=1&id=2",
         "https://facebed.com/permalink.php?story_fbid=1&id=2"),
        ("https://www.facebook.com/story.php?story_fbid=1&id=2", "https://facebed.com/story.php?story_fbid=1&id=2"),
        ("https://www.facebook.com/photo/?fbid=1&set=a.2", "https://facebed.com/photo/?fbid=1&set=a.2"),
        ("https://www.facebook.com/photo.php?fbid=1", "https://facebed.com/photo.php?fbid=1"),
        ("https://www.facebook.com/media/set/?set=a.1", "https://facebed.com/media/set/?set=a.1"),
    ],
)
def test_facebook_post_links_are_rewritten(url, expected):
    fixes = fixlink._find_and_fix_links_sync(f"看這篇 {url} 好笑", ALL_ON)
    assert [(o, f, k, t) for o, f, k, t in fixes] == [(url, expected, "facebook", False)]


@pytest.mark.parametrize(
    "url",
    [
        "https://www.facebook.com/",
        "https://www.facebook.com/zuck",
        "https://www.facebook.com/profile.php?id=4",
        "https://www.facebook.com/groups/some.group",
        "https://www.facebook.com/marketplace/item/123/",
        "https://fb.watch/abcDEF/",
        "https://notfacebook.com/share/p/1D2eoNSfZa/",
    ],
)
def test_facebook_non_post_links_are_left_alone(url):
    assert fixlink._find_and_fix_links_sync(url, ALL_ON) == []


def test_facebook_cjk_punctuation_and_spoiler():
    fixes = fixlink._find_and_fix_links_sync("https://www.facebook.com/share/p/1D2eoNSfZa/，超好笑", ALL_ON)
    assert fixes[0][1] == "https://facebed.com/share/p/1D2eoNSfZa/"
    assert fixlink._find_and_fix_links_sync("||https://www.facebook.com/share/p/1D2eoNSfZa/||", ALL_ON) == []


def test_facebook_respects_guild_switch_and_defaults_on():
    url = "https://www.facebook.com/share/p/1D2eoNSfZa/"
    assert fixlink._find_and_fix_links_sync(url, {**ALL_ON, "facebook": False}) == []
    # 沒設定過的伺服器（包含升級前就存在的設定檔）預設開啟
    assert fixlink.get_guild_settings({"1": {"twitter": False}}, 1)["facebook"] is True
    # 設定面板的下拉選單最多 25 個選項
    assert len(fixlink.PLATFORMS) <= 25
    assert "Facebook" in fixlink.SUPPORTED_LABELS


def test_facebook_reply_format():
    fixes = fixlink._find_and_fix_links_sync("https://www.facebook.com/share/p/1D2eoNSfZa/", ALL_ON)
    assert fixlink.build_fix_reply(fixes) == (
        "[Facebook](<https://www.facebook.com/share/p/1D2eoNSfZa/>) • "
        "[Facebed](https://facebed.com/share/p/1D2eoNSfZa/)"
    )
