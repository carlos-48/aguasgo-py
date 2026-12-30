"""Asynchronous client for the Global Omnium mobile app API.

The official Android app talks to a token-based API that is separate from the
virtual office website. Access tokens last about 20 minutes; instead of
refreshing them (which needs key material only the app has), the client logs
in again with the stored credentials when the token expires or is rejected:
one new login per failure, never a retry loop.

So far the API has not asked for an e-mailed code on login. If it ever does,
:class:`AguasGoVerificationRequiredError` is raised.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import json
import logging
import re
import secrets
import time
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Final, Self

import aiohttp
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from yarl import URL

from .const import DEFAULT_REQUEST_TIMEOUT, LOCAL_TZ
from .exceptions import (
    AguasGoApiError,
    AguasGoBlockedError,
    AguasGoConnectionError,
    AguasGoContractNotFoundError,
    AguasGoInvalidCredentialsError,
    AguasGoRequestError,
    AguasGoServiceUnavailableError,
    AguasGoSessionExpiredError,
    AguasGoVerificationRequiredError,
)
from .models import (
    BilledReading,
    Contract,
    CurrentPeriod,
    HourlyConsumption,
    HourlyReading,
    Invoice,
    Town,
)

if TYPE_CHECKING:
    from types import TracebackType

_LOGGER = logging.getLogger(__name__)

APP_BASE_URL: Final = "https://mobileapp-a.globalomnium.com/mobileapp/api/"
APP_VERSION: Final = "1.6.0"
APP_BUILD: Final = "30"
ANDROID_SDK: Final = "34"
DEVICE_MODEL: Final = "Pixel 8"
DEFAULT_DAY_DELAY: Final = 0.2
"""Seconds to wait between the per-day requests of a date range."""

TOKEN_MARGIN: Final = 60
"""Seconds before expiry at which the access token is considered expired."""

BUSINESS_CODES: Final[dict[str, str]] = {
    "00": "1001",
    "01": "1200",
    "02": "1400",
    "03": "1505",
    "05": "1202",
    "08": "1188",
    "09": "1001",
    "10": "1591",
    "14": "1590",
    "15": "1201",
    "17": "1019",
    "20": "1507",
    "21": "1319",
    "91": "$102",
    "98": "1002",
    "99": "1004",
}
"""Company (business) code for each site code of the app's town list."""

_SERVER_KEY_DER: Final = (
    "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQC2FArt3c3092wyZElV/bgYnMB+DK5aBx8kSHwY4xBagc43G809"
    "MqRBXof4lBAKKxWmlOSKz6WC4fuMqsDuduB4YDsmmOAL8b0g2IqmCY++HXhMwKvX04zw+KFucpnMDgTRv5/DIuFJ"
    "TFv/8sTsxj1pnJ2+LCYfstF2UeNhQkoWdwIDAQAB"
)
"""The API server's PUBLIC key: values sent to the server are encrypted with it."""

_PUBLIC_TOKEN_PREFIX: Final = "hfter62i22e854856d0c5by89i"  # noqa: S105 - app constant, not a secret
"""Prefix of the public-call token (embedded in the app; identifies the app, not a user)."""
_PUBLIC_PATHS: Final = ("v1/Usuario/LoginBack", "v1/Poblacion/DamePoblaciones")
_LOGIN_CODE: Final = "6"
_PERIOD_RE: Final = re.compile(r"^(\d{4})\s+(\d{1,2})\s*[ºª°o]")


def _load_server_key() -> rsa.RSAPublicKey:
    key = serialization.load_der_public_key(base64.b64decode(_SERVER_KEY_DER))
    if not isinstance(key, rsa.RSAPublicKey):  # pragma: no cover - constant key
        raise TypeError("Unexpected server key type")
    return key


_SERVER_KEY: Final = _load_server_key()


def encrypt_for_server(text: str, *, wrap: bool = True) -> str:
    """Encrypt ``text`` for the API server (RSA PKCS#1 v1.5, base64).

    ``wrap`` reproduces Android's ``Base64.DEFAULT`` (76-character lines).
    """
    raw = base64.b64encode(_SERVER_KEY.encrypt(text.encode(), padding.PKCS1v15())).decode()
    if not wrap:
        return raw
    return "".join(raw[i : i + 76] + "\n" for i in range(0, len(raw), 76))


def _token_expiry(token: str) -> float:
    """Return the ``exp`` claim of a JWT (epoch seconds), or 15 minutes from now."""
    try:
        part = token.split(".")[1]
        claims = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return float(claims["exp"])
    except (IndexError, ValueError, KeyError, TypeError, binascii.Error):
        return time.time() + 15 * 60


def synthetic_reference(site_code: str, town_code: str, address: str) -> str:
    """Return a stable contract identifier when the user gave no contract reference.

    The app API only returns the contract reference encrypted with a key that
    the app does not publish; this hash of non-secret supply data stays the same
    across logins and contains no personal data.
    """
    normalized = " ".join(address.upper().split())
    digest = hashlib.sha256(f"{site_code}|{town_code}|{normalized}".encode()).hexdigest()
    return f"S{digest[:10].upper()}"


def _as_dict(value: object, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise AguasGoApiError(f"Unexpected {what}: expected an object")
    return value


def _as_list(value: object, what: str) -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise AguasGoApiError(f"Unexpected {what}: expected a list")
    return value


def _number(value: object, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise AguasGoApiError(f"Unexpected {what}: expected a number")
    return float(value)


def _local_date(value: object, what: str) -> date:
    if not isinstance(value, str):
        raise AguasGoApiError(f"Unexpected {what}: expected a date")
    try:
        return datetime.fromisoformat(value).date()
    except ValueError as err:
        raise AguasGoApiError(f"Unexpected {what}: {value!r}") from err


def parse_towns(payload: object) -> list[Town]:
    """Parse the public town list (``DamePoblaciones``)."""
    towns = []
    for item in _as_list(payload, "town list"):
        row = _as_dict(item, "town")
        name, town_code, site_code = (
            row.get("nombrePoblacion"),
            row.get("codPoblacion"),
            row.get("codSitePropio"),
        )
        if not (
            isinstance(name, str) and isinstance(town_code, str) and isinstance(site_code, str)
        ):
            raise AguasGoApiError("Unexpected town: missing fields")
        towns.append(Town(name=" ".join(name.split()), town_code=town_code, site_code=site_code))
    return towns


def parse_hourly(payload: object) -> HourlyConsumption:
    """Parse one day of hourly consumption (``LecturasHorarias``).

    Each row is stamped with the LAST minute of its local hour (``08:59`` is the
    hour from 08:00 to 09:00, Europe/Madrid). When clocks go back the repeated
    hour appears twice, in chronological order.
    """
    body = _as_dict(payload, "hourly consumption")
    seen: set[datetime] = set()
    readings: list[HourlyReading] = []
    for item in _as_list(body.get("consumosHorarios"), "hourly rows"):
        row = _as_dict(item, "hourly row")
        stamp = row.get("fecha")
        if not isinstance(stamp, str):
            raise AguasGoApiError("Unexpected hourly row: missing date")
        try:
            hour = datetime.fromisoformat(stamp).replace(minute=0, second=0, microsecond=0)
        except ValueError as err:
            raise AguasGoApiError(f"Unexpected hourly date: {stamp!r}") from err
        fold = 1 if hour in seen else 0
        seen.add(hour)
        amount = _number(row.get("cantidad"), "hourly consumption")
        liters = amount * 1000 if str(row.get("medida", "l")).lower() == "m3" else amount
        readings.append(
            HourlyReading(
                start=hour.replace(tzinfo=LOCAL_TZ, fold=fold).astimezone(UTC),
                consumption_liters=liters,
            )
        )
    alarms: list[str] = []
    for item in _as_list(body.get("alarmas"), "alarms"):
        row = _as_dict(item, "alarm")
        text = row.get("descTipo") or row.get("txtAlarmas")
        if isinstance(text, str) and text.strip() and text.strip() not in alarms:
            alarms.append(text.strip())
    readings.sort(key=lambda reading: reading.start)
    return HourlyConsumption(readings=tuple(readings), alarms=tuple(alarms))


def parse_billed(payload: object) -> list[BilledReading]:
    """Parse billed consumption (``LecturasFacturadas``).

    The app gives the reading date and the billed consumption of each period,
    but neither the meter index nor the period name: ``period`` is the reading
    date (unique per period), so invoices are matched to periods by date.
    """
    body = _as_dict(payload, "billed readings")
    readings = []
    for item in _as_list(body.get("consumosFacturados"), "billed rows"):
        row = _as_dict(item, "billed row")
        read_on = _local_date(row.get("fecha"), "billed date")
        readings.append(
            BilledReading(
                read_on=read_on,
                period=read_on.isoformat(),
                consumption_m3=_number(row.get("cantidad"), "billed consumption"),
                meter_reading_m3=None,
                reading_type="",
                remarks=None,
            )
        )
    readings.sort(key=lambda reading: reading.read_on)
    return readings


def parse_invoices(payload: object) -> list[Invoice]:
    """Parse the invoice summaries (``DameFacturas``).

    The invoice number is encrypted with a key the app does not publish, so
    ``Invoice.number`` is empty.
    """
    body = _as_dict(payload, "invoices")
    invoices = []
    for item in _as_list(body.get("facturasResumen"), "invoice rows"):
        row = _as_dict(item, "invoice")
        concept = " ".join(str(row.get("queFactura") or "").split())
        match = _PERIOD_RE.match(concept)
        status = row.get("estado")
        payable = row.get("cobrable")
        invoices.append(
            Invoice(
                number="",
                concept=concept,
                billing_period=f"{match.group(1)}/{int(match.group(2))}" if match else None,
                issued_on=_local_date(row.get("fecha"), "invoice date"),
                amount_eur=_number(row.get("precio"), "invoice amount"),
                status=str(status.get("descripcion") or "") if isinstance(status, dict) else "",
                payable=payable if isinstance(payable, bool) else None,
            )
        )
    invoices.sort(key=lambda invoice: invoice.issued_on)
    return invoices


def parse_current_period(payload: object) -> CurrentPeriod | None:
    """Parse the summary of the period without an invoice (``DameDatosHome``).

    The app hides some figures depending on the company or the contract, and
    writes unknown dates as year 1. Returns ``None`` if there is no period.
    """
    body = _as_dict(payload, "summary")

    def day(key: str) -> date | None:
        if body.get(key) is None:
            return None
        value = _local_date(body[key], key)
        return value if value.year > 1 else None

    def amount(key: str, shown: str) -> float | None:
        if body.get(key) is None or body.get(shown) is False:
            return None
        return _number(body[key], key)

    start, end = day("fechaInicio"), day("fechaFin")
    if start is None or end is None:
        return None
    consumption = amount("totalConsumo", "mostrarConsumoMetros")
    if consumption is not None and str(body.get("medida", "m3")).lower() == "l":
        consumption /= 1000
    return CurrentPeriod(
        start=start,
        end=end,
        consumption_m3=consumption,
        cost_eur=amount("totalGasto", "mostrarConsumoEuros"),
        next_reading_on=day("fechaProximaLectura"),
        next_invoice_on=day("fechaProximaFactura"),
        estimated=body.get("consumoEstimado") is True,
    )


class AguasGoAppClient:
    """Client for one account through the mobile app API.

    Only the contract currently selected in the account is available.
    """

    def __init__(
        self,
        site_code: str,
        *,
        session: aiohttp.ClientSession | None = None,
        device_id: str | None = None,
        contract_reference: str | None = None,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
        day_delay: float = DEFAULT_DAY_DELAY,
        base_url: str = APP_BASE_URL,
    ) -> None:
        """Create a client.

        Args:
            site_code: company site code of the user's town (``Town.site_code``).
            session: optional shared ``aiohttp`` session.
            device_id: stable pseudo device identifier; keep it across restarts.
            contract_reference: the user's contract reference, if known (see
                :meth:`verify_contract`); otherwise a synthetic one is used.
            request_timeout: seconds allowed per HTTP request.
            day_delay: seconds to wait between per-day requests.
            base_url: API base URL (tests).

        Raises:
            ValueError: if the site code is unknown.

        """
        if site_code not in BUSINESS_CODES:
            raise ValueError(f"Unknown site code: {site_code!r}")
        self._site_code = site_code
        self._business = BUSINESS_CODES[site_code]
        self._session = session
        self._owns_session = session is None
        self._device_id = device_id or secrets.token_hex(8)
        self._contract_reference = contract_reference.strip() if contract_reference else None
        self._request_timeout = request_timeout
        self._day_delay = day_delay
        self._base_url = URL(base_url if base_url.endswith("/") else f"{base_url}/")
        self._email: str | None = None
        self._password: str | None = None
        self._access_token: str | None = None
        self._expires_at = 0.0
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> Self:
        """Enter the async context."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        """Close the client."""
        await self.close()

    async def close(self) -> None:
        """Close the HTTP session if the client created it."""
        if self._owns_session and self._session is not None:
            await self._session.close()
            self._session = None

    @property
    def device_id(self) -> str:
        """Pseudo device identifier sent to the API (persist it)."""
        return self._device_id

    @property
    def site_code(self) -> str:
        """Company site code."""
        return self._site_code

    @property
    def contract_reference(self) -> str | None:
        """Contract reference given by the user, if any."""
        return self._contract_reference

    @property
    def is_authenticated(self) -> bool:
        """Whether the client holds a non-expired access token."""
        return self._access_token is not None and time.time() < self._expires_at - TOKEN_MARGIN

    # Authentication -----------------------------------------------------------------

    async def login(self, email: str, password: str) -> None:
        """Log in and remember the credentials for later automatic logins.

        Raises:
            AguasGoInvalidCredentialsError: the API rejected the credentials.
            AguasGoVerificationRequiredError: the API asked for an e-mailed code.

        """
        async with self._lock:
            await self._login(email.strip(), password)
        self._email, self._password = email.strip(), password

    async def logout(self) -> None:
        """Forget the access token and the credentials (no request is sent)."""
        self._access_token = None
        self._expires_at = 0.0
        self._email = self._password = None

    async def _login(self, email: str, password: str) -> None:
        body = {
            "Emp": encrypt_for_server(self._business),
            "Site": self._site_code,
            "Codigo": _LOGIN_CODE,
            "username": encrypt_for_server(email),
            "pass": encrypt_for_server(password),
            "dispositivo": {
                "uuid": self._device_id,
                "idioma": "es",
                "plataforma": 0,
                "modelo": DEVICE_MODEL,
                "version": APP_VERSION,
                "sdk": ANDROID_SDK,
                "tokenFirebase": "",
            },
        }
        status, data = await self._send("POST", "v1/Usuario/LoginBack", body)
        if status in (400, 401, 418):
            raise AguasGoInvalidCredentialsError(
                data if isinstance(data, str) and data else "Login rejected"
            )
        self._raise_for_status(status, data)
        token = data.get("tokenAcceso") if isinstance(data, dict) else None
        if not isinstance(token, str) or not token:
            raise AguasGoVerificationRequiredError(
                "The app API asked for a verification code; this is not supported yet"
            )
        self._access_token = token
        self._expires_at = _token_expiry(token)

    async def _relogin(self) -> None:
        if self._email is None or self._password is None:
            raise AguasGoSessionExpiredError("Not logged in")
        _LOGGER.debug("Access token expired; logging in again")
        await self._login(self._email, self._password)

    # Data ---------------------------------------------------------------------------

    async def get_towns(self) -> list[Town]:
        """Return the towns served through the app (public, no login needed)."""
        status, data = await self._send("GET", "v1/Poblacion/DamePoblaciones")
        self._raise_for_status(status, data)
        return [town for town in parse_towns(data) if town.site_code in BUSINESS_CODES]

    async def verify_contract(self, reference: str) -> None:
        """Check that a contract reference belongs to the account.

        Raises:
            AguasGoContractNotFoundError: the API does not know the reference.

        """
        body = {
            "empresa": encrypt_for_server(self._business),
            "idContrato": encrypt_for_server(reference.strip()),
        }
        try:
            await self._authorized("POST", "v1/Suministros/DameInfoSuministros", body)
        except AguasGoRequestError as err:
            raise AguasGoContractNotFoundError(f"Unknown contract reference: {err}") from err

    async def get_contracts(self) -> list[Contract]:
        """Return the contract selected in the account (the app shows one at a time)."""
        data = _as_dict(
            await self._authorized("POST", "v1/Suministros/DameSuministros", {}), "supplies"
        )
        selected = data.get("suministroSeleccionado")
        if not isinstance(selected, dict):
            rows = _as_list(data.get("suministros"), "supplies")
            if not rows:
                return []
            selected = _as_dict(rows[0], "supply")
        address = " ".join(str(selected.get("domicilio") or "").split())
        town_code = str(selected.get("codPoblacion") or "")
        reference = self._contract_reference or synthetic_reference(
            self._site_code, town_code, address
        )
        return [
            Contract(
                reference=reference,
                address=address,
                town=" ".join(str(selected.get("poblacion") or "").split()),
                status="Activo" if selected.get("activo", True) else "Inactivo",
                selection_code="",
            )
        ]

    async def get_hourly_consumption(self, start: date, end: date) -> HourlyConsumption:
        """Return hourly consumption for the local days ``start..end`` (one request per day).

        Raises:
            ValueError: if ``start`` is after ``end``.

        """
        if start > end:
            raise ValueError("start must not be after end")
        readings: list[HourlyReading] = []
        alarms: list[str] = []
        day = start
        while day <= end:
            if day > start and self._day_delay:
                await asyncio.sleep(self._day_delay)
            result = parse_hourly(
                await self._authorized("GET", f"v1/Lectura/LecturasHorarias/{day.isoformat()}")
            )
            readings.extend(result.readings)
            alarms.extend(alarm for alarm in result.alarms if alarm not in alarms)
            day += timedelta(days=1)
        unique = {reading.start: reading for reading in readings}
        return HourlyConsumption(
            readings=tuple(unique[key] for key in sorted(unique)), alarms=tuple(alarms)
        )

    async def get_billed_readings(self, start: date, end: date) -> list[BilledReading]:
        """Return billed consumption periods whose reading date is in ``start..end``."""
        data = await self._authorized("GET", "v1/Lectura/LecturasFacturadas")
        return [r for r in parse_billed(data) if start <= r.read_on <= end]

    async def get_invoices(self, start: date, end: date) -> list[Invoice]:
        """Return the invoices issued in ``start..end`` (the app keeps about three years)."""
        data = await self._authorized("POST", "v1/Factura/DameFacturas", {"limite": 200})
        return [i for i in parse_invoices(data) if start <= i.issued_on <= end]

    async def get_current_period(self) -> CurrentPeriod | None:
        """Return the summary of the billing period that has no invoice yet."""
        return parse_current_period(await self._authorized("GET", "v1/Home/DameDatosHome"))

    # HTTP ---------------------------------------------------------------------------

    async def _authorized(self, method: str, path: str, body: object = None) -> object:
        async with self._lock:
            if not self.is_authenticated:
                await self._relogin()
            status, data = await self._send(method, path, body, authorized=True)
            if status in (401, 419):
                await self._relogin()
                status, data = await self._send(method, path, body, authorized=True)
                if status in (401, 419):
                    raise AguasGoSessionExpiredError("The API rejected a fresh access token")
            self._raise_for_status(status, data)
            return data

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession()
            self._owns_session = True
        return self._session

    def _public_token(self) -> str:
        now = datetime.now(UTC).strftime("%d%m%Y%H%M%S")
        text = f"{_PUBLIC_TOKEN_PREFIX}@{now}@0@{APP_VERSION}@{self._device_id}@{ANDROID_SDK}"
        return encrypt_for_server(text, wrap=False)

    async def _send(
        self, method: str, path: str, body: object = None, *, authorized: bool = False
    ) -> tuple[int, object]:
        headers = {
            "Accept-Language": "es",
            "App-Version": APP_VERSION,
            "App-Build": APP_BUILD,
            "User-Agent": (
                f"Global Omnium/{APP_VERSION} (com.idrica.clients.app; build:{APP_BUILD}; "
                f"Android SDK {ANDROID_SDK}) {DEVICE_MODEL}"
            ),
            "Accept": "application/json",
        }
        if authorized:
            headers["Authorization"] = f"Bearer {self._access_token}"
        else:
            headers["Accept-TokenPublico"] = self._public_token()
        url = self._base_url.join(URL(path))
        _LOGGER.debug("%s %s", method, url.path)
        try:
            async with asyncio.timeout(self._request_timeout):
                async with self._get_session().request(
                    method, url, json=body, headers=headers
                ) as resp:
                    status, text = resp.status, await resp.text()
        except TimeoutError as err:
            raise AguasGoConnectionError(f"Timeout talking to {url.host}") from err
        except aiohttp.ClientError as err:
            raise AguasGoConnectionError(f"Error talking to {url.host}: {err}") from err
        if not text:
            return status, None
        try:
            return status, json.loads(text)
        except ValueError:
            return status, text

    @staticmethod
    def _raise_for_status(status: int, data: object) -> None:
        if 200 <= status < 300:  # noqa: PLR2004
            return
        message = data if isinstance(data, str) else ""
        if status == 418:  # noqa: PLR2004 - the API's "business error" status
            raise AguasGoRequestError([message] if message else [])
        if status in (403, 429):
            raise AguasGoBlockedError(f"Request rejected (HTTP {status})")
        if status >= 500:  # noqa: PLR2004
            raise AguasGoServiceUnavailableError(f"Server error (HTTP {status})")
        raise AguasGoApiError(f"Unexpected response (HTTP {status}) {message}".strip())
