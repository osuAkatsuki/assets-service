from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from typing import Any

import aiohttp
import botocore.exceptions

import app.clients
import settings


@dataclass(frozen=True)
class Download:
    body: bytes
    content_type: str
    etag: str
    last_modified: datetime


class NoDownload(Enum):
    NOT_FOUND = "not_found"
    NOT_MODIFIED = "not_modified"
    FAILED = "failed"


async def download(
    file_name: str,
    directory: str,
    known_etag: str | None = None,
) -> Download | NoDownload:
    """Returns the file, unless its version is the one with `known_etag`."""
    condition: dict[str, Any] = (
        {} if known_etag is None else {"IfNoneMatch": known_etag}
    )
    try:
        response = await app.clients.s3_client.get_object(
            Bucket=settings.AWS_S3_BUCKET_NAME,
            Key=f"{directory}/{file_name}",
            **condition,
        )
        body = await response["Body"].read()
    except app.clients.s3_client.exceptions.NoSuchKey:
        return NoDownload.NOT_FOUND
    except botocore.exceptions.ClientError as exc:
        if exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode") == 304:
            return NoDownload.NOT_MODIFIED
        logging.error("Failed to download file from S3", exc_info=exc)
        return NoDownload.FAILED
    except (
        botocore.exceptions.BotoCoreError,
        aiohttp.ClientError,
        TimeoutError,
    ) as exc:
        logging.error("Failed to download file from S3", exc_info=exc)
        return NoDownload.FAILED

    return Download(
        body=body,
        content_type=response["ContentType"],
        etag=response["ETag"],
        last_modified=response["LastModified"],
    )


async def put(
    file_name: str,
    directory: str,
    content: bytes,
    content_type: str,
) -> bool:
    """Returns whether the file was stored."""
    try:
        await app.clients.s3_client.put_object(
            Bucket=settings.AWS_S3_BUCKET_NAME,
            Key=f"{directory}/{file_name}",
            Body=content,
            ContentType=content_type,
        )
    except (
        botocore.exceptions.BotoCoreError,
        botocore.exceptions.ClientError,
        aiohttp.ClientError,
        TimeoutError,
    ) as exc:
        logging.error("Failed to store a file in S3", exc_info=exc)
        return False

    return True


async def delete(file_name: str, directory: str) -> bool:
    """Returns whether the file is gone, which includes that it never existed."""
    try:
        await app.clients.s3_client.delete_object(
            Bucket=settings.AWS_S3_BUCKET_NAME,
            Key=f"{directory}/{file_name}",
        )
    except app.clients.s3_client.exceptions.NoSuchKey:
        return True
    except (botocore.exceptions.BotoCoreError, botocore.exceptions.ClientError) as exc:
        logging.error("Failed to delete file from S3", exc_info=exc)
        return False

    return True
