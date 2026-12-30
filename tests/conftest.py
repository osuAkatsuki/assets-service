from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator
from datetime import datetime
from datetime import UTC
from typing import Any
from unittest import mock

import botocore.exceptions
import pytest
from fastapi.testclient import TestClient

for name in (
    "APP_ENV",
    "APP_HOST",
    "APP_API_KEY",
    "CODE_HOTRELOAD",
    "AWS_S3_REGION",
    "AWS_S3_ACCESS_KEY_ID",
    "AWS_S3_SECRET_ACCESS_KEY",
    "AWS_S3_ENDPOINT_URL",
    "AWS_S3_BUCKET_NAME",
    "R2_ACCESS_KEY_ID",
    "R2_SECRET_ACCESS_KEY",
    "R2_ENDPOINT_URL",
    "R2_BUCKET_NAME",
    "R2_ORIGINALS_BUCKET_NAME",
    "CLOUDFLARE_ZONE_ID",
    "CLOUDFLARE_CACHE_TOKEN",
    "DB_USER",
    "DB_PASS",
    "DB_HOST",
    "DB_NAME",
):
    os.environ[name] = "test"
os.environ["APP_PORT"] = "80"
os.environ["DB_PORT"] = "3306"
os.environ["R2_BUCKET_NAME"] = "public"
os.environ["R2_ORIGINALS_BUCKET_NAME"] = "originals"
os.environ["DEFAULT_AVATAR_FILENAME"] = "default.png"

import app.api.v1.responses
import app.clients
from app.thumbnail_cache import ThumbnailCache
from main import asgi_app


class NoSuchKey(botocore.exceptions.ClientError):
    pass


class Storage:
    """Answers like S3, with the files that a test puts in it."""

    exceptions = mock.Mock(NoSuchKey=NoSuchKey)

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.broken = False
        self.sent: list[str] = []

    async def get_object(
        self,
        *,
        Bucket: str,
        Key: str,
        IfNoneMatch: str | None = None,
    ) -> dict[str, object]:
        if self.broken:
            raise _refusal(botocore.exceptions.ClientError, 500)
        if Key not in self.files:
            raise _refusal(NoSuchKey, 404)
        body = self.files[Key]
        etag = f'"{body.hex()}"'
        if IfNoneMatch == etag:
            raise _refusal(botocore.exceptions.ClientError, 304)
        self.sent.append(Key)
        return {
            "Body": mock.Mock(read=mock.AsyncMock(return_value=body)),
            "ContentType": "image/png",
            "ETag": etag,
            "LastModified": datetime(2023, 5, 6, 7, 8, 9, tzinfo=UTC),
        }

    async def put_object(self, *, Bucket: str, Key: str, Body: bytes, **_: str) -> None:
        if self.broken:
            raise _refusal(botocore.exceptions.ClientError, 500)
        self.files[Key] = Body

    async def delete_object(self, *, Bucket: str, Key: str) -> None:
        if self.broken:
            raise _refusal(botocore.exceptions.ClientError, 500)
        self.files.pop(Key, None)


def _refusal(
    kind: type[botocore.exceptions.ClientError],
    status: int,
) -> botocore.exceptions.ClientError:
    return kind({"ResponseMetadata": {"HTTPStatusCode": status}}, "GetObject")


@pytest.fixture
def storage(monkeypatch: pytest.MonkeyPatch) -> Storage:
    storage = Storage()
    monkeypatch.setattr(app.clients, "s3_client", storage, raising=False)
    monkeypatch.setattr(
        app.api.v1.responses,
        "thumbnail_cache",
        ThumbnailCache(max_bytes=1024 * 1024),
    )
    return storage


class UploadStorage:
    """Takes files like R2, and keeps them as `<bucket>/<key>`."""

    def __init__(self) -> None:
        self.files: dict[str, dict[str, object]] = {}
        self.refused_bucket: str | None = None

    async def put_object(self, *, Bucket: str, Key: str, **file: object) -> None:
        if Bucket == self.refused_bucket:
            raise _refusal(botocore.exceptions.ClientError, 500)
        self.files[f"{Bucket}/{Key}"] = file

    async def delete_objects(
        self,
        *,
        Bucket: str,
        Delete: dict[str, Any],
    ) -> dict[str, object]:
        assert len(Delete["Objects"]) <= 1000
        if Bucket == self.refused_bucket:
            return {"Errors": Delete["Objects"]}
        for file in Delete["Objects"]:
            self.files.pop(f"{Bucket}/{file['Key']}", None)
        return {}


@pytest.fixture
def upload_storage(monkeypatch: pytest.MonkeyPatch) -> UploadStorage:
    upload_storage = UploadStorage()
    monkeypatch.setattr(app.clients, "r2_client", upload_storage, raising=False)
    return upload_storage


class Cloudflare:
    """Remembers what was cleared from its cache."""

    def __init__(self) -> None:
        self.cleared: list[tuple[str, str]] = []
        self.refused_kind: str | None = None

    @contextlib.asynccontextmanager
    async def post(self, path: str, json: dict[str, list[str]]) -> AsyncIterator[Any]:
        assert path == "zones/test/purge_cache"
        ((kind, items),) = json.items()
        assert 0 < len(items) <= 100
        is_allowed = kind != self.refused_kind
        if is_allowed:
            self.cleared += [(kind, item) for item in items]
        yield mock.Mock(
            ok=is_allowed,
            status=200 if is_allowed else 429,
            text=mock.AsyncMock(return_value="{}"),
        )


@pytest.fixture(autouse=True)
def cloudflare(monkeypatch: pytest.MonkeyPatch) -> Cloudflare:
    cloudflare = Cloudflare()
    monkeypatch.setattr(app.clients, "cloudflare_client", cloudflare, raising=False)
    return cloudflare


class Database:
    """Knows the queries about uploads, and forgets what a failed transaction did."""

    def __init__(self) -> None:
        self.uploads: list[dict[str, Any]] = []
        self.avatar_upload_ids: dict[int, str | None] = {1001: None}
        self.profile_backgrounds: dict[int, dict[str, Any]] = {}
        self.clans: dict[int, dict[str, str | None]] = {
            7: {"icon_upload_id": None, "background_upload_id": None},
        }
        self.locked: set[str] = set()

    @contextlib.asynccontextmanager
    async def connection(self) -> AsyncIterator[Database]:
        yield self

    async def fetch_val(self, query: str, values: dict[str, Any]) -> int:
        name = values["name"]
        if "RELEASE_LOCK" in query:
            self.locked.remove(name)
            return 1
        if name in self.locked:
            return 0
        self.locked.add(name)
        return 1

    @contextlib.asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        before = list(self.uploads), dict(self.avatar_upload_ids)
        try:
            yield
        except BaseException:
            self.uploads, self.avatar_upload_ids = before
            raise

    async def fetch_all(
        self,
        query: str,
        values: dict[str, Any],
    ) -> list[dict[str, Any]]:
        if "FROM users" in query:
            after = [id_ for id_ in self.avatar_upload_ids if id_ > values["after_id"]]
            return [{"id": id_} for id_ in sorted(after)[: values["limit"]]]
        if "BETWEEN" in query:
            return [
                upload
                for upload in self.uploads
                if values["first_id"]
                <= upload["uploaded_by_user_id"]
                <= values["last_id"]
            ]
        if "clan_id = " in query:
            return [
                upload
                for upload in self.uploads
                if (upload["clan_id"], upload["type"])
                == (values["clan_id"], values["type"])
            ]
        return [
            upload
            for upload in self.uploads
            if upload["uploaded_by_user_id"] == values["user_id"]
            and upload["type"] == values["type"]
        ]

    async def execute(self, query: str, values: dict[str, Any]) -> int:
        if "INSERT INTO uploads" in query:
            self.uploads.append({"type": "avatar", **values})
            return 0
        if "UPDATE clans" in query:
            if values["clan_id"] not in self.clans:
                return 0
            self.clans[values["clan_id"]][_clan_column(query)] = values["upload_id"]
            return 1
        user_id = values["user_id"]
        if "INSERT INTO profile_backgrounds" in query:
            self.profile_backgrounds[user_id] = {
                "type": values["type"],
                "upload_id": values["upload_id"],
            }
            return 0
        if "DELETE FROM profile_backgrounds" in query:
            self.profile_backgrounds.pop(user_id, None)
            return 0
        if user_id not in self.avatar_upload_ids:
            return 0
        self.avatar_upload_ids[user_id] = values.get("upload_id")
        return 1


def _clan_column(query: str) -> str:
    (column,) = (
        name for name in ("icon_upload_id", "background_upload_id") if name in query
    )
    return column


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch) -> Database:
    database = Database()
    monkeypatch.setattr(app.clients, "database", database, raising=False)
    return database


@pytest.fixture
def client() -> TestClient:
    return TestClient(asgi_app)
