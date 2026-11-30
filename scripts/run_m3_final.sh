#!/usr/bin/env bash
# Template: re-run M3 supervised pipeline for all 4 members on final data.
# Fill in the paths below (one line per member) and run:
#   bash scripts/run_m3_final.sh
set -euo pipefail

PYTHON="${PYTHON:-python}"
REPO="${REPO:-/home/datle/Arxiv-Project-Group10}"
OUT_ROOT="${OUT_ROOT:-/home/datle/m3-final}"

# Format: member_id|references_path|bibtex_path|manual_labels_path (manual optional)
MEMBERS=(
  "24120010|/path/to/24120010/references.parquet|/path/to/24120010/bibtex|"
  "24120035|/path/to/24120035/references.parquet|/path/to/24120035/bibtex|/path/to/labels_24120035.csv"
  "24120232|/path/to/24120232/references.parquet|/path/to/24120232/bibtex|"
  "24120260|/path/to/24120260/references.parquet|/path/to/24120260/bibtex|"
)

for entry in "${MEMBERS[@]}"; do
  IFS='|' read -r member refs bibtex labels <<< "$entry"
  echo "=== Member $member ==="
  args=(--references "$refs" --bibtex "$bibtex" --output "$OUT_ROOT" --member "$member" --experiment-id "final-$member")
  if [ -n "$labels" ] && [ -f "$labels" ]; then
    args+=(--manual-labels "$labels" --release)
  fi
  "$PYTHON" "$REPO/scripts/run_m3_supervised.py" "${args[@]}"
done
echo "=== Done ==="
