from __future__ import annotations

import app.clients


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


async def clear_avatar_upload_id(user_id: int) -> None:
    await app.clients.database.execute(
        query="""
            UPDATE users
            SET avatar_upload_id = NULL
            WHERE id = :user_id
        """,
        values={"user_id": user_id},
    )
