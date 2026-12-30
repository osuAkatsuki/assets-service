from __future__ import annotations

import app.clients


async def fetch_icon_upload_id(clan_id: int) -> str | None:
    upload_id: str | None = await app.clients.database.fetch_val(
        query="""
            SELECT icon_upload_id
            FROM clans
            WHERE id = :clan_id
        """,
        values={"clan_id": clan_id},
    )
    return upload_id


async def fetch_background_upload_id(clan_id: int) -> str | None:
    upload_id: str | None = await app.clients.database.fetch_val(
        query="""
            SELECT background_upload_id
            FROM clans
            WHERE id = :clan_id
        """,
        values={"clan_id": clan_id},
    )
    return upload_id


async def set_icon_upload_id(clan_id: int, upload_id: str | None) -> bool:
    """Returns whether the clan exists, if it's a new upload."""
    changed_rows: int = await app.clients.database.execute(
        query="""
            UPDATE clans
            SET icon_upload_id = :upload_id
            WHERE id = :clan_id
        """,
        values={"clan_id": clan_id, "upload_id": upload_id},
    )
    return changed_rows == 1


async def set_background_upload_id(clan_id: int, upload_id: str | None) -> bool:
    """Returns whether the clan exists, if it's a new upload."""
    changed_rows: int = await app.clients.database.execute(
        query="""
            UPDATE clans
            SET background_upload_id = :upload_id
            WHERE id = :clan_id
        """,
        values={"clan_id": clan_id, "upload_id": upload_id},
    )
    return changed_rows == 1
