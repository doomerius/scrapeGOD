"""Offline tests for DAWA response parsing (no network required)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from filarkiv_scraper import address as A


# A trimmed but realistic DAWA /adgangsadresser/{id} (nested struktur) payload.
FULL = {
    "id": "0a3f507a-abc0-32b8-e044-0003ba298018",
    "adressebetegnelse": "Rådhuspladsen 1, 1550 København V",
    "esrejendomsnr": "0000123456",
    "kommune": {"kode": "0101", "navn": "København"},
    "adgangspunkt": {"koordinater": [12.5683, 55.6761]},
    "jordstykke": {"matrikelnr": "1a", "ejerlavkode": 2000123},
}


def test_from_full_sets_portal_and_kommune(monkeypatch):
    # Avoid the BFE network call.
    monkeypatch.setattr(A, "_lookup_bfe", lambda addr, timeout=30: "998877")
    r = A._from_full_adgangsadresse("Rådhuspladsen 1", FULL)
    assert r.kommunekode == "0101"
    assert r.portal_url == "https://public.filarkiv.dk/0101"
    assert r.kommune_navn == "København"
    assert r.x == 12.5683 and r.y == 55.6761
    assert r.matrikelnr == "1a"
    assert r.bfe == "998877"


def test_missing_kommune_raises(monkeypatch):
    monkeypatch.setattr(A, "_lookup_bfe", lambda addr, timeout=30: None)
    bad = dict(FULL)
    bad["kommune"] = {}
    try:
        A._from_full_adgangsadresse("x", bad)
        assert False, "should have raised"
    except ValueError:
        pass


def test_portal_url_equals_kommunekode():
    r = A.ResolvedAddress(
        query="q", display="d", kommunekode="751", kommune_navn="Aarhus"
    )
    assert r.portal_url == "https://public.filarkiv.dk/751"
