from __future__ import annotations

import asyncio
import socket
from unittest import mock

import aiohttp
import pytest
from yarl import URL

from backfill_pictures import download_from_website
from backfill_pictures import is_website
from backfill_pictures import OnlyPublicAddresses


@pytest.mark.parametrize(
    ("address", "is_allowed"),
    [
        ("https://i.imgur.com/a.png", True),
        ("http://i.imgur.com/a.png", True),
        ("https://i.imgur.com:8080/a.png", False),
        ("http://10.0.0.1/a.png", False),
        ("http://[::1]/a.png", False),
        ("http://1.1.1.1/a.png", False),
        ("http://127.1/a.png", False),
        ("http://2130706433/a.png", False),
        ("http://0177.0.0.1/a.png", False),
        ("http://127.0.0.1./a.png", False),
        ("ftp://i.imgur.com/a.png", False),
        ("file:///etc/passwd", False),
        ("a.png", False),
    ],
)
def test_only_websites_are_asked(address: str, is_allowed: bool) -> None:
    assert is_website(URL(address)) == is_allowed


@pytest.mark.parametrize("ip_address", ["127.0.0.1", "172.17.0.1", "169.254.169.254"])
def test_names_of_our_own_services_are_refused(ip_address: str) -> None:
    found = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip_address, 80))]

    async def download() -> bytes | None:
        connector = aiohttp.TCPConnector(resolver=OnlyPublicAddresses())
        async with aiohttp.ClientSession(connector=connector) as session:
            return await download_from_website(session, URL("http://example.com/a.png"))

    with (
        mock.patch("socket.getaddrinfo", return_value=found),
        pytest.raises(aiohttp.ClientConnectorError) as refused,
    ):
        asyncio.run(download())
    assert str(refused.value.os_error) == "The website isn't public"
