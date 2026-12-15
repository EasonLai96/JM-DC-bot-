# -*- coding: utf-8 -*-
"""nhentai 下載：任一頁失敗時，其他頁必須一起停下，暫存資料夾也要清掉。

以前用 asyncio.gather，一頁失敗就直接把錯誤丟給使用者，但其餘幾百頁仍在背景下載，
繼續佔用全域 CDN 時段好幾分鐘；使用者重送時就變成兩份同時下載。
"""
import asyncio
import os

import pytest

from cogs import nhentai


class _FakeResponse:
    def __init__(self, status, body=b"x"):
        self.status = status
        self.headers = {}
        self._body = body
        self.content = self

    async def iter_chunked(self, _size):
        yield self._body


class _FakeGet:
    def __init__(self, session, url):
        self.session, self.url = session, url

    async def __aenter__(self):
        s = self.session
        s.started += 1
        s.active += 1
        try:
            if self.url.endswith("/3.jpg"):
                return _FakeResponse(404)
            await asyncio.sleep(0.05)           # 其他頁下載得比較慢
            return _FakeResponse(200)
        finally:
            s.active -= 1

    async def __aexit__(self, *exc):
        return False


class _FakeSession:
    def __init__(self):
        self.started = 0
        self.active = 0

    def get(self, url):
        return _FakeGet(self, url)


@pytest.fixture
def cog(monkeypatch):
    monkeypatch.setattr(nhentai, "PAGE_REQUEST_INTERVAL_SECONDS", 0.0)
    monkeypatch.setattr(nhentai, "PAGE_DOWNLOAD_CONCURRENCY", 4)
    monkeypatch.setattr(nhentai, "CDN_NEXT_REQUEST_AT", 0.0)
    session = _FakeSession()
    obj = nhentai.NhentaiCog.__new__(nhentai.NhentaiCog)

    async def _get_session():
        return session

    obj._get_session = _get_session
    obj.fake_session = session
    return obj


def test_one_failed_page_stops_the_rest(cog, monkeypatch, tmp_path):
    created = []
    real_mkdtemp = nhentai.tempfile.mkdtemp

    def tracking_mkdtemp(*a, **kw):
        kw["dir"] = str(tmp_path)
        path = real_mkdtemp(*a, **kw)
        created.append(path)
        return path

    monkeypatch.setattr(nhentai.tempfile, "mkdtemp", tracking_mkdtemp)
    data = {"pages": [{"path": f"galleries/1/{i}.jpg"} for i in range(1, 41)]}

    async def scenario():
        with pytest.raises(RuntimeError):
            await cog._download_pdf(data, "123")
        started_at_failure = cog.fake_session.started
        await asyncio.sleep(0.3)            # 給任何殘留的背景任務時間「冒出來」
        return started_at_failure, cog.fake_session.started, cog.fake_session.active

    at_failure, later, active = asyncio.run(scenario())
    assert active == 0, "失敗後仍有頁面在背景下載"
    assert later == at_failure, f"失敗後又開始下載了 {later - at_failure} 頁"
    assert created and not os.path.exists(created[0]), "暫存資料夾沒有被清掉"
