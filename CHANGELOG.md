# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

Versions use calendar versioning `YEAR.MONTH.PATCH` (for example `2026.12.0`,
then `2026.12.1` for later fixes in the same month). The first release of each
month starts again at `.0`.

## [2026.12.3] - 2026-12-22

### Added

- `AguasGoAppClient.export_session()` and `import_session()` for persisting app session tokens across restarts.

## [2026.12.2] - 2026-12-22

### Added

- `AguasGoAppClient`: asynchronous client for the Global Omnium mobile app API (`mobileapp-a.globalomnium.com`), featuring RSA credential encryption, device fingerprinting, OTP verification, and automatic session renewal via `CompruebaRefresco` (avoiding daily re-authentications).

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
