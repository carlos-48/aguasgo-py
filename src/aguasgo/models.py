"""Data models returned by the Global Omnium virtual office client."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Self


@dataclass(frozen=True, slots=True, kw_only=True)
class Contract:
    """A water supply contract associated with the account."""

    reference: str
    """Contract reference (stable identifier, e.g. ``12345678/001``)."""
    address: str
    town: str
    status: str
    selection_code: str = field(repr=False)
    """Opaque code used by the site to select this contract (may change per session)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class HourlyReading:
    """Water consumed during one hour."""

    start: datetime
    """Start of the hour (timezone-aware, UTC)."""
    consumption_liters: float
    """Litres consumed between ``start`` and ``start + 1 h``."""
    meter_reading_m3: float | None = None
    """Meter index at ``start`` in cubic metres (the app API does not report it)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class HourlyConsumption:
    """Hourly readings for a date range plus any alarms reported by the site."""

    readings: tuple[HourlyReading, ...]
    alarms: tuple[str, ...] = ()
    """Informational alarms, e.g. continuous night-time consumption."""


@dataclass(frozen=True, slots=True, kw_only=True)
class DailyReading:
    """Water consumed during one day, as reported by the smart meter."""

    period_start: date
    period_end: date
    read_at: datetime
    """Timestamp of the meter reading (timezone-aware, UTC)."""
    consumption_m3: float
    meter_reading_m3: float
    reading_type: str


@dataclass(frozen=True, slots=True, kw_only=True)
class BilledReading:
    """A meter reading used for billing (usually every two months)."""

    read_on: date
    period: str
    """Billing period as reported by the site, e.g. ``2026/6``."""
    consumption_m3: float
    meter_reading_m3: float | None
    """Meter index at ``read_on`` (``None`` when the app API is used)."""
    reading_type: str
    remarks: str | None


@dataclass(frozen=True, slots=True, kw_only=True)
class Town:
    """A town served through the mobile app API, with the codes used to log in."""

    name: str
    town_code: str
    """Municipality code (``codPoblacion``)."""
    site_code: str
    """Company site code (``codSitePropio``), e.g. ``01`` for Emivasa (València)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class Invoice:
    """An invoice issued for the contract (amount including taxes and fixed fees)."""

    number: str = field(repr=False)
    concept: str
    """Description as shown by the site, e.g. ``2026 6º Bimestre`` or ``ALTA``."""
    billing_period: str | None
    """Billing period in the format of ``BilledReading.period`` (``2026/6``), if any."""
    issued_on: date
    amount_eur: float
    """Total amount in euros."""
    status: str
    """Payment status as shown by the site, e.g. ``Pagado``."""
    payable: bool | None = None
    """Whether the app offers to pay it (``None`` when the website is used)."""


@dataclass(frozen=True, slots=True, kw_only=True)
class CurrentPeriod:
    """The billing period that has no invoice yet, as summarized by the app.

    When its reading is taken the period stops growing, and it is still reported
    until the invoice is issued.
    """

    start: date
    end: date
    """Last day included so far, or the day of the reading once it is taken."""
    consumption_m3: float | None
    cost_eur: float | None
    """Amount estimated by the company, with fixed fees and taxes."""
    next_reading_on: date | None
    next_invoice_on: date | None
    estimated: bool
    """Whether the company estimated the consumption instead of measuring it."""


@dataclass(frozen=True, slots=True, kw_only=True)
class OtpChallenge:
    """Pending second login step; pass it to ``AguasGoClient.verify_otp``.

    Only valid on the client instance that created it.
    """

    email: str
    password: str = field(repr=False)
    login_use: str = field(repr=False)
    user_token: str = field(repr=False)
    state: str = field(repr=False)
    action: str = field(default="", repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionState:
    """Serializable authenticated session, used to resume without a new OTP."""

    base_url: str
    cookies: dict[str, str] = field(repr=False)
    authenticated_at: datetime

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return {
            "base_url": self.base_url,
            "cookies": dict(self.cookies),
            "authenticated_at": self.authenticated_at.isoformat(),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Self:
        """Build a session state from ``to_dict`` output.

        Raises:
            TypeError: if the data is malformed.

        """
        base_url = data.get("base_url")
        cookies = data.get("cookies")
        authenticated_at = data.get("authenticated_at")
        if not isinstance(base_url, str) or not isinstance(authenticated_at, str):
            raise TypeError("Invalid session state")
        if not isinstance(cookies, dict) or not all(
            isinstance(k, str) and isinstance(v, str) for k, v in cookies.items()
        ):
            raise TypeError("Invalid session cookies")
        when = datetime.fromisoformat(authenticated_at)
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return cls(base_url=base_url, cookies=dict(cookies), authenticated_at=when)
