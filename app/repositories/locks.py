from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator

import app.clients

# In seconds
MAX_WAIT = 10
TIME_BETWEEN_TRIES = 0.1


class LockNotAvailable(Exception):
    pass


@contextlib.asynccontextmanager
async def only_one(name: str) -> AsyncIterator[None]:
    """
    Lets nobody else in with the same name until it's done, in any instance of this service. Raises `LockNotAvailable` if
    that takes too long.

    MySQL ties the lock to a connection, and frees it if that's lost. Queries inside use the same connection.
    """
    try:
        async with asyncio.timeout(MAX_WAIT) as waiting:
            while True:
                # Given back between tries, so that those who wait don't take the connections of everybody else.
                async with app.clients.database.connection() as connection:
                    acquired = await connection.fetch_val(
                        query="SELECT GET_LOCK(:name, 0)",
                        values={"name": name},
                    )
                    if acquired == 1:
                        waiting.reschedule(None)
                        try:
                            yield
                        finally:
                            await connection.fetch_val(
                                query="SELECT RELEASE_LOCK(:name)",
                                values={"name": name},
                            )
                        return
                await asyncio.sleep(TIME_BETWEEN_TRIES)
    except TimeoutError as exc:
        if waiting.expired():
            raise LockNotAvailable from exc
        raise
