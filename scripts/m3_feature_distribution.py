"""Generate a feature distribution table from an M3 supervised run summary.json.

Usage:
    python scripts/m3_feature_distribution.py --summary /path/to/run/summary.json --output /path/to/table.csv
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

from src.m3.supervised import FEATURES


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--summary", type=Path, required=True, help="Path to summary.json")
    parser.add_argument("--output", type=Path, help="Output CSV path (default: stdout)")
    args = parser.parse_args()

    summary = json.loads(args.summary.read_text(encoding="utf-8"))
    pos = summary.get("train_feature_means_positive", {})
    neg = summary.get("train_feature_means_negative", {})

    rows = []
    for feat in FEATURES:
        p = pos.get(feat, 0.0)
        n = neg.get(feat, 0.0)
        rows.append({"feature": feat, "mean_positive": p, "mean_negative": n, "diff": p - n})

    # Print table
    print(f"{'Feature':<20} {'Pos mean':>10} {'Neg mean':>10} {'Diff':>10}")
    print("-" * 52)
    for r in rows:
        print(f"{r['feature']:<20} {r['mean_positive']:>10.4f} {r['mean_negative']:>10.4f} {r['diff']:>10.4f}")

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("w", encoding="utf-8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=["feature", "mean_positive", "mean_negative", "diff"])
            writer.writeheader()
            writer.writerows(rows)
        print(f"\nWritten to {args.output}")


if __name__ == "__main__":
    main()
