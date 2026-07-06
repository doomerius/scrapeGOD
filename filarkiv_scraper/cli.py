"""Command-line interface for the FilArkiv floorplan scraper.

Subcommands
-----------
* ``resolve``  — resolve a Danish address to its FilArkiv municipality portal.
* ``scrape``   — open the portal, wait for your MitID login, harvest all PDFs.
* ``analyze``  — score already-downloaded PDFs and write a ranked report.
* ``run``      — resolve + scrape + analyze in one go (the usual entry point).

Everything that touches MitID keeps a human in the loop by design.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import __version__
from .address import resolve_address


def _log(msg: str):
    print(msg, flush=True)


def cmd_resolve(args) -> int:
    r = resolve_address(args.address)
    _log(json.dumps(r.to_dict(), indent=2, ensure_ascii=False))
    return 0


def cmd_scrape(args) -> int:
    from .browser import FilArkivSession

    out = Path(args.out)
    pdf_dir = out / "pdfs"

    if args.portal_url:
        portal_url = args.portal_url
        base = portal_url
        addr_info = {"portal_url": portal_url}
    else:
        r = resolve_address(args.address)
        portal_url = r.portal_url
        base = portal_url
        addr_info = r.to_dict()
        _log(f"Resolved: {r.display}  ->  {portal_url} "
             f"({r.kommune_navn} {r.kommunekode})")

    out.mkdir(parents=True, exist_ok=True)
    (out / "address.json").write_text(json.dumps(addr_info, indent=2, ensure_ascii=False))

    with FilArkivSession(
        download_dir=pdf_dir,
        user_data_dir=(out / "browser_profile") if args.persist_profile else None,
        headless=args.headless,
        request_delay=args.delay,
        log=_log,
    ) as sess:
        sess.open_portal(portal_url)
        if args.address and not args.no_autosearch:
            sess.wait_for_login()
            sess.try_search(args.address)
        else:
            sess.wait_for_login()

        # Give the SPA a moment and let the operator open cases if needed.
        _log("Harvesting network traffic for file listings...")
        listing = sess.enumerate_listing_files(base)
        _log(f"Found {len(listing)} file reference(s) in JSON listings; "
             f"{len(sess.captured_files)} total candidate(s).")
        sess.download_pending()

        # A second pass: the operator may have opened more cases after we asked.
        if not args.no_confirm:
            try:
                input("Open any additional cases/documents you want, then press ENTER "
                      "to harvest again (or just press ENTER to finish)... ")
            except EOFError:
                pass
            sess.enumerate_listing_files(base)
            sess.download_pending()

        sess.save_manifest(out / "manifest.json")
        saved = [c for c in sess.captured_files.values() if c.saved_path]
        _log(f"Saved {len(saved)} PDF(s) to {pdf_dir}")

    if args.analyze:
        return _run_analyze(pdf_dir, out, addr_info, ocr=not args.no_ocr, log=_log)
    return 0


def cmd_analyze(args) -> int:
    from .analyzer import analyze_directory

    out = Path(args.out)
    addr_info = {}
    ap = out / "address.json"
    if ap.exists():
        addr_info = json.loads(ap.read_text())
    return _run_analyze(Path(args.pdf_dir), out, addr_info, ocr=not args.no_ocr, log=_log)


def _run_analyze(pdf_dir: Path, out: Path, addr_info: dict, ocr: bool, log) -> int:
    from .analyzer import analyze_directory
    from .report import write_report

    results = analyze_directory(str(pdf_dir), ocr=ocr, log=log)
    if not results:
        log(f"No PDFs found in {pdf_dir}")
        return 1
    summary = write_report(results, str(out), address_info=addr_info)
    log("\n=== TOP FLOORPLANS ===")
    for i, t in enumerate(summary["top"], 1):
        log(f"  {i:2d}. [{t['score']:5.1f}] {t['type']:11s} {t['filename']}")
    log(f"\nReport:      {summary['report_md']}")
    log(f"Best drawings: {summary['best_dir']}")
    return 0


def cmd_run(args) -> int:
    # run == scrape (with resolution) + analyze
    args.analyze = True
    return cmd_scrape(args)


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="filarkiv",
        description="Semi-automatic, consent-based FilArkiv scraper + floorplan finder.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", required=True)

    # resolve
    pr = sub.add_parser("resolve", help="Resolve a Danish address to its FilArkiv portal.")
    pr.add_argument("address")
    pr.set_defaults(func=cmd_resolve)

    def add_common_scrape(sp):
        sp.add_argument("--out", default="output", help="Output directory.")
        sp.add_argument("--portal-url", help="Skip address resolution; use this portal URL directly.")
        sp.add_argument("--headless", action="store_true",
                        help="Run headless (NOT recommended: MitID needs a visible window).")
        sp.add_argument("--persist-profile", action="store_true",
                        help="Persist the browser profile between runs (stay logged in).")
        sp.add_argument("--delay", type=float, default=0.5, help="Delay between downloads (s).")
        sp.add_argument("--no-autosearch", action="store_true",
                        help="Do not auto-type the address; search manually.")
        sp.add_argument("--no-confirm", action="store_true",
                        help="Do not pause for a second harvest pass.")
        sp.add_argument("--no-ocr", action="store_true", help="Disable OCR of scanned pages.")

    # scrape
    ps = sub.add_parser("scrape", help="Open portal, log in with MitID, harvest PDFs.")
    ps.add_argument("address", nargs="?", help="Danish address (omit if using --portal-url).")
    add_common_scrape(ps)
    ps.add_argument("--analyze", action="store_true", help="Analyze after scraping.")
    ps.set_defaults(func=cmd_scrape)

    # analyze
    pa = sub.add_parser("analyze", help="Analyze already-downloaded PDFs.")
    pa.add_argument("--pdf-dir", required=True, help="Directory containing PDFs.")
    pa.add_argument("--out", default="output", help="Output directory for the report.")
    pa.add_argument("--no-ocr", action="store_true")
    pa.set_defaults(func=cmd_analyze)

    # run (all-in-one)
    prun = sub.add_parser("run", help="Resolve + scrape + analyze (recommended).")
    prun.add_argument("address", nargs="?", help="Danish address.")
    add_common_scrape(prun)
    prun.set_defaults(func=cmd_run)

    return p


def main(argv=None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except KeyboardInterrupt:
        _log("\nInterrupted.")
        return 130
    except Exception as e:
        _log(f"Error: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
