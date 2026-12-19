from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any

import pytest

from aguasgo.exceptions import (
    AguasGoApiError,
    AguasGoInvalidCredentialsError,
    AguasGoInvalidOtpError,
    AguasGoPasswordResetRequiredError,
    AguasGoRequestError,
    AguasGoTermsAcceptanceRequiredError,
)
from aguasgo.parsers import (
    interpret_login_response,
    parse_billed,
    parse_contracts,
    parse_daily,
    parse_hourly,
    parse_invoices,
    parse_local_date,
    parse_login_page,
    parse_net_date,
    parse_number,
)

PAGE = """<input type="hidden" id="signin-form--hidden" data-use="INICIASESION_OTP"
 data-state="abc&amp;123" data-original-state="abc&amp;123" data-usr="" />
<input id="iniciarBTN" type="button"
       data-loading-text="Cargando..." data-action="go" data-idsite="00">"""


def test_parse_login_page() -> None:
    form = parse_login_page(PAGE)
    assert (form.use, form.state, form.action) == ("INICIASESION_OTP", "abc&123", "go")


def test_parse_login_page_without_button() -> None:
    assert parse_login_page(PAGE.split("<input id", maxsplit=1)[0]).action == ""


@pytest.mark.parametrize(
    "page",
    ["<html></html>", '<input id="signin-form--hidden" data-use="X" data-state="">'],
)
def test_parse_login_page_invalid(page: str) -> None:
    with pytest.raises(AguasGoApiError):
        parse_login_page(page)


def _ret(**values: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "Parametro1": True,
        "Parametro2": {"Parametro1": False, "Parametro2": "", "Parametro3": ""},
        "Parametro3": "",
        "Parametro5": "",
        "Parametro6": "",
        "Parametro8": "",
    }
    return {"retorno": base | values}


def test_interpret_otp_and_success() -> None:
    step = interpret_login_response(
        _ret(Parametro6="usr", Parametro8="new"), sent_state="old", otp_step=False
    )
    assert (step.logged_in, step.user_token, step.state) == (False, "usr", "new")
    step = interpret_login_response(
        _ret(Parametro8="old", Parametro3="/VirtualOffice/Secure"),
        sent_state="old",
        otp_step=True,
    )
    assert step.logged_in
    assert step.redirect == "/VirtualOffice/Secure"


@pytest.mark.parametrize(
    ("payload", "otp_step", "error"),
    [
        (_ret(Parametro5="<p>t</p>", Parametro6="u"), False, AguasGoTermsAcceptanceRequiredError),
        (_ret(Parametro8="other"), False, AguasGoApiError),
        (
            _ret(Parametro1=False, Parametro2={"Parametro2": "Credenciales"}),
            False,
            AguasGoInvalidCredentialsError,
        ),
        (
            _ret(Parametro1=False, Parametro2={"Parametro2": "Código"}),
            True,
            AguasGoInvalidOtpError,
        ),
        (
            _ret(Parametro1=False, Parametro2={"Parametro3": "Su contraseña ha expirado."}),
            False,
            AguasGoPasswordResetRequiredError,
        ),
        (
            _ret(Parametro1=False, Parametro2={"Parametro1": True, "Parametro2": ""}),
            False,
            AguasGoApiError,
        ),
        (_ret(Parametro1=False, Parametro2=None), False, AguasGoApiError),
        ({"retorno": None}, False, AguasGoApiError),
        ([], False, AguasGoApiError),
    ],
)
def test_interpret_errors(payload: object, otp_step: bool, error: type[Exception]) -> None:
    with pytest.raises(error):
        interpret_login_response(payload, sent_state="old", otp_step=otp_step)


def test_parse_net_date() -> None:
    assert parse_net_date("/Date(1797030000000)/") == datetime(2026, 12, 11, 23, tzinfo=UTC)
    assert parse_net_date("/Date(0+0100)/") == datetime(1970, 1, 1, tzinfo=UTC)
    for bad in ("2026-01-01", None, 5):
        with pytest.raises(AguasGoApiError):
            parse_net_date(bad)


def test_parse_local_date() -> None:
    assert parse_local_date(" 19/12/2026 ") == date(2026, 12, 19)
    with pytest.raises(AguasGoApiError):
        parse_local_date("2026-12-19")


@pytest.mark.parametrize(
    ("raw", "value"),
    [("403,864", 403.864), ("1.403,8640", 1403.864), ("12", 12.0), (3, 3.0), (0.5, 0.5)],
)
def test_parse_number(raw: object, value: float) -> None:
    assert parse_number(raw) == pytest.approx(value)


@pytest.mark.parametrize("raw", ["", "abc", None, True])
def test_parse_number_invalid(raw: object) -> None:
    with pytest.raises(AguasGoApiError):
        parse_number(raw)


def test_parse_contracts_variants() -> None:
    assert parse_contracts({"result": True, "data": None}) == []
    (contract,) = parse_contracts(
        {"result": True, "data": [{"referencia": " 1/2 ", "direccion": "A", "estado": "Baja"}]}
    )
    assert contract.reference == "1/2"
    assert contract.selection_code == ""
    with pytest.raises(AguasGoRequestError, match="falló"):
        parse_contracts({"result": False, "error": "falló"})
    with pytest.raises(AguasGoRequestError) as err:
        parse_contracts({"result": False})
    assert err.value.messages == []
    with pytest.raises(AguasGoApiError, match="list"):
        parse_contracts({"result": True, "data": {}})
    with pytest.raises(AguasGoApiError, match="reference"):
        parse_contracts({"result": True, "data": [{"referencia": ""}]})


def test_parse_hourly_skips_incomplete_rows() -> None:
    payload = {
        "result": True,
        "table": [
            {"Fecha": "/Date(1797030000000)/", "Consumo": "3", "Lectura": "403,864"},
            {"Fecha": "/Date(1797033600000)/", "Consumo": "", "Lectura": None},
        ],
        "alarmas": "  ",
    }
    result = parse_hourly(payload)
    assert len(result.readings) == 1
    assert result.readings[0].consumption_liters == 3
    assert result.alarms == ()


def test_envelope_errors() -> None:
    with pytest.raises(AguasGoRequestError, match="malo"):
        parse_hourly({"result": False, "errors": ["malo", 3]})
    assert parse_daily({"result": False, "errors": None}) == []
    assert parse_hourly({"result": False, "errors": [""], "data": {}}).readings == ()
    with pytest.raises(AguasGoApiError, match="list"):
        parse_billed({"result": True, "table": {}})
    with pytest.raises(AguasGoApiError, match="row"):
        parse_billed({"result": True, "table": ["x"]})
    assert parse_daily({"result": True, "table": None}) == []


def test_parse_invoices() -> None:
    payload = {
        "result": True,
        "data": [
            {
                "NFactura": "X1",
                "Periodo": "2026  6º Bimestre",
                "Fecha": "/Date(1793746800000)/",
                "Importe": "<span style='display:none'>000077</span>77,42 €",
                "Estado": "<i class='fa fa-check-circle'></i> Pagada",
            },
            {
                "NFactura": "X0",
                "Periodo": "ALTA",
                "Fecha": "/Date(1623189600000)/",
                "Importe": '<SPAN style="display: none">001085</SPAN>1.084,86 &euro;',
                "Estado": "Pendiente",
            },
            {
                "NFactura": "X2",
                "Periodo": "2027 1ª Trimestre",
                "Fecha": "/Date(1798758000000)/",
                "Importe": "12,00 €",
                "Estado": None,
            },
        ],
    }
    invoices = parse_invoices(payload)
    assert [i.number for i in invoices] == ["X0", "X1", "X2"]
    assert invoices[0].billing_period is None
    assert invoices[0].amount_eur == pytest.approx(1084.86)
    assert invoices[0].issued_on == date(2021, 6, 9)
    assert invoices[1].concept == "2026 6º Bimestre"
    assert invoices[1].billing_period == "2026/6"
    assert invoices[1].amount_eur == pytest.approx(77.42)
    assert invoices[1].issued_on == date(2026, 11, 4)
    assert invoices[1].status == "Pagada"
    assert invoices[2].billing_period == "2027/1"
    assert invoices[2].status == ""


def test_parse_invoices_envelope() -> None:
    assert parse_invoices({"result": False, "errors": None}) == []
    assert parse_invoices({"result": True, "data": None}) == []
    with pytest.raises(AguasGoRequestError, match="malo"):
        parse_invoices({"result": False, "errors": ["malo"]})
    with pytest.raises(AguasGoApiError, match="list"):
        parse_invoices({"result": True, "data": {}})
    with pytest.raises(AguasGoApiError, match="invoice"):
        parse_invoices({"result": True, "data": ["x"]})
    with pytest.raises(AguasGoApiError, match="number"):
        parse_invoices(
            {"result": True, "data": [{"Fecha": "/Date(0)/", "Importe": "n/a", "Periodo": ""}]}
        )
