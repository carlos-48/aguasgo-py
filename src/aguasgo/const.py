"""Constants for the Global Omnium virtual office client."""

from __future__ import annotations

from typing import Final
from zoneinfo import ZoneInfo

LOCAL_TZ: Final = ZoneInfo("Europe/Madrid")
"""Timezone used by the virtual office for dates sent and received."""

DEFAULT_REQUEST_TIMEOUT: Final = 30.0
"""Seconds allowed for a single HTTP request."""

DEFAULT_WINDOW_DELAY: Final = 1.0
"""Seconds to wait between consecutive window requests of a chunked query."""

USER_AGENT: Final = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0 Safari/537.36"
)
"""Browser-like user agent; the site firewall rejects unusual clients."""

LOGIN_PAGE_PATH: Final = "/VirtualOffice/Login"
LOGIN_PATH: Final = "/VirtualOffice/action_Login"
SECURE_HOME_PATH: Final = "/VirtualOffice/Secure"
LOGOUT_PATH: Final = "/VirtualOffice/Secure/Logout"
CONTRACTS_PATH: Final = "/VirtualOffice/Secure/action_getSuministrosAsociados"
SELECT_CONTRACT_PATH: Final = "/VirtualOffice/Secure/action_setSuministroActivo"
HOURLY_PATH: Final = "/VirtualOffice/Secure/action_getDatosLecturaHorariaEntreFechas"
DAILY_PATH: Final = "/VirtualOffice/Secure/action_getHistorialLecturasWmtM"
BILLED_PATH: Final = "/VirtualOffice/Secure/action_getLecturasFacturadasAbonado"
INVOICES_PATH: Final = "/VirtualOffice/Secure/action_obtenerFacturasAbonadoEntreFechas"

LOGIN_USE_OTP: Final = "INICIASESION_OTP"
"""Login mode advertised by the login page when a one-time code is required."""

OTP_LENGTH: Final = 6

HOURLY_MAX_WINDOW_DAYS: Final = 14
"""Days (inclusive) per hourly request; the site rejects windows over 15 days.

Any past date can be requested (history verified back to 2023)."""

DAILY_MAX_WINDOW_DAYS: Final = 90
"""Days (inclusive) per daily-readings request."""

DAILY_MAX_LOOKBACK_DAYS: Final = 180
"""The site rejects daily-readings requests starting more than six months ago."""

BILLED_MAX_WINDOW_DAYS: Final = 1095
"""Days (inclusive) per billed-readings request."""

BILLED_MAX_LOOKBACK_DAYS: Final = 5 * 365
"""The site rejects billed-readings requests starting more than five years ago."""

INVOICES_MAX_LOOKBACK_YEARS: Final = 6
"""The site rejects invoice requests starting more than six years ago."""

DATE_FORMAT: Final = "%d/%m/%Y"
"""Date format used by the virtual office forms and responses."""
