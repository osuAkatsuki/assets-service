from __future__ import annotations

from enum import IntEnum

import app.clients


class BackgroundType(IntEnum):
    """The types that are pictures. akatsuki-api sets the others, such as colours."""

    IMAGE = 1
    ANIMATION = 3


async def set_upload(
    user_id: int,
    upload_id: str,
    background_type: BackgroundType,
) -> None:
    await app.clients.database.execute(
        query="""
            INSERT INTO profile_backgrounds (uid, time, type, value, upload_id)
            VALUES (:user_id, UNIX_TIMESTAMP(), :type, '', :upload_id) AS new
            ON DUPLICATE KEY UPDATE
                time = new.time, type = new.type, value = new.value, upload_id = new.upload_id
        """,
        values={
            "user_id": user_id,
            "type": background_type.value,
            "upload_id": upload_id,
        },
    )


async def delete(user_id: int) -> None:
    await app.clients.database.execute(
        query="""
            DELETE FROM profile_backgrounds
            WHERE uid = :user_id
        """,
        values={"user_id": user_id},
    )
