from __future__ import annotations

import io

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from tests.conftest import Storage

PICTURES = [
    ("/public/api/v1/avatars/1000", "avatars/1000.png"),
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
    assert first.headers["cache-control"] == "no-cache"

    known = {"If-None-Match": first.headers["etag"]}
    same = client.get(address, headers=known)
    assert (same.status_code, same.content) == (304, b"")
    assert same.headers["etag"] == first.headers["etag"]
    assert same.headers["cache-control"] == first.headers["cache-control"]

    storage.files[key] = b"new"
    changed = client.get(address, headers=known)
    assert (changed.status_code, changed.content) == (200, b"new")


@pytest.mark.parametrize(
    ("address", "key"),
    [*PICTURES, ("/public/api/v1/avatars/136/1000", "avatars/1000.png")],
)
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


def picture(
    size: tuple[int, int],
    file_format: str = "PNG",
    mode: str = "RGB",
    **options: object,
) -> bytes:
    content = io.BytesIO()
    Image.new(mode, size).save(content, file_format, **options)
    return content.getvalue()


def opened(content: bytes) -> Image.Image:
    return Image.open(io.BytesIO(content))


@pytest.mark.parametrize(
    ("original", "max_side", "expected"),
    [
        (picture((256, 256)), 136, (136, 136)),
        (picture((256, 128)), 136, (136, 68)),
        (picture((350, 320), "JPEG"), 256, (256, 234)),
        (picture((80, 60)), 136, (80, 60)),
        (picture((256, 256), mode="P"), 136, (136, 136)),
        (picture((256, 256), mode="I;16"), 136, (136, 136)),
    ],
)
def test_small_avatars_fit_and_keep_their_proportions(
    client: TestClient,
    storage: Storage,
    original: bytes,
    max_side: int,
    expected: tuple[int, int],
) -> None:
    storage.files["avatars/1000.png"] = original
    response = client.get(f"/public/api/v1/avatars/{max_side}/1000")
    assert response.headers["content-type"] == "image/webp"
    assert opened(response.content).size == expected


def test_small_avatars_stay_transparent(client: TestClient, storage: Storage) -> None:
    storage.files["avatars/1000.png"] = picture((256, 256), mode="RGBA")
    small = opened(client.get("/public/api/v1/avatars/136/1000").content)
    assert small.convert("RGBA").getpixel((68, 68))[3] == 0


def test_photos_stay_upright(client: TestClient, storage: Storage) -> None:
    exif = Image.Exif()
    exif[0x0112] = 6  # The camera was turned by 90 degrees
    storage.files["avatars/1000.png"] = picture((200, 100), "JPEG", exif=exif)
    small = opened(client.get("/public/api/v1/avatars/136/1000").content)
    assert small.size == (68, 136)


@pytest.mark.parametrize(
    "original",
    [
        b"not a picture",
        picture((256, 256))[:60],
        picture((256, 256), "BMP"),
        picture((4097, 4096), mode="1"),
        picture(
            (256, 256),
            "GIF",
            save_all=True,
            append_images=[Image.new("RGB", (256, 256), "red")],
        ),
    ],
)
def test_what_cannot_shrink_is_sent_as_it_is(
    client: TestClient,
    storage: Storage,
    original: bytes,
) -> None:
    storage.files["avatars/1000.png"] = original
    response = client.get("/public/api/v1/avatars/136/1000")
    assert (response.status_code, response.content) == (200, original)
    assert response.headers["content-type"] == "image/png"


@pytest.mark.parametrize(
    ("max_side", "cache_control"),
    [(136, "public, max-age=300"), (256, "no-cache")],
)
def test_small_avatars_are_only_sent_again_after_they_changed(
    client: TestClient,
    storage: Storage,
    max_side: int,
    cache_control: str,
) -> None:
    address = f"/public/api/v1/avatars/{max_side}/1000"
    storage.files["avatars/default.png"] = picture((350, 320), "JPEG")
    first = client.get(address)
    assert (first.status_code, first.headers["cache-control"]) == (200, cache_control)

    for etag in (first.headers["etag"], f"W/{first.headers['etag']}"):
        same = client.get(address, headers={"If-None-Match": etag})
        assert (same.status_code, same.content) == (304, b"")
        assert same.headers["etag"] == first.headers["etag"]
        assert same.headers["cache-control"] == cache_control

    storage.files["avatars/1000.png"] = picture((256, 256))
    changed = client.get(address, headers={"If-None-Match": first.headers["etag"]})
    assert opened(changed.content).size == (max_side, max_side)


def test_sizes_are_not_mistaken_for_each_other(
    client: TestClient,
    storage: Storage,
) -> None:
    storage.files["avatars/1000.png"] = picture((256, 256))
    original = client.get("/public/api/v1/avatars/1000").headers["etag"]
    small = client.get("/public/api/v1/avatars/136/1000").headers["etag"]
    for etag, address in [
        (original, "136/1000"),
        (small, "256/1000"),
        (small, "1000"),
    ]:
        response = client.get(
            f"/public/api/v1/avatars/{address}",
            headers={"If-None-Match": etag},
        )
        assert response.status_code == 200


def test_there_are_only_two_small_sizes(client: TestClient, storage: Storage) -> None:
    storage.files["avatars/1000.png"] = picture((256, 256))
    assert client.get("/public/api/v1/avatars/137/1000").status_code == 404
