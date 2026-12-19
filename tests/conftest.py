from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from aguasgo import AguasGoClient
from fake_office import EMAIL, OTP, PASSWORD, FakeOffice

type ServerFactory = Callable[[web.Application], Awaitable[TestServer]]


@pytest.fixture
def office() -> FakeOffice:
    return FakeOffice()


@pytest.fixture
async def office_url(office: FakeOffice, aiohttp_server: ServerFactory) -> str:
    server = await aiohttp_server(office.app())
    return str(server.make_url("")).rstrip("/")


@pytest.fixture
async def http() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar()) as session:
        yield session


@pytest.fixture
async def client(office_url: str, http: aiohttp.ClientSession) -> AguasGoClient:
    return AguasGoClient(office_url, session=http, window_delay=0)


@pytest.fixture
async def logged_client(client: AguasGoClient) -> AguasGoClient:
    challenge = await client.login(EMAIL, PASSWORD)
    assert challenge is not None
    await client.verify_otp(challenge, OTP)
    return client
