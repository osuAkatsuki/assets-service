from __future__ import annotations

import os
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
        }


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


@pytest.fixture
def upload_storage(monkeypatch: pytest.MonkeyPatch) -> UploadStorage:
    upload_storage = UploadStorage()
    monkeypatch.setattr(app.clients, "r2_client", upload_storage, raising=False)
    return upload_storage


@pytest.fixture
def database(monkeypatch: pytest.MonkeyPatch) -> mock.Mock:
    database = mock.Mock(execute=mock.AsyncMock())
    monkeypatch.setattr(app.clients, "database", database, raising=False)
    return database


@pytest.fixture
def client() -> TestClient:
    return TestClient(asgi_app)
