"""TRAIN-only per-feature justification report (mean+/mean-, Mann-Whitney AUC, coverage).

Reads ``<run>/model/train_pairs.parquet`` when it contains all current features, ``target``,
and ``source``; otherwise rebuilds TRAIN pairs from the run's config, ``split_manifest.json``,
and ``labels.parquet``. Never inspects VALID or TEST partitions.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import pyarrow.parquet as pq

from src.m3.artifacts import read_json, write_csv, write_json
from src.m3.config import load_run_config
from src.m3.data import load_corpus
from src.m3.features import FEATURE_GROUPS, FEATURES
from src.m3.model import training_rows_with_sources
from src.m3.types import Label, Partition, Source, Status

REPORT_COLUMNS: tuple[str, ...] = (
    "feature",
    "group",
    "source",
    "n_pairs",
    "n_positive",
    "n_negative",
    "mean_positive",
    "mean_negative",
    "auc",
    "coverage",
)

_FEATURE_TO_GROUP: dict[str, str] = {
    feat: group for group, feats in FEATURE_GROUPS.items() for feat in feats
}


def mann_whitney_auc(values: np.ndarray, targets: np.ndarray) -> float | None:
    """Compute ROC-AUC via Mann-Whitney U with midranks for ties.

    Returns ``None`` when ``targets`` contains only one class (all 0 or all 1).
    """
    vals = np.asarray(values, dtype=np.float64)
    y = np.asarray(targets, dtype=np.int8)
    if len(vals) != len(y):
        raise ValueError(f"Length mismatch: {len(vals)} values vs {len(y)} targets")
    n_pos = int(np.sum(y == 1))
    n_neg = int(np.sum(y == 0))
    if n_pos == 0 or n_neg == 0:
        return None
    order = np.argsort(vals, kind="mergesort")
    sorted_vals = vals[order]
    n = len(sorted_vals)
    diff = np.empty(n, dtype=bool)
    diff[0] = True
    diff[1:] = sorted_vals[1:] != sorted_vals[:-1]
    starts = np.flatnonzero(diff)
    ends = np.empty_like(starts)
    ends[:-1] = starts[1:]
    ends[-1] = n
    ranks = np.empty(n, dtype=np.float64)
    for start, end in zip(starts, ends):
        ranks[start:end] = 0.5 * (start + 1 + end)
    pos_rank_sum = float(np.sum(ranks[y[order] == 1]))
    u_stat = pos_rank_sum - n_pos * (n_pos + 1) / 2.0
    return float(u_stat / (n_pos * n_neg))


def _slice_stats(vals: np.ndarray, y: np.ndarray) -> dict[str, Any]:
    n_pairs = int(len(y))
    pos_mask = y == 1
    neg_mask = y == 0
    n_pos = int(np.sum(pos_mask))
    n_neg = int(np.sum(neg_mask))
    return {
        "n_pairs": n_pairs,
        "n_positive": n_pos,
        "n_negative": n_neg,
        "mean_positive": float(np.mean(vals[pos_mask])) if n_pos else None,
        "mean_negative": float(np.mean(vals[neg_mask])) if n_neg else None,
        "auc": mann_whitney_auc(vals, y),
        "coverage": float(np.mean(vals != 0.0)) if n_pairs else None,
    }


def summarize_features(
    x: np.ndarray,
    y: np.ndarray,
    sources: Sequence[str],
    features: Sequence[str] = FEATURES,
) -> dict[str, Any]:
    """Compute TRAIN feature statistics overall and split by label source (manual/auto)."""
    mat = np.asarray(x, dtype=np.float64)
    targets = np.asarray(y, dtype=np.int8)
    src_arr = np.asarray(list(sources), dtype=object)
    if len(mat) != len(targets) or len(mat) != len(src_arr):
        raise ValueError("Mismatched lengths across X, y, and sources")
    if mat.ndim != 2 or mat.shape[1] != len(features):
        raise ValueError(f"Expected X with {len(features)} columns, got shape {mat.shape}")

    slices: list[tuple[str, np.ndarray]] = [
        ("all", np.ones(len(targets), dtype=bool)),
        ("manual", src_arr == Source.MANUAL.value),
        ("auto", src_arr == Source.AUTO.value),
    ]
    counts: dict[str, dict[str, int]] = {}
    for slice_name, mask in slices:
        sub_y = targets[mask]
        counts[slice_name] = {
            "n_pairs": int(len(sub_y)),
            "n_positive": int(np.sum(sub_y == 1)),
            "n_negative": int(np.sum(sub_y == 0)),
        }

    rows: list[dict[str, Any]] = []
    by_feature: dict[str, dict[str, Any]] = {}
    for col_idx, name in enumerate(features):
        col = mat[:, col_idx]
        group = _FEATURE_TO_GROUP.get(name, "other")
        feat_entry: dict[str, Any] = {"group": group}
        for slice_name, mask in slices:
            stats = _slice_stats(col[mask], targets[mask])
            feat_entry[slice_name] = stats
            rows.append({"feature": name, "group": group, "source": slice_name, **stats})
        by_feature[name] = feat_entry

    return {
        "partition": Partition.TRAIN.value,
        "features": list(features),
        "counts": counts,
        "rows": rows,
        "by_feature": by_feature,
    }


def _resolve_config_path(run_dir: Path, config_path: str | Path | None) -> Path:
    if config_path is not None:
        return Path(config_path)
    manifest_path = run_dir / "run_manifest.json"
    if manifest_path.exists():
        manifest = read_json(manifest_path)
        recorded = manifest.get("config_path")
        if recorded and Path(recorded).is_file():
            return Path(recorded)
    raise ValueError(
        "train_pairs.parquet lacks required columns/source; pass --config to rebuild TRAIN pairs"
    )


def load_train_pairs(
    run_dir: str | Path, config_path: str | Path | None = None
) -> tuple[np.ndarray, np.ndarray, list[str], bool]:
    """Load TRAIN ``(X, y, sources, rebuilt)`` from ``train_pairs.parquet`` or rebuild from TRAIN split."""
    root = Path(run_dir)
    pairs_path = root / "model" / "train_pairs.parquet"
    required_cols = set(FEATURES) | {"target", "source"}
    if pairs_path.is_file():
        table = pq.read_table(pairs_path)
        if required_cols <= set(table.column_names):
            x = np.column_stack([table[name].to_numpy(zero_copy_only=False) for name in FEATURES])
            y = table["target"].to_numpy(zero_copy_only=False).astype(np.int8, copy=False)
            sources = [str(v) for v in table["source"].to_pylist()]
            return x.astype(np.float64, copy=False), y, sources, False

    split_doc = read_json(root / "split_manifest.json")
    train_ids = {
        aid for aid, part in split_doc["partitions"].items() if part == Partition.TRAIN.value
    }
    label_rows = pq.read_table(root / "labels.parquet").to_pylist()
    train_labels: dict[tuple[str, str], Label] = {}
    for row in label_rows:
        if row["arxiv_id"] not in train_ids:
            continue
        lbl = Label(**{**row, "source": Source(row["source"]), "status": Status(row["status"])})
        train_labels[lbl.key] = lbl

    cfg = load_run_config(_resolve_config_path(root, config_path))
    corpus = load_corpus(cfg)
    train_pubs = [
        pub for aid, pub in sorted(corpus.publications.items()) if aid in train_ids
    ]
    x, y, sources = training_rows_with_sources(train_pubs, train_labels)
    return x, y, sources, True


def write_feature_report(
    run_dir: str | Path,
    *,
    config_path: str | Path | None = None,
    output_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Generate TRAIN-only feature report CSV and JSON under ``<run>/analysis/``."""
    root = Path(run_dir)
    x, y, sources, rebuilt = load_train_pairs(root, config_path=config_path)
    report = summarize_features(x, y, sources, FEATURES)
    report["run_dir"] = str(root)
    report["rebuilt_from_corpus"] = rebuilt

    out = Path(output_dir) if output_dir is not None else (root / "analysis")
    out.mkdir(parents=True, exist_ok=True)
    write_csv(out / "feature_report.csv", report["rows"], REPORT_COLUMNS)
    write_json(out / "feature_report.json", report)
    return report


def main(argv: list[str] | None = None) -> int:
    """CLI entry point for generating a TRAIN-only feature justification report."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path, help="Experiment run directory.")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="Optional run config JSON if TRAIN pairs must be rebuilt.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Output directory (default: <run>/analysis).",
    )
    args = parser.parse_args(argv)
    try:
        report = write_feature_report(args.run, config_path=args.config, output_dir=args.output)
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"m3_feature_report: {error}\n")
    summary = {
        "partition": report["partition"],
        "rebuilt_from_corpus": report["rebuilt_from_corpus"],
        "counts": report["counts"],
        "output_dir": str(args.output or (args.run / "analysis")),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
