"""Tests for the JSON->PDF-reference harvesting logic (no browser needed)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from filarkiv_scraper import browser as B


def test_walk_finds_direct_pdf_url():
    data = {
        "cases": [
            {"id": 1, "documents": [
                {"filename": "plan.pdf", "downloadUrl": "/api/files/42/download.pdf"},
                {"filename": "notes.txt", "url": "/api/files/43"},
            ]}
        ]
    }
    out = {}
    B._walk_json_for_files(data, "https://public.filarkiv.dk/101/api/cases", "https://public.filarkiv.dk/101", out)
    urls = list(out.keys())
    assert any(u.endswith("/api/files/42/download.pdf") for u in urls)
    # the .txt entry must not be captured
    assert not any("43" in u for u in urls)


def test_walk_captures_named_pdf_without_url():
    data = {"doc": {"id": "abc", "name": "facade.pdf"}}
    out = {}
    B._walk_json_for_files(data, "u", "b", out)
    assert any(cf.filename == "facade.pdf" for cf in out.values())


def test_abs_url_joins_relative():
    assert B._abs_url("/x/y.pdf", "https://h/101", "https://h/101/api/z") == "https://h/x/y.pdf"
    assert B._abs_url("https://h2/a.pdf", "https://h/101", "u") == "https://h2/a.pdf"


def test_safe_filename_keeps_danish():
    assert B._safe_filename("Plan Å Ø Æ.pdf") == "Plan Å Ø Æ.pdf"
