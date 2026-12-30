from __future__ import annotations

import contextlib
from collections.abc import AsyncIterator

import app.clients

# In seconds
MAX_WAIT = 10


class LockNotAvailable(Exception):
    pass


@contextlib.asynccontextmanager
async def only_one(name: str) -> AsyncIterator[None]:
    """
    Lets nobody else in with the same name until it's done, in any instance of this service. Raises `LockNotAvailable` if
    that takes too long.

    MySQL ties the lock to a connection, and frees it if that's lost. Queries inside use the same connection.
    """
    async with app.clients.database.connection() as connection:
        acquired = await connection.fetch_val(
            query="SELECT GET_LOCK(:name, :max_wait)",
            values={"name": name, "max_wait": MAX_WAIT},
        )
        if acquired != 1:
            raise LockNotAvailable
        try:
            yield
        finally:
            await connection.fetch_val(
                query="SELECT RELEASE_LOCK(:name)",
                values={"name": name},
            )
