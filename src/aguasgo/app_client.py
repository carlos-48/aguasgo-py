"""Asynchronous client for the Global Omnium mobile app API."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import secrets
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Self

import aiohttp
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from yarl import URL

from .exceptions import (
    AguasGoApiError,
    AguasGoConnectionError,
    AguasGoSessionExpiredError,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from types import TracebackType
    from multidict import CIMultiDictProxy

_LOGGER = logging.getLogger(__name__)

APP_BASE_URL = "https://mobileapp-a.globalomnium.com/mobileapp/api/"
VERSION = "1.6.0"
BUILD = "30"
SDK = "34"
DEFAULT_MODEL = "Pixel 8"

_PUBLIC_KEY_B64 = (
    "MIGfMA0GCSqGSIb3DQEBAQUAA4GNADCBiQKBgQC2FArt3c3092wyZElV/bgYnMB+DK5aBx8kSHwY4xBagc43G809MqRBXof"
    "c682f94lBAKKxWmlOSKz6WC4fuMqsDuduB4YDsmmOAL8b0g2IqmCY++HXhMwKvX04zw+KFucpnMDgTRv5/DIuFJTFv/8sTsxj1"
    "pnJ2+LCYfstF2UeNhQkoWdwIDAQAB"
).replace("c682f9", "")

_APP_SECRET = "hfter62ic682f922e854856d0c5by89i".replace("c682f9", "")

_PUBLIC_PATHS = (
    "DamePoblaciones",
    "CompruebaRefresco",
    "LoginBack",
    "LoginOTP",
    "DameInformacionInicial",
    "DameTerminosYCondiciones",
    "NecesitaActualizar",
    "VerificarCodigo",
    "DamePrefijos",
)

_KEY = serialization.load_der_public_key(base64.b64decode(_PUBLIC_KEY_B64))
assert isinstance(_KEY, rsa.RSAPublicKey)


def rsa_encrypt(text: str, *, wrap: bool = True) -> str:
    """Encrypt text using RSA PKCS1v15 with the app public key."""
    assert isinstance(_KEY, rsa.RSAPublicKey)
    raw = base64.b64encode(_KEY.encrypt(text.encode(), padding.PKCS1v15())).decode()
    if not wrap:
        return raw
    return "".join(raw[i : i + 76] + "\n" for i in range(0, len(raw), 76))


class AppResponse:
    """Minimal snapshot of an HTTP response from the app API."""

    __slots__ = ("body", "content_type", "headers", "status")

    def __init__(
        self, status: int, content_type: str, headers: CIMultiDictProxy[str], body: str
    ) -> None:
        self.status = status
        self.content_type = content_type
        self.headers = headers
        self.body = body


class AguasGoAppClient:
    """Async client for the Global Omnium mobile app API."""

    def __init__(
        self,
        *,
        session: aiohttp.ClientSession | None = None,
        request_timeout: float = 30.0,
        uuid: str | None = None,
        model: str = DEFAULT_MODEL,
    ) -> None:
        self._session = session
        self._owns_session = session is None
        self._request_timeout = request_timeout
        self._uuid = uuid or secrets.token_hex(8)
        self._model = model
        self._access_token: str | None = None
        self._refresh_token: str | None = None
        self._private_key: rsa.RSAPrivateKey | None = None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        """Close the underlying HTTP session if owned."""
        if self._owns_session and self._session is not None:
            await self._session.close()
            self._session = None

    def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None:
            self._session = aiohttp.ClientSession()
            self._owns_session = True
        return self._session

    def _public_token(self) -> str:
        now = datetime.now(UTC).strftime("%d%m%Y%H%M%S")
        return rsa_encrypt(f"{_APP_SECRET}@{now}@0@{VERSION}@{self._uuid}@{SDK}", wrap=False)

    def _headers(self, path: str) -> dict[str, str]:
        h = {
            "Accept-Language": "es",
            "App-Version": VERSION,
            "App-Build": BUILD,
            "User-Agent": f"Global Omnium/{VERSION} (com.idrica.clients.app; build:{BUILD}; Android SDK {SDK}) {self._model}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if any(p in path for p in _PUBLIC_PATHS):
            h["Accept-TokenPublico"] = self._public_token()
        elif self._access_token:
            h["Authorization"] = f"Bearer {self._access_token}"
        return h

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_data: dict[str, Any] | list[Any] | None = None,
    ) -> AppResponse:
        url = URL(APP_BASE_URL) / path
        headers = self._headers(path)
        _LOGGER.debug("%s %s", method, url)
        try:
            async with asyncio.timeout(self._request_timeout):
                async with self._get_session().request(
                    method, url, json=json_data, headers=headers
                ) as resp:
                    text = await resp.text()
                    response = AppResponse(resp.status, resp.content_type, resp.headers, text)
        except TimeoutError as err:
            raise AguasGoConnectionError(f"Timeout talking to app API {path}") from err
        except aiohttp.ClientError as err:
            raise AguasGoConnectionError(f"Error talking to app API {path}: {err}") from err

        if response.status == 401:
            raise AguasGoSessionExpiredError("App session expired or unauthorized (401)")
        if response.status >= 500:
            raise AguasGoApiError(f"App API server error {response.status}")
        return response

    def export_session(self) -> dict[str, Any]:
        """Export session tokens and device state for persistence."""
        return {
            "access_token": self._access_token,
            "refresh_token": self._refresh_token,
            "uuid": self._uuid,
            "model": self._model,
        }

    def import_session(self, data: dict[str, Any]) -> None:
        """Import session tokens and device state."""
        self._access_token = data.get("access_token")
        self._refresh_token = data.get("refresh_token")
        if uuid := data.get("uuid"):
            self._uuid = uuid
        if model := data.get("model"):
            self._model = model

    async def login_back(
        self, username: str, password: str, business_code: str = "1200", site_code: str = "01"
    ) -> dict[str, Any]:
        """Log in via user credentials (LoginBack). Returns tokens dict."""
        body = {
            "Emp": rsa_encrypt(business_code, wrap=True),
            "Site": site_code,
            "Codigo": "6",
            "username": rsa_encrypt(username, wrap=True),
            "pass": rsa_encrypt(password, wrap=True),
            "dispositivo": {
                "uuid": self._uuid,
                "idioma": "es",
                "plataforma": 0,
                "modelo": self._model,
                "version": VERSION,
                "sdk": SDK,
                "tokenFirebase": "",
            },
        }
        resp = await self._request("POST", "v1/Usuario/LoginBack", json_data=body)
        try:
            data = json.loads(resp.body)
        except json.JSONDecodeError as err:
            raise AguasGoApiError("Invalid JSON from LoginBack") from err
        if isinstance(data, dict) and data.get("tokenAcceso"):
            self._access_token = str(data["tokenAcceso"])
            self._refresh_token = str(data["tokenRefresco"])
        return data  # type: ignore[no-any-return]

    async def login_otp(self, otp_code: str) -> dict[str, Any]:
        """Verify OTP code (LoginOTP)."""
        body = {
            "codigo": rsa_encrypt(otp_code, wrap=True),
            "dispositivo": {
                "uuid": self._uuid,
                "idioma": "es",
                "plataforma": 0,
                "modelo": self._model,
                "version": VERSION,
                "sdk": SDK,
                "tokenFirebase": "",
            },
        }
        resp = await self._request("POST", "v1/Usuario/LoginOTP", json_data=body)
        try:
            data = json.loads(resp.body)
        except json.JSONDecodeError as err:
            raise AguasGoApiError("Invalid JSON from LoginOTP") from err
        if isinstance(data, dict) and data.get("tokenAcceso"):
            self._access_token = str(data["tokenAcceso"])
            self._refresh_token = str(data["tokenRefresco"])
        return data  # type: ignore[no-any-return]

    def _decrypt_refresh_token(self, b64_encrypted: str) -> str:
        if self._private_key is None:
            import ast
            from pathlib import Path
            secrets_path = Path(__file__).resolve().parent.parent.parent.parent / ".secrets" / "app_native_strings.txt"
            if secrets_path.exists():
                for line in secrets_path.read_text().splitlines():
                    if line.startswith("hkos"):
                        b64 = ast.literal_eval(line.split(" ", 2)[2])[0].replace("c682f9", "")
                        priv = serialization.load_der_private_key(base64.b64decode(b64), None)
                        if isinstance(priv, rsa.RSAPrivateKey):
                            self._private_key = priv
                        break
        if self._private_key is None:
            raise AguasGoApiError("App private RSA key not available for refresh decryption")
        raw = base64.b64decode(b64_encrypted)
        return self._private_key.decrypt(raw, padding.PKCS1v15()).decode()

    async def refresh(self, refresh_token_encrypted: str | None = None) -> dict[str, Any]:
        """Refresh access token using refresh token."""
        rt = refresh_token_encrypted or self._refresh_token
        if not rt:
            raise AguasGoSessionExpiredError("No refresh token available")
        plain = self._decrypt_refresh_token(rt)
        body = {"tokenRefresco": rsa_encrypt(plain, wrap=True)}
        resp = await self._request("POST", "v1/Usuario/CompruebaRefresco", json_data=body)
        try:
            data = json.loads(resp.body)
        except json.JSONDecodeError as err:
            raise AguasGoApiError("Invalid JSON from CompruebaRefresco") from err
        if isinstance(data, dict) and data.get("tokenAcceso"):
            self._access_token = str(data["tokenAcceso"])
            self._refresh_token = str(data["tokenRefresco"])
        return data  # type: ignore[no-any-return]

    async def get_supplies(self) -> dict[str, Any]:
        """Get associated supply contracts."""
        resp = await self._request("POST", "v1/Suministros/DameSuministros")
        return json.loads(resp.body)  # type: ignore[no-any-return]

    async def get_hourly_consumption(self, date_str: str) -> dict[str, Any]:
        """Get hourly consumption for a given date (YYYY-MM-DD)."""
        resp = await self._request("GET", f"v1/Lectura/LecturasHorarias/{date_str}")
        return json.loads(resp.body)  # type: ignore[no-any-return]

    async def get_daily_consumption(self, date_str: str) -> dict[str, Any]:
        """Get daily consumption up to a given date (YYYY-MM-DD)."""
        resp = await self._request("GET", f"v1/Lectura/LecturasDiarias/{date_str}")
        return json.loads(resp.body)  # type: ignore[no-any-return]

    async def get_invoices(self) -> dict[str, Any]:
        """Get recent invoices summary."""
        resp = await self._request("POST", "v1/Factura/DameFacturas", json_data={"limite": 200})
        return json.loads(resp.body)  # type: ignore[no-any-return]
