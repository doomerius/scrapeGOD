"""Render analysis results into a ranked, human-readable report.

Outputs:
* ``report.json`` — the full machine-readable analysis,
* ``report.md``   — a ranked summary, best drawings first,
* ``best/``       — PNG thumbnails of the top-scoring pages, plus copies of the
  top PDFs, so "the highest quality material" is one folder away.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Optional

try:
    import fitz
except Exception:  # pragma: no cover
    fitz = None

from .analyzer import PdfAnalysis


def _render_thumbnail(pdf_path: str, page_index: int, dest: Path, dpi: int = 150) -> Optional[str]:
    if fitz is None:
        return None
    try:
        doc = fitz.open(pdf_path)
        page = doc[page_index]
        pix = page.get_pixmap(dpi=dpi)
        pix.save(str(dest))
        doc.close()
        return str(dest)
    except Exception:
        return None


def write_report(
    results: list[PdfAnalysis],
    out_dir: str,
    address_info: Optional[dict] = None,
    top_n: int = 10,
    make_thumbnails: bool = True,
) -> dict:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    best_dir = out / "best"
    best_dir.mkdir(exist_ok=True)

    # JSON dump.
    payload = {
        "address": address_info or {},
        "pdf_count": len(results),
        "results": [r.to_dict() for r in results],
    }
    (out / "report.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False))

    # Markdown summary.
    lines = ["# FilArkiv floorplan report", ""]
    if address_info:
        lines.append(f"**Address:** {address_info.get('display', '')}  ")
        lines.append(f"**Municipality:** {address_info.get('kommune_navn', '')} "
                     f"({address_info.get('kommunekode', '')})  ")
        if address_info.get("bfe"):
            lines.append(f"**BFE (property):** {address_info['bfe']}  ")
        lines.append("")
    lines.append(f"Analyzed **{len(results)}** PDF file(s). Ranked by best-page quality score (0-100).")
    lines.append("")
    lines.append("## Top drawings")
    lines.append("")

    ranked = [r for r in results if r.best_page]
    top = ranked[:top_n]
    for rank, r in enumerate(top, 1):
        bp = r.best_page
        thumb_note = ""
        if make_thumbnails:
            thumb = _render_thumbnail(
                r.path, bp.page_index, best_dir / f"{rank:02d}_{Path(r.path).stem}_p{bp.page_index+1}.png"
            )
            if thumb:
                thumb_note = f"  \n  ![thumb]({Path(thumb).relative_to(out)})"
        # Copy the top PDF for convenience.
        try:
            shutil.copy2(r.path, best_dir / f"{rank:02d}_{Path(r.path).name}")
        except Exception:
            pass

        lines.append(
            f"### {rank}. {r.filename} — score {bp.score:.1f}\n"
            f"- Best page: **{bp.page_index + 1}** of {r.page_count}\n"
            f"- Type: **{bp.drawing_type}** (confidence {bp.type_confidence})\n"
            f"- Scale: {', '.join(bp.scales) if bp.scales else ('detected' if bp.has_scale else '—')}\n"
            f"- Dimensions: {bp.dimension_count}, areas: {bp.area_mentions}\n"
            f"- Fidelity: {'vector/CAD' if bp.is_vector else f'{bp.max_image_dpi:.0f} DPI scan'}"
            f"{' (OCR)' if bp.used_ocr else ''}\n"
            f"- Why: {', '.join(bp.reasons)}"
            f"{thumb_note}\n"
        )

    # Per-file table.
    lines.append("## All files")
    lines.append("")
    lines.append("| Score | Type | Scale | File | Best page |")
    lines.append("|------:|------|-------|------|----------:|")
    for r in ranked:
        bp = r.best_page
        lines.append(
            f"| {bp.score:.1f} | {bp.drawing_type} | "
            f"{','.join(bp.scales) if bp.scales else ('✓' if bp.has_scale else '')} | "
            f"{r.filename} | {bp.page_index + 1} |"
        )
    failed = [r for r in results if not r.best_page]
    if failed:
        lines.append("")
        lines.append("### Unreadable / empty")
        for r in failed:
            lines.append(f"- {r.filename}: {r.error or 'no analyzable pages'}")

    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")

    return {
        "report_json": str(out / "report.json"),
        "report_md": str(out / "report.md"),
        "best_dir": str(best_dir),
        "top": [
            {"filename": r.filename, "score": r.best_page.score, "type": r.best_page.drawing_type}
            for r in top
        ],
    }
