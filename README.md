# aguasgo-py

[![CI](https://github.com/carlos-48/aguasgo-py/actions/workflows/ci.yml/badge.svg)](https://github.com/carlos-48/aguasgo-py/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/aguasgo-py)](https://pypi.org/project/aguasgo-py/)
[![Python](https://img.shields.io/pypi/pyversions/aguasgo-py)](https://pypi.org/project/aguasgo-py/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Unofficial asynchronous Python client for the **Global Omnium virtual office**
(Emivasa, Aguas de Valencia and the other utilities of the group). It reads the
water consumption published by your smart meter. It is the library behind the
[`ha-aguasgo`](https://github.com/carlos-48/ha-aguasgo) Home Assistant integration.

> Not affiliated with Global Omnium. The virtual office is not a public API and may
> change without notice.

## Features

- Two-step login (password + 6-digit code sent by e-mail).
- Exportable session, so the code is only needed when the session expires.
- Hourly consumption (litres), daily smart-meter readings and billed readings (m³).
- Invoices (total amount in euros, billing period and payment status).
- Any past date range: long ranges are split into the windows the site accepts.
- Fully typed (`py.typed`), `asyncio`/`aiohttp` based, no blocking I/O.
- Read-only: it never changes anything on your account.

## Installation

```bash
pip install aguasgo-py
```

## Usage

Two clients are available:

- `AguasGoAppClient` (recommended): the API of the official mobile app. Login
  needs only e-mail and password, and the client logs in again by itself when
  its short-lived token expires.
- `AguasGoClient`: the virtual office website. Every login needs a code sent by
  e-mail, and the website ends all sessions when it restarts (about once a day).

### Mobile app API

```python
import asyncio
from datetime import date

from aguasgo import AguasGoAppClient


async def main() -> None:
    async with AguasGoAppClient("01") as probe:  # any site code works for the town list
        towns = await probe.get_towns()  # public: pick the user's town
    town = next(t for t in towns if t.name == "VALÈNCIA")

    async with AguasGoAppClient(
        town.site_code,
        device_id="keep-this-stable",  # store it and reuse it across runs
        contract_reference="12345678/001",  # optional
    ) as client:
        await client.login("me@example.com", "password")
        await client.verify_contract("12345678/001")  # optional check
        contract = (await client.get_contracts())[0]
        hourly = await client.get_hourly_consumption(date(2026, 7, 1), date(2026, 7, 31))
        for reading in hourly.readings:
            print(reading.start, reading.consumption_liters)


asyncio.run(main())
```

Notes on the app API:

- Only the contract currently selected in the account is returned.
- The contract reference comes encrypted; give it to the client (the user sees
  it in the app, the website or an invoice) to use it as identifier, otherwise
  a stable synthetic reference based on the supply is used.
- Hourly data is requested one day at a time; the meter index and invoice
  numbers are not available.
- Invoices cover about the last three years. `Invoice.payable` tells whether the
  app offers to pay it.
- `get_current_period()` returns the billing period that has no invoice yet:
  consumption, the amount estimated by the company (fixed fees and taxes
  included) and the date of the next invoice.
- If the API ever asks for an e-mailed code, `login()` raises
  `AguasGoVerificationRequiredError`.

### Virtual office website

```python
import asyncio
from datetime import date

from aguasgo import AguasGoClient, get_site


async def main() -> None:
    async with AguasGoClient(get_site("emivasa")) as client:
        challenge = await client.login("me@example.com", "password")
        if challenge is not None:
            await client.verify_otp(challenge, input("Code: "))

        state = client.export_session()  # store it (it is a secret!)

        contracts = await client.get_contracts()
        hourly = await client.get_hourly_consumption(date(2026, 7, 1), date(2026, 7, 31))
        for reading in hourly.readings:
            print(reading.start, reading.consumption_liters, reading.meter_reading_m3)


asyncio.run(main())
```

Resume later without a new code (until the site expires the session):

```python
client = AguasGoClient(state.base_url, session_state=state)
```

When the session is no longer valid every call raises
`AguasGoSessionExpiredError`; log in again.

### Sites

Accounts belong to one site: use the website where you log in. `aguasgo sites`
lists the known ones. Any other site of the platform can be used by passing its
base URL.

| Site id | Company | Website |
| --- | --- | --- |
| `emivasa` | Emivasa (city of València) | https://www.emivasa.es |
| `aguas_teruel` | Aguas de Teruel | https://www.aguasdeteruel.es |
| `aguas_valencia` | Aguas de Valencia | https://www.aguasdevalencia.es |
| `campillo_altobuey` | Campillo de Altobuey | https://campillodealtobuey.globalomnium.com |
| `egevasa` | Egevasa | https://www.egevasa.es |
| `aigues_sagunt` | Aigües de Sagunt (Sagunto) | https://www.aiguesdesagunt.es |
| `aguas_chiva` | Aguas de Chiva | https://www.aguasdechiva.es |
| `aguas_altea` | Aigües d'Altea | https://www.aguasdealtea.es |
| `aigues_ondara` | Aigües d'Ondara | https://aiguesondara.globalomnium.com |
| `aigues_morella` | Aigües de Morella | https://www.aiguesdemorella.es |
| `aigues_tortosa` | Aigües de Tortosa | https://www.aiguesdetortosa.cat |
| `aigues_catalunya` | Aigües de Catalunya | https://www.xn--aiges-mva.cat |
| `aigues_malgrat` | Aigües Malgrat (Malgrat de Mar) | https://www.aiguesmalgrat.cat |
| `aigues_altafulla` | Aigües d'Altafulla | https://www.aiguesaltafulla.cat |
| `sastesa` | Sastesa | https://www.sastesa.es |
| `global_omnium` | Global Omnium | https://www.globalomnium.com |
| `global_omnium_inversiones` | Global Omnium Inversiones | https://www.globalomniuminversiones.com |

All of them expose the same two-step login (checked); only Emivasa has been
tested with a real account.

### Data notes

- `HourlyReading.start` is the start of the hour (UTC); `consumption_liters` is the
  water used during that hour and `meter_reading_m3` the meter index at `start`.
- The site publishes meter data about once a day, at a variable time: the last
  24 hours (or more) may be missing.
- `HourlyConsumption.alarms` contains notices from the site such as continuous
  night-time consumption (possible leak).
- `Invoice.amount_eur` is the invoice total (fixed fees and taxes included; the
  list does not break it down). `Invoice.billing_period` uses the same format as
  `BilledReading.period` (`2026/6`), so an invoice can be matched with the billed
  m³ of its period; it is `None` when the concept does not state a period in a
  recognized format (`2026 6º Bimestre`, `2027 1º Trimestre`…) or is not a
  consumption invoice (`ALTA`). Billing frequency depends on the company
  (monthly, bimonthly, quarterly); match by date in that case. The site serves
  the last six years of invoices.

### Errors

All exceptions derive from `AguasGoError`:

| Exception | Meaning |
| --- | --- |
| `AguasGoInvalidCredentialsError` | Wrong e-mail/password for that site |
| `AguasGoPasswordResetRequiredError` | The site requires a new password (e.g. expired) |
| `AguasGoTermsAcceptanceRequiredError` | New terms must be accepted on the website |
| `AguasGoInvalidOtpError` | Wrong, expired or malformed verification code |
| `AguasGoSessionExpiredError` | Log in again |
| `AguasGoConnectionError` / `AguasGoServiceUnavailableError` | Temporary problem, retry later |
| `AguasGoBlockedError` | Rejected by the site firewall/rate limit; back off |
| `AguasGoRequestError` / `AguasGoApiError` | Rejected or unexpected answer |

### Shared `aiohttp` sessions

The client manages its own cookies. If you pass a session, create it with
`aiohttp.DummyCookieJar()` so different accounts never share cookies.

## Command line

```bash
aguasgo sites
aguasgo login --site emivasa      # asks for e-mail, password and the code
aguasgo contracts
aguasgo hourly --start 2026-07-01 --end 2026-07-14
aguasgo daily --start 2026-06-01 --end 2026-06-30
aguasgo billed --start 2024-01-01
aguasgo invoices --start 2025-01-01
aguasgo logout
```

The session is stored in `~/.config/aguasgo/session.json` with `0600` permissions.

## Development

```bash
uv sync
uv run pre-commit install
uv run pytest --cov
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

Tests never contact the real site; they run against a local fake server.

## License

[MIT](LICENSE)
