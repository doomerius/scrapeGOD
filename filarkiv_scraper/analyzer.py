"""Analyze PDF drawings to find and score the best floorplans/sections.

For every page of every PDF we compute:

* **Drawing type** (plan / section / facade / situation / other) from Danish
  drafting vocabulary in the page text and title block.
* **Scale** (e.g. ``1:50``, ``1:100``) — a strong signal of a real, measured
  drawing rather than a sketch or a photo.
* **Dimension density** — how many measurement tokens (mm/cm/m, m², bare
  millimetre numbers) appear. Measured floorplans are dimension-rich.
* **Fidelity** — vector (CAD) vs raster (scan), and for scans the effective
  resolution/DPI. Vector drawings and high-DPI scans are "high quality"; a
  fuzzy 90-DPI scan is not.

These feed a single 0-100 quality score per page, and each PDF inherits the
score of its best page. See :func:`analyze_pdf`.

OCR (via pytesseract) is used automatically when a page has no text layer,
which is common for older scanned drawings. It degrades gracefully if Tesseract
is not installed.
"""

from __future__ import annotations

import dataclasses
import math
import re
from pathlib import Path
from typing import Optional

try:
    import fitz  # PyMuPDF
except Exception:  # pragma: no cover
    fitz = None


# --- Danish (and some English) drafting vocabulary ------------------------
PLAN_TERMS = [
    "plantegning", "plan tegning", "grundplan", "etageplan", "stueplan",
    "kælderplan", "kaelderplan", "tagplan", "loftsplan", "planløsning",
    "planloesning", "stueetage", "1. sal", "2. sal", "1.sal", "beboelsesplan",
    "floor plan", "grundrids", "nedrids",
]
SECTION_TERMS = [
    "snit", "tværsnit", "tvaersnit", "længdesnit", "laengdesnit",
    "snittegning", "section", "a-a", "b-b", "snit a", "snit b",
]
FACADE_TERMS = ["facade", "facadetegning", "opstalt", "elevation", "facader"]
SITUATION_TERMS = [
    "situationsplan", "beliggenhedsplan", "oversigtsplan", "matrikelkort",
    "site plan", "situation", "kloakplan", "afløbsplan", "afloebsplan",
]
CONSTRUCTION_TERMS = [
    "konstruktion", "detalje", "fundament", "statik", "armering", "spær",
    "detail", "principsnit",
]

# Scale like "1:100", "1 : 50", "mål 1:200", tolerating spacing/unicode colon.
SCALE_RE = re.compile(r"\b1\s*[:：]\s*(\d{1,4})\b")
MAALESTOK_RE = re.compile(r"m(å|aa)lestok|\bmål\.?\b|\bmaal\b|\bscale\b", re.IGNORECASE)

# Dimension tokens: numbers with mm/cm/m units, areas, and bare millimetre-style
# integers (3-5 digits) typical of building dimensions.
DIM_UNIT_RE = re.compile(r"\b\d{1,3}(?:[.,]\d{1,3})?\s?(mm|cm|m²|m2|kvm|m)\b", re.IGNORECASE)
BARE_MM_RE = re.compile(r"(?<!\d)([1-9]\d{2,4})(?!\d)")
AREA_RE = re.compile(r"\b\d{1,4}(?:[.,]\d{1,2})?\s?(m²|m2|kvm|kvadratmeter)\b", re.IGNORECASE)


@dataclasses.dataclass
class PageAnalysis:
    page_index: int
    drawing_type: str
    type_confidence: float
    scales: list[str]
    has_scale: bool
    dimension_count: int
    area_mentions: int
    is_vector: bool
    vector_paths: int
    max_image_dpi: float
    width_pt: float
    height_pt: float
    used_ocr: bool
    text_chars: int
    score: float
    reasons: list[str] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class PdfAnalysis:
    path: str
    filename: str
    page_count: int
    best_page: Optional[PageAnalysis]
    best_score: float
    pages: list[PageAnalysis]
    error: Optional[str] = None

    def to_dict(self) -> dict:
        d = dataclasses.asdict(self)
        return d


# --- type classification --------------------------------------------------
def _classify(text: str) -> tuple[str, float, dict]:
    t = text.lower()

    def count(terms):
        return sum(t.count(term) for term in terms)

    scores = {
        "plan": count(PLAN_TERMS) * 1.0,
        "section": count(SECTION_TERMS) * 1.0,
        "facade": count(FACADE_TERMS) * 0.9,
        "situation": count(SITUATION_TERMS) * 0.8,
        "construction": count(CONSTRUCTION_TERMS) * 0.6,
    }
    best_type = max(scores, key=scores.get)
    best_val = scores[best_type]
    if best_val <= 0:
        return "other", 0.0, scores
    total = sum(scores.values()) or 1
    confidence = best_val / total
    return best_type, confidence, scores


# --- fidelity / resolution ------------------------------------------------
def _image_dpi(page) -> float:
    """Effective DPI of the largest raster image placed on the page."""
    best = 0.0
    try:
        images = page.get_images(full=True)
    except Exception:
        return 0.0
    page_w_in = page.rect.width / 72.0
    page_h_in = page.rect.height / 72.0
    for img in images:
        xref = img[0]
        try:
            info = page.parent.extract_image(xref)
        except Exception:
            continue
        w = info.get("width", 0)
        h = info.get("height", 0)
        if not (w and h and page_w_in and page_h_in):
            continue
        # Approximate: assume the image roughly fills the page. This slightly
        # over/under-estimates when an image occupies part of the page, but is a
        # good relative-quality proxy across scans.
        dpi = max(w / page_w_in, h / page_h_in) if page_w_in and page_h_in else 0
        # Use the geometric mean of the two axes for a more stable estimate.
        gm = math.sqrt((w / page_w_in) * (h / page_h_in)) if page_w_in and page_h_in else dpi
        best = max(best, gm)
    return best


# --- scoring --------------------------------------------------------------
TYPE_BASE = {
    "plan": 45.0,       # floorplans are the primary target
    "section": 38.0,    # section / level views: explicitly requested
    "facade": 26.0,
    "situation": 22.0,
    "construction": 24.0,
    "other": 6.0,
}


def _score_page(pa_fields: dict) -> tuple[float, list[str]]:
    reasons: list[str] = []
    score = TYPE_BASE.get(pa_fields["drawing_type"], 6.0)
    reasons.append(f"type={pa_fields['drawing_type']} (+{TYPE_BASE.get(pa_fields['drawing_type'], 6.0):.0f})")

    # Scale presence — the single best indicator of a measured drawing.
    if pa_fields["has_scale"]:
        score += 20
        reasons.append(f"scale {','.join(pa_fields['scales'][:3])} (+20)")
        # A finer scale (smaller denominator) means more detail per drawing.
        try:
            best_den = min(int(s.split(":")[1]) for s in pa_fields["scales"])
            if best_den <= 100:
                score += 6
                reasons.append("detailed scale <=1:100 (+6)")
        except Exception:
            pass

    # Dimension richness (capped).
    dim = pa_fields["dimension_count"]
    dim_pts = min(15, dim * 0.4)
    if dim_pts:
        score += dim_pts
        reasons.append(f"{dim} dimensions (+{dim_pts:.0f})")
    if pa_fields["area_mentions"]:
        score += 4
        reasons.append(f"{pa_fields['area_mentions']} area annotations (+4)")

    # Fidelity.
    if pa_fields["is_vector"]:
        score += 12
        reasons.append(f"vector/CAD, {pa_fields['vector_paths']} paths (+12)")
    else:
        dpi = pa_fields["max_image_dpi"]
        if dpi >= 300:
            score += 12
            reasons.append(f"scan {dpi:.0f} DPI (+12)")
        elif dpi >= 200:
            score += 8
            reasons.append(f"scan {dpi:.0f} DPI (+8)")
        elif dpi >= 120:
            score += 4
            reasons.append(f"scan {dpi:.0f} DPI (+4)")
        elif dpi > 0:
            reasons.append(f"low-res scan {dpi:.0f} DPI (+0)")

    # Large-format sheets (A2/A1/A0) tend to be the real construction drawings.
    long_pt = max(pa_fields["width_pt"], pa_fields["height_pt"])
    if long_pt >= 1684:  # ~A2 long edge in points and above
        score += 5
        reasons.append("large-format sheet (+5)")

    return min(100.0, round(score, 1)), reasons


# --- page & document analysis ---------------------------------------------
def _extract_text(page, ocr: bool) -> tuple[str, bool]:
    text = ""
    try:
        text = page.get_text("text") or ""
    except Exception:
        text = ""
    used_ocr = False
    if len(text.strip()) < 12 and ocr:
        ocr_text = _ocr_page(page)
        if ocr_text:
            text = ocr_text
            used_ocr = True
    return text, used_ocr


def _ocr_page(page) -> str:
    try:
        import pytesseract
        from PIL import Image
        import io
    except Exception:
        return ""
    try:
        pix = page.get_pixmap(dpi=200)
        img = Image.open(io.BytesIO(pix.tobytes("png")))
        return pytesseract.image_to_string(img, lang="dan+eng")
    except Exception:
        return ""


def analyze_page(page, page_index: int, ocr: bool = True) -> PageAnalysis:
    text, used_ocr = _extract_text(page, ocr=ocr)
    drawing_type, confidence, _ = _classify(text)

    scales = sorted({f"1:{m}" for m in SCALE_RE.findall(text)}, key=lambda s: int(s.split(":")[1]))
    has_scale = bool(scales) or bool(MAALESTOK_RE.search(text))

    dim_count = len(DIM_UNIT_RE.findall(text)) + len(BARE_MM_RE.findall(text))
    area_mentions = len(AREA_RE.findall(text))

    try:
        drawings = page.get_drawings()
        vector_paths = len(drawings)
    except Exception:
        vector_paths = 0
    is_vector = vector_paths >= 40  # CAD drawings have many line/path objects
    max_dpi = 0.0 if is_vector else _image_dpi(page)

    fields = dict(
        drawing_type=drawing_type,
        has_scale=has_scale,
        scales=scales,
        dimension_count=dim_count,
        area_mentions=area_mentions,
        is_vector=is_vector,
        vector_paths=vector_paths,
        max_image_dpi=max_dpi,
        width_pt=page.rect.width,
        height_pt=page.rect.height,
    )
    score, reasons = _score_page(fields)

    return PageAnalysis(
        page_index=page_index,
        drawing_type=drawing_type,
        type_confidence=round(confidence, 2),
        scales=scales,
        has_scale=has_scale,
        dimension_count=dim_count,
        area_mentions=area_mentions,
        is_vector=is_vector,
        vector_paths=vector_paths,
        max_image_dpi=round(max_dpi, 1),
        width_pt=round(page.rect.width, 1),
        height_pt=round(page.rect.height, 1),
        used_ocr=used_ocr,
        text_chars=len(text.strip()),
        score=score,
        reasons=reasons,
    )


def analyze_pdf(path: str, ocr: bool = True, max_pages: int = 60) -> PdfAnalysis:
    if fitz is None:
        raise RuntimeError("PyMuPDF (fitz) is not installed. See requirements.txt")
    p = Path(path)
    try:
        doc = fitz.open(path)
    except Exception as e:
        return PdfAnalysis(str(path), p.name, 0, None, 0.0, [], error=str(e))

    pages: list[PageAnalysis] = []
    try:
        n = min(len(doc), max_pages)
        for i in range(n):
            try:
                pages.append(analyze_page(doc[i], i, ocr=ocr))
            except Exception as e:  # keep going on a bad page
                pages.append(
                    PageAnalysis(i, "other", 0.0, [], False, 0, 0, False, 0, 0.0, 0, 0,
                                 False, 0, 0.0, [f"error: {e}"])
                )
        best = max(pages, key=lambda pp: pp.score) if pages else None
    finally:
        doc.close()

    return PdfAnalysis(
        path=str(path),
        filename=p.name,
        page_count=len(pages),
        best_page=best,
        best_score=best.score if best else 0.0,
        pages=pages,
    )


def analyze_directory(pdf_dir: str, ocr: bool = True, log=print) -> list[PdfAnalysis]:
    results = []
    pdfs = sorted(Path(pdf_dir).glob("*.pdf"))
    for i, pdf in enumerate(pdfs, 1):
        log(f"[{i}/{len(pdfs)}] analyzing {pdf.name} ...")
        results.append(analyze_pdf(str(pdf), ocr=ocr))
    results.sort(key=lambda r: r.best_score, reverse=True)
    return results
