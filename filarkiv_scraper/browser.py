"""Consent-based browser session for FilArkiv using Playwright.

The whole point of this module is that **you** log in with MitID. The script
opens a real, visible Chromium window, navigates to the correct municipal
FilArkiv portal, and then waits for you to authenticate. It never sees or stores
your MitID credentials.

Because FilArkiv is a single-page app whose backend API is not publicly
documented (and is only reachable after login), we do not hard-code any API
endpoints. Instead we *observe the network*: while you (or the light automation
below) browse to the address and open its cases, we capture

* every JSON response (to enumerate case/file listings), and
* every ``application/pdf`` response (saved directly to disk).

This makes the tool robust to backend changes and to per-municipality
differences, at the cost of needing a human to drive the search once.
"""

from __future__ import annotations

import dataclasses
import json
import re
import time
from pathlib import Path
from typing import Callable, Optional

try:
    from playwright.sync_api import sync_playwright, Response, TimeoutError as PWTimeout
except Exception:  # pragma: no cover - import guard for environments w/o playwright
    sync_playwright = None
    Response = object
    PWTimeout = Exception


PDF_URL_RE = re.compile(r"\.pdf(\?|$)", re.IGNORECASE)
# Keys in JSON blobs that commonly hold a downloadable file reference / url.
URL_KEYS = ("url", "href", "downloadurl", "downloadlink", "link", "path", "uri", "src")
NAME_KEYS = ("filename", "name", "title", "originalname", "displayname", "beskrivelse")
ID_KEYS = ("id", "fileid", "documentid", "dokumentid", "guid", "uuid")


@dataclasses.dataclass
class CapturedFile:
    """A PDF discovered during the session (either from JSON or a live response)."""

    url: str
    filename: str
    source: str  # "response" (bytes captured live) or "listing" (found in JSON)
    context: dict = dataclasses.field(default_factory=dict)
    saved_path: Optional[str] = None
    sha256: Optional[str] = None


class FilArkivSession:
    """Drives a headed browser, harvests PDFs and their metadata."""

    def __init__(
        self,
        download_dir: Path,
        user_data_dir: Optional[Path] = None,
        headless: bool = False,
        request_delay: float = 0.5,
        log: Callable[[str], None] = print,
    ):
        if sync_playwright is None:
            raise RuntimeError(
                "Playwright is not installed. Run:\n"
                "    pip install -r requirements.txt\n"
                "    playwright install chromium"
            )
        self.download_dir = Path(download_dir)
        self.download_dir.mkdir(parents=True, exist_ok=True)
        self.user_data_dir = Path(user_data_dir) if user_data_dir else None
        self.headless = headless
        self.request_delay = request_delay
        self.log = log

        self._pw = None
        self._context = None
        self._page = None

        # Harvested state.
        self.json_responses: list[dict] = []
        self.captured_files: dict[str, CapturedFile] = {}  # keyed by url

    # -- lifecycle ---------------------------------------------------------
    def __enter__(self) -> "FilArkivSession":
        self._pw = sync_playwright().start()
        launch_args = dict(headless=self.headless, accept_downloads=True)
        if self.user_data_dir:
            self.user_data_dir.mkdir(parents=True, exist_ok=True)
            self._context = self._pw.chromium.launch_persistent_context(
                str(self.user_data_dir), **launch_args
            )
            self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        else:
            browser = self._pw.chromium.launch(headless=self.headless)
            self._context = browser.new_context(accept_downloads=True)
            self._page = self._context.new_page()

        self._context.on("response", self._on_response)
        return self

    def __exit__(self, *exc):
        try:
            if self._context:
                self._context.close()
        finally:
            if self._pw:
                self._pw.stop()

    # -- navigation & login ------------------------------------------------
    def open_portal(self, portal_url: str):
        self.log(f"Opening FilArkiv portal: {portal_url}")
        self._page.goto(portal_url, wait_until="domcontentloaded")

    def wait_for_login(self, prompt: bool = True):
        """Block until the human finishes MitID login.

        We cannot reliably detect the exact post-login state across municipalities,
        so we simply ask the operator to confirm. This keeps a human in the loop
        (explicit consent) as required.
        """
        if prompt:
            self.log(
                "\n============================================================\n"
                "  Please complete MitID login in the browser window now.\n"
                "  Search for the address and open the property's cases so the\n"
                "  document lists load. When the documents are visible, come\n"
                "  back here and press ENTER to start harvesting.\n"
                "============================================================\n"
            )
            try:
                input("Press ENTER when logged in and the case list is visible... ")
            except EOFError:
                self.log("No interactive stdin; sleeping 60s to allow manual login.")
                time.sleep(60)

    def try_search(self, query: str) -> bool:
        """Best-effort attempt to type the address into the portal search box.

        Returns True if a plausible search box was found and filled. This is a
        convenience only; if it fails, the operator can search manually.
        """
        selectors = [
            "input[type='search']",
            "input[placeholder*='adresse' i]",
            "input[placeholder*='søg' i]",
            "input[name*='search' i]",
            "input[aria-label*='søg' i]",
            "input",
        ]
        for sel in selectors:
            try:
                el = self._page.query_selector(sel)
                if el and el.is_visible():
                    el.click()
                    el.fill(query)
                    self._page.keyboard.press("Enter")
                    self.log(f"Typed address into search box ({sel}).")
                    return True
            except Exception:
                continue
        self.log("Could not auto-fill a search box; please search manually.")
        return False

    # -- network capture ---------------------------------------------------
    def _on_response(self, response: "Response"):
        try:
            ct = (response.headers or {}).get("content-type", "").lower()
            url = response.url
        except Exception:
            return

        # Directly capture PDF bytes as you browse (works even if we never learn
        # the API schema: whatever you can view, we can save).
        if "application/pdf" in ct or PDF_URL_RE.search(url):
            self._capture_pdf_response(response, url)
            return

        # Record JSON listings for later enumeration.
        if "application/json" in ct or url.endswith(".json"):
            try:
                data = response.json()
            except Exception:
                return
            self.json_responses.append({"url": url, "data": data})

    def _capture_pdf_response(self, response: "Response", url: str):
        if url in self.captured_files and self.captured_files[url].saved_path:
            return
        try:
            body = response.body()
        except Exception:
            # Body may not be retrievable (e.g. served as a download); record the
            # URL so we can fetch it later via the authenticated request context.
            self.captured_files.setdefault(
                url, CapturedFile(url=url, filename=_filename_from_url(url), source="response")
            )
            return
        if not body or not body[:5].startswith(b"%PDF"):
            # Some servers wrap PDFs; still save if content-type said pdf.
            if b"%PDF" not in body[:1024]:
                return
        cf = CapturedFile(url=url, filename=_filename_from_url(url), source="response")
        self._write_pdf(cf, body)
        self.captured_files[url] = cf
        self.log(f"  captured (live): {cf.filename}")

    # -- enumeration from JSON listings ------------------------------------
    def enumerate_listing_files(self, base_url: str) -> list[CapturedFile]:
        """Walk captured JSON responses and extract PDF file references."""
        found: dict[str, CapturedFile] = {}
        for entry in self.json_responses:
            _walk_json_for_files(entry["data"], entry["url"], base_url, found)
        for url, cf in found.items():
            self.captured_files.setdefault(url, cf)
        return list(found.values())

    def download_pending(self) -> None:
        """Download any captured files that don't yet have bytes on disk.

        Uses the browser's own request context so the authenticated session
        cookies are sent automatically.
        """
        req = self._context.request
        for url, cf in list(self.captured_files.items()):
            if cf.saved_path:
                continue
            try:
                resp = req.get(url)
                body = resp.body()
                if not body:
                    continue
                if b"%PDF" not in body[:1024]:
                    continue
                self._write_pdf(cf, body)
                self.log(f"  downloaded: {cf.filename}")
                time.sleep(self.request_delay)
            except Exception as e:
                self.log(f"  failed to download {url}: {e}")

    # -- helpers -----------------------------------------------------------
    def _write_pdf(self, cf: CapturedFile, body: bytes) -> None:
        import hashlib

        digest = hashlib.sha256(body).hexdigest()
        cf.sha256 = digest
        # Deduplicate identical files by content hash.
        safe = _safe_filename(cf.filename) or f"{digest[:12]}.pdf"
        if not safe.lower().endswith(".pdf"):
            safe += ".pdf"
        dest = self.download_dir / f"{digest[:12]}_{safe}"
        dest.write_bytes(body)
        cf.saved_path = str(dest)

    def save_manifest(self, path: Path) -> None:
        manifest = [dataclasses.asdict(cf) for cf in self.captured_files.values()]
        Path(path).write_text(json.dumps(manifest, indent=2, ensure_ascii=False))


# -- module-level helpers --------------------------------------------------
def _filename_from_url(url: str) -> str:
    from urllib.parse import urlparse, unquote

    path = urlparse(url).path
    name = unquote(path.rsplit("/", 1)[-1]) or "document.pdf"
    return name


def _safe_filename(name: str) -> str:
    name = re.sub(r"[^\w\-. æøåÆØÅ]", "_", name).strip()
    return name[:120]


def _looks_like_pdf_ref(value) -> bool:
    return isinstance(value, str) and PDF_URL_RE.search(value) is not None


def _abs_url(candidate: str, base_url: str, listing_url: str) -> str:
    from urllib.parse import urljoin

    if candidate.startswith("http://") or candidate.startswith("https://"):
        return candidate
    # Prefer joining against the listing URL host, fall back to portal base.
    return urljoin(listing_url or base_url, candidate)


def _walk_json_for_files(node, listing_url: str, base_url: str, out: dict) -> None:
    """Recursively find objects that look like downloadable PDF files."""
    if isinstance(node, dict):
        # Does this object itself describe a PDF?
        url_val = None
        for k, v in node.items():
            lk = k.lower()
            if lk in URL_KEYS and _looks_like_pdf_ref(v):
                url_val = v
                break
        # Or a filename that ends in .pdf plus some id/url to fetch it.
        name_val = None
        for k, v in node.items():
            if k.lower() in NAME_KEYS and isinstance(v, str) and v.lower().endswith(".pdf"):
                name_val = v
                break

        if url_val:
            abs_url = _abs_url(url_val, base_url, listing_url)
            out.setdefault(
                abs_url,
                CapturedFile(
                    url=abs_url,
                    filename=name_val or _filename_from_url(abs_url),
                    source="listing",
                    context=_slim(node),
                ),
            )
        elif name_val:
            # No direct URL; keep the metadata so a downstream extractor can
            # build a download URL from an id if the operator configures one.
            fid = next((str(node[k]) for k in node if k.lower() in ID_KEYS), None)
            key = f"listing:{fid or name_val}"
            out.setdefault(
                key,
                CapturedFile(
                    url=key,
                    filename=name_val,
                    source="listing-nourl",
                    context=_slim(node),
                ),
            )

        for v in node.values():
            _walk_json_for_files(v, listing_url, base_url, out)
    elif isinstance(node, list):
        for item in node:
            _walk_json_for_files(item, listing_url, base_url, out)


def _slim(node: dict) -> dict:
    """Keep only small, useful scalar fields as context."""
    out = {}
    for k, v in node.items():
        if isinstance(v, (str, int, float, bool)) and len(str(v)) < 200:
            out[k] = v
    return out
