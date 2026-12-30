#!/usr/bin/env python3
"""
Makes an upload of every avatar from before the uploads table. The game's copy stays as it is.

It can be stopped at any time and started again: players who have an upload are skipped. Run it in a container of its own,
so that its processes stop with it.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import io
import logging
import os
import uuid
from collections import Counter
from collections.abc import Awaitable
from collections.abc import Callable
from concurrent.futures import Executor
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from dataclasses import field
from datetime import datetime
from datetime import UTC
from typing import TypeVar

from PIL import Image

import app.clients
import app.logging
from app import pictures
from app.adapters import s3
from app.adapters.s3 import NoDownload
from app.repositories import uploads
from app.repositories import users
from app.repositories.locks import AlreadyLocked
from app.repositories.locks import only_one
from app.repositories.uploads import UploadType
from app.usecases.avatars import lock_name
from app.usecases.avatars import SIZES
from app.usecases.images import ImageType
from app.usecases.uploads import NotStored
from app.usecases.uploads import store_files
from main import connected_clients

DOWNLOADS_AT_ONCE = 48
STORED_AT_ONCE = 32
PLAYERS_AT_ONCE = 1000

# Downloads that wait for a processor, so that it never waits for them. About 25 MB
MAX_DOWNLOADED = 200
MAX_RESIZED = 100

# In seconds
REPORT_INTERVAL = 10

Item = TypeVar("Item")
Result = TypeVar("Result")


class TooManyFailures(Exception):
    pass


@dataclass(frozen=True)
class Avatar:
    user_id: int
    content: bytes
    etag: str
    changed_at: datetime


@dataclass(frozen=True)
class Resized:
    format: str
    width: int
    height: int
    webp_by_size: dict[int, bytes]


@dataclass
class Progress:
    counts: Counter[str] = field(default_factory=Counter)
    # Players whose avatars need a look, by what's wrong
    skipped: dict[str, list[int]] = field(default_factory=dict)
    max_failures: int = 20

    def skip(self, reason: str, user_id: int) -> None:
        self.skipped.setdefault(reason, []).append(user_id)

    def fail(self, reason: str, user_id: int) -> None:
        self.skip(reason, user_id)
        self.counts["failures"] += 1
        if self.counts["failures"] > self.max_failures:
            raise TooManyFailures


async def backfill(
    executor: Executor,
    resized_at_once: int,
    limit: int | None = None,
    *,
    is_dry_run: bool = False,
) -> Progress:
    progress = Progress()
    players: asyncio.Queue[int | None] = asyncio.Queue(PLAYERS_AT_ONCE)
    downloaded: asyncio.Queue[Avatar | None] = asyncio.Queue(MAX_DOWNLOADED)
    resized: asyncio.Queue[tuple[Avatar, Resized] | None] = asyncio.Queue(MAX_RESIZED)
    done: asyncio.Queue[None] = asyncio.Queue()

    def is_enough() -> bool:
        return limit is not None and progress.counts["downloaded"] >= limit

    async def find_players() -> None:
        last_id = 0
        while not is_enough() and (ids := await fetch_player_ids(last_id)):
            last_id = ids[-1]
            with_uploads = await fetch_player_ids_with_uploads(ids[0], ids[-1])
            for user_id in ids:
                if user_id not in with_uploads:
                    await players.put(user_id)
        await players.put(None)

    async def download(user_id: int) -> Avatar | None:
        if is_enough():
            return None
        file = await s3.download(
            f"{user_id}.png",
            ImageType.USER_AVATAR.get_s3_folder(),
        )
        progress.counts["players"] += 1
        if file is NoDownload.NOT_FOUND:
            return None
        if isinstance(file, NoDownload):
            progress.fail("not downloaded", user_id)
            return None
        if is_enough():
            return None
        progress.counts["downloaded"] += 1
        return Avatar(user_id, file.body, file.etag, file.last_modified)

    async def resize_one(avatar: Avatar) -> tuple[Avatar, Resized] | None:
        if downloaded.empty() and progress.counts["downloaded"] > resized_at_once:
            progress.counts["ran out of downloads"] += 1
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(executor, resize, avatar.content)
        if isinstance(result, str):
            progress.skip(result, avatar.user_id)
            return None
        progress.counts["resized"] += 1
        return avatar, result

    async def store_one(avatar_and_sizes: tuple[Avatar, Resized]) -> None:
        avatar, sizes = avatar_and_sizes
        if is_dry_run:
            return
        try:
            is_stored = await store(avatar, sizes)
        except AlreadyLocked:
            is_stored = False
        except NotStored:
            progress.fail("not stored", avatar.user_id)
            return
        if is_stored:
            progress.counts["stored"] += 1
        else:
            progress.skip("changed meanwhile", avatar.user_id)

    async def report() -> None:
        while True:
            await asyncio.sleep(REPORT_INTERVAL)
            logging.info(
                "Backfilling avatars",
                extra={
                    **progress.counts,
                    "waiting_for_cpu": downloaded.qsize(),
                    "waiting_for_storage": resized.qsize(),
                },
            )

    reporting = asyncio.create_task(report())
    try:
        async with asyncio.TaskGroup() as stages:
            stages.create_task(find_players())
            stages.create_task(
                pass_on(players, download, downloaded, DOWNLOADS_AT_ONCE),
            )
            stages.create_task(
                pass_on(downloaded, resize_one, resized, resized_at_once),
            )
            stages.create_task(pass_on(resized, store_one, done, STORED_AT_ONCE))
    finally:
        reporting.cancel()
        logging.info(
            "Stopped backfilling avatars",
            extra={**progress.counts, "skipped": progress.skipped},
        )
    return progress


async def pass_on(
    source: asyncio.Queue[Item | None],
    work: Callable[[Item], Awaitable[Result | None]],
    sink: asyncio.Queue[Result | None],
    at_once: int,
) -> None:
    """Puts what `work` makes of each item into the next queue. `None` ends a queue."""

    async def worker() -> None:
        while (item := await source.get()) is not None:
            result = await work(item)
            if result is not None:
                await sink.put(result)
        # For the next worker
        await source.put(None)

    async with asyncio.TaskGroup() as workers:
        for _ in range(at_once):
            workers.create_task(worker())
    await sink.put(None)


def resize(content: bytes) -> Resized | str:
    """Returns why not, if the avatar can't be used."""
    try:
        picture = pictures.read(content)
    except pictures.RefusedPicture as exc:
        return exc.refusal.value
    with Image.open(io.BytesIO(content), formats=pictures.FORMATS) as original:
        if getattr(original, "is_animated", False):
            return "animated"
    return Resized(
        format=picture.format,
        width=picture.width,
        height=picture.height,
        webp_by_size={
            size: pictures.square_webp(picture.image, size) for size in SIZES
        },
    )


async def store(avatar: Avatar, resized: Resized) -> bool:
    """
    Returns whether it's still the player's avatar. Otherwise, it isn't stored. Raises `NotStored` if something is broken.
    """
    async with only_one(lock_name(avatar.user_id)):
        if await uploads.fetch_ids_of_user(avatar.user_id, UploadType.AVATAR):
            return False
        now = await s3.download(
            f"{avatar.user_id}.png",
            ImageType.USER_AVATAR.get_s3_folder(),
            known_etag=avatar.etag,
        )
        if now is NoDownload.FAILED:
            raise NotStored
        if now is not NoDownload.NOT_MODIFIED:
            return False

        upload_id = str(uuid.uuid4())
        await store_files(
            upload_id,
            avatar.content,
            resized.format,
            resized.webp_by_size,
        )
        async with app.clients.database.transaction():
            await create_backfilled_upload(upload_id, avatar, resized)
            if not await users.set_avatar_upload_id(avatar.user_id, upload_id):
                raise RuntimeError(f"Player {avatar.user_id} doesn't exist anymore")
    return True


async def fetch_player_ids(after_id: int) -> list[int]:
    rows = await app.clients.database.fetch_all(
        query="""
            SELECT id
            FROM users
            WHERE id > :after_id
            ORDER BY id
            LIMIT :limit
        """,
        values={"after_id": after_id, "limit": PLAYERS_AT_ONCE},
    )
    return [row["id"] for row in rows]


async def fetch_player_ids_with_uploads(first_id: int, last_id: int) -> set[int]:
    rows = await app.clients.database.fetch_all(
        query="""
            SELECT DISTINCT uploaded_by_user_id
            FROM uploads
            WHERE uploaded_by_user_id BETWEEN :first_id AND :last_id AND type = 'avatar'
        """,
        values={"first_id": first_id, "last_id": last_id},
    )
    return {row["uploaded_by_user_id"] for row in rows}


async def create_backfilled_upload(
    upload_id: str,
    avatar: Avatar,
    resized: Resized,
) -> None:
    await app.clients.database.execute(
        query="""
            INSERT INTO uploads (
                id, type, uploaded_by_user_id, uploaded_at, is_backfilled, original_sha256, original_format,
                original_bytes, original_width, original_height
            )
            VALUES (
                :id, 'avatar', :uploaded_by_user_id, :uploaded_at, 1, UNHEX(:original_sha256), :original_format,
                :original_bytes, :original_width, :original_height
            )
        """,
        values={
            "id": upload_id,
            "uploaded_by_user_id": avatar.user_id,
            "uploaded_at": avatar.changed_at.astimezone(UTC).replace(tzinfo=None),
            "original_sha256": hashlib.sha256(avatar.content).hexdigest(),
            "original_format": resized.format,
            "original_bytes": len(avatar.content),
            "original_width": resized.width,
            "original_height": resized.height,
        },
    )


async def run(
    executor: Executor,
    processes: int,
    limit: int | None,
    *,
    is_dry_run: bool,
) -> None:
    async with connected_clients(
        storage_connections=DOWNLOADS_AT_ONCE + STORED_AT_ONCE * len(SIZES),
        database_connections=STORED_AT_ONCE + 1,
    ):
        # One more for each process, so that none waits for its next avatar.
        await backfill(executor, 2 * processes, limit, is_dry_run=is_dry_run)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--processes", type=int, default=5, help="for resizing")
    parser.add_argument("--limit", type=int, help="how many avatars at most")
    parser.add_argument("--dry-run", action="store_true", help="store nothing")
    arguments = parser.parse_args()

    app.logging.configure_logging()
    with ProcessPoolExecutor(arguments.processes) as executor:
        # Starts the processes, which would otherwise get copies of open connections.
        executor.submit(os.getpid).result()
        asyncio.run(
            run(
                executor,
                arguments.processes,
                arguments.limit,
                is_dry_run=arguments.dry_run,
            ),
        )


if __name__ == "__main__":
    main()
