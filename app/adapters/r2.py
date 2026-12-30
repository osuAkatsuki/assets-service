from __future__ import annotations

import logging

import aiohttp
import botocore.exceptions

import app.clients

# R2's limit
MAX_KEYS_AT_ONCE = 1000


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


async def delete(bucket: str, keys: list[str]) -> bool:
    """Returns whether the files are gone, which includes that they never existed."""
    for start in range(0, len(keys), MAX_KEYS_AT_ONCE):
        try:
            response = await app.clients.r2_client.delete_objects(
                Bucket=bucket,
                Delete={
                    "Objects": [
                        {"Key": key} for key in keys[start : start + MAX_KEYS_AT_ONCE]
                    ],
                    # Only answers with those that couldn't be deleted
                    "Quiet": True,
                },
            )
        except (
            botocore.exceptions.BotoCoreError,
            botocore.exceptions.ClientError,
            aiohttp.ClientError,
            TimeoutError,
        ) as exc:
            logging.error("Failed to delete files from R2", exc_info=exc)
            return False
        if response.get("Errors"):
            logging.error(
                "Failed to delete files from R2",
                extra={"errors": response["Errors"]},
            )
            return False

    return True
