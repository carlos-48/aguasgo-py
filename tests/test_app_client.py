"""Tests for the mobile app API client."""

from __future__ import annotations

from typing import Any
import aiohttp
from aiohttp import web
import pytest

from aguasgo import AguasGoAppClient, AguasGoSessionExpiredError, AguasGoApiError, AguasGoConnectionError


@pytest.mark.asyncio
async def test_app_client_login_refresh_and_methods(aiohttp_client: Any) -> None:
    async def login_back(request: web.Request) -> web.Response:
        return web.json_response({
            "tokenAcceso": "fake.access.token",
            "tokenRefresco": "fake.refresh.token",
            "estaAceptado": True,
        })

    async def login_otp(request: web.Request) -> web.Response:
        return web.json_response({
            "tokenAcceso": "fake.otp.access.token",
            "tokenRefresco": "fake.otp.refresh.token",
            "estaAceptado": True,
        })

    async def refresh_handler(request: web.Request) -> web.Response:
        return web.json_response({
            "tokenAcceso": "new.fake.access.token",
            "tokenRefresco": "new.fake.refresh.token",
            "estaAceptado": True,
        })

    async def supplies_handler(request: web.Request) -> web.Response:
        return web.json_response({"suministros": [{"idContrato": "123"}]})

    async def hourly_handler(request: web.Request) -> web.Response:
        return web.json_response({"consumosHorarios": []})

    async def daily_handler(request: web.Request) -> web.Response:
        return web.json_response({"consumosDiarios": []})

    async def invoices_handler(request: web.Request) -> web.Response:
        return web.json_response({"facturasResumen": []})

    app = web.Application()
    app.router.add_post("/mobileapp/api/v1/Usuario/LoginBack", login_back)
    app.router.add_post("/mobileapp/api/v1/Usuario/LoginOTP", login_otp)
    app.router.add_post("/mobileapp/api/v1/Usuario/CompruebaRefresco", refresh_handler)
    app.router.add_post("/mobileapp/api/v1/Suministros/DameSuministros", supplies_handler)
    app.router.add_get("/mobileapp/api/v1/Lectura/LecturasHorarias/2026-12-20", hourly_handler)
    app.router.add_get("/mobileapp/api/v1/Lectura/LecturasDiarias/2026-12-20", daily_handler)
    app.router.add_post("/mobileapp/api/v1/Factura/DameFacturas", invoices_handler)
    client = await aiohttp_client(app)

    import aguasgo.app_client as ac
    ac.APP_BASE_URL = str(client.make_url("/mobileapp/api/"))

    async with AguasGoAppClient(session=client.session) as go:
        await go.login_back("user@example.com", "secret")
        await go.login_otp("123456")

        # Test refresh with encrypted refresh token if private key mock or actual encryption
        # We can test refresh if we set _refresh_token or call refresh()
        # For testing refresh without full RSA private key decryption in test unit,
        # we can mock _decrypt_refresh_token or pass encrypted token
        go._refresh_token = "fake"
        go._private_key = type("FakeKey", (), {"decrypt": lambda self, cipher, pad: b"plaintext_refresh"})()
        ref = await go.refresh("fake")
        assert ref["tokenAcceso"] == "new.fake.access.token"

        sess = go.export_session()
        go2 = AguasGoAppClient(session=client.session)
        go2.import_session(sess)
        assert go2._access_token == "new.fake.access.token"
        await go2.close()

        supplies = await go.get_supplies()
        assert supplies["suministros"][0]["idContrato"] == "123"

        hourly = await go.get_hourly_consumption("2026-12-20")
        assert "consumosHorarios" in hourly

        daily = await go.get_daily_consumption("2026-12-20")
        assert "consumosDiarios" in daily

        invoices = await go.get_invoices()
        assert "facturasResumen" in invoices


@pytest.mark.asyncio
async def test_app_client_errors(aiohttp_client: Any) -> None:
    async def unauthorized(request: web.Request) -> web.Response:
        return web.Response(status=401)

    async def server_error(request: web.Request) -> web.Response:
        return web.Response(status=500, text="Internal Error")

    async def bad_json(request: web.Request) -> web.Response:
        return web.Response(status=200, text="not json")

    app = web.Application()
    app.router.add_post("/mobileapp/api/v1/Suministros/DameSuministros", unauthorized)
    app.router.add_post("/mobileapp/api/v1/Usuario/LoginBack", server_error)
    app.router.add_post("/mobileapp/api/v1/Usuario/LoginOTP", bad_json)
    app.router.add_post("/mobileapp/api/v1/Usuario/CompruebaRefresco", server_error)
    client = await aiohttp_client(app)

    import aguasgo.app_client as ac
    ac.APP_BASE_URL = str(client.make_url("/mobileapp/api/"))

    async with AguasGoAppClient(session=client.session) as go:
        with pytest.raises(AguasGoSessionExpiredError):
            await go.get_supplies()

        with pytest.raises(AguasGoApiError):
            await go.login_back("u", "p")

        with pytest.raises(AguasGoApiError):
            await go.login_otp("123")

        go._refresh_token = "fake"
        go._private_key = type("FakeKey", (), {"decrypt": lambda self, cipher, pad: b"plaintext_refresh"})()
        with pytest.raises(AguasGoApiError):
            await go.refresh()

        with pytest.raises(AguasGoSessionExpiredError):
            async with AguasGoAppClient(session=client.session) as go2:
                await go2.refresh(None)
