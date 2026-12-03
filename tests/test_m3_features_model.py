"""Tests for ``src.m3.features`` and ``src.m3.model``."""
from __future__ import annotations

import json
import joblib
import numpy as np
import pytest

from src.m3.data import Publication
from src.m3.features import FEATURE_GROUPS, FEATURES, entry_features
from src.m3.model import (
    MODEL_CONFIG_SCHEMA,
    ModelSpec,
    Ranker,
    ablation,
    default_grid,
    load_model_spec,
    predict,
    rank,
    save_model,
    select_model,
    training_rows,
    training_rows_with_groups,
    publication_folds,
)
from src.m3.types import Label, Source, Status


def _ref(
    rid: str,
    title: str = "",
    authors: list[str] | None = None,
    date: str = "",
) -> dict:
    return {
        "arxiv_id": "2501.00001",
        "ref_arxiv_id": rid,
        "ref_title": title,
        "ref_authors": [] if authors is None else authors,
        "ref_submission_date": date,
        "ref_s2_id": f"s2-{rid}",
    }


def _entry(
    ckey: str = "k1",
    title: str = "",
    authors: list[str] | str | None = None,
    year: int | None = None,
    url: str = "",
    doi: str = "",
    journal: str = "",
    arxiv_id: str = "2501.00001",
) -> dict:
    return {
        "arxiv_id": arxiv_id,
        "citation_key": ckey,
        "entry_type": "article",
        "title": title,
        "authors": [] if authors is None else authors,
        "year": year,
        "doi": doi,
        "journal": journal,
        "url": url,
    }


def _synthetic_publications() -> tuple[list[Publication], list[Publication], dict]:
    """Build deterministic train & valid publications with clear positive/negative signals."""
    refs_template = [
        ("2101.00001", "Graph Neural Networks for Citations", ["Alice Smith", "Bob Jones"], "2021-03-01"),
        ("2101.00002", "Attention Is All You Need", ["Ashish Vaswani"], "2017-06-12"),
        ("2101.00003", "Deep Residual Learning for Image Recognition", ["Kaiming He"], "2015-12-10"),
        ("2101.00004", "Graph Neural Networks for Molecules", ["Carol White"], "2020-01-15"),
        ("2101.00005", "BERT Pretraining of Deep Bidirectional Transformers", ["Jacob Devlin"], "2018-10-11"),
        ("2101.00006", "Scaling Laws for Neural Language Models", ["Jared Kaplan"], "2020-01-23"),
    ]

    def make_pub(aid: str, member: str, include_missing_year: bool = False) -> Publication:
        refs = tuple(
            {
                "arxiv_id": aid,
                "ref_arxiv_id": rid,
                "ref_title": title,
                "ref_authors": authors,
                "ref_submission_date": date,
                "ref_s2_id": f"s2-{rid}",
            }
            for rid, title, authors, date in refs_template
        )
        entries = (
            _entry(
                "e1",
                r"\textbf{Graph Neural Networks} for Citations",
                ["A. Smith", "B. Jones"],
                2021,
                arxiv_id=aid,
            ),
            _entry(
                "e2",
                "Attention Is All You Need",
                ["A. Vaswani"],
                None if include_missing_year else 2017,
                url="https://arxiv.org/abs/2101.00002",
                arxiv_id=aid,
            ),
            _entry(
                "e3",
                "Deep Residual Learning",
                ["K. He"],
                2016,
                arxiv_id=aid,
            ),
            _entry(
                "e4",
                "Completely Unrelated Textbook on Calculus",
                ["J. Stewart"],
                1999,
                arxiv_id=aid,
            ),
            _entry(
                "e5",
                "",
                [],
                None,
                arxiv_id=aid,
            ),
        )
        return Publication(arxiv_id=aid, member=member, entries=entries, references=refs)

    train_m = make_pub("2501.00001", "m1")
    train_a = make_pub("2501.00002", "m1")
    valid_m = make_pub("2501.00003", "m1", include_missing_year=True)
    valid_a = make_pub("2501.00004", "m1")

    labels = {
        # train manual: matched, matched, matched, no_match, unresolved
        ("2501.00001", "e1"): Label("2501.00001", "e1", Source.MANUAL, Status.MATCHED, "2101.00001", "rev", "ok"),
        ("2501.00001", "e2"): Label("2501.00001", "e2", Source.MANUAL, Status.MATCHED, "2101.00002", "rev", "ok"),
        ("2501.00001", "e3"): Label("2501.00001", "e3", Source.MANUAL, Status.MATCHED, "2101.00003", "rev", "ok"),
        ("2501.00001", "e4"): Label("2501.00001", "e4", Source.MANUAL, Status.NO_MATCH, None, "rev", "none"),
        ("2501.00001", "e5"): Label("2501.00001", "e5", Source.MANUAL, Status.UNRESOLVED, None, "rev", "empty"),
        # train auto: matched + heuristic_no_match + unresolved
        ("2501.00002", "e1"): Label("2501.00002", "e1", Source.AUTO, Status.MATCHED, "2101.00001", "rule", "ok", "v1"),
        ("2501.00002", "e2"): Label("2501.00002", "e2", Source.AUTO, Status.MATCHED, "2101.00002", "rule", "ok", "v1"),
        ("2501.00002", "e3"): Label("2501.00002", "e3", Source.AUTO, Status.MATCHED, "2101.00003", "rule", "ok", "v1"),
        ("2501.00002", "e4"): Label("2501.00002", "e4", Source.AUTO, Status.HEURISTIC_NO_MATCH, None, "rule", "none", "v1"),
        ("2501.00002", "e5"): Label("2501.00002", "e5", Source.AUTO, Status.UNRESOLVED, None, "rule", "empty", "v1"),
        # valid manual
        ("2501.00003", "e1"): Label("2501.00003", "e1", Source.MANUAL, Status.MATCHED, "2101.00001", "rev", "ok"),
        ("2501.00003", "e2"): Label("2501.00003", "e2", Source.MANUAL, Status.MATCHED, "2101.00002", "rev", "ok"),
        ("2501.00003", "e3"): Label("2501.00003", "e3", Source.MANUAL, Status.MATCHED, "2101.00003", "rev", "ok"),
        ("2501.00003", "e4"): Label("2501.00003", "e4", Source.MANUAL, Status.NO_MATCH, None, "rev", "none"),
        ("2501.00003", "e5"): Label("2501.00003", "e5", Source.MANUAL, Status.UNRESOLVED, None, "rev", "empty"),
        # valid auto
        ("2501.00004", "e1"): Label("2501.00004", "e1", Source.AUTO, Status.MATCHED, "2101.00001", "rule", "ok", "v1"),
        ("2501.00004", "e2"): Label("2501.00004", "e2", Source.AUTO, Status.MATCHED, "2101.00002", "rule", "ok", "v1"),
        ("2501.00004", "e3"): Label("2501.00004", "e3", Source.AUTO, Status.MATCHED, "2101.00003", "rule", "ok", "v1"),
        ("2501.00004", "e4"): Label("2501.00004", "e4", Source.AUTO, Status.HEURISTIC_NO_MATCH, None, "rule", "none", "v1"),
        ("2501.00004", "e5"): Label("2501.00004", "e5", Source.AUTO, Status.UNRESOLVED, None, "rule", "empty", "v1"),
    }
    return [train_m, train_a], [valid_m, valid_a], labels


def test_features_order_groups_and_baseline_parity() -> None:
    expected = (
        "title_exact",
        "title_jaccard",
        "title_ratio",
        "author_jaccard",
        "year_exact",
        "year_near",
        "title_missing",
        "authors_missing",
        "year_missing",
        "arxiv_id_in_entry",
        "title_token_set",
        "first_author_match",
        "title_ratio_gap",
        "title_ratio_rank",
        "title_containment",
        "title_char_ngram",
        "part_mismatch",
        "author_jaccard_gap",
        "author_jaccard_rank",
    )
    assert FEATURES == expected
    assert "part" in FEATURE_GROUPS
    assert "author_jaccard_gap" in FEATURE_GROUPS["context"]
    assert "author_jaccard_rank" in FEATURE_GROUPS["context"]
    grouped = [f for feats in FEATURE_GROUPS.values() for f in feats]
    assert set(grouped) == set(FEATURES)
    assert len(grouped) == len(FEATURES)

    entry = _entry(
        title=r"\textbf{Định lý: Étude} on Graphs",
        authors=["John Smith", "Van der Berg"],
        year=2021,
        doi="10.48550/arXiv.2101.00001",
    )
    refs = [
        _ref("2101.00001", "Định lý: Étude on Graphs", ["J. Smith", "A. Berg"], "2020-05-01"),
        _ref("2101.00002", "Graphs Study", ["A. Jones"], "2018-01-01"),
    ]
    mat = entry_features(entry, refs)
    assert mat.shape == (2, len(FEATURES))
    assert mat.dtype == np.float64

    # Frozen results from the retired nine-feature implementation.
    expected_baseline = [
        [1., 1., 1., 1., 0., 1., 0., 0., 0.],
        [0., 1 / 6, 12 / 35, 0., 0., 0., 0., 0., 0.],
    ]
    for idx, expected_row in enumerate(expected_baseline):
        assert mat[idx, :9].tolist() == pytest.approx(expected_row)

    # Row 0: arXiv ID matched via DOI, exact token set, first author match
    idx_id = FEATURES.index("arxiv_id_in_entry")
    idx_tset = FEATURES.index("title_token_set")
    idx_ratio = FEATURES.index("title_ratio")
    idx_first = FEATURES.index("first_author_match")
    assert mat[0, idx_id] == 1.0
    assert mat[1, idx_id] == 0.0
    assert mat[0, idx_tset] == pytest.approx(1.0)
    assert mat[0, idx_first] == 1.0
    assert mat[1, idx_first] == 0.0

    # Truncated/reordered title yields title_token_set == 1.0 even when title_ratio < 1.0
    trunc_entry = _entry(title="Graphs Study")
    trunc_mat = entry_features(trunc_entry, [_ref("2101.00003", "A Comprehensive Study on Graphs")])
    assert trunc_mat[0, idx_tset] == pytest.approx(1.0)
    assert trunc_mat[0, idx_ratio] < 0.8

    # Empty references -> (0, 14)
    empty = entry_features(entry, [])
    assert empty.shape == (0, len(FEATURES))


def test_features_missing_fields_and_invariance() -> None:
    entry = _entry(ckey="orig_key", arxiv_id="2501.00001", title="", authors=None, year=None)
    refs = [_ref("2101.00001", "", [], "")]
    mat = entry_features(entry, refs)
    row = dict(zip(FEATURES, mat[0]))
    assert row["title_missing"] == 1.0
    assert row["authors_missing"] == 1.0
    assert row["year_missing"] == 1.0
    assert row["title_exact"] == 0.0
    assert row["title_ratio"] == 0.0
    assert row["title_token_set"] == 0.0
    assert row["first_author_match"] == 0.0
    assert row["arxiv_id_in_entry"] == 0.0

    # Changing citation_key / arxiv_id does not change any feature
    entry_a = _entry(ckey="key_a", arxiv_id="2501.00001", title="Neural Nets", authors="Alice Smith and Bob Jones", year=2022, journal="arXiv:2101.00001")
    entry_b = _entry(ckey="completely_different", arxiv_id="2599.99999", title="Neural Nets", authors="Alice Smith and Bob Jones", year=2022, journal="arXiv:2101.00001")
    refs2 = [_ref("2101.00001", "Neural Nets", ["Smith, Alice"], "2022-01-01"), _ref("2101.00002", "Other", ["Z. Lee"], "2019")]
    np.testing.assert_allclose(entry_features(entry_a, refs2), entry_features(entry_b, refs2))


def test_features_listwise_gap_and_rank_ties() -> None:
    entry = _entry(title="Graph Neural Networks")
    idx_gap = FEATURES.index("title_ratio_gap")
    idx_rank = FEATURES.index("title_ratio_rank")
    idx_ratio = FEATURES.index("title_ratio")

    # Single candidate: gap = 0, rank = 1
    single = entry_features(entry, [_ref("2101.00001", "Graph Neural Networks")])
    assert single[0, idx_gap] == 0.0
    assert single[0, idx_rank] == 1.0

    # Tied top candidates share rank 1 (1/1 = 1.0), third gets rank 3 (1/3)
    refs = [
        _ref("2101.00001", "Graph Neural Networks"),
        _ref("2101.00002", "Graph Neural Networks"),
        _ref("2101.00003", "Unrelated Paper"),
    ]
    mat = entry_features(entry, refs)
    assert mat[0, idx_gap] == pytest.approx(0.0)
    assert mat[1, idx_gap] == pytest.approx(0.0)
    assert mat[2, idx_gap] == pytest.approx(mat[2, idx_ratio] - mat[0, idx_ratio])
    assert mat[0, idx_rank] == pytest.approx(1.0)
    assert mat[1, idx_rank] == pytest.approx(1.0)
    assert mat[2, idx_rank] == pytest.approx(1.0 / 3.0)

    # Unique winner has strictly positive gap
    refs_unique = [
        _ref("2101.00001", "Graph Neural Networks"),
        _ref("2101.00002", "Graph Neural"),
    ]
    mat_u = entry_features(entry, refs_unique)
    assert mat_u[0, idx_gap] > 0.0
    assert mat_u[1, idx_gap] == pytest.approx(-mat_u[0, idx_gap])
    assert mat_u[0, idx_rank] == pytest.approx(1.0)
    assert mat_u[1, idx_rank] == pytest.approx(0.5)


def test_training_rows_d5_filtering() -> None:
    train, _, labels = _synthetic_publications()
    X, y = training_rows(train, labels)
    # train_m contributes e1, e2, e3 (matched) + e4 (no_match); e5 (unresolved) skipped -> 4 * 6 = 24
    # train_a contributes e1, e2, e3 (matched); e4 (heuristic_no_match) & e5 (unresolved) skipped -> 3 * 6 = 18
    assert X.shape == (42, len(FEATURES))
    assert y.shape == (42,)
    assert int(y.sum()) == 6  # 3 manual matched + 3 auto matched
    # e4 rows in train_m (rows 18..24) are all-negative
    assert int(y[18:24].sum()) == 0


def test_rank_tie_break_and_padding() -> None:
    ranked = rank([0.5, 0.9, 0.9, 0.2], ["2101.0004", "2101.0002", "2101.0001", "2101.0003"], k=5)
    assert ranked == ["2101.0001", "2101.0002", "2101.0004", "2101.0003", None]
    assert rank([], [], k=5) == [None, None, None, None, None]


def test_select_model_valid_only_determinism_and_ablation() -> None:
    train, valid, labels = _synthetic_publications()

    with pytest.raises(ValueError, match="overlap"):
        select_model(train, [train[0]], labels, default_grid(), seed=42)

    grid = [
        ModelSpec("title_baseline"),
        ModelSpec("logreg", {"C": 0.1}),
        ModelSpec("logreg", {"C": 1.0}),
        ModelSpec("hgb", {"max_iter": 20, "learning_rate": 0.1, "max_leaf_nodes": 15}),
    ]
    sel1 = select_model(train, valid, labels, grid, seed=42)
    sel2 = select_model(train, valid, labels, grid, seed=42)
    assert len(sel1.table) == len(grid)
    assert sel1.best == sel2.best
    assert predict(sel1.ranker, valid) == predict(sel2.ranker, valid)

    # Tie-break on valid MRR chooses earlier spec in grid
    tie_grid = [
        ModelSpec("title_baseline"),
        ModelSpec("logreg", {"C": 0.1}),
        ModelSpec("logreg", {"C": 1.0}),
    ]
    tie_sel = select_model(train, valid, labels, tie_grid, seed=42)
    top_mrr = max(row["valid_mrr_at_5"] for row in tie_sel.table)
    first_best = next(spec for spec, row in zip(tie_grid, tie_sel.table) if row["valid_mrr_at_5"] == top_mrr)
    assert tie_sel.best == first_best

    # Four candidates in each learned family follow the baseline, simpler first
    full_grid = default_grid()
    assert len(full_grid) == 13
    assert [s.kind for s in full_grid] == (
        ["title_baseline"] + ["logreg"] * 4 + ["hgb"] * 4 + ["lambdarank"] * 4
    )

    # predict emits every entry even when a publication has no references
    no_ref_pub = Publication("2501.00099", "m1", (_entry("only", "Title", arxiv_id="2501.00099"),), ())
    preds = predict(sel1.ranker, [no_ref_pub])
    assert preds == {("2501.00099", "only"): [None, None, None, None, None]}

    abl = ablation(train, valid, labels, ModelSpec("logreg", {"C": 1.0}), seed=42)
    assert [row["group"] for row in abl] == list(FEATURE_GROUPS.keys())


def test_save_and_load_model_round_trip(tmp_path) -> None:
    train, valid, labels = _synthetic_publications()
    X_train, y_train = training_rows(train, labels)
    spec = ModelSpec("logreg", {"C": 0.1})
    ranker = Ranker(spec, seed=123).fit(X_train, y_train)

    save_dir = tmp_path / "artifacts"
    save_model(ranker, spec, save_dir, seed=123, extra={"note": "synthetic"})

    cfg = json.loads((save_dir / "model_config.json").read_text(encoding="utf-8"))
    assert cfg["schema"] == MODEL_CONFIG_SCHEMA
    assert cfg["top_k"] == 5
    assert cfg["seed"] == 123
    assert cfg["features"] == list(FEATURES)
    assert cfg["extra"] == {"note": "synthetic"}

    loaded_ranker = joblib.load(save_dir / "model.joblib")
    assert predict(loaded_ranker, valid) == predict(ranker, valid)

    loaded_spec, loaded_seed = load_model_spec(save_dir)
    assert loaded_spec == spec
    assert loaded_seed == 123
    assert load_model_spec(save_dir / "model_config.json") == (spec, 123)

    retrained = Ranker(loaded_spec, seed=loaded_seed).fit(X_train, y_train)
    assert predict(retrained, valid) == predict(ranker, valid)


def test_lambdarank_query_groups_determinism_and_round_trip(
    tmp_path, monkeypatch,
) -> None:
    train, valid, labels = _synthetic_publications()
    x, y, groups = training_rows_with_groups(reversed(train), labels)
    old_x, old_y = training_rows(train, labels)
    np.testing.assert_array_equal(x, old_x)
    np.testing.assert_array_equal(y, old_y)
    np.testing.assert_array_equal(groups, np.repeat(np.arange(7), 6))
    spec = ModelSpec("lambdarank", {"n_estimators": 100, "num_leaves": 15,
                                  "learning_rate": 0.05,
                                  "min_child_samples": 2})
    first = Ranker(spec, seed=123)
    original_fit = first.estimator.fit
    captured = {}

    def capture(fit_x, fit_y, *, group):
        captured.update(x=fit_x.copy(), y=fit_y.copy(), sizes=group)
        return original_fit(fit_x, fit_y, group=group)

    monkeypatch.setattr(first.estimator, "fit", capture)
    first.fit(x, y, groups)
    assert captured["sizes"] == [6] * 6
    # Manual no_match is retained by D5, but contributes no ranking preference.
    keep = groups != 3
    np.testing.assert_array_equal(captured["x"], x[keep])
    np.testing.assert_array_equal(captured["y"], y[keep])
    assert all(sum(chunk) == 1 for chunk in captured["y"].reshape(6, 6))
    params = first.estimator.get_params()
    assert {key: params[key] for key in (
        "objective", "random_state", "n_jobs", "deterministic",
        "force_row_wise", "verbose",
    )} == {"objective": "lambdarank", "random_state": 123, "n_jobs": 1,
           "deterministic": True, "force_row_wise": True, "verbose": -1}
    second = Ranker(spec, seed=123).fit(x, y, groups)
    np.testing.assert_array_equal(first.scores(x), second.scores(x))
    assert np.ptp(first.scores(x)) > 0  # trees learn a nonconstant score
    assert predict(first, valid) == predict(second, valid)
    with pytest.raises(ValueError, match="query group"):
        Ranker(spec).fit(x, y)
    broken = groups.copy()
    broken[-1] = 0
    with pytest.raises(ValueError, match="contiguous"):
        Ranker(spec).fit(x, y, broken)
    # Remove the capture wrapper before serializing the actual estimator.
    monkeypatch.undo()
    save_model(first, spec, tmp_path, seed=123,
               extra={"selection_mode": "groupkfold", "selection_folds": 5})
    assert load_model_spec(tmp_path) == (spec, 123)
    loaded = joblib.load(tmp_path / "model.joblib")
    np.testing.assert_array_equal(loaded.scores(x), first.scores(x))
    cfg = json.loads((tmp_path / "model_config.json").read_text())
    assert cfg["versions"]["lightgbm"] == "4.6.0"
    assert cfg["extra"]["selection_mode"] == "groupkfold"
    rows = ablation(train, valid, labels, spec, seed=123)
    assert len(rows) == len(FEATURE_GROUPS)


def _cv_publications():
    """Replicate TRAIN papers, with distinct publication identities."""
    from dataclasses import replace

    train, valid, labels = _synthetic_publications()
    expanded = []
    expanded_labels = dict(labels)
    for i in range(10):
        source = train[i % 2]
        aid = f"2502.{i:05}"
        expanded.append(Publication(
            aid, source.member,
            tuple({**entry, "arxiv_id": aid} for entry in source.entries),
            tuple({**ref, "arxiv_id": aid} for ref in source.references),
        ))
        for entry in source.entries:
            key = entry["citation_key"]
            expanded_labels[aid, key] = replace(
                labels[source.arxiv_id, key], arxiv_id=aid,
            )
    return expanded, valid, expanded_labels


def test_groupkfold_disjoint_seeded_and_simple_ties() -> None:
    train, valid, labels = _cv_publications()
    folds = publication_folds(train, seed=42)
    def identities(fs):
        return [([p.arxiv_id for p in fit], [p.arxiv_id for p in held])
                for fit, held in fs]

    reversed_folds = publication_folds(list(reversed(train)), 42)
    assert identities(folds) == identities(reversed_folds)
    assert identities(folds) != identities(publication_folds(train, 43))
    seen = []
    for fit, held in folds:
        assert {p.arxiv_id for p in fit}.isdisjoint(p.arxiv_id for p in held)
        assert len(fit) == 8 and len(held) == 2
        seen.extend(p.arxiv_id for p in held)
    assert sorted(seen) == sorted(p.arxiv_id for p in train)
    with pytest.raises(ValueError, match="at least 5"):
        publication_folds(train[:4])
    grid = [ModelSpec("title_baseline"), ModelSpec("logreg", {"C": 0.1}),
            ModelSpec("lambdarank", {"n_estimators": 100, "num_leaves": 15,
                                    "learning_rate": 0.05})]
    first = select_model(train, valid, labels, grid, 42, "groupkfold")
    second = select_model(train, valid, labels, grid, 42, "groupkfold")
    assert first.table == second.table
    assert first.best == grid[0]
    assert {row["selection_mrr_at_5"] for row in first.table} == {1.0}
    for row in first.table:
        assert row["selection_mode"] == "groupkfold"
        reports = row["fold_reports"]
        assert len(reports) == 5
        mean = np.mean([r["mrr_at_5"] for r in reports])
        assert row["selection_mrr_at_5"] == mean
        for report in reports:
            assert set(report["train_publications"]).isdisjoint(
                report["held_publications"]
            )
        assert all(r["denominator"] == 6 for r in reports)
        assert row["denominator"] == 6  # separate VALID report
    # Removing every VALID label cannot change CV scores or the chosen model.
    train_labels = {key: value for key, value in labels.items()
                    if key[0] in {p.arxiv_id for p in train}}
    without_valid = select_model(
        train, valid, train_labels, grid, 42, "groupkfold",
    )
    assert without_valid.best == first.best
    assert [r["selection_mrr_at_5"] for r in without_valid.table] == [1.0] * 3
    assert all(r["denominator"] == 0 for r in without_valid.table)


def test_new_features_handcrafted_cases() -> None:
    idx_jac = FEATURES.index("title_jaccard")
    idx_cont = FEATURES.index("title_containment")
    idx_ngram = FEATURES.index("title_char_ngram")
    idx_part = FEATURES.index("part_mismatch")
    idx_agap = FEATURES.index("author_jaccard_gap")
    idx_arank = FEATURES.index("author_jaccard_rank")

    # 1. Truncated .bbl title: containment == 1.0 while Jaccard penalises heavily
    trunc_entry = _entry(title="Graph Neural Networks")
    trunc_refs = [
        _ref("2101.00001", "Graph Neural Networks for Citation Prediction in Large Graphs"),
        _ref("2101.00002", "Graph Neural Models for Vision"),
    ]
    mat_trunc = entry_features(trunc_entry, trunc_refs)
    assert mat_trunc[0, idx_cont] == pytest.approx(1.0)
    assert mat_trunc[0, idx_jac] == pytest.approx(3.0 / 9.0)
    assert mat_trunc[1, idx_cont] == pytest.approx(2.0 / 3.0)

    # 2. Merged words / missing space: char 3-4-gram cosine stays high despite token mismatch
    merged_entry = _entry(title="GraphNeural Networks for Citations")
    merged_refs = [
        _ref("2101.00001", "Graph Neural Networks for Citations"),
        _ref("2101.00002", "Quantum Mechanics of Black Holes"),
    ]
    mat_merged = entry_features(merged_entry, merged_refs)
    assert mat_merged[0, idx_ngram] > 0.8
    assert mat_merged[0, idx_jac] < 0.6
    assert mat_merged[1, idx_ngram] < 0.15

    # Exact normalised match (with LaTeX stripped) -> char ngram cosine == 1.0
    tex_entry = _entry(title=r"\textbf{Graph Neural} Networks")
    mat_tex = entry_features(tex_entry, [_ref("2101.00001", "Graph Neural Networks")])
    assert mat_tex[0, idx_ngram] == pytest.approx(1.0)

    # 3. Part / Volume mismatch
    part_entry = _entry(title="Quantum Gravity, Part I: Foundations")
    part_refs = [
        _ref("2101.00001", "Quantum Gravity, Part II: Applications"),
        _ref("2101.00002", "Quantum Gravity, Part 1: Foundations"),
        _ref("2101.00003", "Quantum Gravity: Foundations"),
        _ref("2101.00004", "Quantum Gravity, Vol. 2"),
    ]
    mat_part = entry_features(part_entry, part_refs)
    assert mat_part[0, idx_part] == 1.0  # Part I vs Part II
    assert mat_part[1, idx_part] == 0.0  # Part I vs Part 1 (same)
    assert mat_part[2, idx_part] == 0.0  # missing part on ref
    assert mat_part[3, idx_part] == 1.0  # Part 1 vs Vol. 2

    vol_entry = _entry(title="Algebraic Geometry, Vol. 2")
    vol_refs = [
        _ref("2101.00001", "Algebraic Geometry, Volume 3"),
        _ref("2101.00002", "Algebraic Geometry, Volume II"),
    ]
    mat_vol = entry_features(vol_entry, vol_refs)
    assert mat_vol[0, idx_part] == 1.0
    assert mat_vol[1, idx_part] == 0.0

    # Non-part Roman numerals should not trigger part_mismatch
    roman_entry = _entry(title="Type I Superconductors")
    mat_roman = entry_features(roman_entry, [_ref("2101.00001", "Type II Superconductors")])
    assert mat_roman[0, idx_part] == 0.0

    # 4. Missing data -> 0.0 for pairwise new features, gap=0 / rank=1 for single candidate
    empty_mat = entry_features(_entry(title="", authors=[]), [_ref("2101.00001", "", [])])
    assert empty_mat[0, idx_cont] == 0.0
    assert empty_mat[0, idx_ngram] == 0.0
    assert empty_mat[0, idx_part] == 0.0
    assert empty_mat[0, idx_agap] == 0.0
    assert empty_mat[0, idx_arank] == 1.0

    # Short title (< 3 chars) -> char ngram cosine == 0.0
    short_mat = entry_features(_entry(title="AI"), [_ref("2101.00001", "AI")])
    assert short_mat[0, idx_ngram] == 0.0

    # 5. author_jaccard_gap and author_jaccard_rank (unique winner and ties)
    auth_entry = _entry(title="Paper", authors=["Alice Smith", "Bob Jones"])
    auth_refs = [
        _ref("2101.00001", "Paper", ["A. Smith", "B. Jones"]),  # jaccard 1.0
        _ref("2101.00002", "Paper", ["A. Smith", "C. Lee"]),    # jaccard 1/3
        _ref("2101.00003", "Paper", ["D. Brown"]),              # jaccard 0.0
    ]
    mat_auth = entry_features(auth_entry, auth_refs)
    assert mat_auth[0, idx_agap] == pytest.approx(1.0 - 1.0 / 3.0)
    assert mat_auth[1, idx_agap] == pytest.approx(1.0 / 3.0 - 1.0)
    assert mat_auth[2, idx_agap] == pytest.approx(-1.0)
    assert mat_auth[0, idx_arank] == pytest.approx(1.0)
    assert mat_auth[1, idx_arank] == pytest.approx(0.5)
    assert mat_auth[2, idx_arank] == pytest.approx(1.0 / 3.0)

    # Tied top authors
    tied_refs = [
        _ref("2101.00001", "Paper", ["A. Smith", "B. Jones"]),
        _ref("2101.00002", "Paper", ["A. Smith", "B. Jones"]),
        _ref("2101.00003", "Paper", ["D. Brown"]),
    ]
    mat_tied = entry_features(auth_entry, tied_refs)
    assert mat_tied[0, idx_agap] == pytest.approx(0.0)
    assert mat_tied[1, idx_agap] == pytest.approx(0.0)
    assert mat_tied[2, idx_agap] == pytest.approx(-1.0)
    assert mat_tied[0, idx_arank] == pytest.approx(1.0)
    assert mat_tied[1, idx_arank] == pytest.approx(1.0)
    assert mat_tied[2, idx_arank] == pytest.approx(1.0 / 3.0)

    # 6. Never reads citation_key, arxiv_id, or label fields
    entry_with_labels = {
        **_entry(ckey="secret_key_1", arxiv_id="2501.00001", title="Part I: GraphNeural", authors=["A. Smith"]),
        "groundtruth_arxiv_id": "2101.00001",
        "status": "matched",
        "source": "manual",
    }
    entry_clean = _entry(ckey="other_key_9", arxiv_id="2599.99999", title="Part I: GraphNeural", authors=["A. Smith"])
    refs_with_labels = [
        {**_ref("2101.00001", "Part II: Graph Neural", ["A. Smith"]), "target": 1},
        {**_ref("2101.00002", "Part I: Other", ["B. Jones"]), "target": 0},
    ]
    np.testing.assert_allclose(
        entry_features(entry_with_labels, refs_with_labels),
        entry_features(entry_clean, refs_with_labels),
    )


def test_feature_report_auc_and_cli(tmp_path) -> None:
    import csv
    import pyarrow as pa
    import pyarrow.parquet as pq
    from scripts.m3_feature_report import main as report_main
    from scripts.m3_feature_report import mann_whitney_auc, summarize_features

    # Perfect separation -> AUC == 1.0
    assert mann_whitney_auc(np.array([0.1, 0.2, 0.8, 0.9]), np.array([0, 0, 1, 1])) == pytest.approx(1.0)
    # Reversed separation -> AUC == 0.0
    assert mann_whitney_auc(np.array([0.9, 0.8, 0.2, 0.1]), np.array([0, 0, 1, 1])) == pytest.approx(0.0)
    # Constant feature -> AUC == 0.5
    assert mann_whitney_auc(np.array([0.5, 0.5, 0.5, 0.5]), np.array([0, 1, 0, 1])) == pytest.approx(0.5)
    # Partial ties: sorted [0(0), 1(0), 1(1), 2(1)] -> ranks [1, 2.5, 2.5, 4], pos sum = 6.5, U = 3.5 -> 0.875
    assert mann_whitney_auc(np.array([1.0, 2.0, 0.0, 1.0]), np.array([1, 1, 0, 0])) == pytest.approx(0.875)
    # Single class -> None
    assert mann_whitney_auc(np.array([0.1, 0.2]), np.array([0, 0])) is None
    assert mann_whitney_auc(np.array([0.1, 0.2]), np.array([1, 1])) is None

    # Build a minimal run dir with train_pairs.parquet (TRAIN only)
    run_dir = tmp_path / "run_demo"
    (run_dir / "model").mkdir(parents=True)
    n_rows = 6
    x = np.zeros((n_rows, len(FEATURES)), dtype=np.float64)
    y = np.array([1, 0, 0, 1, 0, 0], dtype=np.int8)
    sources = ["manual", "manual", "manual", "auto", "auto", "auto"]
    # Feature 0 (title_exact): perfectly separates positives (1.0) from negatives (0.0)
    x[:, 0] = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    # Feature 1 (title_jaccard): constant 0.5 -> AUC 0.5, coverage 1.0
    x[:, 1] = 0.5
    # Feature 2 (title_ratio): all zero -> AUC 0.5, coverage 0.0

    table = pa.table({
        **{name: x[:, i] for i, name in enumerate(FEATURES)},
        "target": y,
        "source": pa.array(sources, type=pa.string()),
    })
    pq.write_table(table, run_dir / "model" / "train_pairs.parquet")

    assert report_main(["--run", str(run_dir)]) == 0
    json_path = run_dir / "analysis" / "feature_report.json"
    csv_path = run_dir / "analysis" / "feature_report.csv"
    assert json_path.is_file()
    assert csv_path.is_file()

    report = json.loads(json_path.read_text(encoding="utf-8"))
    assert report["partition"] == "train"
    assert report["rebuilt_from_corpus"] is False
    assert report["counts"]["all"] == {"n_pairs": 6, "n_positive": 2, "n_negative": 4}
    assert report["counts"]["manual"] == {"n_pairs": 3, "n_positive": 1, "n_negative": 2}
    assert report["counts"]["auto"] == {"n_pairs": 3, "n_positive": 1, "n_negative": 2}

    te = report["by_feature"]["title_exact"]
    assert te["all"]["auc"] == pytest.approx(1.0)
    assert te["manual"]["auc"] == pytest.approx(1.0)
    assert te["auto"]["auc"] == pytest.approx(1.0)
    assert te["all"]["mean_positive"] == pytest.approx(1.0)
    assert te["all"]["mean_negative"] == pytest.approx(0.0)
    assert te["all"]["coverage"] == pytest.approx(2.0 / 6.0)

    tj = report["by_feature"]["title_jaccard"]
    assert tj["all"]["auc"] == pytest.approx(0.5)
    assert tj["all"]["coverage"] == pytest.approx(1.0)

    tr = report["by_feature"]["title_ratio"]
    assert tr["all"]["auc"] == pytest.approx(0.5)
    assert tr["all"]["coverage"] == pytest.approx(0.0)

    with csv_path.open(encoding="utf-8", newline="") as stream:
        csv_rows = list(csv.DictReader(stream))
    assert len(csv_rows) == len(FEATURES) * 3

    # Direct summarize_features consistency
    direct = summarize_features(x, y, sources, FEATURES)
    assert direct["by_feature"]["title_exact"]["all"]["auc"] == pytest.approx(1.0)
