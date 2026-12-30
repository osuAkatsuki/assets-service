from __future__ import annotations

from dataclasses import asdict
from dataclasses import dataclass
from enum import Enum

import app.clients


class UploadType(str, Enum):
    AVATAR = "avatar"


@dataclass(frozen=True)
class Upload:
    id: str
    type: UploadType
    uploaded_by_user_id: int
    ip_address: str
    user_agent: str
    # Tells where the file is that the player sent. It must not be shown to players.
    original_name: str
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
                id, type, uploaded_by_user_id, ip_address, user_agent, original_name, original_sha256,
                original_format, original_bytes, original_width, original_height
            )
            VALUES (
                :id, :type, :uploaded_by_user_id, :ip_address, :user_agent, :original_name, UNHEX(:original_sha256),
                :original_format, :original_bytes, :original_width, :original_height
            )
        """,
        values={**asdict(upload), "type": upload.type.value},
    )
