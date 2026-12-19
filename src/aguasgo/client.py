"""Asynchronous client for the Global Omnium virtual office."""

from __future__ import annotations

import asyncio
import json
import logging
from datetime import UTC, date, datetime, time, timedelta
from email.utils import parsedate_to_datetime
from http import HTTPStatus
from typing import TYPE_CHECKING, Self

import aiohttp
from yarl import URL

from .const import (
    BILLED_MAX_LOOKBACK_DAYS,
    BILLED_MAX_WINDOW_DAYS,
    BILLED_PATH,
    CONTRACTS_PATH,
    DAILY_MAX_LOOKBACK_DAYS,
    DAILY_MAX_WINDOW_DAYS,
    DAILY_PATH,
    DATE_FORMAT,
    DEFAULT_REQUEST_TIMEOUT,
    DEFAULT_WINDOW_DELAY,
    HOURLY_MAX_WINDOW_DAYS,
    HOURLY_PATH,
    INVOICES_MAX_LOOKBACK_YEARS,
    INVOICES_PATH,
    LOCAL_TZ,
    LOGIN_PAGE_PATH,
    LOGIN_PATH,
    LOGOUT_PATH,
    OTP_LENGTH,
    SECURE_HOME_PATH,
    SELECT_CONTRACT_PATH,
    USER_AGENT,
)
from .exceptions import (
    AguasGoApiError,
    AguasGoBlockedError,
    AguasGoConnectionError,
    AguasGoInvalidOtpError,
    AguasGoServiceUnavailableError,
    AguasGoSessionExpiredError,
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
from .parsers import (
    interpret_login_response,
    parse_billed,
    parse_contracts,
    parse_daily,
    parse_hourly,
    parse_invoices,
    parse_login_page,
)
from .sites import Site, normalize_base_url

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import TracebackType

    from multidict import CIMultiDictProxy

_LOGGER = logging.getLogger(__name__)

_LOGIN_MARKERS = ("signin-form--hidden", "form_login")


class _Response:
    """Minimal snapshot of an HTTP response (the body is read eagerly)."""

    __slots__ = ("body", "content_type", "headers", "status")

    def __init__(
        self, status: int, content_type: str, headers: CIMultiDictProxy[str], body: str
    ) -> None:
        self.status = status
        self.content_type = content_type
        self.headers = headers
        self.body = body


def date_windows(start: date, end: date, max_days: int) -> list[tuple[date, date]]:
    """Split ``start..end`` (inclusive) into consecutive windows of ``max_days`` days.

    Raises:
        ValueError: if ``start`` is after ``end`` or ``max_days`` is not positive.

    """
    if max_days < 1:
        raise ValueError("max_days must be positive")
    if start > end:
        raise ValueError("start must not be after end")
    windows: list[tuple[date, date]] = []
    cursor = start
    while cursor <= end:
        window_end = min(cursor + timedelta(days=max_days - 1), end)
        windows.append((cursor, window_end))
        cursor = window_end + timedelta(days=1)
    return windows


def _today() -> date:
    return datetime.now(LOCAL_TZ).date()


def _years_ago(day: date, years: int) -> date:
    try:
        return day.replace(year=day.year - years)
    except ValueError:  # 29 February
        return day.replace(year=day.year - years, day=28)


class AguasGoClient:
    """Client for one account on one Global Omnium site.

    The site keeps server-side state per session (logged-in user, selected
    contract), so requests made through one client are serialized.

    Cookies are managed by the client itself. When passing your own
    ``aiohttp.ClientSession`` use ``aiohttp.DummyCookieJar()`` so that sessions
    from different accounts never mix.
    """

    def __init__(
        self,
        site: Site | str,
        *,
        session: aiohttp.ClientSession | None = None,
        session_state: SessionState | None = None,
        request_timeout: float = DEFAULT_REQUEST_TIMEOUT,
        window_delay: float = DEFAULT_WINDOW_DELAY,
        user_agent: str = USER_AGENT,
    ) -> None:
        """Create a client.

        Args:
            site: a known ``Site`` or the base URL of the virtual office site.
            session: optional shared ``aiohttp`` session (see class docstring).
            session_state: previously exported session to resume.
            request_timeout: seconds allowed per HTTP request.
            window_delay: seconds to wait between window requests of long ranges.
            user_agent: user agent sent to the site.

        Raises:
            ValueError: if the site URL or the session state do not match.

        """
        self._base_url = normalize_base_url(site.url if isinstance(site, Site) else site)
        self._session = session
        self._owns_session = session is None
        if session is not None and not isinstance(session.cookie_jar, aiohttp.DummyCookieJar):
            _LOGGER.warning(
                "The provided aiohttp session has a cookie jar; use "
                "aiohttp.DummyCookieJar() to keep accounts isolated"
            )
        self._request_timeout = request_timeout
        self._window_delay = window_delay
        self._user_agent = user_agent
        self._lock = asyncio.Lock()
        self._cookies: dict[str, str] = {}
        self._authenticated_at: datetime | None = None
        if session_state is not None:
            if normalize_base_url(session_state.base_url) != self._base_url:
                raise ValueError("Session state belongs to a different site")
            self._cookies = dict(session_state.cookies)
            self._authenticated_at = session_state.authenticated_at

    async def __aenter__(self) -> Self:
        """Enter the async context manager."""
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        """Close the client when leaving the context manager."""
        await self.close()

    async def close(self) -> None:
        """Close the HTTP session if it was created by this client."""
        if self._owns_session and self._session is not None:
            await self._session.close()
            self._session = None

    @property
    def base_url(self) -> str:
        """Base URL of the site this client talks to."""
        return str(self._base_url)

    @property
    def is_authenticated(self) -> bool:
        """Whether the client holds a (possibly expired) authenticated session."""
        return self._authenticated_at is not None

    def export_session(self) -> SessionState:
        """Return the current authenticated session so it can be stored.

        Raises:
            AguasGoSessionExpiredError: if the client is not authenticated.

        """
        if self._authenticated_at is None:
            raise AguasGoSessionExpiredError("Not authenticated")
        return SessionState(
            base_url=str(self._base_url),
            cookies=dict(self._cookies),
            authenticated_at=self._authenticated_at,
        )

    # Authentication -----------------------------------------------------------------

    async def login(self, email: str, password: str) -> OtpChallenge | None:
        """Start a login with e-mail and password.

        Returns:
            An ``OtpChallenge`` when the site e-mailed a verification code (pass it
            to ``verify_otp``), or ``None`` if the login completed directly.

        Raises:
            AguasGoInvalidCredentialsError: wrong credentials for this site.
            AguasGoPasswordResetRequiredError: the password must be changed on the web.
            AguasGoTermsAcceptanceRequiredError: new terms must be accepted on the web.
            AguasGoError: other communication errors.

        """
        if not email or not password:
            raise ValueError("email and password are required")
        async with self._lock:
            self._reset_session()
            page = await self._request("GET", LOGIN_PAGE_PATH, xhr=False)
            if page.status != HTTPStatus.OK:
                raise AguasGoApiError(f"Login page answered HTTP {page.status}")
            form = parse_login_page(page.body)
            payload = await self._post_login(
                email=email,
                password=password,
                use=form.use,
                action=form.action,
                state=form.state,
                user_token="",
                code="",
            )
            step = interpret_login_response(payload, sent_state=form.state, otp_step=False)
            if step.logged_in:
                await self._finish_login(step.redirect)
                return None
            _LOGGER.debug("Verification code requested by %s", self._base_url.host)
            return OtpChallenge(
                email=email,
                password=password,
                login_use=form.use,
                user_token=step.user_token,
                state=step.state,
                action=form.action,
            )

    async def verify_otp(self, challenge: OtpChallenge, code: str) -> None:
        """Complete a login with the verification code received by e-mail.

        Raises:
            AguasGoInvalidOtpError: the code is malformed, wrong or expired.
            AguasGoError: other communication errors.

        """
        digits = "".join(ch for ch in code if ch.isascii() and ch.isdigit())
        if len(digits) != OTP_LENGTH:
            raise AguasGoInvalidOtpError(f"The verification code must have {OTP_LENGTH} digits")
        async with self._lock:
            payload = await self._post_login(
                email=challenge.email,
                password=challenge.password,
                use=challenge.login_use,
                action=challenge.action,
                state=challenge.state,
                user_token=challenge.user_token,
                code=digits,
            )
            step = interpret_login_response(payload, sent_state=challenge.state, otp_step=True)
            if not step.logged_in:
                raise AguasGoInvalidOtpError("The site asked for another verification code")
            await self._finish_login(step.redirect)

    async def logout(self) -> None:
        """Close the session on the site and forget it locally."""
        async with self._lock:
            if self._authenticated_at is not None:
                try:
                    await self._request("GET", LOGOUT_PATH, xhr=False)
                except (AguasGoApiError, AguasGoSessionExpiredError):
                    # The site answers with a redirect; the session is gone either way.
                    _LOGGER.debug("Logout answered with a redirect")
                finally:
                    self._reset_session()

    async def _post_login(
        self,
        *,
        email: str,
        password: str,
        use: str,
        action: str,
        state: str,
        user_token: str,
        code: str,
    ) -> object:
        fields = {
            "Parametro1": email,
            "Parametro2": password,
            "Parametro3": "",
            "Parametro4": action,
            "Parametro6": user_token,
            "Parametro7": use,
            "Parametro8": code,
            "Parametro9": state,
        }
        response = await self._request(
            "POST",
            LOGIN_PATH,
            data={f"loginVM[{key}]": value for key, value in fields.items()},
        )
        return self._decode_json(response)

    async def _finish_login(self, redirect: str) -> None:
        target = URL(redirect) if redirect else URL(SECURE_HOME_PATH)
        if target.is_absolute() or not target.path.startswith("/VirtualOffice/"):
            target = URL(SECURE_HOME_PATH)
        response = await self._request("GET", str(target), xhr=False)
        if response.status != HTTPStatus.OK or self._looks_like_login_page(response):
            self._reset_session()
            raise AguasGoSessionExpiredError("The site did not accept the new session")
        self._authenticated_at = datetime.now(UTC)
        _LOGGER.debug("Logged in to %s", self._base_url.host)

    # Data ---------------------------------------------------------------------------

    async def get_contracts(self) -> list[Contract]:
        """Return the contracts associated with the account."""
        return parse_contracts(await self._secure_post(CONTRACTS_PATH))

    async def select_contract(self, contract: Contract) -> None:
        """Make ``contract`` the active one for the following data requests.

        Only needed for accounts with several contracts; the selection code must
        come from ``get_contracts`` in the current session.
        """
        if not contract.selection_code:
            raise ValueError("Contract has no selection code; call get_contracts first")
        payload = await self._secure_post(
            SELECT_CONTRACT_PATH, {"suministro": contract.selection_code}
        )
        if not isinstance(payload, dict) or payload.get("success") is not True:
            raise AguasGoApiError("The site did not accept the contract selection")

    async def get_hourly_consumption(self, start: date, end: date) -> HourlyConsumption:
        """Return hourly consumption between two local dates (inclusive).

        Long ranges are split into windows accepted by the site; any past range
        can be requested. Recent days may be incomplete: the site publishes meter
        data roughly once a day.

        The site leaves out the last hour of every requested range, so each window
        is requested with one extra day (when it is not in the future) and the
        result is trimmed to ``start..end``.
        """
        results = await self._windowed(
            start, end, HOURLY_MAX_WINDOW_DAYS - 1, HOURLY_PATH, parse_hourly, extra_day=True
        )
        first = datetime.combine(start, time.min, LOCAL_TZ)
        after_last = datetime.combine(end + timedelta(days=1), time.min, LOCAL_TZ)
        readings: dict[datetime, HourlyReading] = {}
        alarms: list[str] = []
        for result in results:
            for reading in result.readings:
                if first <= reading.start < after_last:
                    readings[reading.start] = reading
            alarms.extend(alarm for alarm in result.alarms if alarm not in alarms)
        return HourlyConsumption(
            readings=tuple(readings[key] for key in sorted(readings)), alarms=tuple(alarms)
        )

    async def get_daily_readings(self, start: date, end: date) -> list[DailyReading]:
        """Return daily smart-meter readings between two local dates (inclusive).

        The site only serves about the last six months; older starts are clamped.
        Use ``get_hourly_consumption`` for older history.
        """
        start = max(start, _today() - timedelta(days=DAILY_MAX_LOOKBACK_DAYS))
        if start > end:
            return []
        results = await self._windowed(start, end, DAILY_MAX_WINDOW_DAYS, DAILY_PATH, parse_daily)
        merged = {reading.period_end: reading for result in results for reading in result}
        return [merged[key] for key in sorted(merged)]

    async def get_billed_readings(self, start: date, end: date) -> list[BilledReading]:
        """Return billed meter readings between two local dates (inclusive).

        The site only serves the last five years; older starts are clamped.
        """
        start = max(start, _today() - timedelta(days=BILLED_MAX_LOOKBACK_DAYS))
        if start > end:
            return []
        results = await self._windowed(
            start, end, BILLED_MAX_WINDOW_DAYS, BILLED_PATH, parse_billed
        )
        merged = {(r.read_on, r.period): r for result in results for r in result}
        return [merged[key] for key in sorted(merged)]

    async def get_invoices(self, start: date, end: date) -> list[Invoice]:
        """Return the invoices issued between two local dates (inclusive), oldest first.

        The site only serves the last six years; older starts are clamped. The
        amounts are invoice totals (taxes and fixed fees included).
        """
        start = max(start, _years_ago(_today(), INVOICES_MAX_LOOKBACK_YEARS) + timedelta(days=1))
        if start > end:
            return []
        if end > _today():
            raise ValueError("end must not be in the future")
        return parse_invoices(
            await self._secure_post(
                INVOICES_PATH,
                {"start": start.strftime(DATE_FORMAT), "end": end.strftime(DATE_FORMAT)},
            )
        )

    async def _windowed[T](
        self,
        start: date,
        end: date,
        max_days: int,
        path: str,
        parser: Callable[[object], T],
        *,
        extra_day: bool = False,
    ) -> list[T]:
        today = _today()
        if end > today:
            raise ValueError("end must not be in the future")
        results: list[T] = []
        for index, (window_start, window_end) in enumerate(date_windows(start, end, max_days)):
            if index and self._window_delay > 0:
                await asyncio.sleep(self._window_delay)
            request_end = min(window_end + timedelta(days=1), today) if extra_day else window_end
            payload = await self._secure_post(
                path,
                {
                    "start": window_start.strftime(DATE_FORMAT),
                    "end": request_end.strftime(DATE_FORMAT),
                },
            )
            results.append(parser(payload))
        return results

    # HTTP ---------------------------------------------------------------------------

    async def _secure_post(self, path: str, data: dict[str, str] | None = None) -> object:
        if self._authenticated_at is None:
            raise AguasGoSessionExpiredError("Not authenticated")
        async with self._lock:
            response = await self._request("POST", path, data=data or {})
            if self._looks_like_login_page(response):
                self._reset_session()
                raise AguasGoSessionExpiredError("The session is no longer valid")
            if "json" not in response.content_type:
                raise AguasGoApiError(f"Unexpected content type: {response.content_type}")
            return self._decode_json(response)

    def _reset_session(self) -> None:
        self._cookies.clear()
        self._authenticated_at = None

    @staticmethod
    def _looks_like_login_page(response: _Response) -> bool:
        return "html" in response.content_type and any(
            marker in response.body for marker in _LOGIN_MARKERS
        )

    @staticmethod
    def _decode_json(response: _Response) -> object:
        try:
            return json.loads(response.body)
        except json.JSONDecodeError as err:
            raise AguasGoApiError("The site returned invalid JSON") from err

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar())
            self._owns_session = True
        return self._session

    async def _request(
        self,
        method: str,
        path: str,
        *,
        data: dict[str, str] | None = None,
        xhr: bool = True,
    ) -> _Response:
        url = self._base_url.join(URL(path))
        headers = {
            "User-Agent": self._user_agent,
            "Accept-Language": "es-ES,es;q=0.9",
            "Referer": str(self._base_url.join(URL(LOGIN_PAGE_PATH))),
        }
        if xhr:
            headers["X-Requested-With"] = "XMLHttpRequest"
            headers["Accept"] = "application/json, text/javascript, */*; q=0.01"
        if self._cookies:
            headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in self._cookies.items())
        _LOGGER.debug("%s %s", method, url.path)
        try:
            async with asyncio.timeout(self._request_timeout):
                async with self._get_session().request(
                    method, url, data=data, headers=headers, allow_redirects=False
                ) as resp:
                    self._store_cookies(resp)
                    response = _Response(
                        resp.status, resp.content_type, resp.headers, await resp.text()
                    )
        except TimeoutError as err:
            raise AguasGoConnectionError(f"Timeout talking to {url.host}") from err
        except aiohttp.ClientError as err:
            raise AguasGoConnectionError(f"Error talking to {url.host}: {err}") from err
        self._raise_for_status(response)
        return response

    def _store_cookies(self, resp: aiohttp.ClientResponse) -> None:
        for name, morsel in resp.cookies.items():
            expires = morsel["expires"]
            expired = morsel["max-age"] == "0" or (bool(expires) and _cookie_expired(expires))
            if expired or not morsel.value:
                self._cookies.pop(name, None)
            else:
                self._cookies[name] = morsel.value

    def _raise_for_status(self, response: _Response) -> None:
        status = response.status
        if HTTPStatus.OK <= status < HTTPStatus.MULTIPLE_CHOICES:
            return
        if status in (
            HTTPStatus.MOVED_PERMANENTLY,
            HTTPStatus.FOUND,
            HTTPStatus.SEE_OTHER,
            HTTPStatus.TEMPORARY_REDIRECT,
            HTTPStatus.PERMANENT_REDIRECT,
        ):
            location = response.headers.get("Location", "")
            if "login" in location.lower():
                self._reset_session()
                raise AguasGoSessionExpiredError("Redirected to the login page")
            raise AguasGoApiError(f"Unexpected redirect (HTTP {status})")
        if status == HTTPStatus.TOO_MANY_REQUESTS:
            raise AguasGoBlockedError("Too many requests; slow down")
        if status == HTTPStatus.FORBIDDEN and "access denied" in response.body.lower():
            raise AguasGoBlockedError("Request blocked by the site firewall")
        if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
            self._reset_session()
            raise AguasGoSessionExpiredError(f"Access refused (HTTP {status})")
        if status >= HTTPStatus.INTERNAL_SERVER_ERROR:
            raise AguasGoServiceUnavailableError(f"The site is unavailable (HTTP {status})")
        raise AguasGoApiError(f"Unexpected answer (HTTP {status})")


def _cookie_expired(expires: str) -> bool:
    try:
        when = parsedate_to_datetime(expires)
    except (TypeError, ValueError):
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when <= datetime.now(UTC)


__all__ = ["AguasGoClient", "date_windows"]
