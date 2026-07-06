"""Unit tests for the analysis heuristics.

These test the pure-Python scoring/classification logic without needing a real
PDF, Playwright, or network access. Run with: ``python -m pytest -q``.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from filarkiv_scraper import analyzer as A


def test_classify_floorplan():
    t, conf, _ = A._classify("Plantegning stueplan 1:100 opholdsrum køkken")
    assert t == "plan"
    assert conf > 0


def test_classify_section():
    t, _, _ = A._classify("Snit A-A tværsnit gennem bygning")
    assert t == "section"


def test_classify_facade():
    t, _, _ = A._classify("Facade mod nord opstalt")
    assert t == "facade"


def test_classify_other_when_empty():
    t, conf, _ = A._classify("random photo of a garden")
    assert t == "other"
    assert conf == 0.0


def test_scale_regex():
    assert set(A.SCALE_RE.findall("Målestok 1:100 og detalje 1 : 20")) == {"100", "20"}


def test_area_regex():
    assert len(A.AREA_RE.findall("Areal 124 m² samt 30,5 kvm")) == 2


def test_score_prefers_measured_vector_plan():
    plan = A._score_page(dict(
        drawing_type="plan", has_scale=True, scales=["1:50"], dimension_count=30,
        area_mentions=2, is_vector=True, vector_paths=500, max_image_dpi=0,
        width_pt=1684, height_pt=2384,
    ))[0]
    photo = A._score_page(dict(
        drawing_type="other", has_scale=False, scales=[], dimension_count=0,
        area_mentions=0, is_vector=False, vector_paths=0, max_image_dpi=72,
        width_pt=595, height_pt=842,
    ))[0]
    assert plan > 80
    assert photo < 20
    assert plan > photo


def test_score_highres_scan_beats_lowres_scan():
    hi = A._score_page(dict(
        drawing_type="plan", has_scale=True, scales=["1:100"], dimension_count=10,
        area_mentions=1, is_vector=False, vector_paths=0, max_image_dpi=300,
        width_pt=1684, height_pt=1190,
    ))[0]
    lo = A._score_page(dict(
        drawing_type="plan", has_scale=True, scales=["1:100"], dimension_count=10,
        area_mentions=1, is_vector=False, vector_paths=0, max_image_dpi=90,
        width_pt=1684, height_pt=1190,
    ))[0]
    assert hi > lo
