"""Label quality and supplementary evaluation (offline, deterministic)."""
import csv

import pytest

from src.m3 import model, quality, robustness
from src.m3.data import Corpus, MemberInputs, Publication
from src.m3.types import Label, Partition, Source, Status


def ref(aid, title, authors=("Alice Smith",)):
    return {"ref_arxiv_id": aid, "ref_title": title, "ref_authors": list(authors), "ref_submission_date": "2020-01-01"}


def entry(key, title, url=None):
    return {"citation_key": key, "title": title, "authors": ["Alice Smith"], "year": 2020, "url": url,
            "doi": None, "journal": None, "entry_type": "article"}


TITLES = ["graph neural networks for molecules", "attention is all you need again",
          "deep residual learning revisited", "a survey of contrastive methods"]


def pub(aid, member="m"):
    refs = tuple(ref(f"20{i:02}.0000{i}", t) for i, t in enumerate(TITLES))
    entries = tuple(entry(f"k{i}", t) for i, t in enumerate(TITLES)) + (entry("none", "unrelated cooking recipes"),)
    return Publication(aid, member, entries, refs)


def labels_for(p, source=Source.MANUAL):
    out = {(p.arxiv_id, f"k{i}"): Label(p.arxiv_id, f"k{i}", source, Status.MATCHED, r["ref_arxiv_id"], "rev", "")
           for i, r in enumerate(p.references)}
    out[(p.arxiv_id, "none")] = Label(p.arxiv_id, "none", source, Status.NO_MATCH, None, "rev", "")
    return out


def corpus_of(*pubs):
    return Corpus({p.arxiv_id: p for p in pubs}, {"m": MemberInputs("m", 5000, "f", "c", {}, {})})


def test_cohen_kappa_known_values():
    assert quality.cohen_kappa([("a", "a"), ("b", "b")]) == 1.0
    assert quality.cohen_kappa([("a", "b"), ("b", "a")]) == -1.0
    assert quality.cohen_kappa([("a", "a"), ("a", "a")]) is None
    assert quality.cohen_kappa([]) is None


def test_agreement_excludes_undecided_and_lists_disagreements(tmp_path):
    rows_a = [("p", "k1", "X"), ("p", "k2", "NO_MATCH"), ("p", "k3", ""), ("p", "k4", "Y")]
    rows_b = [("p", "k1", "X"), ("p", "k2", "Z"), ("p", "k3", "X"), ("p", "k4", "Y")]
    paths = []
    for name, rows in (("a", rows_a), ("b", rows_b)):
        path = tmp_path / f"{name}.csv"
        with path.open("w", newline="") as fh:
            w = csv.writer(fh); w.writerow(["arxiv_id", "citation_key", "groundtruth_arxiv_id"]); w.writerows(rows)
        paths.append(path)
    report = quality.cross_review_report([tuple(paths)])
    pair = report["pairs"][0]
    assert pair["common_entries"] == 4 and pair["decided_by_both"] == 3
    assert pair["exact_agreement"] == pytest.approx(2 / 3)
    assert {d["citation_key"] for d in pair["disagreements"]} == {"k2", "k3"}
    assert "disagreements" not in report["pooled"]


def test_rule_against_manual_counts_precision_recall_and_false_matches():
    p = pub("2501.00001")
    labels = labels_for(p)
    # human says k3 has no match although the rule finds an exact title
    labels[(p.arxiv_id, "k3")] = Label(p.arxiv_id, "k3", Source.MANUAL, Status.NO_MATCH, None, "rev", "")
    report = quality.rule_against_manual(labels, corpus_of(p))
    assert report["manual_matched"] == 3 and report["manual_no_match"] == 2
    assert report["rule_proposed"] == 4 and report["rule_correct"] == 3
    assert report["precision"] == pytest.approx(0.75) and report["recall"] == 1.0
    assert report["false_match_on_no_match"] == 1


def test_bootstrap_resamples_publications_and_is_deterministic():
    entries = [{"arxiv_id": "a", "rr": 1.0}, {"arxiv_id": "a", "rr": 1.0}, {"arxiv_id": "b", "rr": 0.0}]
    first = robustness.bootstrap_ci(entries, n_boot=200, seed=3)
    assert first == robustness.bootstrap_ci(entries, n_boot=200, seed=3)
    assert first["mrr_at_5"] == pytest.approx(2 / 3)
    assert 0.0 <= first["low"] <= first["mrr_at_5"] <= first["high"] <= 1.0
    assert first["publications"] == 2 and first["resampling_unit"] == "publication"
    assert robustness.bootstrap_ci([])["mrr_at_5"] is None


def test_mask_entry_removes_only_arxiv_identifiers():
    masked = robustness.mask_entry({"title": "T", "url": "https://arxiv.org/abs/2001.00001v2",
                                    "doi": "10.1000/xyz", "journal": "arXiv:2001.00001, Phys. Rev."})
    assert masked["url"] is None and masked["doi"] == "10.1000/xyz"
    assert "2001.00001" not in masked["journal"] and "Phys. Rev." in masked["journal"]
    assert masked["title"] == "T"


def _setup():
    pubs = {f"2501.0000{i}": pub(f"2501.0000{i}") for i in range(1, 6)}
    parts = {"2501.00001": Partition.TRAIN, "2501.00002": Partition.TRAIN, "2501.00003": Partition.TRAIN,
             "2501.00004": Partition.VALID, "2501.00005": Partition.TEST}
    labels = {}
    for p in pubs.values():
        labels.update(labels_for(p))
    return pubs, parts, labels


def test_lopo_never_reads_test_and_scores_each_manual_paper():
    pubs, parts, labels = _setup()
    report = robustness.leave_one_publication_out(pubs, parts, labels, model.ModelSpec("logreg", {"C": 1.0}), 0)
    ids = [r["arxiv_id"] for r in report["publications"]]
    assert ids == ["2501.00001", "2501.00002", "2501.00003", "2501.00004"]
    assert report["pooled"]["denominator"] == 16
    assert report["pooled"]["mrr_at_5"] == pytest.approx(1.0)


def test_lopo_lambdarank_gets_unique_query_groups_across_publications():
    pubs, parts, labels = _setup()
    spec = model.ModelSpec("lambdarank", {"n_estimators": 20, "num_leaves": 4, "learning_rate": 0.1,
                                          "min_child_samples": 1})
    report = robustness.leave_one_publication_out(pubs, parts, labels, spec, 0)
    assert len(report["publications"]) == 4
    assert report["pooled"]["denominator"] == 16


def test_open_set_threshold_from_valid_rejects_unrelated_entry():
    pubs, parts, labels = _setup()
    train = [pubs[a] for a, p in parts.items() if p is Partition.TRAIN]
    x, y = model.training_rows(train, labels)
    ranker = model.Ranker(model.ModelSpec("logreg", {"C": 1.0}), 0).fit(x, y)
    report = robustness.open_set(ranker, [pubs["2501.00004"]], labels, evaluate_on=[pubs["2501.00005"]])
    assert report["valid"]["e2e_accuracy"] == 1.0 and report["valid"]["entries"] == 5
    assert report["applied"]["e2e_accuracy"] == 1.0
