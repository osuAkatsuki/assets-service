from __future__ import annotations

import logging

import aiohttp
import botocore.exceptions

import app.clients


async def put(
    bucket: str,
    key: str,
    content: bytes,
    content_type: str,
    cache_control: str,
) -> bool:
    """Returns whether the file was stored."""
    try:
        await app.clients.r2_client.put_object(
            Bucket=bucket,
            Key=key,
            Body=content,
            ContentType=content_type,
            CacheControl=cache_control,
        )
    except (
        botocore.exceptions.BotoCoreError,
        botocore.exceptions.ClientError,
        aiohttp.ClientError,
        TimeoutError,
    ) as exc:
        logging.error("Failed to store a file in R2", exc_info=exc)
        return False

    return True


async def delete(bucket: str, key: str) -> bool:
    """Returns whether the file is gone, which includes that it never existed."""
    try:
        await app.clients.r2_client.delete_object(Bucket=bucket, Key=key)
    except (
        botocore.exceptions.BotoCoreError,
        botocore.exceptions.ClientError,
        aiohttp.ClientError,
        TimeoutError,
    ) as exc:
        logging.error("Failed to delete a file from R2", exc_info=exc)
        return False

    return True
