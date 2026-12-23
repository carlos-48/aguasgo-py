"""Water utilities that share the Global Omnium virtual office platform.

Accounts are per site: credentials valid on one site are rejected on another.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from yarl import URL

_LOOPBACK_HOSTS: Final = frozenset({"localhost", "127.0.0.1", "::1"})


@dataclass(frozen=True, slots=True, kw_only=True)
class Site:
    """A water utility website exposing the virtual office."""

    id: str
    name: str
    url: str


SITES: Final[tuple[Site, ...]] = (
    Site(id="aguas_altea", name="Aigües d'Altea", url="https://www.aguasdealtea.es"),
    Site(id="aguas_chiva", name="Aguas de Chiva", url="https://www.aguasdechiva.es"),
    Site(id="aguas_teruel", name="Aguas de Teruel", url="https://www.aguasdeteruel.es"),
    Site(id="aguas_valencia", name="Aguas de Valencia", url="https://www.aguasdevalencia.es"),
    Site(id="aigues_altafulla", name="Aigües d'Altafulla", url="https://www.aiguesaltafulla.cat"),
    Site(id="aigues_catalunya", name="Aigües de Catalunya", url="https://www.xn--aiges-mva.cat"),
    Site(id="aigues_malgrat", name="Aigües Malgrat", url="https://www.aiguesmalgrat.cat"),
    Site(id="aigues_morella", name="Aigües de Morella", url="https://www.aiguesdemorella.es"),
    Site(id="aigues_ondara", name="Aigües d'Ondara", url="https://aiguesondara.globalomnium.com"),
    Site(id="aigues_sagunt", name="Aigües de Sagunt", url="https://www.aiguesdesagunt.es"),
    Site(id="aigues_tortosa", name="Aigües de Tortosa", url="https://www.aiguesdetortosa.cat"),
    Site(
        id="campillo_altobuey",
        name="Campillo de Altobuey",
        url="https://campillodealtobuey.globalomnium.com",
    ),
    Site(id="egevasa", name="Egevasa", url="https://www.egevasa.es"),
    Site(id="emivasa", name="Emivasa (València)", url="https://www.emivasa.es"),
    Site(id="global_omnium", name="Global Omnium", url="https://www.globalomnium.com"),
    Site(
        id="global_omnium_inversiones",
        name="Global Omnium Inversiones",
        url="https://www.globalomniuminversiones.com",
    ),
    Site(id="sastesa", name="Sastesa", url="https://www.sastesa.es"),
)
"""Known sites, verified to expose the OTP-protected virtual office."""

_SITES_BY_ID: Final = {site.id: site for site in SITES}


def get_site(site_id: str) -> Site:
    """Return the known site with the given identifier.

    Raises:
        KeyError: if the identifier is unknown.

    """
    return _SITES_BY_ID[site_id]


def normalize_base_url(url: str) -> URL:
    """Validate a site base URL and return it without path, query or fragment.

    Only HTTPS is accepted, except plain HTTP towards loopback hosts (tests).

    Raises:
        ValueError: if the URL is not an acceptable base URL.

    """
    parsed = URL(url)
    if not parsed.is_absolute() or not parsed.host:
        raise ValueError(f"Not an absolute URL: {url!r}")
    if parsed.scheme == "http" and parsed.host in _LOOPBACK_HOSTS:
        return parsed.origin()
    if parsed.scheme != "https":
        raise ValueError(f"Only https URLs are allowed: {url!r}")
    return parsed.origin()
