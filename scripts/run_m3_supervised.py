"""Run reproducible supervised reference matching for a member."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.m3.supervised import run


def main() -> None:
    """Parse inputs and run the publication-scoped experiment."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--references", type=Path, required=True)
    parser.add_argument("--bibtex", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manual-labels", type=Path)
    parser.add_argument("--member", type=str, default=None,
                        help="Member MSSV (e.g. 24120035); resolves seed and assigned "
                             "publication count from config/group10_id_ranges.json")
    parser.add_argument("--config", type=Path, default=None,
                        help="Path to group10_id_ranges.json (default: config/group10_id_ranges.json)")
    parser.add_argument("--experiment-id", type=str, default=None,
                        help="Unique experiment id; defaults to a timestamped run-* directory")
    parser.add_argument("--release", action="store_true",
                        help="Release mode: requires completed manual labels and full audit")
    parser.add_argument("--step", type=str, default=None,
                        choices=["prepare", "review", "split", "features", "train", "evaluate", "export", "summary", "all"],
                        help="Run only up to this step (default: all)")
    args = parser.parse_args()
    result = run(
        args.references,
        args.bibtex,
        args.output,
        manual_path=args.manual_labels,
        member_id=args.member,
        config_path=args.config,
        experiment_id=args.experiment_id,
        release=args.release,
        step=args.step,
    )
    print(result.get("status"))


if __name__ == "__main__":
    main()
