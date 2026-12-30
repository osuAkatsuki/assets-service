from __future__ import annotations

from dataclasses import asdict
from dataclasses import dataclass
from enum import Enum

import app.clients


class UploadType(str, Enum):
    AVATAR = "avatar"
    PROFILE_BACKGROUND = "profile_background"
    CLAN_ICON = "clan_icon"
    CLAN_BACKGROUND = "clan_background"


@dataclass(frozen=True)
class Upload:
    id: str
    type: UploadType
    uploaded_by_user_id: int
    # Only for a clan's pictures
    clan_id: int | None
    ip_address: str
    user_agent: str
    # As hex
    original_sha256: str
    original_format: str
    original_bytes: int
    original_width: int
    original_height: int


async def create(upload: Upload) -> None:
    await app.clients.database.execute(
        query="""
            INSERT INTO uploads (
                id, type, uploaded_by_user_id, clan_id, ip_address, user_agent, original_sha256, original_format,
                original_bytes, original_width, original_height
            )
            VALUES (
                :id, :type, :uploaded_by_user_id, :clan_id, :ip_address, :user_agent, UNHEX(:original_sha256), :original_format,
                :original_bytes, :original_width, :original_height
            )
        """,
        values={**asdict(upload), "type": upload.type.value},
    )


async def fetch_ids_of_user(user_id: int, upload_type: UploadType) -> list[str]:
    rows = await app.clients.database.fetch_all(
        query="""
            SELECT id
            FROM uploads
            WHERE uploaded_by_user_id = :user_id AND type = :type
        """,
        values={"user_id": user_id, "type": upload_type.value},
    )
    return [row["id"] for row in rows]


async def fetch_ids_of_clan(clan_id: int, upload_type: UploadType) -> list[str]:
    rows = await app.clients.database.fetch_all(
        query="""
            SELECT id
            FROM uploads
            WHERE clan_id = :clan_id AND type = :type
        """,
        values={"clan_id": clan_id, "type": upload_type.value},
    )
    return [row["id"] for row in rows]
