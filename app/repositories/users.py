from __future__ import annotations

from typing import cast

import app.clients


async def fetch_avatar_upload_id(user_id: int) -> str | None:
    """Also returns nothing for players that don't exist."""
    return cast(
        str | None,
        await app.clients.database.fetch_val(
            query="""
                SELECT avatar_upload_id
                FROM users
                WHERE id = :user_id
            """,
            values={"user_id": user_id},
        ),
    )


async def set_avatar_upload_id(user_id: int, upload_id: str) -> bool:
    """Returns whether the player exists."""
    changed_rows: int = await app.clients.database.execute(
        query="""
            UPDATE users
            SET avatar_upload_id = :upload_id
            WHERE id = :user_id
        """,
        values={"user_id": user_id, "upload_id": upload_id},
    )
    return changed_rows == 1


async def clear_avatar_upload_id(user_id: int, upload_id: str) -> None:
    """Leaves an avatar that the player chose in the meantime."""
    await app.clients.database.execute(
        query="""
            UPDATE users
            SET avatar_upload_id = NULL
            WHERE id = :user_id AND avatar_upload_id = :upload_id
        """,
        values={"user_id": user_id, "upload_id": upload_id},
    )
