from __future__ import annotations

import asyncio
import hashlib
import io
import struct
from collections.abc import Awaitable

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import ExifTags
from PIL import Image
from PIL import ImageCms

from app import pictures
from app.api.authorization import AdminAuthorization
from app.repositories import locks
from app.usecases import avatars
from app.usecases import uploads
from app.usecases.uploads import Uploader
from tests.conftest import Database
from tests.conftest import Storage
from tests.conftest import UploadStorage

TURNED_RIGHT = 6
SRGB_PROFILE = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def picture(size: tuple[int, int], format: str = "PNG", **options: object) -> bytes:
    content = io.BytesIO()
    Image.new("RGB", size, "red").save(content, format, **options)
    return content.getvalue()


def without_its_palette(png: bytes) -> bytes:
    # A part of a PNG is its length, its name, the content and a checksum.
    start = png.index(b"PLTE") - 4
    (length,) = struct.unpack_from(">I", png, start)
    return png[:start] + png[start + 12 + length :]


def picture_with_a_palette() -> bytes:
    content = io.BytesIO()
    Image.new("P", (10, 10)).save(content, "PNG")
    return content.getvalue()


PLAYER = 1001
ADDRESS = f"/api/v1/users/{PLAYER}/avatar"
AUTHORIZATION = {"X-Api-Key": "test"}


@pytest.fixture(autouse=True)
def game_storage(storage: Storage) -> Storage:
    """Has the copies that the game shows."""
    return storage


def upload(
    client: TestClient,
    content: bytes,
    address: str = ADDRESS,
    api_key: str = "test",
    **changes: str,
) -> httpx.Response:
    return client.put(
        address,
        data={"ip_address": "2001:db8::1", "user_agent": "Firefox", **changes},
        files={"file": content},
        headers={"X-Api-Key": api_key},
    )


def test_an_avatar_is_stored_in_all_sizes_and_recorded(
    client: TestClient,
    upload_storage: UploadStorage,
    game_storage: Storage,
    database: Database,
) -> None:
    content = picture((1000, 500), "JPEG")
    response = upload(client, content)
    assert response.status_code == 200
    upload_id = response.json()["upload_id"]

    for size in (136, 256):
        file = upload_storage.files[f"public/uploads/{upload_id}/{size}.webp"]
        with Image.open(io.BytesIO(file["Body"])) as resized:
            assert (resized.format, resized.size) == ("WEBP", (size, size))
        assert file["ContentType"] == "image/webp"
        assert "immutable" in file["CacheControl"]

    with Image.open(io.BytesIO(game_storage.files["avatars/1001.png"])) as for_game:
        assert (for_game.format, for_game.size) == ("PNG", (256, 256))

    assert database.avatar_upload_ids == {PLAYER: upload_id}
    (row,) = database.uploads
    assert upload_storage.files[f"originals/{upload_id}"]["Body"] == content
    assert len(upload_storage.files) == 3
    assert row == {
        "id": upload_id,
        "type": "avatar",
        "uploaded_by_user_id": 1001,
        "ip_address": "2001:db8::1",
        "user_agent": "Firefox",
        "original_sha256": hashlib.sha256(content).hexdigest(),
        "original_format": "jpeg",
        "original_bytes": len(content),
        "original_width": 1000,
        "original_height": 500,
    }


def test_the_same_picture_twice_is_two_uploads(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    content = picture((10, 10))
    ids = {upload(client, content).json()["upload_id"] for _ in range(2)}
    assert len(ids) == 2
    assert {row["id"] for row in database.uploads} == ids


def public_size(
    client: TestClient,
    upload_storage: UploadStorage,
    content: bytes,
) -> Image.Image:
    response = upload(client, content)
    assert response.status_code == 200
    file = upload_storage.files[
        f"public/uploads/{response.json()['upload_id']}/256.webp"
    ]
    return Image.open(io.BytesIO(file["Body"]))


def test_public_sizes_are_upright(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    # The width is a text, which Pillow's own function for turning photos fails on.
    text, number = 2, 3
    exif = b"Exif\0\0II*\0" + struct.pack(
        "<IHHHI4sHHIII",
        8,
        2,
        *(ExifTags.Base.ImageWidth, text, 4, b"wide"),
        *(ExifTags.Base.Orientation, number, 1, TURNED_RIGHT),
        0,
    )
    left_is_blue = Image.new("RGB", (100, 100), "red")
    left_is_blue.paste("blue", (0, 0, 50, 100))
    photo = io.BytesIO()
    left_is_blue.save(photo, "JPEG", exif=exif)
    public = public_size(client, upload_storage, photo.getvalue()).convert("RGB")
    top, bottom = public.getpixel((50, 10)), public.getpixel((50, 90))
    assert top[2] > 200 > 50 > top[0]
    assert bottom[0] > 200 > 50 > bottom[2]


@pytest.mark.parametrize(
    ("size", "side"),
    [((71, 78), 71), ((300, 100), 100), ((1000, 500), 256), ((4096, 1), 1)],
)
def test_public_sizes_are_the_middle_of_the_picture(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    size: tuple[int, int],
    side: int,
) -> None:
    middle = Image.new("RGB", size, "blue")
    shorter = min(size)
    left, top = (size[0] - shorter) // 2, (size[1] - shorter) // 2
    middle.paste("red", (left, top, left + shorter, top + shorter))
    content = io.BytesIO()
    middle.save(content, "PNG")
    public = public_size(client, upload_storage, content.getvalue()).convert("RGB")
    assert public.size == (side, side)
    # Nothing of the blue edges
    assert public.getchannel("R").getextrema()[0] > 240


def test_pixel_art_stays_exact(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    art = Image.new("RGBA", (64, 64))
    for x in range(0, 64, 4):
        for y in range(0, 64, 4):
            colour = ("orange", "black", "white", (0, 0, 0, 0))[(x * y + x) // 4 % 4]
            art.paste(colour, (x, y, x + 4, y + 4))
    content = io.BytesIO()
    art.save(content, "PNG")
    public = public_size(client, upload_storage, content.getvalue()).convert("RGBA")
    empty = Image.new("RGBA", art.size)
    assert (
        Image.alpha_composite(empty, public).tobytes()
        == Image.alpha_composite(empty, art).tobytes()
    )


def test_public_sizes_have_nothing_else_from_the_file(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    exif = Image.Exif()
    exif[ExifTags.Base.Make] = "SECRET"
    for photo in (
        picture((200, 100), "JPEG", exif=exif, icc_profile=b"SECRET" * 99),
        picture((200, 100), "WEBP", exif=exif, icc_profile=b"SECRET" * 99),
        picture((200, 100), "JPEG", icc_profile=SRGB_PROFILE + b"SECRET"),
    ):
        assert b"SECRET" in photo
        public = public_size(client, upload_storage, photo)
        assert not {"exif", "icc_profile", "xmp"} & public.info.keys()
    for name, file in upload_storage.files.items():
        if name.startswith("public/"):
            assert b"SECRET" not in file["Body"]


@pytest.mark.parametrize(
    ("image", "colour"),
    [
        (Image.new("I;16", (50, 50), 64 * 256), (64, 64, 64)),
        (Image.new("L", (50, 50), 64), (64, 64, 64)),
        (Image.new("LA", (50, 50), (64, 128)), (64, 64, 64, 128)),
        (Image.new("RGBA", (50, 50), (200, 0, 0, 128)), (200, 0, 0, 128)),
        (Image.new("RGB", (50, 50), (200, 0, 0)).quantize(), (200, 0, 0)),
        (Image.new("1", (50, 50), 1), (255, 255, 255)),
    ],
    ids=["16 bits", "gray", "gray and clear", "clear", "palette", "1 bit"],
)
def test_colours_stay_the_same(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    image: Image.Image,
    colour: tuple[int, ...],
) -> None:
    content = io.BytesIO()
    image.save(content, "PNG")
    public = public_size(client, upload_storage, content.getvalue())
    shown = public.getpixel((25, 25))
    assert len(shown) == len(colour)
    assert all(abs(is_ - was) <= 4 for is_, was in zip(shown, colour, strict=True))


def test_missing_user_agents_are_fine(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    assert upload(client, picture((10, 10)), user_agent="").status_code == 200
    assert database.uploads[0]["user_agent"] == ""


@pytest.mark.parametrize("player", [2**31, 0, -1])
def test_ids_that_no_player_can_have_are_refused_first(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    player: int,
) -> None:
    response = upload(client, picture((10, 10)), f"/api/v1/users/{player}/avatar")
    assert response.status_code == 422
    assert not upload_storage.files


@pytest.mark.parametrize("ip_address", ["fe80::1%" + "a" * 60, "localhost"])
def test_addresses_that_the_table_cannot_have_are_refused_first(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    ip_address: str,
) -> None:
    response = upload(client, picture((10, 10)), ip_address=ip_address)
    assert response.status_code == 422
    assert not upload_storage.files


def photo_with_a_second_picture() -> bytes:
    content = io.BytesIO()
    Image.new("RGB", (20, 10), "red").save(
        content,
        "MPO",
        save_all=True,
        append_images=[Image.new("RGB", (20, 10), "blue")],
    )
    return content.getvalue()


def test_photos_with_several_pictures_are_jpegs(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    assert upload(client, photo_with_a_second_picture()).status_code == 200
    (row,) = database.uploads
    assert row["original_format"] == "jpeg"
    original = upload_storage.files[f"originals/{row['id']}"]
    assert original["ContentType"] == "image/jpeg"


@pytest.mark.parametrize(
    ("content", "code"),
    [
        (b"<svg></svg>", "not_a_picture"),
        (b"", "not_a_picture"),
        (picture((300, 300))[:200], "not_a_picture"),
        (without_its_palette(picture_with_a_palette()), "not_a_picture"),
        (picture((pictures.MAX_SIDE + 1, 1)), "too_big"),
        (picture((4000, 3001)), "too_big"),
        (picture((10, 10)) + bytes(pictures.MAX_BYTES), "too_big"),
        (
            picture((10, 10), "JPEG")
            + pictures.JPEG_SCAN_MARKER * pictures.MAX_JPEG_SCANS,
            "too_big",
        ),
        (
            photo_with_a_second_picture()
            + pictures.JPEG_SCAN_MARKER * pictures.MAX_JPEG_SCANS,
            "too_big",
        ),
    ],
    ids=[
        "svg",
        "empty",
        "cut off",
        "no palette",
        "too wide",
        "too many pixels",
        "file",
        "scans",
        "scans of several pictures",
    ],
)
def test_files_that_cannot_be_used_are_refused(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    content: bytes,
    code: str,
) -> None:
    response = upload(client, content)
    assert (response.status_code, response.json()) == (422, {"code": code})
    assert not upload_storage.files
    assert not database.uploads


@pytest.mark.parametrize("bucket", ["public", "originals"])
def test_an_avatar_only_changes_with_all_its_files(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    bucket: str,
) -> None:
    upload_storage.refused_bucket = bucket
    response = upload(client, picture((10, 10)))
    assert (response.status_code, response.json()) == (
        503,
        {"code": "service_unavailable"},
    )
    assert not database.uploads
    assert database.avatar_upload_ids == {PLAYER: None}


def test_players_can_try_again_when_the_copy_for_the_game_fails(
    client: TestClient,
    upload_storage: UploadStorage,
    game_storage: Storage,
    database: Database,
) -> None:
    game_storage.broken = True
    assert upload(client, picture((10, 10))).status_code == 503
    game_storage.broken = False
    response = upload(client, picture((10, 10)))
    assert response.status_code == 200
    assert database.avatar_upload_ids == {PLAYER: response.json()["upload_id"]}
    assert "avatars/1001.png" in game_storage.files


def test_players_that_do_not_exist_have_no_uploads(
    client: TestClient,
    upload_storage: UploadStorage,
    game_storage: Storage,
    database: Database,
) -> None:
    response = upload(client, picture((10, 10)), "/api/v1/users/1002/avatar")
    assert (response.status_code, response.json()) == (404, {"code": "user_not_found"})
    assert not database.uploads
    assert not game_storage.files


def test_uploads_do_not_wait_forever_for_others(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opening = asyncio.Lock()
    asyncio.run(opening.acquire())
    monkeypatch.setattr(uploads, "_opening", opening)
    monkeypatch.setattr(uploads, "MAX_WAIT", 0.01)
    response = upload(client, picture((10, 10)))
    assert (response.status_code, response.json()) == (503, {"code": "busy"})


def test_removing_an_avatar_takes_down_every_one_the_player_had(
    client: TestClient,
    upload_storage: UploadStorage,
    game_storage: Storage,
    database: Database,
) -> None:
    database.avatar_upload_ids[1002] = None
    others_id = upload(
        client,
        picture((10, 10)),
        "/api/v1/users/1002/avatar",
    ).json()["upload_id"]
    ids = [upload(client, picture((10, 10))).json()["upload_id"] for _ in range(2)]

    assert client.delete(ADDRESS, headers=AUTHORIZATION).status_code == 204
    assert {name for name in upload_storage.files if name.startswith("public/")} == {
        f"public/uploads/{others_id}/136.webp",
        f"public/uploads/{others_id}/256.webp",
    }
    assert game_storage.files.keys() == {"avatars/1002.png"}
    assert database.avatar_upload_ids == {PLAYER: None, 1002: others_id}

    # For reports of abuse
    assert all(f"originals/{id_}" in upload_storage.files for id_ in ids)
    assert [row["id"] for row in database.uploads] == [others_id, *ids]


def test_players_with_many_avatars_can_lose_them_all(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    upload(client, picture((10, 10)))
    (row,) = database.uploads
    for number in range(600):
        database.uploads.append({**row, "id": str(number)})
        upload_storage.files[f"public/uploads/{number}/256.webp"] = {}
    assert client.delete(ADDRESS, headers=AUTHORIZATION).status_code == 204
    assert not [name for name in upload_storage.files if name.startswith("public/")]


def test_avatars_from_before_the_uploads_table_can_be_removed(
    client: TestClient,
    upload_storage: UploadStorage,
    game_storage: Storage,
    database: Database,
) -> None:
    game_storage.files["avatars/1001.png"] = picture((10, 10))
    response = client.delete(ADDRESS, headers=AUTHORIZATION)
    assert response.status_code == 204
    assert not game_storage.files


@pytest.mark.parametrize("broken", ["uploads", "game"])
def test_removing_an_avatar_can_be_tried_again(
    client: TestClient,
    upload_storage: UploadStorage,
    game_storage: Storage,
    database: Database,
    broken: str,
) -> None:
    upload(client, picture((10, 10)))
    if broken == "uploads":
        upload_storage.refused_bucket = "public"
    else:
        game_storage.broken = True
    assert client.delete(ADDRESS, headers=AUTHORIZATION).status_code == 503

    upload_storage.refused_bucket = None
    game_storage.broken = False
    assert client.delete(ADDRESS, headers=AUTHORIZATION).status_code == 204
    assert not game_storage.files
    assert not [name for name in upload_storage.files if name.startswith("public/")]
    assert database.avatar_upload_ids == {PLAYER: None}


def test_changes_do_not_wait_forever_for_others_of_the_same_player(
    client: TestClient,
    upload_storage: UploadStorage,
    game_storage: Storage,
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database.locked.add("assets-service.avatar.1001")
    monkeypatch.setattr(locks, "MAX_WAIT", 0.01)
    response = upload(client, picture((10, 10)))
    assert (response.status_code, response.json()) == (503, {"code": "busy"})
    assert client.delete(ADDRESS, headers=AUTHORIZATION).status_code == 503
    assert database.avatar_upload_ids == {PLAYER: None}

    database.locked.clear()
    assert upload(client, picture((10, 10))).status_code == 200


@pytest.mark.parametrize("first", ["change", "remove"])
def test_a_change_and_a_removal_at_once_leave_all_of_an_avatar_or_nothing(
    upload_storage: UploadStorage,
    game_storage: Storage,
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
    first: str,
) -> None:
    def change() -> Awaitable[object]:
        return avatars.change(picture((10, 10)), Uploader(PLAYER, "192.0.2.1", ""))

    def remove() -> Awaitable[object]:
        return avatars.remove(PLAYER, AdminAuthorization())

    async def both_at_once() -> None:
        await change()
        reached = asyncio.Event()
        operation = "put_object" if first == "change" else "delete_object"
        finish = getattr(game_storage, operation)

        async def slowly(**file: object) -> None:
            reached.set()
            await asyncio.sleep(0.1)
            await finish(**file)

        monkeypatch.setattr(game_storage, operation, slowly)
        slow, other = (change, remove) if first == "change" else (remove, change)
        slow_one = asyncio.ensure_future(slow())
        await reached.wait()
        await other()
        await slow_one

    asyncio.run(both_at_once())
    public = [name for name in upload_storage.files if name.startswith("public/")]
    shown = database.avatar_upload_ids[PLAYER]
    # The one that came second wins.
    if first == "change":
        assert (shown, public, game_storage.files) == (None, [], {})
    else:
        assert public and all(f"/{shown}/" in name for name in public)
        assert game_storage.files.keys() == {"avatars/1001.png"}


def test_only_our_services_can_change_avatars(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    response = upload(client, picture((10, 10)), api_key="wrong")
    assert response.status_code == 401
    assert not upload_storage.files
