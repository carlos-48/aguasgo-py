"""In-process fake of the Global Omnium virtual office used by the tests.

It mirrors the behaviour observed on the real site: per-session cookie, login
state token, e-mailed one-time code, JSON data endpoints with a 15-day window
limit for hourly data, and redirects to the login page when not authenticated.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from aiohttp import web

TZ = ZoneInfo("Europe/Madrid")
EMAIL = "user@example.com"
PASSWORD = "s3cret-Pass"
OTP = "123456"
SESSION_COOKIE = "x_SessionId"

LOGIN_PAGE = """<!DOCTYPE html><html><body>
<input type="hidden" id="signin-form--hidden" data-use="INICIASESION_OTP"
 data-state="{state}" data-original-state="{state}" data-usr="" />
<form id="form_login" method="post"></form>
<input id="iniciarBTN" type="button" value="Iniciar" class="btn iniciar-sesion"
 data-loading-text="Cargando..." data-action="" data-idsite="00">
</body></html>"""

CONTRACTS: dict[str, Any] = {
    "result": True,
    "data": [
        {
            "referencia": "12345678/001",
            "direccion": "C/ FALSA, 123, 1&#170; A",
            "poblacion": "VAL&#200;NCIA",
            "estado": "Activo",
            "datos": "<a onclick=\"Editar('CODE-ABC_123')\" title='Editar'>Editar</a>",
            "tipo": "<a onclick=\"Desasociar('CODE-ABC_123')\">Desvincular</a>",
        }
    ],
    "error": "Ha habido un error. Por favor inténtelo de nuevo más tarde",
}


def net_date(moment: datetime) -> str:
    return f"/Date({int(moment.timestamp() * 1000)})/"


def es_number(value: float, decimals: int) -> str:
    return f"{value:.{decimals}f}".replace(".", ",")


@dataclass
class Session:
    state: str
    user_token: str = ""
    otp_state: str = ""
    authenticated: bool = False


@dataclass
class FakeOffice:
    """Configurable fake server state."""

    login_mode: str = "otp"
    expired_style: str = "redirect"
    published_until: datetime | None = None
    hourly_alarm: str = ""
    sessions: dict[str, Session] = field(default_factory=dict)
    windows: list[tuple[str, date, date]] = field(default_factory=list)
    selected: list[str] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    force_status: int | None = None
    force_body: str = ""

    def app(self) -> web.Application:
        app = web.Application(middlewares=[self._middleware])
        app.router.add_get("/VirtualOffice/Login", self.login_page)
        app.router.add_post("/VirtualOffice/action_Login", self.login)
        app.router.add_get("/VirtualOffice/Secure", self.secure_home)
        app.router.add_get("/VirtualOffice/Secure/Logout", self.logout)
        secure = "/VirtualOffice/Secure/"
        app.router.add_post(secure + "action_getSuministrosAsociados", self.contracts)
        app.router.add_post(secure + "action_setSuministroActivo", self.select)
        app.router.add_post(secure + "action_getDatosLecturaHorariaEntreFechas", self.hourly)
        app.router.add_post(secure + "action_getHistorialLecturasWmtM", self.daily)
        app.router.add_post(secure + "action_getLecturasFacturadasAbonado", self.billed)
        app.router.add_post(secure + "action_obtenerFacturasAbonadoEntreFechas", self.invoices)
        return app

    @web.middleware
    async def _middleware(self, request: web.Request, handler: Any) -> web.StreamResponse:
        self.calls.append(f"{request.method} {request.path}")
        if self.force_status is not None:
            return web.Response(status=self.force_status, text=self.force_body)
        response: web.StreamResponse = await handler(request)
        return response

    # helpers -------------------------------------------------------------------------

    def _session(self, request: web.Request) -> Session | None:
        return self.sessions.get(request.cookies.get(SESSION_COOKIE, ""))

    def _not_authenticated(self) -> web.Response:
        if self.expired_style == "login_html":
            return web.Response(
                text=LOGIN_PAGE.format(state="x"), content_type="text/html", status=200
            )
        if self.expired_style == "401":
            return web.Response(status=401)
        raise web.HTTPFound("/VirtualOffice/Login")

    def _authenticated(self, request: web.Request) -> bool:
        session = self._session(request)
        return session is not None and session.authenticated

    @staticmethod
    def _range(form: Any) -> tuple[date, date]:
        start = datetime.strptime(form["start"], "%d/%m/%Y").replace(tzinfo=TZ).date()
        end = datetime.strptime(form["end"], "%d/%m/%Y").replace(tzinfo=TZ).date()
        return start, end

    # handlers ------------------------------------------------------------------------

    async def login_page(self, request: web.Request) -> web.Response:
        session_id = request.cookies.get(SESSION_COOKIE)
        response = web.Response(content_type="text/html")
        if session_id not in self.sessions:
            session_id = secrets.token_hex(8)
            response.set_cookie(SESSION_COOKIE, session_id, httponly=True)
            response.set_cookie("ADC_REQ_1", "balancer")
        state = secrets.token_hex(32)
        self.sessions[session_id] = Session(state=state)
        response.text = LOGIN_PAGE.format(state=state)
        return response

    async def login(self, request: web.Request) -> web.Response:
        session = self._session(request)
        form = await request.post()
        values = {key[len("loginVM[") : -1]: str(v) for key, v in form.items()}
        ok: dict[str, Any] = {
            "Parametro1": True,
            "Parametro2": {"Parametro1": False, "Parametro2": "", "Parametro3": ""},
            "Parametro3": "",
            "Parametro4": False,
            "Parametro5": "",
            "Parametro6": "",
            "Parametro7": "",
            "Parametro8": "",
        }

        def fail(message: str = "", warning: str = "", generic: bool = False) -> web.Response:
            body = dict(ok)
            body["Parametro1"] = False
            body["Parametro2"] = {
                "Parametro1": generic,
                "Parametro2": message,
                "Parametro3": warning,
            }
            return web.json_response({"retorno": body})

        if session is None or values.get("Parametro7") != "INICIASESION_OTP":
            return fail(generic=True, message="Sesión no válida")
        if values["Parametro1"] != EMAIL or values["Parametro2"] != PASSWORD:
            return fail("Error de inicio de sesión, comprueba que las credencias son válidas.")
        if self.login_mode == "expired_password":
            return fail(warning="Su contraseña ha expirado. ")
        if self.login_mode == "generic_error":
            return fail(generic=True, message="Error interno")
        if self.login_mode == "silent_error":
            return fail()
        if not values["Parametro8"]:
            if values["Parametro9"] != session.state:
                return fail(generic=True, message="Estado no válido")
            if self.login_mode == "terms":
                return web.json_response(
                    {"retorno": ok | {"Parametro5": "<p>Nuevos términos</p>", "Parametro6": "u"}}
                )
            if self.login_mode == "direct":
                session.authenticated = True
                return web.json_response(
                    {
                        "retorno": ok
                        | {"Parametro3": "/VirtualOffice/Secure", "Parametro8": session.state}
                    }
                )
            if self.login_mode == "weird":
                return web.json_response({"retorno": ok | {"Parametro8": "", "Parametro6": ""}})
            session.user_token = secrets.token_hex(32)
            session.otp_state = secrets.token_hex(32)
            return web.json_response(
                {
                    "retorno": ok
                    | {"Parametro6": session.user_token, "Parametro8": session.otp_state}
                }
            )
        if (
            values["Parametro9"] != session.otp_state
            or values["Parametro6"] != session.user_token
            or values["Parametro8"] != OTP
        ):
            return fail("El código de verificación no es correcto")
        if self.login_mode == "otp_again":
            return web.json_response(
                {"retorno": ok | {"Parametro6": "again", "Parametro8": "other-state"}}
            )
        session.authenticated = self.login_mode != "otp_not_accepted"
        redirect = "https://evil.example.com/" if self.login_mode == "otp_offsite" else ""
        return web.json_response(
            {
                "retorno": ok
                | {
                    "Parametro3": redirect or "/VirtualOffice/Secure",
                    "Parametro8": session.otp_state,
                }
            }
        )

    async def secure_home(self, request: web.Request) -> web.Response:
        if not self._authenticated(request):
            return self._not_authenticated()
        return web.Response(text="<html>Oficina Virtual</html>", content_type="text/html")

    async def logout(self, request: web.Request) -> web.Response:
        session = self._session(request)
        if session is not None:
            session.authenticated = False
        response = web.HTTPFound("/")
        response.del_cookie(SESSION_COOKIE)
        raise response

    async def contracts(self, request: web.Request) -> web.Response:
        if not self._authenticated(request):
            return self._not_authenticated()
        return web.json_response(CONTRACTS)

    async def select(self, request: web.Request) -> web.Response:
        if not self._authenticated(request):
            return self._not_authenticated()
        form = await request.post()
        self.selected.append(str(form["suministro"]))
        return web.json_response(
            {"success": form["suministro"] == "CODE-ABC_123", "encryptionKey": ""}
        )

    async def hourly(self, request: web.Request) -> web.Response:
        if not self._authenticated(request):
            return self._not_authenticated()
        start, end = self._range(await request.post())
        self.windows.append(("hourly", start, end))
        if (end - start).days + 1 > 15:
            return web.json_response(
                {"result": False, "errors": ["El periodo máximo es de 15 días"], "data": None}
            )
        if start.year < 2021:  # no data stored for this range
            return web.json_response({"result": False, "data": {}, "errors": []})
        rows = []
        moment = datetime.combine(start, datetime.min.time(), TZ)
        # Like the real site, the last hour of the requested range is left out.
        limit = datetime.combine(end, datetime.min.time(), TZ).replace(hour=23)
        if self.published_until is not None:
            limit = min(limit, self.published_until)
        meter = 400.0 + (moment.timestamp() / 3600 - 490000) * 0.002
        while moment < limit:
            liters = 2 if moment.hour in (7, 8, 21) else 0
            rows.append(
                {
                    "Fecha": net_date(moment),
                    "FechaString": "<span style='display:none'>x</span>",
                    "Consumo": str(liters),
                    "Lectura": es_number(meter, 3),
                    "Observacion": moment.strftime("%d/%m %H:%M"),
                }
            )
            meter += liters / 1000
            moment = (moment.astimezone(ZoneInfo("UTC")) + timedelta(hours=1)).astimezone(TZ)
        return web.json_response(
            {"result": True, "data": {}, "table": rows, "alarmas": self.hourly_alarm}
        )

    async def daily(self, request: web.Request) -> web.Response:
        if not self._authenticated(request):
            return self._not_authenticated()
        start, end = self._range(await request.post())
        self.windows.append(("daily", start, end))
        if start < datetime.now(TZ).date() - timedelta(days=183):
            return web.json_response(
                {
                    "result": False,
                    "errors": ["La fecha de inicio ... inferior a seis meses antes del día de hoy"],
                }
            )
        rows = []
        day = start
        while day <= end:
            rows.append(
                {
                    "Fecha": net_date(datetime.combine(day, datetime.min.time(), TZ)),
                    "FechaDesde": (day - timedelta(days=1)).strftime("%d/%m/%Y"),
                    "FechaHasta": day.strftime("%d/%m/%Y"),
                    "Consumo": "0,1385",
                    "Lectura": "1.397,8083",
                    "TipoLectura": "Diaria",
                    "Observacion": None,
                }
            )
            day += timedelta(days=1)
        return web.json_response({"result": True, "data": {}, "table": rows})

    async def billed(self, request: web.Request) -> web.Response:
        if not self._authenticated(request):
            return self._not_authenticated()
        start, end = self._range(await request.post())
        self.windows.append(("billed", start, end))
        if start < datetime.now(TZ).date() - timedelta(days=5 * 365 + 1):
            return web.json_response(
                {
                    "result": False,
                    "errors": [
                        (
                            "La fecha de inicio para la solicitud de este servicio debe ser "
                            "inferior a cinco años antes del día de hoy"
                        )
                    ],
                }
            )
        rows = [
            {
                "Fecha": net_date(datetime.combine(end, datetime.min.time(), TZ)),
                "Periodo": "2026/6",
                "Consumo": "19",
                "Lectura": "389",
                "TipoLectura": "Real    ",
                "Observacion": "               ",
            }
        ]
        return web.json_response({"result": True, "data": {}, "table": rows})

    async def invoices(self, request: web.Request) -> web.Response:
        if not self._authenticated(request):
            return self._not_authenticated()
        start, end = self._range(await request.post())
        self.windows.append(("invoices", start, end))
        today = datetime.now(TZ).date()
        if start < today - timedelta(days=6 * 366):
            return web.json_response(
                {"result": False, "errors": ["La fecha de inicio debe ser posterior a hace 6 años"]}
            )

        def row(concept: str, issued: date, amount: str) -> dict[str, Any]:
            return {
                "NFactura": f"FAKE{issued:%Y%m%d}",
                "Periodo": concept,
                "Fecha": net_date(datetime.combine(issued, datetime.min.time(), TZ)),
                "FechaString": f"<span style='display:none'>{issued:%Y%m%d}</span>",
                "Importe": f"<span style='display:none'>000077</span>{amount} &euro;",
                "Estado": "<i class='fa fa-check-circle'></i> Pagada",
                "URL": "<a href='/VirtualOffice/Secure/x'>Ver</a>",
                "Direccion": "CALLE FALSA 1",
                "Nia": "1",
            }

        rows = [
            row("2026  6º Bimestre", end, "77,42"),
            row("ALTA", end - timedelta(days=200), "1.084,86"),
            row("2026  5º Bimestre", end - timedelta(days=60), "78,65"),
        ]
        return web.json_response(
            {"result": True, "data": rows, "deudaPendiente": "", "hayPendientes": False}
        )
