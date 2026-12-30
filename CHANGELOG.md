# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

Versions use calendar versioning `YEAR.MONTH.PATCH` (for example `2026.12.0`,
then `2026.12.1` for later fixes in the same month). The first release of each
month starts again at `.0`.

## [2026.12.5] - 2026-12-30

### Added

- `AguasGoAppClient.get_current_period()` and the `CurrentPeriod` model: the
  billing period without an invoice, with its consumption, the amount estimated
  by the company and the date of the next invoice.
- `Invoice.payable`: whether the app offers to pay the invoice.

## [2026.12.4] - 2026-12-23

### Added

- Websites of Aguas de Teruel and Campillo de Altobuey: every town of the app
  now has its website.

## [2026.12.3] - 2026-12-22

### Added

- `AguasGoAppClient`: client for the API used by the official mobile app. It
  logs in with e-mail and password only (no e-mailed code so far) and logs in
  again by itself when the short-lived access token expires, so sessions no
  longer end when the website restarts.
- Optional contract reference: `verify_contract()` checks it against the
  account; without it a stable synthetic reference is used.
- `get_towns()` (public town list) and the `Town` model: the town selects the
  company codes used to log in.
- Hourly data from the app keeps the repeated hour when clocks go back (the
  website drops it) and is published sooner.
- `AguasGoVerificationRequiredError` and `AguasGoContractNotFoundError`.

### Changed

- `HourlyReading.meter_reading_m3` and `BilledReading.meter_reading_m3` are
  optional: the app API does not report the meter index.

Version 2026.12.2 was tagged by mistake and never published.

## [2026.12.1] - 2026-12-19

### Added

- `AguasGoClient.get_invoices()` and the `Invoice` model: invoice totals in
  euros, billing period (matching `BilledReading.period`), issue date and status.
- `aguasgo invoices` command.
- Search keywords for every company of the group.

## [2026.12.0] - 2026-12-19

### Added

- Asynchronous client for the Global Omnium virtual office.
- Two-step login with e-mailed verification code and exportable sessions.
- Hourly consumption, daily smart-meter readings and billed readings with
  automatic date windowing.
- Known sites of the Global Omnium group.
- `aguasgo` command line tool.

[2026.12.1]: https://github.com/carlos-48/aguasgo-py/releases/tag/v2026.12.1
[2026.12.0]: https://github.com/carlos-48/aguasgo-py/releases/tag/v2026.12.0
