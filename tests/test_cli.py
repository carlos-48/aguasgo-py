from __future__ import annotations

import asyncio
import json
import stat
from datetime import date, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from aguasgo import cli
from fake_office import EMAIL, OTP, PASSWORD, TZ, FakeOffice

if TYPE_CHECKING:
    from collections.abc import Coroutine
    from pathlib import Path


@pytest.fixture
def session_file(tmp_path: Path) -> Path:
    return tmp_path / "cfg" / "session.json"


def _run(capsys: pytest.CaptureFixture[str], session_file: Path, *args: str) -> tuple[int, str]:
    code = cli.main(["--session-file", str(session_file), *args])
    out = capsys.readouterr()
    return code, out.out + out.err


async def _main(*args: str) -> int:
    """Run the CLI in a worker thread (it starts its own event loop)."""
    return await asyncio.to_thread(cli.main, list(args))


def test_sites(capsys: pytest.CaptureFixture[str], session_file: Path) -> None:
    code, out = _run(capsys, session_file, "sites")
    assert code == 0
    assert "https://www.emivasa.es" in out


def test_requires_session(session_file: Path) -> None:
    with pytest.raises(SystemExit, match="login"):
        cli.main(["--session-file", str(session_file), "contracts"])


async def test_full_flow(
    office_url: str,
    office: FakeOffice,
    session_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    answers = iter([EMAIL, OTP])
    monkeypatch.setattr("builtins.input", lambda _prompt: next(answers))
    monkeypatch.setattr("aguasgo.cli.getpass.getpass", lambda _prompt: PASSWORD)
    args = ["--session-file", str(session_file)]

    assert await _main(*args, "login", "--site", office_url) == 0
    assert stat.S_IMODE(session_file.stat().st_mode) == 0o600
    assert PASSWORD not in session_file.read_text()
    assert "Logged in" in capsys.readouterr().out

    assert await _main(*args, "contracts") == 0
    assert json.loads(capsys.readouterr().out)[0]["reference"] == "12345678/001"

    yesterday = (datetime.now(TZ).date() - timedelta(days=1)).isoformat()
    assert await _main(*args, "hourly", "--start", yesterday) == 0
    hourly = json.loads(capsys.readouterr().out)
    assert hourly["readings"][0]["consumption_liters"] == 0

    assert await _main(*args, "daily", "--end", yesterday) == 0
    assert len(json.loads(capsys.readouterr().out)) == 2

    assert await _main(*args, "billed") == 0
    assert json.loads(capsys.readouterr().out)[0]["period"] == "2026/6"

    assert await _main(*args, "invoices") == 0
    invoices = json.loads(capsys.readouterr().out)
    assert [i["billing_period"] for i in invoices] == [None, "2026/5", "2026/6"]
    assert invoices[-1]["amount_eur"] == 77.42

    for session in office.sessions.values():
        session.authenticated = False
    assert await _main(*args, "contracts") == 1
    assert "AguasGoSessionExpiredError" in capsys.readouterr().err

    assert await _main(*args, "logout") == 0
    assert not session_file.exists()
    assert "Logged out" in capsys.readouterr().out


async def test_direct_login_with_env(
    office_url: str,
    office: FakeOffice,
    session_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    office.login_mode = "direct"
    monkeypatch.setenv("AGUASGO_EMAIL", EMAIL)
    monkeypatch.setenv("AGUASGO_PASSWORD", PASSWORD)
    code = await _main("--session-file", str(session_file), "login", "--site", office_url)
    assert code == 0
    assert session_file.exists()


def test_keyboard_interrupt(monkeypatch: pytest.MonkeyPatch, session_file: Path) -> None:
    def interrupt(coro: Coroutine[object, object, None]) -> None:
        coro.close()
        raise KeyboardInterrupt

    monkeypatch.setattr("aguasgo.cli.asyncio.run", interrupt)
    assert cli.main(["--session-file", str(session_file), "sites"]) == 130


def test_json_default() -> None:
    assert cli._json_default(date(2026, 1, 2)) == "2026-01-02"
    with pytest.raises(TypeError):
        cli._json_default(object())


def test_site_url() -> None:
    assert cli._site_url("emivasa") == "https://www.emivasa.es"
    assert cli._site_url("https://x.es") == "https://x.es"
