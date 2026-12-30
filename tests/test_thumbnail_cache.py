from __future__ import annotations

import asyncio
from datetime import datetime
from datetime import UTC
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from app import thumbnails
from app.adapters.s3 import Download
from app.thumbnail_cache import Key
from app.thumbnail_cache import ThumbnailCache
from tests.conftest import Storage
from tests.test_pictures import opened
from tests.test_pictures import picture

ADDRESS = "/public/api/v1/avatars/136/1000"
LONG_AGO = datetime(2023, 1, 1, tzinfo=UTC)


@pytest.fixture
def shrink(monkeypatch: pytest.MonkeyPatch) -> mock.Mock:
    shrink = mock.Mock(side_effect=thumbnails.shrink)
    monkeypatch.setattr(thumbnails, "shrink", shrink)
    return shrink


def test_everybody_gets_the_same_thumbnail(
    client: TestClient,
    storage: Storage,
    shrink: mock.Mock,
) -> None:
    storage.files["avatars/1000.png"] = picture((256, 256))
    first = client.get(ADDRESS)
    second = client.get(ADDRESS)
    assert (second.status_code, second.content) == (200, first.content)
    assert second.headers == first.headers
    assert shrink.call_count == 1
    assert storage.sent == ["avatars/1000.png"]

    known = {"If-None-Match": first.headers["etag"]}
    assert client.get(ADDRESS, headers=known).status_code == 304


def test_players_without_an_avatar_share_a_thumbnail(
    client: TestClient,
    storage: Storage,
    shrink: mock.Mock,
) -> None:
    storage.files["avatars/default.png"] = picture((350, 320))
    for player in range(1000, 1003):
        response = client.get(f"/public/api/v1/avatars/136/{player}")
        assert opened(response.content).size == (136, 124)
    assert shrink.call_count == 1


def test_new_and_deleted_avatars_show_up_right_away(
    client: TestClient,
    storage: Storage,
) -> None:
    storage.files["avatars/default.png"] = picture((10, 10))
    storage.files["avatars/1000.png"] = picture((256, 256))
    old = client.get(ADDRESS)
    storage.files["avatars/1000.png"] = picture((256, 128))
    for headers in ({}, {"If-None-Match": old.headers["etag"]}):
        new = client.get(ADDRESS, headers=headers)
        assert opened(new.content).size == (136, 68)

    # Somebody has the new one, but the thumbnail is made from a newer one by now.
    known = {"If-None-Match": new.headers["etag"]}
    storage.files["avatars/1000.png"] = picture((128, 256))
    client.get(ADDRESS)
    newest = client.get(ADDRESS, headers=known)
    assert opened(newest.content).size == (68, 136)

    del storage.files["avatars/1000.png"]
    assert opened(client.get(ADDRESS).content).size == (10, 10)


def test_a_thumbnail_is_made_once_if_many_ask_at_the_same_time(
    shrink: mock.Mock,
) -> None:
    async def ask() -> None:
        cache = ThumbnailCache(max_bytes=1024 * 1024)
        original = Download(picture((256, 256)), "image/png", '"1"', LONG_AGO)
        key = Key("avatars", "1000.png", 136)
        made = await asyncio.gather(*(cache.make(key, original) for _ in range(20)))
        assert len({thumbnail.content for thumbnail in made}) == 1

    asyncio.run(ask())
    assert shrink.call_count == 1


def test_the_ones_nobody_asks_for_go_first(shrink: mock.Mock) -> None:
    shrink.side_effect = lambda original, max_side: original

    async def fill() -> None:
        cache = ThumbnailCache(max_bytes=30)
        keys = [Key("avatars", f"{player}.png", 136) for player in range(4)]

        async def make(key: Key, size: int, etag: str) -> None:
            await cache.make(key, Download(b"x" * size, "image/png", etag, LONG_AGO))

        for key in keys[:3]:
            await make(key, 10, '"1"')
        cache.get(keys[0])
        await make(keys[3], 10, '"1"')
        assert [cache.get(key) is not None for key in keys] == [True, False, True, True]

        # A new version takes the place of the old one.
        await make(keys[0], 5, '"2"')
        await make(keys[1], 5, '"1"')
        assert all(cache.get(key) for key in keys)

        # It doesn't fit at all.
        await make(keys[0], 31, '"3"')
        assert not any(cache.get(key) for key in keys)

    asyncio.run(fill())
