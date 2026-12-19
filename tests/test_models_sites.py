from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest

import aguasgo
from aguasgo import SITES, SessionState, get_site
from aguasgo.sites import normalize_base_url


def test_session_state_round_trip() -> None:
    state = SessionState(
        base_url="https://www.emivasa.es",
        cookies={"x_SessionId": "abc"},
        authenticated_at=datetime(2026, 12, 19, 10, tzinfo=UTC),
    )
    assert "abc" not in repr(state)
    assert SessionState.from_dict(state.to_dict()) == state


def test_session_state_naive_datetime() -> None:
    state = SessionState.from_dict(
        {"base_url": "https://x.es", "cookies": {}, "authenticated_at": "2026-12-19T10:00:00"}
    )
    assert state.authenticated_at.tzinfo is UTC


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"base_url": "https://x.es", "cookies": {}, "authenticated_at": 1},
        {"base_url": "https://x.es", "cookies": [], "authenticated_at": "2026-01-01"},
        {"base_url": "https://x.es", "cookies": {"a": 1}, "authenticated_at": "2026-01-01"},
    ],
)
def test_session_state_invalid(data: dict[str, Any]) -> None:
    with pytest.raises(TypeError):
        SessionState.from_dict(data)


def test_sites() -> None:
    assert len({site.id for site in SITES}) == len(SITES)
    assert all(site.url.startswith("https://") for site in SITES)
    assert get_site("emivasa").url == "https://www.emivasa.es"
    with pytest.raises(KeyError):
        get_site("nope")


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.emivasa.es/VirtualOffice/Login?x=1", "https://www.emivasa.es"),
        ("http://127.0.0.1:8080/", "http://127.0.0.1:8080"),
        ("http://localhost", "http://localhost"),
    ],
)
def test_normalize_base_url(url: str, expected: str) -> None:
    assert str(normalize_base_url(url)) == expected


@pytest.mark.parametrize("url", ["www.emivasa.es", "http://www.emivasa.es", "ftp://x.es"])
def test_normalize_base_url_invalid(url: str) -> None:
    with pytest.raises(ValueError, match="URL"):
        normalize_base_url(url)


def test_version() -> None:
    assert aguasgo.__version__
