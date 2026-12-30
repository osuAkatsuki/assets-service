#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import functools
import hashlib
import ipaddress
import logging
import re
import socket
import uuid
from collections import defaultdict
from collections.abc import Callable
from collections.abc import Coroutine
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from datetime import UTC
from typing import Any

import aiohttp
from aiohttp.abc import ResolveResult
from aiohttp.helpers import is_ip_address
from PIL import Image
from yarl import URL

import app.clients
import app.logging
from app import pictures
from app.adapters import s3
from app.adapters.s3 import NoDownload
from app.repositories import clans
from app.repositories import users
from app.repositories.locks import AlreadyLocked
from app.repositories.locks import only_one
from app.repositories.uploads import UploadType
from app.usecases import backgrounds
from app.usecases import profile_backgrounds
from app.usecases.clans import background_lock_name
from app.usecases.clans import icon_lock_name
from app.usecases.clans import remove_background
from app.usecases.clans import remove_icon
from app.usecases.clans import resize_icon
from app.usecases.images import ImageType
from app.usecases.uploads import NotStored
from app.usecases.uploads import store_files
from main import connected_clients

DESCRIPTION = """
Makes uploads of the profile backgrounds and clan pictures from before the uploads table. The old ones stay as they are.

It can be stopped at any time and started again. Whoever uploaded something since then is left alone.
"""

COLOUR = re.compile("#([0-9a-f]{6}|[0-9a-f]{3})", re.IGNORECASE)
FILE_NAME = re.compile(r"[0-9]+\.(jpg|gif)")

# Of other websites
DOWNLOADS_AT_ONCE = 16
MAX_REDIRECTS = 5
TIMEOUT = aiohttp.ClientTimeout(total=20)

# One at a time, as they can take hundreds of MB
_opening = asyncio.Lock()


@dataclass(frozen=True)
class OldPicture:
    type: UploadType
    # One of them
    user_id: int | None
    clan_id: int | None
    content: bytes
    changed_at: datetime

    @functools.cached_property
    def sha256(self) -> str:
        return hashlib.sha256(self.content).hexdigest()


@dataclass(frozen=True)
class ExistingUpload:
    id: str
    is_backfilled: bool
    sha256: str


def allow_what_exists() -> None:
    """
    Some old backgrounds are bigger than what the website accepts now, and nobody should lose theirs. Not for files from
    other websites.
    """
    pictures.MAX_BYTES = 64 * 1024 * 1024
    pictures.MAX_SIDE = 16_000
    pictures.MAX_PIXELS = Image.MAX_IMAGE_PIXELS = 100_000_000
    pictures.MAX_ANIMATION_PIXELS = 300_000_000
    pictures.MAX_ANIMATION_BYTES = 64 * 1024 * 1024


async def backfill_profile_background(
    user_id: int,
    kind: int,
    value: str,
    *,
    is_dry_run: bool,
) -> str:
    """Returns what became of it."""
    # Also around the download, so that a background that staff remove meanwhile stays gone.
    async with only_one(profile_backgrounds.lock_name(user_id)):
        uploads = await fetch_uploads(UploadType.PROFILE_BACKGROUND, user_id, None)
        if any(not upload.is_backfilled for upload in uploads):
            return "uploaded a new one"

        if kind == 0 or (kind == 2 and COLOUR.fullmatch(value)):
            colour = value.lower() if kind == 2 else None
            if not is_dry_run:
                await set_colour(user_id, colour)
            return "colour" if colour else "nothing"
        if kind not in (1, 3) or not FILE_NAME.fullmatch(value):
            return "not a background"

        file = await s3.download(
            value,
            ImageType.USER_PROFILE_BACKGROUND.get_s3_folder(),
        )
        if file is NoDownload.NOT_FOUND:
            return "file is gone"
        if isinstance(file, NoDownload):
            return "failed: not downloaded"
        old = OldPicture(
            UploadType.PROFILE_BACKGROUND,
            user_id,
            None,
            file.body,
            file.last_modified,
        )
        if any(upload.sha256 == old.sha256 for upload in uploads):
            return "already an upload"
        return await store(
            old,
            lambda image: profile_backgrounds.resize(old.content, image),
            lambda upload_id: users.set_profile_background_upload_id(
                user_id,
                upload_id,
            ),
            is_dry_run=is_dry_run,
        )


async def backfill_clan_picture(
    session: aiohttp.ClientSession,
    clan_id: int,
    upload_type: UploadType,
    address: str,
    *,
    is_dry_run: bool,
) -> str:
    """Returns what became of it."""
    try:
        content = await download_from_website(session, URL(address))
    except (aiohttp.ClientError, OSError, ValueError, KeyError):
        return "gone"
    if content is None:
        return "gone"
    is_icon = upload_type is UploadType.CLAN_ICON
    lock_name = icon_lock_name(clan_id) if is_icon else background_lock_name(clan_id)
    async with only_one(lock_name):
        # Also if it was removed since then, and whatever the website sends now
        if await fetch_uploads(upload_type, None, clan_id):
            return "already has an upload"
        return await store(
            OldPicture(upload_type, None, clan_id, content, datetime.now(UTC)),
            resize_icon if is_icon else backgrounds.resize,
            lambda upload_id: (
                clans.set_icon_upload_id(clan_id, upload_id)
                if is_icon
                else clans.set_background_upload_id(clan_id, upload_id)
            ),
            is_dry_run=is_dry_run,
        )


async def store(
    old: OldPicture,
    resize: Callable[[Image.Image], dict[int, bytes]],
    show: Callable[[str], Coroutine[Any, Any, bool]],
    *,
    is_dry_run: bool,
) -> str:
    """Returns what became of it. The caller has to have the lock."""
    try:
        async with _opening:
            picture, webp_by_size = await asyncio.to_thread(
                open_and_resize,
                old.content,
                resize,
            )
    except pictures.RefusedPicture as exc:
        return exc.refusal.value
    if is_dry_run:
        return "would be stored"
    upload_id = str(uuid.uuid4())
    await store_files(upload_id, old.content, picture.format, webp_by_size)
    async with app.clients.database.transaction():
        await create_backfilled_upload(upload_id, old, picture)
        if not await show(upload_id):
            raise RuntimeError(f"There's nobody anymore who had {old.type.value}")
    return "stored"


def open_and_resize(
    content: bytes,
    resize: Callable[[Image.Image], dict[int, bytes]],
) -> tuple[pictures.Picture, dict[int, bytes]]:
    picture = pictures.read(content)
    return picture, resize(picture.image)


class OnlyPublicAddresses(aiohttp.ThreadedResolver):
    """Clan owners chose the websites, so none may be a service of ours."""

    async def resolve(
        self,
        host: str,
        port: int = 0,
        family: socket.AddressFamily = socket.AF_INET,
    ) -> list[ResolveResult]:
        addresses = await super().resolve(host, port, family)
        if not all(ipaddress.ip_address(each["host"]).is_global for each in addresses):
            raise OSError("The website isn't public")
        return addresses


def is_website(address: URL) -> bool:
    """aiohttp connects to IP addresses without a resolver, also to short ones like 127.1, so none are allowed."""
    return (
        address.scheme in ("http", "https")
        and address.port in (80, 443)
        and address.host is not None
        and not is_ip_address(address.host)
    )


async def download_from_website(
    session: aiohttp.ClientSession,
    address: URL,
) -> bytes | None:
    """`session` has to use `OnlyPublicAddresses`."""
    for _ in range(MAX_REDIRECTS):
        if not is_website(address):
            return None
        # Every address has to be checked, so aiohttp may not follow them by itself.
        async with session.get(address, allow_redirects=False) as response:
            if response.status in (301, 302, 303, 307, 308):
                address = address.join(URL(response.headers["Location"]))
                continue
            if response.status != 200:
                return None
            content = bytearray()
            async for part in response.content.iter_chunked(64 * 1024):
                content += part
                if len(content) > pictures.MAX_BYTES:
                    return None
            return bytes(content)
    return None


async def fetch_uploads(
    upload_type: UploadType,
    user_id: int | None,
    clan_id: int | None,
) -> list[ExistingUpload]:
    rows = await app.clients.database.fetch_all(
        query="""
            SELECT id, is_backfilled, LOWER(HEX(original_sha256)) AS sha256
            FROM uploads
            WHERE type = :type AND (uploaded_by_user_id = :user_id OR clan_id = :clan_id)
        """,
        values={"type": upload_type.value, "user_id": user_id, "clan_id": clan_id},
    )
    return [
        ExistingUpload(row["id"], bool(row["is_backfilled"]), row["sha256"])
        for row in rows
    ]


async def create_backfilled_upload(
    upload_id: str,
    old: OldPicture,
    picture: pictures.Picture,
) -> None:
    await app.clients.database.execute(
        query="""
            INSERT INTO uploads (
                id, type, uploaded_by_user_id, clan_id, uploaded_at, is_backfilled, original_sha256, original_format,
                original_bytes, original_width, original_height
            )
            VALUES (
                :id, :type, :uploaded_by_user_id, :clan_id, :uploaded_at, 1, UNHEX(:original_sha256), :original_format,
                :original_bytes, :original_width, :original_height
            )
        """,
        values={
            "id": upload_id,
            "type": old.type.value,
            "uploaded_by_user_id": old.user_id,
            "clan_id": old.clan_id,
            "uploaded_at": old.changed_at.astimezone(UTC).replace(tzinfo=None),
            "original_sha256": old.sha256,
            "original_format": picture.format,
            "original_bytes": len(old.content),
            "original_width": picture.width,
            "original_height": picture.height,
        },
    )


async def set_colour(user_id: int, colour: str | None) -> None:
    await app.clients.database.execute(
        query="""
            UPDATE users
            SET profile_background_colour = :colour, profile_background_upload_id = NULL
            WHERE id = :user_id
        """,
        values={"user_id": user_id, "colour": colour},
    )


async def backfill_profile_backgrounds(
    changed_since: int,
    limit: int,
    *,
    is_dry_run: bool,
) -> dict[str, list[int]]:
    """Returns what became of them, by player."""
    rows = await app.clients.database.fetch_all(
        query="""
            SELECT uid, type, value
            FROM profile_backgrounds
            INNER JOIN users ON users.id = uid
            WHERE time >= :changed_since
            ORDER BY uid
            LIMIT :limit
        """,
        values={"changed_since": changed_since, "limit": limit},
    )
    results: dict[str, list[int]] = defaultdict(list)
    for row in rows:
        result = await or_failure(
            backfill_profile_background(
                row["uid"],
                row["type"],
                row["value"],
                is_dry_run=is_dry_run,
            ),
        )
        results[result].append(row["uid"])
    return results


async def backfill_clan_pictures(
    limit: int,
    *,
    is_dry_run: bool,
) -> dict[str, list[int]]:
    """Returns what became of them, by clan."""
    rows = await app.clients.database.fetch_all(
        query="""
            SELECT id, 'clan_icon' AS type, TRIM(icon) AS address
            FROM clans
            WHERE icon LIKE '%http%'
            UNION ALL
            SELECT id, 'clan_background' AS type, TRIM(background) AS address
            FROM clans
            WHERE background LIKE '%http%'
            ORDER BY id, type
            LIMIT :limit
        """,
        values={"limit": limit},
    )
    results: dict[str, list[int]] = defaultdict(list)
    websites = asyncio.Semaphore(DOWNLOADS_AT_ONCE)

    async def backfill_one(
        session: aiohttp.ClientSession,
        row: Mapping[str, Any],
    ) -> None:
        async with websites:
            result = await or_failure(
                backfill_clan_picture(
                    session,
                    row["id"],
                    UploadType(row["type"]),
                    row["address"],
                    is_dry_run=is_dry_run,
                ),
            )
        results[f"{row['type']}: {result}"].append(row["id"])

    async with (
        aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(resolver=OnlyPublicAddresses()),
            timeout=TIMEOUT,
            headers={"User-Agent": "Mozilla/5.0"},
        ) as session,
        asyncio.TaskGroup() as pictures_of_clans,
    ):
        for row in rows:
            pictures_of_clans.create_task(backfill_one(session, row))
    return results


async def remove_cleared_clan_pictures(*, is_dry_run: bool) -> dict[str, list[int]]:
    """
    Until the API is deployed, a clan's picture is removed by clearing its address. This does the same for the copies
    that an earlier run made. Returns the clans.
    """
    rows = await app.clients.database.fetch_all(
        query="""
            SELECT clans.id, uploads.type
            FROM clans
            INNER JOIN uploads ON uploads.id IN (clans.icon_upload_id, clans.background_upload_id)
            WHERE uploads.is_backfilled = 1
            AND TRIM(CASE uploads.type WHEN 'clan_icon' THEN COALESCE(clans.icon, '') ELSE clans.background END) = ''
        """,
    )
    results: dict[str, list[int]] = defaultdict(list)
    for row in rows:
        is_icon = row["type"] == UploadType.CLAN_ICON.value
        remove = remove_icon if is_icon else remove_background
        is_removed = is_dry_run or await remove(row["id"])
        result = "removed" if is_removed else "failed: not removed"
        results[f"{row['type']}: {result}"].append(row["id"])
    return results


async def or_failure(backfilling: Coroutine[Any, Any, str]) -> str:
    """One that fails shouldn't stop the others. Running it again tries those again."""
    try:
        return await backfilling
    except AlreadyLocked:
        return "failed: is being changed"
    except NotStored:
        return "failed: not stored"


async def run(arguments: argparse.Namespace) -> None:
    async with connected_clients(database_connections=DOWNLOADS_AT_ONCE + 1):
        if arguments.what == "backgrounds":
            allow_what_exists()
            results = await backfill_profile_backgrounds(
                arguments.changed_since,
                arguments.limit,
                is_dry_run=arguments.dry_run,
            )
        else:
            results = await remove_cleared_clan_pictures(is_dry_run=arguments.dry_run)
            results |= await backfill_clan_pictures(
                arguments.limit,
                is_dry_run=arguments.dry_run,
            )
    for result, ids in sorted(results.items()):
        logging.info(
            "Backfilled pictures",
            extra={"result": result, "count": len(ids), "ids": ids},
        )


def main() -> None:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("what", choices=("backgrounds", "clans"))
    parser.add_argument("--dry-run", action="store_true", help="store nothing")
    parser.add_argument("--limit", type=int, default=1_000_000, help="how many")
    parser.add_argument(
        "--changed-since",
        type=int,
        default=0,
        help="only backgrounds from this Unix time on, which is when an earlier run started",
    )
    app.logging.configure_logging()
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
