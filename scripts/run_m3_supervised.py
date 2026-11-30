"""Run reproducible supervised reference matching for a member."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.m3.supervised import run


def _resolve(base: Path, value: str | None) -> Path | None:
    if value is None:
        return None
    path = Path(value)
    return path if path.is_absolute() else (base / path)


def apply_run_config(args: argparse.Namespace) -> argparse.Namespace:
    """Fill --references/--bibtex/--pools/--output for ``--member`` from a run config.

    Relative paths in the config resolve against the config file's directory, so one
    file describes the dev or the final snapshot of all four members.
    """
    config = json.loads(args.run_config.read_text(encoding="utf-8"))
    base = args.run_config.resolve().parent
    if args.member is None:
        raise SystemExit("--run-config needs --member")
    members = config.get("members", {})
    if args.member not in members:
        raise SystemExit(f"Member {args.member} is not in {args.run_config}")
    member = members[args.member]
    args.references = args.references or _resolve(base, member["references"])
    args.bibtex = args.bibtex or _resolve(base, member["bibtex"])
    args.pools = args.pools or _resolve(base, config.get("pools"))
    args.output = args.output or _resolve(base, config["output"]) / args.member
    if args.manual_labels is None and member.get("manual_labels"):
        args.manual_labels = _resolve(base, member["manual_labels"])
    return args


def main() -> None:
    """Parse inputs and run the publication-scoped experiment."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--references", type=Path)
    parser.add_argument("--bibtex", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--manual-labels", type=Path)
    parser.add_argument("--pools", type=Path, default=None,
                        help="Frozen pools.json (schema m3-pools-v1); manual/automatic "
                             "publications are read by arxiv_id instead of being re-selected")
    parser.add_argument("--run-config", type=Path, default=None,
                        help="JSON with pools, output and per-member references/bibtex paths "
                             "(example: config/m3_dev_snapshot.example.json)")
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
    if args.run_config is not None:
        args = apply_run_config(args)
    for name in ("references", "bibtex", "output"):
        if getattr(args, name) is None:
            parser.error(f"--{name} is required (directly or through --run-config)")
    if args.release and args.pools is None:
        parser.error("--release requires --pools so the labelled publications stay fixed")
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
        pools_path=args.pools,
    )
    print(result.get("status"))


if __name__ == "__main__":
    main()
