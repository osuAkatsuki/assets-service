from __future__ import annotations

import io

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from PIL import ImageSequence

from app import pictures
from tests.conftest import Cloudflare
from tests.conftest import Database
from tests.conftest import Storage
from tests.conftest import UploadStorage

PLAYER = 1001
CLAN = 7
PROFILE_BACKGROUND = f"/api/v1/users/{PLAYER}/profile-background"
ICON = f"/api/v1/clans/{CLAN}/icon"
CLAN_BACKGROUND = f"/api/v1/clans/{CLAN}/background"
AUTHORIZATION = {"X-Api-Key": "test"}


@pytest.fixture(autouse=True)
def old_storage(storage: Storage) -> Storage:
    """Has the profile backgrounds from before uploads."""
    return storage


def picture(size: tuple[int, int], format: str = "PNG") -> bytes:
    content = io.BytesIO()
    Image.new("RGB", size, "red").save(content, format)
    return content.getvalue()


def gif(
    size: tuple[int, int],
    frames: int,
    duration: int | list[int] = 70,
) -> bytes:
    colours = [
        Image.new("RGB", size, (index * 50 % 256, 0, 0)) for index in range(frames)
    ]
    content = io.BytesIO()
    colours[0].save(
        content,
        "GIF",
        save_all=True,
        append_images=colours[1:],
        duration=duration,
    )
    return content.getvalue()


def gif_with_a_later_frame_of(size: tuple[int, int]) -> bytes:
    def without_optimizing(size: tuple[int, int]) -> bytes:
        content = io.BytesIO()
        Image.new("P", size).save(content, "GIF", optimize=False)
        return content.getvalue()

    first, later = without_optimizing((10, 10)), without_optimizing(size)
    # The last byte ends the file, and a frame starts with a comma, its position (0, 0) and its size.
    return first[:-1] + later[later.index(b",\0\0\0\0") :]


def upload(
    client: TestClient,
    address: str,
    content: bytes,
    **changes: str,
) -> httpx.Response:
    data = {"ip_address": "2001:db8::1", "user_agent": "Firefox"}
    if "/clans/" in address:
        data["uploaded_by_user_id"] = str(PLAYER)
    return client.put(
        address,
        data={**data, **changes},
        files={"file": content},
        headers=AUTHORIZATION,
    )


def public_files(upload_storage: UploadStorage, upload_id: str) -> dict[str, bytes]:
    folder = f"public/uploads/{upload_id}/"
    return {
        name.removeprefix(folder): file["Body"]
        for name, file in upload_storage.files.items()
        if name.startswith(folder)
    }


@pytest.mark.parametrize(
    ("address", "type", "sizes"),
    [
        (
            PROFILE_BACKGROUND,
            "profile_background",
            {"1200.webp": (1200, 600), "2400.webp": (2400, 1200)},
        ),
        (
            CLAN_BACKGROUND,
            "clan_background",
            {"1200.webp": (1200, 600), "2400.webp": (2400, 1200)},
        ),
        (ICON, "clan_icon", {"256.webp": (256, 256)}),
    ],
)
def test_pictures_are_stored_in_all_sizes_and_recorded(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    address: str,
    type: str,
    sizes: dict[str, tuple[int, int]],
) -> None:
    content = picture((3000, 1500), "JPEG")
    response = upload(client, address, content)
    assert response.status_code == 200
    upload_id = response.json()["upload_id"]

    files = public_files(upload_storage, upload_id)
    assert {
        name: Image.open(io.BytesIO(file)).size for name, file in files.items()
    } == sizes
    assert upload_storage.files[f"originals/{upload_id}"]["Body"] == content
    (row,) = database.uploads
    assert (row["id"], row["type"]) == (upload_id, type)
    assert (row["uploaded_by_user_id"], row["ip_address"]) == (PLAYER, "2001:db8::1")
    assert row["clan_id"] == (CLAN if "/clans/" in address else None)


def test_each_picture_is_shown_where_it_belongs(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    background, icon, clan_background = (
        upload(client, address, picture((30, 30))).json()["upload_id"]
        for address in (PROFILE_BACKGROUND, ICON, CLAN_BACKGROUND)
    )
    assert database.profile_backgrounds == {PLAYER: background}
    assert database.clans[CLAN] == {
        "icon_upload_id": icon,
        "background_upload_id": clan_background,
    }


def test_backgrounds_never_get_bigger(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    response = upload(client, PROFILE_BACKGROUND, picture((1500, 100)))
    files = public_files(upload_storage, response.json()["upload_id"])
    assert Image.open(io.BytesIO(files["1200.webp"])).size == (1200, 80)
    assert Image.open(io.BytesIO(files["2400.webp"])).size == (1500, 100)


@pytest.mark.parametrize(
    ("address", "frames"),
    [(PROFILE_BACKGROUND, 5), (CLAN_BACKGROUND, 1), (ICON, 1)],
)
def test_only_profile_backgrounds_stay_animated(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    address: str,
    frames: int,
) -> None:
    response = upload(client, address, gif((40, 40), 5))
    for file in public_files(upload_storage, response.json()["upload_id"]).values():
        with Image.open(io.BytesIO(file)) as webp:
            assert (webp.format, webp.size, webp.n_frames) == ("WEBP", (40, 40), frames)


def test_animations_keep_their_timing(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    response = upload(
        client,
        PROFILE_BACKGROUND,
        gif((40, 20), 4, duration=[50, 200, 0, 1000]),
    )
    files = public_files(upload_storage, response.json()["upload_id"])
    durations = []
    with Image.open(io.BytesIO(files["1200.webp"])) as webp:
        for frame in ImageSequence.Iterator(webp):
            frame.load()
            durations.append(frame.info["duration"])
    # Browsers show what says 0 for 100 milliseconds.
    assert durations == [50, 200, 100, 1000]


def test_gifs_with_one_frame_are_ordinary_pictures(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    response = upload(client, PROFILE_BACKGROUND, gif((1500, 20), 1))
    files = public_files(upload_storage, response.json()["upload_id"])
    assert Image.open(io.BytesIO(files["1200.webp"])).width == 1200


def test_players_have_to_exist(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    address = "/api/v1/users/4242/profile-background"
    response = upload(client, address, picture((30, 30)))
    assert (response.status_code, response.json()) == (404, {"code": "user_not_found"})
    assert database.uploads == []


@pytest.mark.parametrize(
    "content",
    [
        gif((1, 1), 2001),
        gif((2000, 2000), 31),
        # Its first frame is fine, and the others would take gigabytes.
        gif_with_a_later_frame_of((8000, 8000)),
        # Small enough for Pillow, but a file can have a thousand of them.
        gif_with_a_later_frame_of((3000, 3000)),
    ],
    ids=["too many frames", "too many pixels", "a huge later frame", "a growing one"],
)
def test_huge_animations_are_refused(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    content: bytes,
) -> None:
    response = upload(client, PROFILE_BACKGROUND, content)
    assert (response.status_code, response.json()) == (422, {"code": "too_big"})
    assert (upload_storage.files, database.uploads) == ({}, [])


def test_animations_that_get_too_heavy_are_refused(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(pictures, "MAX_ANIMATION_BYTES", 100)
    response = upload(client, PROFILE_BACKGROUND, gif((40, 20), 5))
    assert (response.status_code, response.json()) == (422, {"code": "too_big"})
    assert upload_storage.files == {}


def test_gifs_that_were_cut_off_never_break_the_service(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    whole = gif((40, 20), 3)
    statuses = {
        upload(client, PROFILE_BACKGROUND, whole[:length]).status_code
        for length in range(1, len(whole))
    }
    assert statuses <= {200, 422}


@pytest.mark.parametrize("address", [PROFILE_BACKGROUND, ICON, CLAN_BACKGROUND])
def test_nothing_changes_if_storing_fails(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    address: str,
) -> None:
    upload_storage.refused_bucket = "originals"
    response = upload(client, address, picture((30, 30)))
    assert response.status_code == 503
    assert response.json() == {"code": "service_unavailable"}
    assert database.uploads == []
    assert database.profile_backgrounds == {PLAYER: "#ff66aa"}
    assert set(database.clans[CLAN].values()) == {None}


@pytest.mark.parametrize("kind", ["icon", "background"])
def test_clans_have_to_exist(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    kind: str,
) -> None:
    response = upload(client, f"/api/v1/clans/8/{kind}", picture((30, 30)))
    assert (response.status_code, response.json()) == (404, {"code": "clan_not_found"})
    assert database.uploads == []


@pytest.mark.parametrize("address", [PROFILE_BACKGROUND, ICON, CLAN_BACKGROUND])
def test_only_our_own_services_can_change_and_remove(
    client: TestClient,
    address: str,
) -> None:
    assert client.put(address, headers={"X-Api-Key": "wrong"}).status_code == 401
    assert client.delete(address, headers={"X-Api-Key": "wrong"}).status_code == 401


@pytest.mark.parametrize("address", [ICON, CLAN_BACKGROUND])
def test_removing_a_clans_picture_takes_all_of_its_kind_down(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    cloudflare: Cloudflare,
    address: str,
) -> None:
    old, new = (
        upload(client, address, picture((30, 30))).json()["upload_id"] for _ in range(2)
    )
    database.clans[8] = {}
    others = upload(client, address.replace("/7/", "/8/"), picture((30, 30))).json()

    # Another try after a failure finds them, although the clan doesn't show one anymore.
    cloudflare.refused_kind = "prefixes"
    assert client.delete(address, headers=AUTHORIZATION).status_code == 503
    assert set(database.clans[CLAN].values()) == {None}
    cloudflare.refused_kind = None
    assert client.delete(address, headers=AUTHORIZATION).status_code == 204

    assert not public_files(upload_storage, old)
    assert not public_files(upload_storage, new)
    assert public_files(upload_storage, others["upload_id"])
    assert {f"originals/{old}", f"originals/{new}"} < set(upload_storage.files)
    assert {address for _, address in cloudflare.cleared} == {
        f"media.akatsuki.gg/uploads/{upload_id}/" for upload_id in (old, new)
    }


@pytest.mark.parametrize("address", [PROFILE_BACKGROUND, ICON, CLAN_BACKGROUND])
def test_removing_what_is_not_there_is_fine(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    address: str,
) -> None:
    assert client.delete(address, headers=AUTHORIZATION).status_code == 204


def test_removing_a_profile_background_takes_all_of_the_players_down(
    client: TestClient,
    upload_storage: UploadStorage,
    old_storage: Storage,
    database: Database,
    cloudflare: Cloudflare,
) -> None:
    old_storage.files[f"profile-backgrounds/{PLAYER}.jpg"] = b"from before uploads"
    ids = {
        upload(client, PROFILE_BACKGROUND, picture((30, 30))).json()["upload_id"]
        for _ in range(2)
    }
    icon = upload(client, ICON, picture((30, 30))).json()["upload_id"]

    upload_storage.refused_bucket = "public"
    assert client.delete(PROFILE_BACKGROUND, headers=AUTHORIZATION).status_code == 503
    upload_storage.refused_bucket = None
    assert client.delete(PROFILE_BACKGROUND, headers=AUTHORIZATION).status_code == 204

    assert (database.profile_backgrounds, old_storage.files) == ({PLAYER: None}, {})
    assert set(upload_storage.files) == {
        *(f"originals/{upload_id}" for upload_id in (*ids, icon)),
        f"public/uploads/{icon}/256.webp",
    }
    assert {address for _, address in cloudflare.cleared} == {
        f"media.akatsuki.gg/uploads/{upload_id}/" for upload_id in ids
    }


@pytest.mark.parametrize(
    ("address", "lock"),
    [
        (PROFILE_BACKGROUND, f"assets-service.profile-background.{PLAYER}"),
        (ICON, "assets-service.clan-icon.7"),
        (CLAN_BACKGROUND, "assets-service.clan-background.7"),
    ],
)
def test_changes_never_cross(
    client: TestClient,
    upload_storage: UploadStorage,
    database: Database,
    address: str,
    lock: str,
) -> None:
    database.locked.add(lock)
    response = upload(client, address, picture((30, 30)))
    assert (response.status_code, response.json()) == (503, {"code": "busy"})
    assert client.delete(address, headers=AUTHORIZATION).status_code == 503
    assert (upload_storage.files, database.uploads) == ({}, [])

    database.locked.clear()
    assert upload(client, address, picture((30, 30))).status_code == 200
    assert client.delete(address, headers=AUTHORIZATION).status_code == 204
    assert database.locked == set()
