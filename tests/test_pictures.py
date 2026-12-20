from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.conftest import Storage

PICTURES = [
    ("/public/api/v1/avatars/1000", "avatars/1000.png"),
    ("/public/api/v1/clan-icons/1.png", "clan-icons/1.png"),
    ("/public/api/v1/profile-backgrounds/1000.gif", "profile-backgrounds/1000.gif"),
]


@pytest.mark.parametrize(("address", "key"), PICTURES)
def test_pictures_are_only_sent_again_after_they_changed(
    client: TestClient,
    storage: Storage,
    address: str,
    key: str,
) -> None:
    storage.files[key] = b"old"
    first = client.get(address)
    assert (first.status_code, first.content) == (200, b"old")
    assert "stale-while-revalidate" in first.headers["cache-control"]

    known = {"If-None-Match": first.headers["etag"]}
    same = client.get(address, headers=known)
    assert (same.status_code, same.content) == (304, b"")
    assert same.headers["etag"] == first.headers["etag"]
    assert same.headers["cache-control"] == first.headers["cache-control"]

    storage.files[key] = b"new"
    changed = client.get(address, headers=known)
    assert (changed.status_code, changed.content) == (200, b"new")


@pytest.mark.parametrize(("address", "key"), PICTURES)
def test_failures_are_not_kept(
    client: TestClient,
    storage: Storage,
    address: str,
    key: str,
) -> None:
    storage.files = {key: b"mine", "avatars/default.png": b"default"}
    storage.broken = True
    response = client.get(address)
    assert (response.status_code, response.content) == (503, b"")
    assert response.headers["cache-control"] == "no-store"


def test_players_without_an_avatar_have_the_default_one(
    client: TestClient,
    storage: Storage,
) -> None:
    storage.files["avatars/default.png"] = b"default"
    first = client.get("/public/api/v1/avatars/1000")
    assert (first.status_code, first.content) == (200, b"default")

    known = {"If-None-Match": first.headers["etag"]}
    assert client.get("/public/api/v1/avatars/1000", headers=known).status_code == 304

    storage.files["avatars/1000.png"] = b"mine"
    assert client.get("/public/api/v1/avatars/1000", headers=known).content == b"mine"


@pytest.mark.parametrize(
    "address",
    [
        "/public/api/v1/clan-icons/1.png",
        "/public/api/v1/profile-backgrounds/1000.gif",
        "/public/api/v1/avatars/a%2Fb",
    ],
)
def test_what_does_not_exist_is_not_found(
    client: TestClient,
    storage: Storage,
    address: str,
) -> None:
    assert client.get(address).status_code == 404
