from __future__ import annotations

import asyncio
import hashlib
import io
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from PIL import Image

import backfill_avatars
from backfill_avatars import Progress
from backfill_avatars import TooManyFailures
from tests.conftest import Database
from tests.conftest import Storage
from tests.conftest import UploadStorage
from tests.test_avatar_changes import picture


def backfill(limit: int | None = None, *, is_dry_run: bool = False) -> Progress:
    with ThreadPoolExecutor(2) as executor:
        return asyncio.run(
            backfill_avatars.backfill(executor, 2, limit, is_dry_run=is_dry_run),
        )


@pytest.fixture(autouse=True)
def players(database: Database) -> None:
    database.avatar_upload_ids = dict.fromkeys(range(1000, 1010))


def animation() -> bytes:
    content = io.BytesIO()
    frames = [Image.new("RGB", (20, 20), colour) for colour in ("red", "blue")]
    frames[0].save(content, "PNG", save_all=True, append_images=frames[1:])
    return content.getvalue()


def test_every_avatar_becomes_an_upload(
    storage: Storage,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    for user_id in (1001, 1009):
        storage.files[f"avatars/{user_id}.png"] = picture((200, 100 + user_id % 1000))
    before = dict(storage.files)
    progress = backfill()

    assert progress.counts["stored"] == 2
    assert not progress.skipped
    assert storage.files == before
    rows = {row["uploaded_by_user_id"]: row for row in database.uploads}
    assert database.avatar_upload_ids == {
        user_id: rows[user_id]["id"] if user_id in rows else None
        for user_id in range(1000, 1010)
    }
    assert rows.keys() == {1001, 1009}
    content = before["avatars/1009.png"]
    assert rows[1009] == {
        "type": "avatar",
        "id": rows[1009]["id"],
        "uploaded_by_user_id": 1009,
        "uploaded_at": datetime.fromisoformat("2023-05-06 07:08:09"),
        "original_sha256": hashlib.sha256(content).hexdigest(),
        "original_format": "png",
        "original_bytes": len(content),
        "original_width": 200,
        "original_height": 109,
    }
    assert len(upload_storage.files) == 6
    assert (
        upload_storage.files[f"originals/{rows[1009]['id']}"]["Body"]
        == before["avatars/1009.png"]
    )
    webp = upload_storage.files[f"public/uploads/{rows[1009]['id']}/136.webp"]
    with Image.open(io.BytesIO(webp["Body"])) as small:
        assert small.size == (109, 109)


def test_it_can_be_run_again(
    storage: Storage,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    for user_id in range(1000, 1010):
        storage.files[f"avatars/{user_id}.png"] = picture((10, 10))
    assert backfill(limit=4).counts["stored"] == 4
    shown = {
        id_: upload for id_, upload in database.avatar_upload_ids.items() if upload
    }
    assert len(shown) == 4

    assert backfill().counts["stored"] == 6
    assert database.avatar_upload_ids.items() >= shown.items()
    assert backfill().counts["stored"] == 0
    assert len(database.uploads) == 10


def test_a_dry_run_stores_nothing(
    storage: Storage,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    storage.files["avatars/1001.png"] = picture((10, 10))
    assert backfill(is_dry_run=True).counts["resized"] == 1
    assert not database.uploads
    assert not upload_storage.files


def test_avatars_that_cannot_be_used_are_listed(
    storage: Storage,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    storage.files["avatars/1001.png"] = animation()
    storage.files["avatars/1002.png"] = b"<html>"
    storage.files["avatars/1003.png"] = picture((10, 10))
    progress = backfill()
    assert progress.skipped == {"animated": [1001], "not_a_picture": [1002]}
    assert progress.counts["stored"] == 1


@pytest.mark.parametrize("change", ["replaced", "removed", "uploaded", "locked"])
def test_avatars_that_change_meanwhile_are_left_alone(
    storage: Storage,
    upload_storage: UploadStorage,
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
    change: str,
) -> None:
    storage.files["avatars/1001.png"] = picture((10, 10))
    resize = backfill_avatars.resize

    def change_while_resizing(content: bytes) -> backfill_avatars.Resized | str:
        if change == "replaced":
            storage.files["avatars/1001.png"] = picture((20, 20))
        elif change == "removed":
            del storage.files["avatars/1001.png"]
        elif change == "uploaded":
            database.uploads.append(
                {"id": "new", "type": "avatar", "uploaded_by_user_id": 1001},
            )
            database.avatar_upload_ids[1001] = "new"
        else:
            database.locked.add("assets-service.avatar.1001")
        return resize(content)

    monkeypatch.setattr(backfill_avatars, "resize", change_while_resizing)
    progress = backfill()
    assert progress.skipped == {"changed meanwhile": [1001]}
    assert not upload_storage.files
    assert database.avatar_upload_ids[1001] == ("new" if change == "uploaded" else None)


def test_failures_are_listed(
    storage: Storage,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    storage.files["avatars/1001.png"] = picture((10, 10))
    upload_storage.refused_bucket = "public"
    assert backfill().skipped == {"not stored": [1001]}
    assert not database.uploads
    assert database.avatar_upload_ids[1001] is None


def test_it_stops_when_storage_goes_down_later(
    storage: Storage,
    upload_storage: UploadStorage,
    database: Database,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    database.avatar_upload_ids = dict.fromkeys(range(1000, 1050))
    for user_id in database.avatar_upload_ids:
        storage.files[f"avatars/{user_id}.png"] = picture((10, 10))
    resize = backfill_avatars.resize

    def fail_while_resizing(content: bytes) -> backfill_avatars.Resized | str:
        storage.broken = len(storage.sent) == len(storage.files)
        return resize(content)

    monkeypatch.setattr(backfill_avatars, "resize", fail_while_resizing)
    with pytest.raises(ExceptionGroup) as stopped:
        backfill()
    assert stopped.group_contains(TooManyFailures)
    assert not upload_storage.files


def test_it_stops_when_storage_is_down(
    storage: Storage,
    upload_storage: UploadStorage,
    database: Database,
) -> None:
    database.avatar_upload_ids = dict.fromkeys(range(1000, 2000))
    storage.broken = True
    with pytest.raises(ExceptionGroup) as stopped:
        backfill()
    assert stopped.group_contains(TooManyFailures)
