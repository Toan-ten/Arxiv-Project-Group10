"""Supplementary M3 reports for a finished or stopped run (label quality and robustness).

Never selects a model and never changes a run. TEST-dependent parts need ``--include-test``
and a run whose model was already fitted (selection happened on TRAIN/VALID only).

Example::

    python -m scripts.m3_supplementary --config cfg.json --run runs/exp-01 \\
        --cross labels_0312_cross_24120260.csv labels_0312_24120010.csv --include-test
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from src.m3 import model, quality, robustness
from src.m3.config import load_run_config
from src.m3.data import load_corpus
from src.m3.evaluate import mrr
from src.m3.pipeline import _restore
from src.m3.types import Partition


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--output", type=Path, help="default: <run>/analysis/supplementary.json")
    parser.add_argument("--cross", nargs="*", default=[], type=Path,
                        help="pairs of sheets labeled independently: A1 B1 A2 B2 ...")
    parser.add_argument("--include-test", action="store_true")
    parser.add_argument("--n-boot", type=int, default=2000)
    args = parser.parse_args(argv)
    if len(args.cross) % 2:
        parser.error("--cross needs an even number of sheets")

    config = load_run_config(args.config)
    corpus = load_corpus(config)
    labels = _restore("label", args.run)
    partitions = _restore("split", args.run).partitions
    spec, seed = model.load_model_spec(args.run / "model" / "model_config.json")
    pubs = corpus.publications
    by_part = {p: [pubs[a] for a, q in sorted(partitions.items()) if q is p] for p in Partition}
    visible = {k: v for k, v in labels.items() if partitions.get(k[0]) is not Partition.TEST}

    report: dict = {"run": str(args.run), "model": spec.name, "include_test": args.include_test}
    report["label_quality"] = {
        "rule_against_manual": quality.rule_against_manual(labels, corpus),
        "cross_review": quality.cross_review_report(zip(args.cross[::2], args.cross[1::2])) if args.cross else None,
    }
    report["lopo_manual"] = robustness.leave_one_publication_out(pubs, partitions, labels, spec, seed)

    x, y = model.training_rows(by_part[Partition.TRAIN], visible)
    ranker = model.Ranker(spec, seed).fit(x, y)
    test = by_part[Partition.TEST] if args.include_test else None
    report["open_set"] = robustness.open_set(ranker, by_part[Partition.VALID], labels, evaluate_on=test)

    masked = robustness.mask_identifiers(pubs.values())
    xm, ym = model.training_rows([masked[p.arxiv_id] for p in by_part[Partition.TRAIN]], visible)
    masked_ranker = model.Ranker(spec, seed).fit(xm, ym)
    report["masked_identifiers"] = {}
    for part in (Partition.VALID, Partition.TEST):
        if part is Partition.TEST and not args.include_test:
            continue
        keys = [k for k in labels if partitions.get(k[0]) is part]
        part_pubs = by_part[part]
        report["masked_identifiers"][part.value] = {
            "unmasked": _mrr(model.predict(ranker, part_pubs), labels, keys),
            "masked": _mrr(model.predict(masked_ranker, [masked[p.arxiv_id] for p in part_pubs]), labels, keys),
        }
    if args.include_test:
        evaluation = json.loads((args.run / "evaluation.json").read_text(encoding="utf-8"))
        entries = evaluation["test"]["entries"]
        report["bootstrap_test"] = {
            "official": robustness.bootstrap_ci(entries, n_boot=args.n_boot, seed=seed),
            **{source: robustness.bootstrap_ci([e for e in entries if e["source"] == source],
                                               n_boot=args.n_boot, seed=seed)
               for source in sorted({e["source"] for e in entries})}}
    output = args.output or args.run / "analysis" / "supplementary.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "label_quality"}, ensure_ascii=False, default=str)[:4000])
    return 0


def _mrr(rankings, labels, keys) -> dict:
    report = mrr(rankings, labels, keys)
    return {k: report[k] for k in ("mrr_at_5", "numerator", "denominator")}


if __name__ == "__main__":
    raise SystemExit(main())
