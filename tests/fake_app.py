"""In-memory fake of the mobile app API (anonymized data shaped like the real one)."""

from __future__ import annotations

import base64
import json
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiohttp import web

type Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]

EMAIL = "user@example.com"
PASSWORD = "s3cret"
REFERENCE = "12345678/001"


def make_jwt(lifetime: float = 1200) -> str:
    def part(data: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps(data).encode()).decode().rstrip("=")

    return f"{part({'alg': 'HS256'})}.{part({'exp': time.time() + lifetime})}.sig"


class FakeApp:
    """Configurable fake; counts calls per path."""

    def __init__(self) -> None:
        self.calls: dict[str, int] = {}
        self.login_mode = "ok"  # ok | invalid | otp | server_error
        self.token_lifetime = 1200.0
        self.reject_next: list[int] = []  # statuses returned once by private calls
        self.valid_tokens: set[str] = set()
        self.supplies: dict[str, Any] = {
            "suministros": [
                {
                    "codPoblacion": "010",
                    "domicilio": "C/ FALSA  123",
                    "poblacion": "VALÈNCIA",
                    "idContrato": "ENC",
                    "activo": True,
                }
            ],
            "suministroSeleccionado": {
                "codPoblacion": "010",
                "domicilio": "C/ FALSA  123",
                "poblacion": "VALÈNCIA",
                "idContrato": "ENC",
                "activo": True,
            },
        }
        self.hourly: dict[str, dict[str, Any]] = {}
        self.known_contract = True

    def _count(self, request: web.Request) -> None:
        key = (
            request.match_info.route.resource.canonical if request.match_info.route.resource else ""
        )
        self.calls[key] = self.calls.get(key, 0) + 1

    def app(self) -> web.Application:
        app = web.Application()
        base = "/mobileapp/api/v1"
        app.router.add_get(f"{base}/Poblacion/DamePoblaciones", self.towns)
        app.router.add_post(f"{base}/Usuario/LoginBack", self.login)
        app.router.add_post(
            f"{base}/Suministros/DameSuministros", self.private(self.supplies_handler)
        )
        app.router.add_post(f"{base}/Suministros/DameInfoSuministros", self.private(self.info))
        app.router.add_get(
            f"{base}/Lectura/LecturasHorarias/{{day}}", self.private(self.hourly_handler)
        )
        app.router.add_get(f"{base}/Lectura/LecturasFacturadas", self.private(self.billed))
        app.router.add_post(f"{base}/Factura/DameFacturas", self.private(self.invoices))
        app.router.add_get(f"{base}/Home/DameDatosHome", self.private(self.home))
        return app

    async def towns(self, request: web.Request) -> web.Response:
        self._count(request)
        assert request.headers.get("Accept-TokenPublico")
        return web.json_response(
            [
                {
                    "codEmpresa": "x",
                    "codPoblacion": "010",
                    "codSitePropio": "01",
                    "nombrePoblacion": "VALÈNCIA",
                },
                {
                    "codEmpresa": "x",
                    "codPoblacion": "025",
                    "codSitePropio": "03",
                    "nombrePoblacion": "ÀGER ",
                },
                {
                    "codEmpresa": "x",
                    "codPoblacion": "999",
                    "codSitePropio": "77",
                    "nombrePoblacion": "NOWHERE",
                },
            ]
        )

    async def login(self, request: web.Request) -> web.Response:
        self._count(request)
        body = await request.json()
        assert request.headers.get("Accept-TokenPublico")
        assert body["Site"] and body["Emp"] and body["username"] and body["pass"]
        assert body["dispositivo"]["uuid"]
        if self.login_mode == "invalid":
            return web.Response(status=418, text="Usuario o contraseña incorrectos")
        if self.login_mode == "otp":
            return web.json_response({"estaAceptado": True, "necesitaOTP": True})
        if self.login_mode == "server_error":
            return web.Response(status=500)
        token = make_jwt(self.token_lifetime)
        self.valid_tokens.add(token)
        return web.json_response(
            {
                "tokenAcceso": token,
                "tokenRefresco": "enc",
                "estaAceptado": True,
                "ultimoAcceso": "enc",
            }
        )

    def private(self, handler: Handler) -> Handler:
        async def wrapped(request: web.Request) -> web.StreamResponse:
            self._count(request)
            auth = request.headers.get("Authorization", "")
            if self.reject_next:
                status = self.reject_next.pop(0)
                return web.Response(status=status, text="Sesión expirada" if status == 419 else "")
            if not auth.startswith("Bearer ") or auth[7:] not in self.valid_tokens:
                return web.Response(status=401)
            return await handler(request)

        return wrapped

    async def supplies_handler(self, request: web.Request) -> web.Response:
        return web.json_response(self.supplies)

    async def info(self, request: web.Request) -> web.Response:
        body = await request.json()
        assert body["empresa"] and body["idContrato"]
        if not self.known_contract:
            return web.Response(status=418, text="Se ha producido un error, inténtelo más tarde")
        return web.json_response({"uso": "DOMESTICO", "numeroContador": "X1"})

    async def hourly_handler(self, request: web.Request) -> web.Response:
        day = request.match_info["day"]
        return web.json_response(self.hourly.get(day, {"consumosHorarios": [], "alarmas": []}))

    async def billed(self, request: web.Request) -> web.Response:
        return web.json_response(
            {
                "medida": "m3",
                "consumosFacturados": [
                    {"fecha": "2026-10-23T00:00:00", "cantidad": 19.0, "medida": "m3"},
                    {"fecha": "2026-08-23T00:00:00", "cantidad": 18.0, "medida": "m3"},
                ],
            }
        )

    async def home(self, request: web.Request) -> web.Response:
        return web.json_response(HOME)

    async def invoices(self, request: web.Request) -> web.Response:
        body = await request.json()
        assert body == {"limite": 200}
        return web.json_response(
            {
                "facturasResumen": [
                    {
                        "fecha": "2026-11-04T00:00:00",
                        "numeroFactura": "enc",
                        "queFactura": "2026  6º Bimestre",
                        "estado": {"codigo": "04", "descripcion": "Pagado"},
                        "cobrable": False,
                        "precio": 77.42,
                    },
                    {
                        "fecha": "2021-06-10T00:00:00",
                        "numeroFactura": "enc",
                        "queFactura": "ALTA",
                        "estado": None,
                        "precio": 30.0,
                    },
                ]
            }
        )


HOME: dict[str, Any] = {
    "fechaInicio": "2026-10-23T00:00:00",
    "fechaFin": "2026-12-23T00:00:00",
    "fechaProximaFactura": "2027-01-07T00:00:00",
    "fechaProximaLectura": "0001-01-01T00:00:00",
    "totalConsumo": 17.0,
    "medida": "m3",
    "totalGasto": 78.99,
    "moneda": "€",
    "mostrarConsumoMetros": True,
    "mostrarConsumoEuros": True,
    "consumoEstimado": False,
}


def day_rows(day: str, values: list[float], *, repeat_hour: int | None = None) -> dict[str, Any]:
    """Build a LecturasHorarias answer: hour h is stamped HH:59 (local)."""
    rows = []
    hours = list(range(len(values)))
    if repeat_hour is not None:
        hours = list(range(repeat_hour + 1)) + list(range(repeat_hour, len(values) - 1))
    for hour, value in zip(hours, values, strict=True):
        rows.append({"fecha": f"{day}T{hour:02d}:59:00", "cantidad": value, "medida": "l"})
    return {
        "media": 1.0,
        "total": sum(values),
        "medida": "l",
        "consumosHorarios": rows,
        "alarmas": [],
    }
