"""Pure functions that turn virtual office responses into models.

Nothing in this module performs I/O, which keeps it easy to test with fixtures.
"""

from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Final

from .const import DATE_FORMAT, LOCAL_TZ
from .exceptions import (
    AguasGoApiError,
    AguasGoInvalidCredentialsError,
    AguasGoInvalidOtpError,
    AguasGoPasswordResetRequiredError,
    AguasGoRequestError,
    AguasGoTermsAcceptanceRequiredError,
)
from .models import (
    BilledReading,
    Contract,
    DailyReading,
    HourlyConsumption,
    HourlyReading,
    Invoice,
)

_LOGGER = logging.getLogger(__name__)

_NET_DATE_RE: Final = re.compile(r"^/Date\((-?\d+)(?:[+-]\d{4})?\)/$")
_TAG_RE: Final = re.compile(r"<input\b[^>]*\bid=\"signin-form--hidden\"[^>]*>", re.IGNORECASE)
_LOGIN_BUTTON_RE: Final = re.compile(r"<input\b[^>]*\bid=\"iniciarBTN\"[^>]*>", re.IGNORECASE)
_ATTR_RE: Final = re.compile(r"([\w-]+)=\"([^\"]*)\"")
_CONTRACT_CODE_RE: Final = re.compile(r"(?:Editar|Desasociar)\('([^']+)'\)")
_HIDDEN_SPAN_RE: Final = re.compile(
    r"<span\b[^>]*display\s*:\s*none[^>]*>.*?</span>", re.IGNORECASE | re.DOTALL
)
_ANY_TAG_RE: Final = re.compile(r"<[^>]+>")
_INVOICE_PERIOD_RE: Final = re.compile(r"^(\d{4})\s+(\d{1,2})\s*[ºª°o]")


@dataclass(frozen=True, slots=True, kw_only=True)
class LoginForm:
    """Hidden login parameters embedded in the login page."""

    use: str
    state: str
    action: str = ""


@dataclass(frozen=True, slots=True, kw_only=True)
class LoginStep:
    """Interpreted answer of the login endpoint."""

    logged_in: bool
    user_token: str = ""
    state: str = ""
    redirect: str = ""


def _attributes(tag: str) -> dict[str, str]:
    return {name: html.unescape(value) for name, value in _ATTR_RE.findall(tag)}


def parse_login_page(page: str) -> LoginForm:
    """Extract the login mode and anti-replay state from the login page.

    Raises:
        AguasGoApiError: if the page does not contain the expected form.

    """
    match = _TAG_RE.search(page)
    if match is None:
        raise AguasGoApiError("Login form not found in the login page")
    attrs = _attributes(match.group(0))
    use = attrs.get("data-use", "")
    state = attrs.get("data-state", "")
    if not use or not state:
        raise AguasGoApiError("Login form is missing its state")
    action = ""
    if (button := _LOGIN_BUTTON_RE.search(page)) is not None:
        action = _attributes(button.group(0)).get("data-action", "")
    return LoginForm(use=use, state=state, action=action)


def _as_dict(value: object, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise AguasGoApiError(f"Unexpected {what}: expected an object")
    return value


def _as_str(value: object) -> str:
    return value if isinstance(value, str) else ""


def interpret_login_response(payload: object, *, sent_state: str, otp_step: bool) -> LoginStep:
    """Interpret the ``action_Login`` answer, mirroring the website logic.

    Raises:
        AguasGoInvalidCredentialsError: wrong e-mail/password for the site.
        AguasGoInvalidOtpError: wrong or expired verification code.
        AguasGoPasswordResetRequiredError: the password must be changed.
        AguasGoTermsAcceptanceRequiredError: new terms must be accepted on the web.
        AguasGoApiError: any other unexpected answer.

    """
    ret = _as_dict(_as_dict(payload, "login response").get("retorno"), "login result")
    if ret.get("Parametro1") is True:
        user_token = _as_str(ret.get("Parametro6"))
        new_state = _as_str(ret.get("Parametro8"))
        if _as_str(ret.get("Parametro5")) and user_token:
            raise AguasGoTermsAcceptanceRequiredError(
                "New terms and conditions must be accepted on the website"
            )
        if new_state and new_state != sent_state and user_token:
            return LoginStep(logged_in=False, user_token=user_token, state=new_state)
        if new_state == sent_state:
            return LoginStep(logged_in=True, redirect=_as_str(ret.get("Parametro3")))
        raise AguasGoApiError("Unrecognized successful login answer")

    errors = ret.get("Parametro2")
    errors = errors if isinstance(errors, dict) else {}
    message = _as_str(errors.get("Parametro2")).strip()
    warning = _as_str(errors.get("Parametro3")).strip()
    if errors.get("Parametro1") is True:
        raise AguasGoApiError(message or "The virtual office reported an error")
    if message:
        if otp_step:
            raise AguasGoInvalidOtpError(message)
        raise AguasGoInvalidCredentialsError(message)
    if warning:
        raise AguasGoPasswordResetRequiredError(warning)
    raise AguasGoApiError("Login rejected without a reason")


def parse_net_date(value: object) -> datetime:
    """Parse a ``/Date(milliseconds)/`` value into an aware UTC datetime.

    Raises:
        AguasGoApiError: if the value is not a .NET JSON date.

    """
    match = _NET_DATE_RE.match(_as_str(value))
    if match is None:
        raise AguasGoApiError(f"Invalid date value: {value!r}")
    return datetime.fromtimestamp(int(match.group(1)) / 1000, tz=UTC)


def parse_local_date(value: object) -> date:
    """Parse a ``dd/mm/yyyy`` date.

    Raises:
        AguasGoApiError: if the value is not a valid date.

    """
    try:
        return (
            datetime.strptime(_as_str(value).strip(), DATE_FORMAT).replace(tzinfo=LOCAL_TZ).date()
        )
    except ValueError as err:
        raise AguasGoApiError(f"Invalid date value: {value!r}") from err


def parse_number(value: object) -> float:
    """Parse a Spanish formatted number (``1.234,56``) or a JSON number.

    Raises:
        AguasGoApiError: if the value is not numeric.

    """
    if isinstance(value, bool):
        raise AguasGoApiError(f"Invalid number: {value!r}")
    if isinstance(value, int | float):
        return float(value)
    text = _as_str(value).strip().replace(".", "").replace(",", ".")
    try:
        return float(text)
    except ValueError as err:
        raise AguasGoApiError(f"Invalid number: {value!r}") from err


def _rows(payload: object) -> list[dict[str, Any]]:
    """Validate the common data envelope and return its table rows."""
    body = _as_dict(payload, "response")
    if body.get("result") is not True:
        raw = body.get("errors")
        messages = [m for m in raw if isinstance(m, str) and m] if isinstance(raw, list) else []
        if messages:
            raise AguasGoRequestError(messages)
        # A failed result without messages is how the site reports "no data"
        # for the range (the website shows an empty chart in that case).
        _LOGGER.debug("No data for the requested range")
        return []
    table = body.get("table")
    if table is None:
        return []
    if not isinstance(table, list):
        raise AguasGoApiError("Unexpected table: expected a list")
    return [_as_dict(row, "table row") for row in table]


def _optional_text(value: object) -> str | None:
    text = _as_str(value).strip()
    return text or None


def parse_contracts(payload: object) -> list[Contract]:
    """Parse the associated-contracts answer.

    Raises:
        AguasGoRequestError: the site reported a failure.
        AguasGoApiError: the answer is malformed.

    """
    body = _as_dict(payload, "response")
    if body.get("result") is not True:
        message = _as_str(body.get("error")).strip()
        raise AguasGoRequestError([message] if message else [])
    data = body.get("data")
    if data is None:
        return []
    if not isinstance(data, list):
        raise AguasGoApiError("Unexpected contracts: expected a list")
    contracts: list[Contract] = []
    for item in data:
        row = _as_dict(item, "contract")
        reference = _as_str(row.get("referencia")).strip()
        if not reference:
            raise AguasGoApiError("Contract without reference")
        code_match = _CONTRACT_CODE_RE.search(_as_str(row.get("datos")) + _as_str(row.get("tipo")))
        contracts.append(
            Contract(
                reference=reference,
                address=html.unescape(_as_str(row.get("direccion"))).strip(),
                town=html.unescape(_as_str(row.get("poblacion"))).strip(),
                status=_as_str(row.get("estado")).strip(),
                selection_code=code_match.group(1) if code_match else "",
            )
        )
    return contracts


def parse_hourly(payload: object) -> HourlyConsumption:
    """Parse the hourly readings answer.

    Raises:
        AguasGoRequestError: the site reported a failure.
        AguasGoApiError: the answer is malformed.

    """
    readings: list[HourlyReading] = []
    for row in _rows(payload):
        consumption, reading = row.get("Consumo"), row.get("Lectura")
        if consumption in (None, "") or reading in (None, ""):
            _LOGGER.debug("Skipping incomplete hourly row %s", row.get("Fecha"))
            continue
        readings.append(
            HourlyReading(
                start=parse_net_date(row.get("Fecha")),
                consumption_liters=parse_number(consumption),
                meter_reading_m3=parse_number(reading),
            )
        )
    alarm = _optional_text(html.unescape(_as_str(_as_dict(payload, "response").get("alarmas"))))
    return HourlyConsumption(readings=tuple(readings), alarms=(alarm,) if alarm else ())


def parse_daily(payload: object) -> list[DailyReading]:
    """Parse the daily (smart meter) readings answer.

    Raises:
        AguasGoRequestError: the site reported a failure.
        AguasGoApiError: the answer is malformed.

    """
    return [
        DailyReading(
            period_start=parse_local_date(row.get("FechaDesde")),
            period_end=parse_local_date(row.get("FechaHasta")),
            read_at=parse_net_date(row.get("Fecha")),
            consumption_m3=parse_number(row.get("Consumo")),
            meter_reading_m3=parse_number(row.get("Lectura")),
            reading_type=_as_str(row.get("TipoLectura")).strip(),
        )
        for row in _rows(payload)
    ]


def parse_billed(payload: object) -> list[BilledReading]:
    """Parse the billed readings answer.

    Raises:
        AguasGoRequestError: the site reported a failure.
        AguasGoApiError: the answer is malformed.

    """
    return [
        BilledReading(
            read_on=parse_net_date(row.get("Fecha")).astimezone(LOCAL_TZ).date(),
            period=_as_str(row.get("Periodo")).strip(),
            consumption_m3=parse_number(row.get("Consumo")),
            meter_reading_m3=parse_number(row.get("Lectura")),
            reading_type=_as_str(row.get("TipoLectura")).strip(),
            remarks=_optional_text(row.get("Observacion")),
        )
        for row in _rows(payload)
    ]


def _visible_text(value: object) -> str:
    """Return the visible text of an HTML cell (hidden sort keys removed)."""
    text = _ANY_TAG_RE.sub("", _HIDDEN_SPAN_RE.sub("", _as_str(value)))
    return " ".join(html.unescape(text).split())


def parse_invoices(payload: object) -> list[Invoice]:
    """Parse the invoice list answer.

    Raises:
        AguasGoRequestError: the site reported a failure.
        AguasGoApiError: the answer is malformed.

    """
    body = _as_dict(payload, "response")
    if body.get("result") is not True:
        raw = body.get("errors")
        messages = [m for m in raw if isinstance(m, str) and m] if isinstance(raw, list) else []
        if messages:
            raise AguasGoRequestError(messages)
        return []
    data = body.get("data")
    if data is None:
        return []
    if not isinstance(data, list):
        raise AguasGoApiError("Unexpected invoices: expected a list")
    invoices: list[Invoice] = []
    for item in data:
        row = _as_dict(item, "invoice")
        concept = " ".join(_as_str(row.get("Periodo")).split())
        match = _INVOICE_PERIOD_RE.match(concept)
        amount = _visible_text(row.get("Importe")).replace("€", "").strip()
        invoices.append(
            Invoice(
                number=_as_str(row.get("NFactura")).strip(),
                concept=concept,
                billing_period=f"{match.group(1)}/{int(match.group(2))}" if match else None,
                issued_on=parse_net_date(row.get("Fecha")).astimezone(LOCAL_TZ).date(),
                amount_eur=parse_number(amount),
                status=_visible_text(row.get("Estado")),
            )
        )
    invoices.sort(key=lambda invoice: (invoice.issued_on, invoice.number))
    return invoices
