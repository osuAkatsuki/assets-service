from __future__ import annotations

import logging
from typing import Literal

import aiohttp

import app.clients
import settings

# Cloudflare's limit
MAX_ITEMS_AT_ONCE = 100


async def clear_cache(
    kind: Literal["files", "prefixes", "tags"],
    items: list[str],
) -> bool:
    """
    Returns whether Cloudflare doesn't keep any of them anymore, which includes that it never did.

    `files` are whole addresses. `prefixes` are the start of some, without `https://`. `tags` are from the `Cache-Tag`
    header. Our plan allows 800 files a second, but only 5 requests a minute with prefixes or tags (up to 25 at once).
    """
    for start in range(0, len(items), MAX_ITEMS_AT_ONCE):
        try:
            async with app.clients.cloudflare_client.post(
                f"zones/{settings.CLOUDFLARE_ZONE_ID}/purge_cache",
                json={kind: items[start : start + MAX_ITEMS_AT_ONCE]},
            ) as response:
                is_cleared = response.ok
                answer = await response.text()
        except (aiohttp.ClientError, TimeoutError) as exc:
            logging.error("Failed to clear Cloudflare's cache", exc_info=exc)
            return False
        if not is_cleared:
            logging.error(
                "Failed to clear Cloudflare's cache",
                extra={"status": response.status, "answer": answer[:1000]},
            )
            return False

    return True
