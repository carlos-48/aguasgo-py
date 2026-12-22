"""Asynchronous client for the Global Omnium water virtual office."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from .app_client import AguasGoAppClient
from .client import AguasGoClient, date_windows
from .exceptions import (
    AguasGoApiError,
    AguasGoAuthError,
    AguasGoBlockedError,
    AguasGoConnectionError,
    AguasGoError,
    AguasGoInvalidCredentialsError,
    AguasGoInvalidOtpError,
    AguasGoPasswordResetRequiredError,
    AguasGoRequestError,
    AguasGoServiceUnavailableError,
    AguasGoSessionExpiredError,
    AguasGoTermsAcceptanceRequiredError,
)
from .models import (
    BilledReading,
    Contract,
    DailyReading,
    HourlyConsumption,
    HourlyReading,
    Invoice,
    OtpChallenge,
    SessionState,
)
from .sites import SITES, Site, get_site

try:
    __version__ = version("aguasgo-py")
except PackageNotFoundError:  # pragma: no cover - only when running from a source tree
    __version__ = "0.0.0"

__all__ = [
    "SITES",
    "AguasGoApiError",
    "AguasGoAppClient",
    "AguasGoAuthError",
    "AguasGoBlockedError",
    "AguasGoClient",
    "AguasGoConnectionError",
    "AguasGoError",
    "AguasGoInvalidCredentialsError",
    "AguasGoInvalidOtpError",
    "AguasGoPasswordResetRequiredError",
    "AguasGoRequestError",
    "AguasGoServiceUnavailableError",
    "AguasGoSessionExpiredError",
    "AguasGoTermsAcceptanceRequiredError",
    "BilledReading",
    "Contract",
    "DailyReading",
    "HourlyConsumption",
    "HourlyReading",
    "Invoice",
    "OtpChallenge",
    "SessionState",
    "Site",
    "__version__",
    "date_windows",
    "get_site",
]
