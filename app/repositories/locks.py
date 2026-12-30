from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator

import app.clients


class AlreadyLocked(Exception):
    pass


@contextlib.asynccontextmanager
async def only_one(name: str) -> AsyncIterator[None]:
    """
    Raises `AlreadyLocked` if somebody else is in here with the same name, in any instance of this service.

    MySQL ties the lock to a connection, and frees it if that's lost. Queries inside use the same connection.
    """
    async with app.clients.database.connection() as connection:
        acquired = await connection.fetch_val(
            query="SELECT GET_LOCK(:name, 0)",
            values={"name": name},
        )
        if acquired != 1:
            raise AlreadyLocked
        try:
            yield
        finally:
            await connection.fetch_val(
                query="SELECT RELEASE_LOCK(:name)",
                values={"name": name},
            )
