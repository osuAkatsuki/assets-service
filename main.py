#!/usr/bin/env python3
import atexit
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import quote

import aiobotocore.session
import aiohttp
import uvicorn
from aiobotocore.config import AioConfig
from databases import Database
from databases import DatabaseURL
from fastapi import FastAPI

import app.clients
import app.exception_handling
import app.logging
import settings
from app.api.v1 import avatars as avatars_v1
from app.api.v1 import clans as clans_v1
from app.api.v1 import profile_backgrounds as profile_backgrounds_v1


def create_database(max_connections: int) -> Database:
    url = DatabaseURL("mysql+aiomysql://").replace(
        username=quote(settings.DB_USER, safe=""),
        password=quote(settings.DB_PASS, safe=""),
        hostname=settings.DB_HOST,
        port=settings.DB_PORT,
        database=settings.DB_NAME,
    )
    # Without a minimum, it only connects once a player changes a picture. Pictures are served without the database.
    return Database(url, min_size=0, max_size=max_connections, pool_recycle=60 * 60)


@asynccontextmanager
async def connected_clients(
    *,
    storage_connections: int = 10,
    database_connections: int = 5,
) -> AsyncIterator[None]:
    """`storage_connections` is for each of the two storages."""
    session = aiobotocore.session.get_session()
    config = AioConfig(max_pool_connections=storage_connections)

    async with (
        session.create_client(
            service_name="s3",
            region_name=settings.AWS_S3_REGION,
            aws_access_key_id=settings.AWS_S3_ACCESS_KEY_ID,
            aws_secret_access_key=settings.AWS_S3_SECRET_ACCESS_KEY,
            endpoint_url=settings.AWS_S3_ENDPOINT_URL,
            config=config,
        ) as app.clients.s3_client,
        session.create_client(
            service_name="s3",
            region_name="auto",
            aws_access_key_id=settings.R2_ACCESS_KEY_ID,
            aws_secret_access_key=settings.R2_SECRET_ACCESS_KEY,
            endpoint_url=settings.R2_ENDPOINT_URL,
            config=config,
        ) as app.clients.r2_client,
        create_database(database_connections) as app.clients.database,
        aiohttp.ClientSession(
            "https://api.cloudflare.com/client/v4/",
            headers={"Authorization": f"Bearer {settings.CLOUDFLARE_CACHE_TOKEN}"},
            timeout=aiohttp.ClientTimeout(total=10),
        ) as app.clients.cloudflare_client,
    ):
        yield


@asynccontextmanager
async def lifespan(asgi_app: FastAPI) -> AsyncIterator[None]:
    async with connected_clients():
        yield


asgi_app = FastAPI(lifespan=lifespan)


@asgi_app.get("/_health")
async def health():
    return {"status": "ok"}


asgi_app.include_router(avatars_v1.router)
asgi_app.include_router(profile_backgrounds_v1.router)
asgi_app.include_router(clans_v1.router)


def main() -> int:
    app.logging.configure_logging()

    app.exception_handling.hook_exception_handlers()
    atexit.register(app.exception_handling.unhook_exception_handlers)

    uvicorn.run(
        "main:asgi_app",
        reload=settings.CODE_HOTRELOAD,
        server_header=False,
        date_header=False,
        host=settings.APP_HOST,
        port=settings.APP_PORT,
        access_log=False,
        # nginx keeps idle connections open for an hour, and has to close them before this does.
        timeout_keep_alive=2 * 60 * 60,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
