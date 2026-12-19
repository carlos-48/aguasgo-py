"""Command line interface for manual use and testing.

The session is stored in a private JSON file so that a verification code is only
needed when the session expires. Credentials are read from the environment
(``AGUASGO_EMAIL``/``AGUASGO_PASSWORD``) or prompted for; they are never stored.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import getpass
import json
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from .client import AguasGoClient
from .exceptions import AguasGoError
from .models import SessionState
from .sites import SITES, get_site

DEFAULT_SESSION_FILE = Path("~/.config/aguasgo/session.json")


def _json_default(value: object) -> str:
    if isinstance(value, datetime | date):
        return value.isoformat()
    raise TypeError(type(value).__name__)


def _dump(data: object) -> None:
    output: object = data
    if dataclasses.is_dataclass(data) and not isinstance(data, type):
        output = dataclasses.asdict(data)
    elif isinstance(data, list):
        output = [dataclasses.asdict(item) for item in data]
    print(json.dumps(output, indent=2, ensure_ascii=False, default=_json_default))


def _save_session(path: Path, state: SessionState) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(state.to_dict(), handle)
    tmp.replace(path)


def _load_session(path: Path) -> SessionState:
    try:
        return SessionState.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        raise SystemExit("No session found; run 'aguasgo login' first") from None


def _site_url(value: str) -> str:
    return value if "://" in value else get_site(value).url


def _parse_date(value: str) -> date:
    return date.fromisoformat(value)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="aguasgo", description=__doc__)
    parser.add_argument(
        "--session-file", type=Path, default=DEFAULT_SESSION_FILE, help="session file path"
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("sites", help="list known sites")
    login = sub.add_parser("login", help="log in (asks for the e-mailed code)")
    login.add_argument("--site", required=True, help="site id (see 'sites') or base URL")
    sub.add_parser("contracts", help="list contracts")
    for name, text in (
        ("hourly", "hourly consumption"),
        ("daily", "daily readings"),
        ("billed", "billed readings"),
        ("invoices", "invoices (amounts in euros)"),
    ):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--start", type=_parse_date, help="first day (YYYY-MM-DD)")
        cmd.add_argument("--end", type=_parse_date, help="last day (YYYY-MM-DD)")
    sub.add_parser("logout", help="close the session")
    return parser


async def _login(args: argparse.Namespace) -> None:
    email = os.environ.get("AGUASGO_EMAIL") or await asyncio.to_thread(input, "E-mail: ")
    password = os.environ.get("AGUASGO_PASSWORD") or await asyncio.to_thread(
        getpass.getpass, "Password: "
    )
    async with AguasGoClient(_site_url(args.site)) as client:
        challenge = await client.login(email, password)
        if challenge is not None:
            code = await asyncio.to_thread(input, "Verification code sent by e-mail: ")
            await client.verify_otp(challenge, code)
        _save_session(args.session_file.expanduser(), client.export_session())
    print("Logged in; session saved.")


async def _run(args: argparse.Namespace) -> None:
    if args.command == "sites":
        for site in SITES:
            print(f"{site.id:28} {site.name:30} {site.url}")
        return
    if args.command == "login":
        await _login(args)
        return
    path = args.session_file.expanduser()
    state = _load_session(path)
    async with AguasGoClient(state.base_url, session_state=state) as client:
        if args.command == "contracts":
            _dump(await client.get_contracts())
        elif args.command == "logout":
            await client.logout()
            path.unlink(missing_ok=True)
            print("Logged out.")
        else:
            end = args.end or date.today()  # noqa: DTZ011 - local day is intended
            start = args.start or end - timedelta(days=1)
            if args.command == "hourly":
                _dump(await client.get_hourly_consumption(start, end))
            elif args.command == "daily":
                _dump(await client.get_daily_readings(start, end))
            elif args.command == "invoices":
                _dump(await client.get_invoices(args.start or end - timedelta(days=365), end))
            else:
                _dump(await client.get_billed_readings(start, end))
        if client.is_authenticated:
            _save_session(path, client.export_session())


def main(argv: list[str] | None = None) -> int:
    """Run the command line interface."""
    args = _build_parser().parse_args(argv)
    try:
        asyncio.run(_run(args))
    except AguasGoError as err:
        print(f"Error: {type(err).__name__}: {err}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
