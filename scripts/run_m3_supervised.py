"""Run reproducible supervised reference matching for member 24120260."""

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
    args = parser.parse_args()
    run(args.references, args.bibtex, args.output, manual_path=args.manual_labels)


if __name__ == "__main__":
    main()
