"""Tests for the mobile app API client (fake server only)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import UTC, date, datetime
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from aguasgo import (
    AguasGoApiError,
    AguasGoAppClient,
    AguasGoBlockedError,
    AguasGoConnectionError,
    AguasGoContractNotFoundError,
    AguasGoInvalidCredentialsError,
    AguasGoRequestError,
    AguasGoServiceUnavailableError,
    AguasGoSessionExpiredError,
    AguasGoVerificationRequiredError,
    CurrentPeriod,
)
from aguasgo.app_client import (
    _token_expiry,
    encrypt_for_server,
    parse_billed,
    parse_current_period,
    parse_hourly,
    parse_towns,
    synthetic_reference,
)
from fake_app import EMAIL, HOME, PASSWORD, REFERENCE, FakeApp, day_rows, make_jwt

type ServerFactory = Callable[[web.Application], Awaitable[TestServer]]


def _authenticated(client: AguasGoAppClient) -> bool:
    """Read the property through a call (mypy keeps narrowing it across awaits)."""
    return client.is_authenticated


@pytest.fixture
def fake() -> FakeApp:
    return FakeApp()


@pytest.fixture
async def base_url(fake: FakeApp, aiohttp_server: ServerFactory) -> str:
    server = await aiohttp_server(fake.app())
    return str(server.make_url("/mobileapp/api/"))


@pytest.fixture
async def http() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as session:
        yield session


@pytest.fixture
def make_client(base_url: str, http: aiohttp.ClientSession) -> Callable[..., AguasGoAppClient]:
    def build(**kwargs: Any) -> AguasGoAppClient:
        return AguasGoAppClient(
            "01", session=http, base_url=base_url, day_delay=0, device_id="dev1", **kwargs
        )

    return build


async def test_towns_public(make_client: Callable[..., AguasGoAppClient]) -> None:
    towns = await make_client().get_towns()
    assert [(t.name, t.site_code) for t in towns] == [("VALÈNCIA", "01"), ("ÀGER", "03")]


async def test_login_contracts_and_data(
    fake: FakeApp, make_client: Callable[..., AguasGoAppClient]
) -> None:
    client = make_client()
    assert client.device_id == "dev1"
    assert client.site_code == "01"
    assert client.contract_reference is None
    await client.login(f" {EMAIL} ", PASSWORD)
    assert client.is_authenticated

    contracts = await client.get_contracts()
    assert len(contracts) == 1
    contract = contracts[0]
    assert contract.reference == synthetic_reference("01", "010", "C/ FALSA 123")
    assert contract.address == "C/ FALSA 123"
    assert contract.status == "Activo"

    fake.hourly["2026-12-20"] = day_rows("2026-12-20", [0.0, 2.0] + [0.0] * 22)
    fake.hourly["2026-12-21"] = day_rows("2026-12-21", [1.0] * 9)
    fake.hourly["2026-12-21"]["alarmas"] = [{"descTipo": "Consumo continuo", "txtAlarmas": "x"}]
    hourly = await client.get_hourly_consumption(date(2026, 12, 20), date(2026, 12, 21))
    assert len(hourly.readings) == 33
    assert hourly.readings[0].start == datetime(2026, 12, 19, 23, tzinfo=UTC)
    assert hourly.readings[1].consumption_liters == 2.0
    assert hourly.readings[0].meter_reading_m3 is None
    assert hourly.alarms == ("Consumo continuo",)

    billed = await client.get_billed_readings(date(2026, 1, 1), date(2026, 12, 31))
    assert [(b.read_on, b.period, b.consumption_m3) for b in billed] == [
        (date(2026, 8, 23), "2026-08-23", 18.0),
        (date(2026, 10, 23), "2026-10-23", 19.0),
    ]
    invoices = await client.get_invoices(date(2020, 1, 1), date(2026, 12, 31))
    assert [(i.concept, i.billing_period, i.amount_eur, i.status) for i in invoices] == [
        ("ALTA", None, 30.0, ""),
        ("2026 6º Bimestre", "2026/6", 77.42, "Pagado"),
    ]
    assert [i.payable for i in invoices] == [None, False]
    assert await client.get_invoices(date(2026, 12, 1), date(2026, 12, 31)) == []
    assert await client.get_current_period() == CurrentPeriod(
        start=date(2026, 10, 23),
        end=date(2026, 12, 23),
        consumption_m3=17.0,
        cost_eur=78.99,
        next_reading_on=None,
        next_invoice_on=date(2027, 1, 7),
        estimated=False,
    )
    assert fake.calls  # every call reached the fake
    await client.logout()
    assert not _authenticated(client)
    with pytest.raises(AguasGoSessionExpiredError):
        await client.get_contracts()


async def test_contract_reference(
    fake: FakeApp, make_client: Callable[..., AguasGoAppClient]
) -> None:
    client = make_client(contract_reference=f" {REFERENCE} ")
    await client.login(EMAIL, PASSWORD)
    await client.verify_contract(REFERENCE)
    assert (await client.get_contracts())[0].reference == REFERENCE
    fake.known_contract = False
    with pytest.raises(AguasGoContractNotFoundError):
        await client.verify_contract("00000001/001")


async def test_supplies_fallbacks(
    fake: FakeApp, make_client: Callable[..., AguasGoAppClient]
) -> None:
    client = make_client()
    await client.login(EMAIL, PASSWORD)
    del fake.supplies["suministroSeleccionado"]
    fake.supplies["suministros"][0]["activo"] = False
    assert (await client.get_contracts())[0].status == "Inactivo"
    fake.supplies["suministros"] = []
    assert await client.get_contracts() == []


async def test_login_errors(fake: FakeApp, make_client: Callable[..., AguasGoAppClient]) -> None:
    client = make_client()
    fake.login_mode = "invalid"
    with pytest.raises(AguasGoInvalidCredentialsError, match="incorrectos"):
        await client.login(EMAIL, PASSWORD)
    fake.login_mode = "otp"
    with pytest.raises(AguasGoVerificationRequiredError):
        await client.login(EMAIL, PASSWORD)
    fake.login_mode = "server_error"
    with pytest.raises(AguasGoServiceUnavailableError):
        await client.login(EMAIL, PASSWORD)


async def test_relogin_when_token_expires(
    fake: FakeApp, make_client: Callable[..., AguasGoAppClient]
) -> None:
    fake.token_lifetime = 30  # inside the safety margin: always considered expired
    client = make_client()
    await client.login(EMAIL, PASSWORD)
    assert not client.is_authenticated
    await client.get_contracts()
    assert fake.calls["/mobileapp/api/v1/Usuario/LoginBack"] == 2


@pytest.mark.parametrize("status", [401, 419])
async def test_relogin_once_on_rejection(
    fake: FakeApp, make_client: Callable[..., AguasGoAppClient], status: int
) -> None:
    client = make_client()
    await client.login(EMAIL, PASSWORD)
    fake.reject_next = [status]
    assert await client.get_contracts()
    assert fake.calls["/mobileapp/api/v1/Usuario/LoginBack"] == 2
    fake.reject_next = [status, status]
    with pytest.raises(AguasGoSessionExpiredError):
        await client.get_contracts()
    assert fake.calls["/mobileapp/api/v1/Usuario/LoginBack"] == 3


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (418, AguasGoRequestError),
        (403, AguasGoBlockedError),
        (503, AguasGoServiceUnavailableError),
        (404, AguasGoApiError),
    ],
)
async def test_http_errors(
    fake: FakeApp, make_client: Callable[..., AguasGoAppClient], status: int, error: type
) -> None:
    client = make_client()
    await client.login(EMAIL, PASSWORD)
    fake.reject_next = [status]
    with pytest.raises(error):
        await client.get_contracts()


async def test_connection_errors(http: aiohttp.ClientSession) -> None:
    client = AguasGoAppClient("01", session=http, base_url="http://127.0.0.1:9", request_timeout=2)
    with pytest.raises(AguasGoConnectionError):
        await client.get_towns()


async def test_timeout(aiohttp_server: ServerFactory, http: aiohttp.ClientSession) -> None:
    async def slow(request: web.Request) -> web.Response:
        await asyncio.sleep(1)
        return web.json_response([])

    app = web.Application()
    app.router.add_get("/v1/Poblacion/DamePoblaciones", slow)
    server = await aiohttp_server(app)
    client = AguasGoAppClient(
        "01", session=http, base_url=str(server.make_url("")), request_timeout=0.05
    )
    with pytest.raises(AguasGoConnectionError, match="Timeout"):
        await client.get_towns()


async def test_owned_session_and_validation(base_url: str) -> None:
    with pytest.raises(ValueError, match="site code"):
        AguasGoAppClient("42")
    async with AguasGoAppClient("01", base_url=base_url.rstrip("/")) as client:
        assert len(client.device_id) == 16
        assert await client.get_towns()
        with pytest.raises(ValueError, match="start"):
            await client.get_hourly_consumption(date(2026, 1, 2), date(2026, 1, 1))
    await client.close()


def test_parse_hourly_dst_and_units() -> None:
    back = day_rows("2026-10-25", [float(i) for i in range(25)], repeat_hour=2)
    readings = parse_hourly(back).readings
    assert len(readings) == 25
    assert readings[2].start == datetime(2026, 10, 25, 0, tzinfo=UTC)  # 02:00 CEST
    assert readings[3].start == datetime(2026, 10, 25, 1, tzinfo=UTC)  # 02:00 CET
    forward = {
        "consumosHorarios": [{"fecha": "2026-03-29T03:59:00", "cantidad": 0.002, "medida": "m3"}]
    }
    reading = parse_hourly(forward).readings[0]
    assert reading.start == datetime(2026, 3, 29, 1, tzinfo=UTC)
    assert reading.consumption_liters == 2.0


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"consumosHorarios": {}},
        {"consumosHorarios": ["x"]},
        {"consumosHorarios": [{"cantidad": 1}]},
        {"consumosHorarios": [{"fecha": "nope", "cantidad": 1}]},
        {"consumosHorarios": [{"fecha": "2026-01-01T00:59:00", "cantidad": "1"}]},
        {"consumosHorarios": [{"fecha": "2026-01-01T00:59:00", "cantidad": True}]},
    ],
)
def test_parse_hourly_malformed(payload: object) -> None:
    with pytest.raises(AguasGoApiError):
        parse_hourly(payload)


def test_parse_towns_malformed() -> None:
    with pytest.raises(AguasGoApiError):
        parse_towns([{"nombrePoblacion": "X"}])


@pytest.mark.parametrize(
    "payload",
    [
        {"consumosFacturados": [{"fecha": "x", "cantidad": 1.0}]},
        {"consumosFacturados": [{"cantidad": 1.0}]},
    ],
)
def test_parse_billed_malformed(payload: object) -> None:
    with pytest.raises(AguasGoApiError):
        parse_billed(payload)


def test_parse_hourly_alarm_dedup() -> None:
    payload = {"consumosHorarios": [], "alarmas": [{"descTipo": "A"}, {"txtAlarmas": "A"}, {}]}
    assert parse_hourly(payload).alarms == ("A",)


def test_helpers() -> None:
    assert _token_expiry("garbage") > 0
    token = make_jwt(100)
    assert _token_expiry(token) == pytest.approx(datetime.now(UTC).timestamp() + 100, abs=5)
    wrapped = encrypt_for_server("1200")
    assert wrapped.endswith("\n")
    assert all(len(line) <= 76 for line in wrapped.splitlines())
    assert "\n" not in encrypt_for_server("1200", wrap=False)
    assert synthetic_reference("01", "010", "c/ falsa   123") == synthetic_reference(
        "01", "010", "C/ FALSA 123"
    )


def test_current_period_variants() -> None:
    """Hidden figures and unknown dates are not made up."""
    hidden = parse_current_period(
        {
            **HOME,
            "mostrarConsumoEuros": False,
            "totalConsumo": 1500.0,
            "medida": "L",
            "fechaProximaFactura": None,
            "fechaProximaLectura": "2026-12-28T00:00:00",
            "consumoEstimado": True,
        }
    )
    assert hidden is not None
    assert hidden.cost_eur is None
    assert hidden.consumption_m3 == 1.5
    assert hidden.next_invoice_on is None
    assert hidden.next_reading_on == date(2026, 12, 28)
    assert hidden.estimated
    assert parse_current_period({}) is None
    assert parse_current_period({**HOME, "fechaInicio": "0001-01-01T00:00:00"}) is None
    malformed: list[object] = [[], {**HOME, "totalGasto": "x"}, {**HOME, "fechaFin": 3}]
    for wrong in malformed:
        with pytest.raises(AguasGoApiError):
            parse_current_period(wrong)
