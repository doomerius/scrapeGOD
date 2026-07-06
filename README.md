# scrapeGOD — FilArkiv floorplan finder

A **semi-automatic, consent-based** tool that, for any Danish address, helps you
retrieve the building-case PDFs from [public.filarkiv.dk](https://public.filarkiv.dk)
and then automatically finds the **highest-quality floorplans, section/level
views and measured drawings** among them — ranked by scale, dimension richness
and scan/vector fidelity.

FilArkiv is the digital building-case archive (*byggesagsarkiv*) used by ~40
Danish municipalities. Its documents are gated behind **MitID** for GDPR
reasons, so there is no anonymous bulk download. This tool respects that: **you**
log in with MitID in a real browser window; the script never sees your
credentials and only automates the boring parts (navigation, download,
analysis) once you're authenticated.

---

## What it does

```
address ──DAWA──▶ municipality portal ──you log in w/ MitID──▶ harvest PDFs ──▶ analyze ──▶ ranked report
```

1. **Resolve** a free-text Danish address to its municipality via the free
   public [DAWA](https://dawadocs.dataforsyningen.dk/) API. The `kommunekode`
   *is* the FilArkiv portal path (e.g. København `101` →
   `https://public.filarkiv.dk/101`).
2. **Scrape (with your consent):** open the portal in a visible Chromium window,
   wait for you to complete MitID login and open the property's cases, then
   harvest every PDF. Because FilArkiv's backend API is undocumented and differs
   per municipality, the tool **observes the network** rather than hard-coding
   endpoints: it captures JSON case/file listings *and* saves every
   `application/pdf` the page loads. Whatever you can view, it can save.
3. **Analyze** every PDF page for:
   - **Drawing type** — plan / section (*snit*) / facade / situation — from
     Danish drafting vocabulary.
   - **Scale** — `1:50`, `1:100`, *målestok* … the key signal of a measured drawing.
   - **Dimension density** — measurement tokens (mm/cm/m, m², millimetre dims).
   - **Fidelity** — vector/CAD vs raster scan, and the scan's effective DPI.
4. **Report:** a ranked `report.md` + `report.json`, and a `best/` folder with
   thumbnails and copies of the top drawings — "the highest quality material,"
   one folder away.

---

## Install

Requires Python 3.9+.

```bash
pip install -r requirements.txt
playwright install chromium

# Optional, for OCR of old scans that have no text layer:
#   macOS:          brew install tesseract tesseract-lang
#   Debian/Ubuntu:  sudo apt-get install tesseract-ocr tesseract-ocr-dan
```

> **Note on this repo's environment:** the network is egress-restricted, so
> `public.filarkiv.dk` and DAWA are unreachable *here*. This tool is meant to be
> run **on your own machine**, where you have normal internet and your MitID.

---

## Usage

All-in-one (recommended):

```bash
python -m filarkiv_scraper run "Rådhuspladsen 1, 1550 København V" --out output --persist-profile
```

This will:
1. print the resolved municipality + portal,
2. open a Chromium window and pause — **you** complete MitID login and open the
   address's cases so the document lists appear,
3. press ENTER; it harvests + downloads all PDFs to `output/pdfs/`,
4. analyze them and write `output/report.md` and `output/best/`.

`--persist-profile` keeps you logged in between runs.

### Individual steps

```bash
# Just resolve an address -> portal
python -m filarkiv_scraper resolve "Banegårdsgade 1, 8000 Aarhus C"

# Scrape only (skip analysis)
python -m filarkiv_scraper scrape "Banegårdsgade 1, 8000 Aarhus C" --out output

# Point directly at a portal, skip address resolution
python -m filarkiv_scraper scrape --portal-url https://public.filarkiv.dk/751 --out output

# Analyze PDFs you already have
python -m filarkiv_scraper analyze --pdf-dir output/pdfs --out output
```

### Useful flags

| Flag | Meaning |
|------|---------|
| `--persist-profile` | Reuse the browser profile so you stay logged in. |
| `--no-autosearch` | Don't auto-type the address; you search manually. |
| `--no-confirm` | Don't pause for a second harvest pass. |
| `--no-ocr` | Skip OCR of scanned pages (faster). |
| `--delay N` | Seconds between downloads (be polite to the archive). |

---

## How the quality score works

Each page gets a 0–100 score (a PDF inherits its best page's score):

- **Type** — floorplan +45, section +38, facade +26, situation +22, other +6
  (floorplans and section/level views are the request's targets).
- **Scale** — `+20`, plus `+6` if `≤ 1:100` (more detail per sheet).
- **Dimensions** — up to `+15` by density, `+4` for area (m²) annotations.
- **Fidelity** — vector/CAD `+12`; scans `+12/+8/+4` at `≥300/≥200/≥120` DPI.
- **Large-format sheet** (A2+) `+5` — real construction drawings tend to be big.

See `filarkiv_scraper/analyzer.py` for the exact heuristics; tune the weights to
taste.

---

## Project layout

```
filarkiv_scraper/
  address.py   # DAWA address -> kommunekode/portal + BFE property lookup
  browser.py   # Playwright session: MitID login (human), network capture, download
  analyzer.py  # per-page PDF analysis + quality scoring
  report.py    # ranked report.md/report.json + best/ thumbnails
  cli.py       # resolve / scrape / analyze / run
tests/         # offline unit tests (no network/browser needed)
```

Run the tests: `python -m pytest -q`

---

## Legal & ethical use

- **You** authenticate with MitID; the tool never handles your credentials and
  only acts on data you are entitled to see.
- Access is per-address and rate-limited (`--delay`). Don't mass-harvest.
- Building cases may contain **personal/sensitive data** — the archive hides
  some attachments, and downloaded files are git-ignored by default. Handle and
  store what you download responsibly and in line with GDPR and FilArkiv's terms
  of use.
- This is an independent tool and is not affiliated with FilArkiv / JO Informatik
  or any municipality.
