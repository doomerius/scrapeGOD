"""Danish address resolution via DAWA / Datafordeler (Dataforsyningen).

Given a free-text Danish address, we resolve it to:

* a canonical address string,
* the ``kommunekode`` (municipality code), which is *also* the FilArkiv portal
  path (e.g. Copenhagen = 101 -> https://public.filarkiv.dk/101),
* the access-address id and coordinates,
* (best effort) the BFE property number.

DAWA ("Danmarks Adressers Web API") is a free, public, unauthenticated API
hosted at https://api.dataforsyningen.dk. No key is required for address lookup.
"""

from __future__ import annotations

import dataclasses
import json
import urllib.parse
import urllib.request
from typing import Optional

DAWA_BASE = "https://api.dataforsyningen.dk"

# A small, human-friendly subset for messages. The portal path always equals the
# kommunekode, so this table is only used for nicer logging; resolution does not
# depend on it being complete.
KOMMUNE_NAMES = {
    "101": "København",
    "147": "Frederiksberg",
    "751": "Aarhus",
    "461": "Odense",
    "851": "Aalborg",
    "621": "Kolding",
    "510": "Haderslev",
    "740": "Silkeborg",
    "710": "Favrskov",
    "259": "Køge",
    "746": "Skanderborg",
    "657": "Herning",
    "615": "Horsens",
}


@dataclasses.dataclass
class ResolvedAddress:
    """The result of resolving a free-text address."""

    query: str
    display: str
    kommunekode: str
    kommune_navn: str
    adgangsadresse_id: Optional[str] = None
    x: Optional[float] = None
    y: Optional[float] = None
    bfe: Optional[str] = None
    esr_ejendomsnr: Optional[str] = None
    matrikelnr: Optional[str] = None
    ejerlav_kode: Optional[str] = None

    @property
    def portal_url(self) -> str:
        return f"https://public.filarkiv.dk/{self.kommunekode}"

    def to_dict(self) -> dict:
        d = dataclasses.asdict(self)
        d["portal_url"] = self.portal_url
        return d


def _get_json(url: str, timeout: int = 30):
    req = urllib.request.Request(url, headers={"User-Agent": "filarkiv-scraper/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def resolve_address(query: str, timeout: int = 30) -> ResolvedAddress:
    """Resolve a free-text Danish address to a :class:`ResolvedAddress`.

    Uses DAWA ``datavask`` (address washing) to snap the free text to the single
    best canonical access address, then enriches it with property (BFE) data.

    Raises ``ValueError`` if the address cannot be resolved.
    """

    # 1) Wash the address to the best canonical access address.
    wash_url = (
        f"{DAWA_BASE}/datavask/adgangsadresser?betegnelse="
        + urllib.parse.quote(query)
    )
    wash = _get_json(wash_url, timeout=timeout)
    results = wash.get("resultater") or []
    if not results:
        # Fall back to a plain autocomplete-style query.
        return _resolve_via_query(query, timeout=timeout)

    best = results[0]["adresse"]
    adgangs_id = best.get("id")

    # 2) Fetch the full access address for kommunekode + coordinates + matrikel.
    full = _get_json(
        f"{DAWA_BASE}/adgangsadresser/{adgangs_id}", timeout=timeout
    )
    return _from_full_adgangsadresse(query, full, timeout=timeout)


def _resolve_via_query(query: str, timeout: int = 30) -> ResolvedAddress:
    url = (
        f"{DAWA_BASE}/adgangsadresser?per_side=1&q="
        + urllib.parse.quote(query)
    )
    hits = _get_json(url, timeout=timeout)
    if not hits:
        raise ValueError(f"Could not resolve address: {query!r}")
    return _from_full_adgangsadresse(query, hits[0], timeout=timeout)


def _from_full_adgangsadresse(query: str, full: dict, timeout: int = 30) -> ResolvedAddress:
    kommune = full.get("kommune") or {}
    kommunekode = str(kommune.get("kode") or "").zfill(3)
    if not kommunekode or kommunekode == "000":
        raise ValueError(
            f"Resolved address has no municipality code: {query!r}"
        )
    kommune_navn = kommune.get("navn") or KOMMUNE_NAMES.get(kommunekode, "")

    adgangspunkt = (full.get("adgangspunkt") or {}).get("koordinater") or [None, None]
    jordstykke = full.get("jordstykke") or {}

    resolved = ResolvedAddress(
        query=query,
        display=full.get("adressebetegnelse")
        or full.get("betegnelse")
        or _compose_betegnelse(full),
        kommunekode=kommunekode,
        kommune_navn=kommune_navn,
        adgangsadresse_id=full.get("id"),
        x=adgangspunkt[0] if len(adgangspunkt) > 0 else None,
        y=adgangspunkt[1] if len(adgangspunkt) > 1 else None,
        esr_ejendomsnr=full.get("esrejendomsnr"),
        matrikelnr=jordstykke.get("matrikelnr"),
        ejerlav_kode=str(jordstykke.get("ejerlavkode")) if jordstykke.get("ejerlavkode") else None,
    )

    # 3) Best-effort BFE lookup (property number) via the BBR/jordstykke join.
    try:
        resolved.bfe = _lookup_bfe(resolved, timeout=timeout)
    except Exception:
        resolved.bfe = None
    return resolved


def _compose_betegnelse(full: dict) -> str:
    vejnavn = full.get("vejstykke", {}).get("navn") if isinstance(full.get("vejstykke"), dict) else full.get("vejnavn")
    husnr = full.get("husnr", "")
    post = full.get("postnummer", {})
    postnr = post.get("nr") if isinstance(post, dict) else full.get("postnr")
    postnavn = post.get("navn") if isinstance(post, dict) else full.get("postnrnavn")
    return f"{vejnavn or ''} {husnr}, {postnr or ''} {postnavn or ''}".strip()


def _lookup_bfe(addr: ResolvedAddress, timeout: int = 30) -> Optional[str]:
    """Look up the BFE (property) number from the matrikel via DAWA jordstykker."""
    if not (addr.matrikelnr and addr.ejerlav_kode):
        return None
    url = (
        f"{DAWA_BASE}/jordstykker?ejerlavkode={addr.ejerlav_kode}"
        f"&matrikelnr={urllib.parse.quote(addr.matrikelnr)}"
    )
    hits = _get_json(url, timeout=timeout)
    if hits and isinstance(hits, list):
        return str(hits[0].get("bfenummer")) if hits[0].get("bfenummer") else None
    return None
