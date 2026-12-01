"""Ablation: drop each feature and feature group, measure MRR@5 on valid set."""
from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

import numpy as np
import pyarrow.parquet as pq
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.m3.supervised import (
    _group, _read, _member_scope_ids, automatic_label, features, reciprocal_rank,
)

FEATURES = (
    "title_exact", "title_jaccard", "title_ratio", "author_jaccard",
    "year_exact", "year_near", "title_missing", "authors_missing", "year_missing",
)


def build_matrix(refs, bib, pools, partition, labels):
    matrices, yparts, spans = [], [], []
    offset = 0
    for aid in pools:
        for entry in bib[aid]:
            truth = labels[(aid, entry["citation_key"])]
            rows = [features(entry, ref) for ref in refs[aid]]
            matrices.extend(rows)
            yparts.extend(
                int(truth is not None and truth == ref["ref_arxiv_id"])
                for ref in refs[aid]
            )
            spans.append((aid, entry, offset, offset + len(rows)))
            offset += len(rows)
    x = np.asarray(matrices, dtype=np.float64)
    y = np.asarray(yparts, dtype=np.int8)
    train = np.zeros(len(y), dtype=bool)
    for aid, _, start, stop in spans:
        if partition[aid] == "train":
            train[start:stop] = True
    return x, y, train, spans


def mrr_for_features(x, y, train, spans, partition, refs, labels, feature_indices, seed):
    model = make_pipeline(
        StandardScaler(),
        LogisticRegression(C=0.1, class_weight="balanced", max_iter=1000, random_state=seed),
    )
    model.fit(x[train][:, feature_indices], y[train])
    scores = model.predict_proba(x[:, feature_indices])[:, 1]
    rrs = []
    for aid, entry, start, stop in spans:
        if partition[aid] != "valid":
            continue
        ordering = sorted(
            range(stop - start),
            key=lambda i: (-scores[start + i], refs[aid][i]["ref_arxiv_id"]),
        )
        ranked = [refs[aid][i]["ref_arxiv_id"] for i in ordering[:5]]
        rrs.append(reciprocal_rank(ranked, labels[(aid, entry["citation_key"])]))
    return float(np.mean(rrs)) if rrs else 0.0


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--references", required=True)
    ap.add_argument("--bibtex", required=True)
    ap.add_argument("--pools", required=True)
    ap.add_argument("--member", required=True)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    refs = _group(_read(Path(args.references)), "ref_arxiv_id", _member_scope_ids(args.member))
    bib = _group(_read(Path(args.bibtex)), "citation_key", _member_scope_ids(args.member))
    pools_data = json.loads(Path(args.pools).read_text())
    member = pools_data["members"][args.member]
    manual_pool = [m["arxiv_id"] for m in member["manual"]]
    auto_pool = member["automatic"]
    partition = {a: "train" for a in auto_pool + manual_pool}
    for pool in [auto_pool, manual_pool]:
        partition[pool[0]] = "test"
        partition[pool[1]] = "valid"

    labels = {}
    for aid in (auto_pool + manual_pool):
        for entry in bib[aid]:
            truth, _ = automatic_label(entry, refs[aid])
            labels[(aid, entry["citation_key"])] = truth

    x, y, train, spans = build_matrix(refs, bib, auto_pool + manual_pool, partition, labels)
    seed = int(args.member)
    all_idx = list(range(len(FEATURES)))

    baseline = mrr_for_features(x, y, train, spans, partition, refs, labels, all_idx, seed)

    results = [{"dropped": "(none - all features)", "mrr_at_5": baseline, "delta": 0.0}]
    # Single-feature ablation
    for i, feat in enumerate(FEATURES):
        idx = [j for j in all_idx if j != i]
        mrr = mrr_for_features(x, y, train, spans, partition, refs, labels, idx, seed)
        results.append({"dropped": feat, "mrr_at_5": mrr, "delta": mrr - baseline})

    # Group ablation
    groups = {
        "title (exact+jaccard+ratio)": [0, 1, 2],
        "author (jaccard)": [3],
        "year (exact+near)": [4, 5],
        "missing flags": [6, 7, 8],
    }
    for name, drop_idx in groups.items():
        idx = [j for j in all_idx if j not in drop_idx]
        mrr = mrr_for_features(x, y, train, spans, partition, refs, labels, idx, seed)
        results.append({"dropped": f"group: {name}", "mrr_at_5": mrr, "delta": mrr - baseline})

    print(f"{'Feature/Group dropped':<32} {'MRR@5 valid':>12} {'Delta':>10}")
    print("-" * 56)
    for r in results:
        print(f"{r['dropped']:<32} {r['mrr_at_5']:>12.4f} {r['delta']:>+10.4f}")

    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    (out / "ablation.json").write_text(
        json.dumps({"baseline_mrr_at_5": baseline, "results": results}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"\nWritten to {out / 'ablation.json'}")


if __name__ == "__main__":
    main()
