from __future__ import annotations

import asyncio
import itertools
import logging
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import aiohttp
import pytest
from aiohttp import web

from aguasgo import (
    AguasGoApiError,
    AguasGoBlockedError,
    AguasGoClient,
    AguasGoConnectionError,
    AguasGoInvalidCredentialsError,
    AguasGoInvalidOtpError,
    AguasGoPasswordResetRequiredError,
    AguasGoRequestError,
    AguasGoServiceUnavailableError,
    AguasGoSessionExpiredError,
    AguasGoTermsAcceptanceRequiredError,
    SessionState,
    date_windows,
    get_site,
)
from aguasgo import client as client_module
from fake_office import EMAIL, OTP, PASSWORD, SESSION_COOKIE, TZ, FakeOffice

if TYPE_CHECKING:
    from aiohttp.test_utils import TestServer

    from conftest import ServerFactory


def today() -> date:
    return datetime.now(TZ).date()


# date_windows -------------------------------------------------------------------------


def test_date_windows_splits_inclusive_ranges() -> None:
    windows = date_windows(date(2026, 7, 1), date(2026, 7, 31), 14)
    assert windows == [
        (date(2026, 7, 1), date(2026, 7, 14)),
        (date(2026, 7, 15), date(2026, 7, 28)),
        (date(2026, 7, 29), date(2026, 7, 31)),
    ]
    assert date_windows(date(2026, 7, 1), date(2026, 7, 1), 14) == [
        (date(2026, 7, 1), date(2026, 7, 1))
    ]


@pytest.mark.parametrize(
    ("start", "end", "days"),
    [(date(2026, 7, 2), date(2026, 7, 1), 14), (date(2026, 7, 1), date(2026, 7, 2), 0)],
)
def test_date_windows_rejects_invalid(start: date, end: date, days: int) -> None:
    with pytest.raises(ValueError, match="must"):
        date_windows(start, end, days)


# construction ---------------------------------------------------------------------------


def test_rejects_insecure_site() -> None:
    with pytest.raises(ValueError, match="https"):
        AguasGoClient("http://www.emivasa.es")


def test_accepts_known_site() -> None:
    client = AguasGoClient(get_site("emivasa"))
    assert client.base_url == "https://www.emivasa.es"
    assert not client.is_authenticated
    with pytest.raises(AguasGoSessionExpiredError):
        client.export_session()


def test_rejects_session_from_other_site() -> None:
    state = SessionState(
        base_url="https://www.egevasa.es", cookies={}, authenticated_at=datetime.now(UTC)
    )
    with pytest.raises(ValueError, match="different site"):
        AguasGoClient(get_site("emivasa"), session_state=state)


async def test_warns_about_shared_cookie_jar(caplog: pytest.LogCaptureFixture) -> None:
    async with aiohttp.ClientSession() as session:
        with caplog.at_level(logging.WARNING):
            AguasGoClient("https://www.emivasa.es", session=session)
    assert "DummyCookieJar" in caplog.text


async def test_owned_session_is_closed(office_url: str) -> None:
    async with AguasGoClient(office_url) as client:
        assert await client.login(EMAIL, PASSWORD) is not None
        session = client._session
        assert session is not None
    assert session.closed
    await client.close()


# login ----------------------------------------------------------------------------------


async def test_login_with_otp(client: AguasGoClient, office: FakeOffice) -> None:
    challenge = await client.login(EMAIL, PASSWORD)
    assert challenge is not None
    assert PASSWORD not in repr(challenge)
    authenticated_before_code = client.is_authenticated
    assert not authenticated_before_code
    await client.verify_otp(challenge, " 123-456 ")
    assert client.is_authenticated
    state = client.export_session()
    assert SESSION_COOKIE in state.cookies
    assert office.calls[-1] == "GET /VirtualOffice/Secure"


async def test_login_direct(client: AguasGoClient, office: FakeOffice) -> None:
    office.login_mode = "direct"
    assert await client.login(EMAIL, PASSWORD) is None
    assert client.is_authenticated


async def test_login_requires_values(client: AguasGoClient) -> None:
    with pytest.raises(ValueError, match="required"):
        await client.login("", PASSWORD)


@pytest.mark.parametrize(
    ("mode", "email", "error"),
    [
        ("otp", "other@example.com", AguasGoInvalidCredentialsError),
        ("expired_password", EMAIL, AguasGoPasswordResetRequiredError),
        ("terms", EMAIL, AguasGoTermsAcceptanceRequiredError),
        ("generic_error", EMAIL, AguasGoApiError),
        ("silent_error", EMAIL, AguasGoApiError),
        ("weird", EMAIL, AguasGoApiError),
    ],
)
async def test_login_errors(
    client: AguasGoClient, office: FakeOffice, mode: str, email: str, error: type[Exception]
) -> None:
    office.login_mode = mode
    with pytest.raises(error):
        await client.login(email, PASSWORD)
    assert not client.is_authenticated


async def test_wrong_otp(client: AguasGoClient) -> None:
    challenge = await client.login(EMAIL, PASSWORD)
    assert challenge is not None
    with pytest.raises(AguasGoInvalidOtpError, match="no es correcto"):
        await client.verify_otp(challenge, "000000")
    assert not client.is_authenticated


@pytest.mark.parametrize("code", ["12345", "1234567", "abcdef", "١٢٣٤٥٦"])
async def test_malformed_otp_is_not_sent(
    client: AguasGoClient, office: FakeOffice, code: str
) -> None:
    challenge = await client.login(EMAIL, PASSWORD)
    assert challenge is not None
    calls = len(office.calls)
    with pytest.raises(AguasGoInvalidOtpError, match="6 digits"):
        await client.verify_otp(challenge, code)
    assert len(office.calls) == calls


async def test_otp_asked_again(client: AguasGoClient, office: FakeOffice) -> None:
    office.login_mode = "otp_again"
    challenge = await client.login(EMAIL, PASSWORD)
    assert challenge is not None
    with pytest.raises(AguasGoInvalidOtpError, match="another"):
        await client.verify_otp(challenge, OTP)


@pytest.mark.parametrize("style", ["redirect", "login_html"])
async def test_session_not_accepted_after_otp(
    client: AguasGoClient, office: FakeOffice, style: str
) -> None:
    office.login_mode = "otp_not_accepted"
    office.expired_style = style
    challenge = await client.login(EMAIL, PASSWORD)
    assert challenge is not None
    with pytest.raises(AguasGoSessionExpiredError):
        await client.verify_otp(challenge, OTP)
    assert not client.is_authenticated


async def test_offsite_redirect_is_ignored(client: AguasGoClient, office: FakeOffice) -> None:
    office.login_mode = "otp_offsite"
    challenge = await client.login(EMAIL, PASSWORD)
    assert challenge is not None
    await client.verify_otp(challenge, OTP)
    assert office.calls[-1] == "GET /VirtualOffice/Secure"


async def test_login_page_error(client: AguasGoClient, office: FakeOffice) -> None:
    office.force_status = 204
    with pytest.raises(AguasGoApiError, match="204"):
        await client.login(EMAIL, PASSWORD)


# sessions -------------------------------------------------------------------------------


async def test_resume_exported_session(
    logged_client: AguasGoClient, office_url: str, http: aiohttp.ClientSession
) -> None:
    state = SessionState.from_dict(logged_client.export_session().to_dict())
    resumed = AguasGoClient(office_url, session=http, session_state=state)
    assert resumed.is_authenticated
    contracts = await resumed.get_contracts()
    assert contracts[0].reference == "12345678/001"


async def test_requires_login(client: AguasGoClient) -> None:
    with pytest.raises(AguasGoSessionExpiredError, match="Not authenticated"):
        await client.get_contracts()


@pytest.mark.parametrize("style", ["redirect", "login_html", "401"])
async def test_expired_session(
    logged_client: AguasGoClient, office: FakeOffice, style: str
) -> None:
    office.expired_style = style
    for session in office.sessions.values():
        session.authenticated = False
    with pytest.raises(AguasGoSessionExpiredError):
        await logged_client.get_contracts()
    assert not logged_client.is_authenticated


async def test_logout(logged_client: AguasGoClient, office: FakeOffice) -> None:
    await logged_client.logout()
    assert not logged_client.is_authenticated
    assert "GET /VirtualOffice/Secure/Logout" in office.calls
    assert not any(s.authenticated for s in office.sessions.values())
    await logged_client.logout()  # no-op when already logged out


# data -----------------------------------------------------------------------------------


async def test_contracts_and_selection(logged_client: AguasGoClient, office: FakeOffice) -> None:
    (contract,) = await logged_client.get_contracts()
    assert contract.address == "C/ FALSA, 123, 1ª A"
    assert contract.town == "VALÈNCIA"
    assert contract.selection_code == "CODE-ABC_123"
    await logged_client.select_contract(contract)
    assert office.selected == ["CODE-ABC_123"]


async def test_selection_errors(logged_client: AguasGoClient) -> None:
    (contract,) = await logged_client.get_contracts()
    with pytest.raises(ValueError, match="selection code"):
        await logged_client.select_contract(
            type(contract)(reference="x", address="", town="", status="", selection_code="")
        )
    with pytest.raises(AguasGoApiError, match="selection"):
        await logged_client.select_contract(
            type(contract)(reference="x", address="", town="", status="", selection_code="other")
        )


async def test_hourly_long_range_is_windowed(
    logged_client: AguasGoClient, office: FakeOffice
) -> None:
    office.hourly_alarm = "Consumos nocturnos continuos los días: 15/12."
    start, end = date(2026, 3, 1), date(2026, 4, 5)
    result = await logged_client.get_hourly_consumption(start, end)
    windows = [(s, e) for kind, s, e in office.windows if kind == "hourly"]
    assert windows == [(s, e + timedelta(days=1)) for s, e in date_windows(start, end, 13)]
    assert all((e - s).days + 1 <= 14 for s, e in windows)
    # 36 days, one of them with the spring DST change (23 hours)
    assert len(result.readings) == 36 * 24 - 1
    starts = [r.start for r in result.readings]
    assert starts == sorted(set(starts))
    assert all(b - a == timedelta(hours=1) for a, b in itertools.pairwise(starts))
    assert result.readings[0].start == datetime(2026, 2, 28, 23, tzinfo=UTC)
    assert result.alarms == ("Consumos nocturnos continuos los días: 15/12.",)


async def test_hourly_last_hour_of_window(logged_client: AguasGoClient) -> None:
    result = await logged_client.get_hourly_consumption(date(2026, 1, 1), date(2026, 1, 1))
    assert len(result.readings) == 24
    assert result.readings[-1].start == datetime(2026, 1, 1, 22, tzinfo=UTC)


async def test_hourly_partial_recent_day(logged_client: AguasGoClient, office: FakeOffice) -> None:
    now = datetime.now(TZ).replace(minute=0, second=0, microsecond=0)
    office.published_until = now - timedelta(hours=20)
    result = await logged_client.get_hourly_consumption(today() - timedelta(days=2), today())
    assert result.readings[-1].start == (now - timedelta(hours=21)).astimezone(UTC)


async def test_hourly_rejects_future(logged_client: AguasGoClient) -> None:
    with pytest.raises(ValueError, match="future"):
        await logged_client.get_hourly_consumption(today(), today() + timedelta(days=1))


async def test_hourly_window_rejected_by_site(
    logged_client: AguasGoClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client_module, "HOURLY_MAX_WINDOW_DAYS", 20)
    with pytest.raises(AguasGoRequestError, match="15 días") as err:
        await logged_client.get_hourly_consumption(date(2026, 1, 1), date(2026, 1, 20))
    assert err.value.messages == ["El periodo máximo es de 15 días"]


async def test_window_delay(office_url: str, http: aiohttp.ClientSession) -> None:
    client = AguasGoClient(office_url, session=http, window_delay=0.01)
    challenge = await client.login(EMAIL, PASSWORD)
    assert challenge is not None
    await client.verify_otp(challenge, OTP)
    result = await client.get_daily_readings(date(2020, 1, 1), today())
    assert len(result) == 181
    assert result[0].period_end == today() - timedelta(days=180)
    assert await client.get_daily_readings(date(2020, 1, 1), date(2020, 2, 1)) == []


async def test_hourly_without_data(logged_client: AguasGoClient) -> None:
    result = await logged_client.get_hourly_consumption(date(2020, 7, 1), date(2020, 7, 14))
    assert result.readings == ()


async def test_daily_and_billed(logged_client: AguasGoClient, office: FakeOffice) -> None:
    first = today() - timedelta(days=5)
    daily = await logged_client.get_daily_readings(first, today() - timedelta(days=3))
    assert [d.period_end for d in daily] == [first + timedelta(days=n) for n in range(3)]
    assert daily[0].meter_reading_m3 == pytest.approx(1397.8083)
    assert daily[0].consumption_m3 == pytest.approx(0.1385)
    billed = await logged_client.get_billed_readings(date(2015, 1, 1), today())
    windows = [(s, e) for kind, s, e in office.windows if kind == "billed"]
    assert windows[0][0] == today() - timedelta(days=5 * 365)
    assert len(windows) == 2
    assert billed[0].reading_type == "Real"
    assert billed[0].remarks is None
    calls = len(office.calls)
    assert await logged_client.get_billed_readings(date(2010, 1, 1), date(2011, 1, 1)) == []
    assert len(office.calls) == calls


async def test_invoices(logged_client: AguasGoClient, office: FakeOffice) -> None:
    invoices = await logged_client.get_invoices(date(2010, 1, 1), today())
    windows = [(s, e) for kind, s, e in office.windows if kind == "invoices"]
    assert len(windows) == 1
    assert windows[0][0] > today() - timedelta(days=6 * 366)
    assert windows[0][1] == today()
    assert [i.concept for i in invoices] == ["ALTA", "2026 5º Bimestre", "2026 6º Bimestre"]
    assert [i.billing_period for i in invoices] == [None, "2026/5", "2026/6"]
    assert [i.amount_eur for i in invoices] == [1084.86, 78.65, 77.42]
    assert invoices[-1].issued_on == today()
    assert invoices[-1].status == "Pagada"
    assert "FAKE" not in repr(invoices[-1])
    calls = len(office.calls)
    assert await logged_client.get_invoices(date(2010, 1, 1), date(2011, 1, 1)) == []
    assert len(office.calls) == calls
    with pytest.raises(ValueError, match="future"):
        await logged_client.get_invoices(today(), today() + timedelta(days=1))


# transport errors -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (500, "", AguasGoServiceUnavailableError),
        (503, "", AguasGoServiceUnavailableError),
        (429, "", AguasGoBlockedError),
        (403, "<html>Access Denied</html>", AguasGoBlockedError),
        (403, "", AguasGoSessionExpiredError),
        (404, "", AguasGoApiError),
    ],
)
async def test_http_errors(
    logged_client: AguasGoClient,
    office: FakeOffice,
    status: int,
    body: str,
    error: type[Exception],
) -> None:
    office.force_status = status
    office.force_body = body
    with pytest.raises(error):
        await logged_client.get_contracts()


async def test_unexpected_redirect(
    aiohttp_server: ServerFactory, http: aiohttp.ClientSession
) -> None:
    async def handler(_: web.Request) -> web.Response:
        raise web.HTTPFound("/elsewhere")

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    server: TestServer = await aiohttp_server(app)
    client = AguasGoClient(str(server.make_url("")), session=http)
    with pytest.raises(AguasGoApiError, match="redirect"):
        await client.login(EMAIL, PASSWORD)


async def _serve(aiohttp_server: ServerFactory, response: web.Response) -> str:
    async def handler(_: web.Request) -> web.Response:
        return response

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    server: TestServer = await aiohttp_server(app)
    return str(server.make_url(""))


def _resumed(url: str, http: aiohttp.ClientSession) -> AguasGoClient:
    state = SessionState(base_url=url, cookies={"a": "b"}, authenticated_at=datetime.now(UTC))
    return AguasGoClient(url, session=http, session_state=state)


async def test_invalid_json(aiohttp_server: ServerFactory, http: aiohttp.ClientSession) -> None:
    url = await _serve(aiohttp_server, web.Response(text="{", content_type="application/json"))
    with pytest.raises(AguasGoApiError, match="invalid JSON"):
        await _resumed(url, http).get_contracts()


async def test_non_json_answer(aiohttp_server: ServerFactory, http: aiohttp.ClientSession) -> None:
    url = await _serve(
        aiohttp_server, web.Response(body=b"", content_type="application/octet-stream")
    )
    with pytest.raises(AguasGoApiError, match="content type"):
        await _resumed(url, http).get_contracts()


async def test_connection_error(http: aiohttp.ClientSession, unused_tcp_port: int) -> None:
    client = _resumed(f"http://127.0.0.1:{unused_tcp_port}", http)
    with pytest.raises(AguasGoConnectionError):
        await client.get_contracts()


async def test_timeout(aiohttp_server: ServerFactory, http: aiohttp.ClientSession) -> None:
    async def slow(_: web.Request) -> web.Response:
        await asyncio.sleep(1)
        return web.json_response({})

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", slow)
    server: TestServer = await aiohttp_server(app)
    url = str(server.make_url(""))
    state = SessionState(base_url=url, cookies={}, authenticated_at=datetime.now(UTC))
    client = AguasGoClient(url, session=http, session_state=state, request_timeout=0.05)
    with pytest.raises(AguasGoConnectionError, match="Timeout"):
        await client.get_contracts()


async def test_cookie_updates(aiohttp_server: ServerFactory, http: aiohttp.ClientSession) -> None:
    seen: list[str] = []

    async def handler(request: web.Request) -> web.Response:
        seen.append(request.headers.get("Cookie", ""))
        response = web.json_response({"result": True, "data": []})
        response.set_cookie("new", "1")
        response.set_cookie("gone", "", max_age=0)
        response.set_cookie("old", "x", expires="Thu, 01 Jan 1970 00:00:00 GMT")
        response.set_cookie("bad", "y", expires="not a date")
        response.set_cookie("naive", "z", expires="Thu, 01 Jan 1970 00:00:00 -0000")
        return response

    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", handler)
    server: TestServer = await aiohttp_server(app)
    url = str(server.make_url(""))
    state = SessionState(
        base_url=url,
        cookies={"gone": "1", "old": "1", "keep": "1"},
        authenticated_at=datetime.now(UTC),
    )
    client = AguasGoClient(url, session=http, session_state=state)
    assert await client.get_contracts() == []
    cookies: dict[str, Any] = client.export_session().cookies
    assert cookies == {"keep": "1", "new": "1", "bad": "y"}
    assert seen == ["gone=1; old=1; keep=1"]


def test_years_ago_leap_day() -> None:
    assert client_module._years_ago(date(2028, 2, 29), 6) == date(2022, 2, 28)
    assert client_module._years_ago(date(2026, 12, 19), 6) == date(2020, 12, 19)
