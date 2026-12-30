from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from tests.conftest import Cloudflare
from tests.conftest import Database
from tests.conftest import Storage
from tests.conftest import UploadStorage
from tests.test_avatar_changes import ADDRESS
from tests.test_avatar_changes import AUTHORIZATION
from tests.test_avatar_changes import picture
from tests.test_avatar_changes import upload

PUBLIC = "/public/api/v1/avatars/"
FOR_CLOUDFLARE = "cloudflare-cdn-cache-control"


@pytest.fixture(autouse=True)
def avatars(storage: Storage) -> None:
    storage.files["avatars/default.png"] = picture((10, 10))
    storage.files["avatars/1001.png"] = picture((20, 20))


@pytest.mark.parametrize("path", ["1001", "136/1001", "256/1001", "1002", "136/1002"])
def test_cloudflare_keeps_what_a_change_clears(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    cloudflare: Cloudflare,
    path: str,
) -> None:
    player = int(path.split("/")[-1])
    database.avatar_upload_ids[player] = None
    kept = client.get(PUBLIC + path)
    assert kept.status_code == 200
    assert kept.headers[FOR_CLOUDFLARE] == "public, max-age=31536000"
    assert "max-age=31536000" not in kept.headers["cache-control"]

    address = f"/api/v1/users/{player}/avatar"
    assert upload(client, picture((30, 30)), address).status_code == 200
    assert ("files", f"https://a.akatsuki.gg/{path}") in cloudflare.cleared
    assert ("files", f"http://a.akatsuki.gg/{path}") in cloudflare.cleared

    cloudflare.cleared.clear()
    assert client.delete(address, headers=AUTHORIZATION).status_code == 204
    assert ("tags", kept.headers["cache-tag"]) in cloudflare.cleared


@pytest.mark.parametrize(
    "path",
    [
        "1001.png",
        "01001",
        "136/01001",
        "0136/1001",
        "137/1001",
        "1/2/1001",
        "default.png",
        "nobody",
        "9" * 5000,
    ],
)
def test_cloudflare_keeps_no_unusual_addresses(client: TestClient, path: str) -> None:
    response = client.get(PUBLIC + path)
    assert response.status_code < 500
    assert response.headers[FOR_CLOUDFLARE] == "no-store"


@pytest.mark.parametrize("name", ["Origin", "Forwarded", "X-Forwarded-Host"])
def test_cloudflare_keeps_no_copies_that_a_change_would_miss(
    client: TestClient,
    name: str,
) -> None:
    for path in ("1001", "136/1001"):
        response = client.get(PUBLIC + path, headers={name: "example.com"})
        assert response.status_code == 200
        assert response.headers[FOR_CLOUDFLARE] == "no-store"


def test_cloudflare_keeps_no_failures(client: TestClient, storage: Storage) -> None:
    storage.broken = True
    for path in ("1001", "136/1001"):
        response = client.get(PUBLIC + path)
        assert response.status_code == 503
        assert response.headers[FOR_CLOUDFLARE] == "no-store"


def test_cloudflare_keeps_nothing_while_the_default_avatar_is_missing(
    client: TestClient,
    storage: Storage,
) -> None:
    del storage.files["avatars/default.png"]
    for path in ("1002", "136/1002"):
        response = client.get(PUBLIC + path)
        assert response.status_code == 404
        assert response.headers[FOR_CLOUDFLARE] == "no-store"


@pytest.mark.parametrize(
    ("uploads", "cleared"),
    [
        (100, {f"media.akatsuki.gg/uploads/{number}/" for number in range(100)}),
        # Everybody's, as there are too many for one request
        (101, {"media.akatsuki.gg/uploads/"}),
    ],
)
def test_removing_clears_every_avatar_the_player_had(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    cloudflare: Cloudflare,
    uploads: int,
    cleared: set[str],
) -> None:
    upload(client, picture((10, 10)))
    (row,) = database.uploads
    database.uploads[:] = [{**row, "id": str(number)} for number in range(uploads)]
    assert client.delete(ADDRESS, headers=AUTHORIZATION).status_code == 204
    assert {item for kind, item in cloudflare.cleared if kind == "prefixes"} == cleared


def test_a_change_can_be_tried_again_if_cloudflare_fails(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    cloudflare: Cloudflare,
) -> None:
    cloudflare.refused_kind = "files"
    assert upload(client, picture((10, 10))).status_code == 503
    cloudflare.refused_kind = None
    assert upload(client, picture((10, 10))).status_code == 200


@pytest.mark.parametrize("kind", ["prefixes", "tags"])
def test_a_removal_can_be_tried_again_if_cloudflare_fails(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    cloudflare: Cloudflare,
    storage: Storage,
    kind: str,
) -> None:
    upload(client, picture((10, 10)))
    cloudflare.refused_kind = kind
    assert client.delete(ADDRESS, headers=AUTHORIZATION).status_code == 503
    assert "avatars/1001.png" not in storage.files
    assert not [name for name in upload_storage.files if name.startswith("public/")]
    cloudflare.refused_kind = None
    cloudflare.cleared.clear()
    assert client.delete(ADDRESS, headers=AUTHORIZATION).status_code == 204
    assert {kind for kind, _ in cloudflare.cleared} == {"prefixes", "tags"}
    assert database.avatar_upload_ids == {1001: None}
