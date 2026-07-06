#!/usr/bin/env bash
# Convenience wrapper: set up (once) and run the FilArkiv floorplan finder.
#
# Usage:
#   scripts/run.sh "Rådhuspladsen 1, 1550 København V"
#   scripts/run.sh "Banegårdsgade 1, 8000 Aarhus C" output_aarhus
set -euo pipefail

ADDRESS="${1:?Usage: run.sh \"<danish address>\" [out_dir]}"
OUT="${2:-output}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

# First-run setup marker.
if [ ! -f .setup_done ]; then
  echo ">> Installing dependencies..."
  python -m pip install -r requirements.txt
  python -m playwright install chromium
  touch .setup_done
fi

exec python -m filarkiv_scraper run "$ADDRESS" --out "$OUT" --persist-profile
