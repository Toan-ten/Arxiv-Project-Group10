"""Group-level candidate rankers, training-pair assembly, model selection, and persistence."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Sequence

import joblib
import lightgbm
import numpy as np
import sklearn
from lightgbm import LGBMRanker
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import GroupKFold
from sklearn.pipeline import Pipeline, make_pipeline
from sklearn.preprocessing import StandardScaler

from src.m3.config import DEFAULT_SEED
from src.m3.data import Publication
from src.m3.evaluate import mrr
from src.m3.features import FEATURE_GROUPS, FEATURES, entry_features
from src.m3.types import EntryId, Label, Source, Status

MODEL_CONFIG_SCHEMA = "m3-model-config-v2"
VALID_KINDS = ("title_baseline", "logreg", "hgb", "lambdarank")


@dataclass(frozen=True)
class ModelSpec:
    """Declarative specification of a ranker family, hyperparameters, and feature subset."""

    kind: str
    params: dict[str, Any] = field(default_factory=dict)
    features: tuple[str, ...] = FEATURES

    def __post_init__(self) -> None:
        if self.kind not in VALID_KINDS:
            raise ValueError(f"Unsupported model kind {self.kind!r}; expected one of {VALID_KINDS}")
        unknown = [f for f in self.features if f not in FEATURES]
        if unknown:
            raise ValueError(f"Unknown feature(s) in ModelSpec: {unknown}")

    @property
    def name(self) -> str:
        if not self.params:
            return self.kind
        args = ", ".join(f"{k}={self.params[k]}" for k in sorted(self.params))
        return f"{self.kind}({args})"


@dataclass(frozen=True)
class Selection:
    """Result of model selection on VALID or publication folds within TRAIN."""

    best: ModelSpec
    ranker: Ranker
    table: list[dict[str, Any]]


def training_rows(
    publications: Iterable[Publication], labels: dict[EntryId, Label],
) -> tuple[np.ndarray, np.ndarray]:
    """Assemble ``(X, y)`` training pairs following decision D5."""
    x, y, _, _ = training_arrays(publications, labels)
    return x, y


def training_rows_with_groups(
    publications: Iterable[Publication], labels: dict[EntryId, Label],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Return D5 pairs plus one contiguous integer query ID per BibTeX entry.

    IDs are metadata for fitting only and never enter the feature matrix.
    """
    x, y, groups, _ = training_arrays(publications, labels)
    return x, y, groups


def training_rows_with_sources(
    publications: Iterable[Publication], labels: dict[EntryId, Label],
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Assemble ``(X, y, sources)`` training pairs following decision D5."""
    x, y, _, sources = training_arrays(publications, labels)
    return x, y, sources


def training_arrays(
    publications: Iterable[Publication], labels: dict[EntryId, Label],
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[str]]:
    """D5 pairs ``(X, y)`` with the query ID and label source of every row."""
    group_blocks: list[np.ndarray] = []
    x_blocks: list[np.ndarray] = []
    y_blocks: list[np.ndarray] = []
    sources: list[str] = []
    for pub in sorted(publications, key=lambda p: p.arxiv_id):
        if not pub.references:
            continue
        ref_ids = pub.reference_ids
        for entry in pub.entries:
            label = labels.get((pub.arxiv_id, entry["citation_key"]))
            if label is None:
                continue
            keep_manual = (
                label.source is Source.MANUAL
                and label.status in (Status.MATCHED, Status.NO_MATCH)
            )
            keep_auto = (
                label.source is Source.AUTO and label.status is Status.MATCHED
            )
            if not (keep_manual or keep_auto):
                continue
            group_blocks.append(
                np.full(len(ref_ids), len(x_blocks), dtype=np.int64)
            )
            x_blocks.append(entry_features(entry, pub.references))
            y_row = (
                [int(rid == label.ref_arxiv_id) for rid in ref_ids]
                if label.status is Status.MATCHED else [0] * len(ref_ids)
            )
            y_blocks.append(np.asarray(y_row, dtype=np.int8))
            sources.extend([label.source.value] * len(ref_ids))
    if not x_blocks:
        return (np.empty((0, len(FEATURES)), dtype=np.float64),
                np.empty(0, dtype=np.int8), np.empty(0, dtype=np.int64), [])
    return (np.vstack(x_blocks).astype(np.float64, copy=False),
            np.concatenate(y_blocks), np.concatenate(group_blocks), sources)


class Ranker:
    """Pointwise or LambdaMART scorer over candidate feature rows."""

    def __init__(self, spec: ModelSpec, seed: int = DEFAULT_SEED) -> None:
        self.spec = spec
        self.seed = int(seed)
        self._indices = [FEATURES.index(name) for name in spec.features]
        self._title_col = spec.features.index("title_ratio") if (spec.kind == "title_baseline" and "title_ratio" in spec.features) else None
        self.estimator: (
            Pipeline | HistGradientBoostingClassifier | LGBMRanker | None
        ) = None
        if spec.kind == "logreg":
            self.estimator = make_pipeline(
                StandardScaler(),
                LogisticRegression(class_weight="balanced", max_iter=1000, random_state=self.seed, **spec.params),
            )
        elif spec.kind == "hgb":
            self.estimator = HistGradientBoostingClassifier(
                random_state=self.seed, **spec.params
            )
        elif spec.kind == "lambdarank":
            params = {
                **spec.params, "objective": "lambdarank",
                "random_state": self.seed, "n_jobs": 1, "deterministic": True,
                "force_row_wise": True, "verbose": -1,
            }
            self.estimator = LGBMRanker(**params)

    def fit(
        self, X: np.ndarray, y: np.ndarray, groups: np.ndarray | None = None,
    ) -> Ranker:
        """Fit full-width rows; LambdaMART needs contiguous query IDs."""
        if self.spec.kind == "title_baseline":
            return self
        if len(X) != len(y):
            raise ValueError(f"Mismatched X ({len(X)}) and y ({len(y)}) lengths")
        if X.shape[1] != len(FEATURES):
            raise ValueError(f"Expected {len(FEATURES)} feature columns, got {X.shape[1]}")
        if len(np.unique(y)) < 2:
            raise ValueError("Training data requires both positive and negative examples")
        assert self.estimator is not None
        if self.spec.kind == "lambdarank":
            if groups is None or len(groups) != len(y):
                raise ValueError(
                    "LambdaMART requires one query group ID per row"
                )
            starts = np.r_[0, np.flatnonzero(groups[1:] != groups[:-1]) + 1]
            if len(np.unique(groups)) != len(starts):
                raise ValueError("Query groups must be contiguous")
            stops = np.r_[starts[1:], len(y)]
            # All-negative entries provide no preference pairs for LambdaRank.
            informative = [slice(a, b) for a, b in zip(starts, stops)
                           if np.any(y[a:b] == 1) and np.any(y[a:b] == 0)]
            if not informative:
                raise ValueError(
                    "LambdaMART requires an informative query group"
                )
            indices = np.concatenate([
                np.arange(q.start, q.stop) for q in informative
            ])
            sizes = [q.stop - q.start for q in informative]
            self.estimator.fit(
                X[indices][:, self._indices], y[indices], group=sizes
            )
        else:
            self.estimator.fit(X[:, self._indices], y)
        return self

    def scores(self, X: np.ndarray) -> np.ndarray:
        """Return candidate match scores for full-width ``FEATURES`` rows."""
        if len(X) == 0:
            return np.empty((0,), dtype=np.float64)
        if X.shape[1] != len(FEATURES):
            raise ValueError(f"Expected {len(FEATURES)} feature columns, got {X.shape[1]}")
        x_sub = X[:, self._indices]
        if self.spec.kind == "title_baseline":
            return np.zeros(len(X), dtype=np.float64) if self._title_col is None else x_sub[:, self._title_col].astype(np.float64, copy=False)
        assert self.estimator is not None
        if self.spec.kind == "lambdarank":
            return np.asarray(
                self.estimator.booster_.predict(x_sub, num_threads=1),
                dtype=np.float64,
            )
        # Logits instead of probabilities: probabilities saturate at 1.0 and create ties.
        return np.asarray(self.estimator.decision_function(x_sub), dtype=np.float64)


def rank(scores: Sequence[float] | np.ndarray, reference_ids: Sequence[str], k: int = 5) -> list[str | None]:
    """Rank distinct ``reference_ids`` by score desc, then ``ref_arxiv_id`` asc, padded with None."""
    if len(scores) != len(reference_ids):
        raise ValueError(f"Length mismatch: {len(scores)} scores vs {len(reference_ids)} reference_ids")
    order = sorted(range(len(reference_ids)), key=lambda i: (-float(scores[i]), str(reference_ids[i])))
    top: list[str | None] = []
    seen: set[str] = set()
    for idx in order:
        rid = reference_ids[idx]
        if rid not in seen:
            seen.add(rid)
            top.append(rid)
            if len(top) == k:
                break
    while len(top) < k:
        top.append(None)
    return top


@dataclass(frozen=True)
class FeatureBlock:
    """Feature rows of every entry of some publications, computed once and reused."""

    X: np.ndarray
    spans: tuple[tuple[EntryId, tuple[str, ...], int, int], ...]
    empty: tuple[EntryId, ...]  # entries of publications without references


def feature_block(publications: Iterable[Publication]) -> FeatureBlock:
    """Compute the candidate feature rows of every entry of ``publications``."""
    blocks: list[np.ndarray] = []
    spans: list[tuple[EntryId, tuple[str, ...], int, int]] = []
    empty: list[EntryId] = []
    offset = 0
    for pub in sorted(publications, key=lambda p: p.arxiv_id):
        ref_ids = pub.reference_ids
        for entry in pub.entries:
            key = (pub.arxiv_id, entry["citation_key"])
            if not ref_ids:
                empty.append(key)
                continue
            blocks.append(entry_features(entry, pub.references))
            spans.append((key, ref_ids, offset, offset + len(ref_ids)))
            offset += len(ref_ids)
    X = np.vstack(blocks) if blocks else np.empty((0, len(FEATURES)), dtype=np.float64)
    return FeatureBlock(X, tuple(spans), tuple(empty))


def predict(ranker: Ranker, publications: Iterable[Publication] | FeatureBlock, *,
            k: int = 5) -> dict[EntryId, list[str | None]]:
    """Produce top-``k`` candidate lists for every BibTeX entry of ``publications``."""
    block = publications if isinstance(publications, FeatureBlock) else feature_block(publications)
    rankings: dict[EntryId, list[str | None]] = {key: [None] * k for key in block.empty}
    if block.spans:
        all_scores = ranker.scores(block.X)
        for key, ref_ids, start, stop in block.spans:
            rankings[key] = rank(all_scores[start:stop], ref_ids, k=k)
    return rankings


def default_grid() -> list[ModelSpec]:
    """Candidate model specifications ordered from simplest to most complex (D6)."""
    grid: list[ModelSpec] = [ModelSpec("title_baseline")]
    grid.extend(ModelSpec("logreg", {"C": c}) for c in (0.01, 0.1, 1.0, 10.0))
    for max_iter in (100, 300):
        for max_leaf_nodes in (15, 31):
            grid.append(ModelSpec("hgb", {"max_iter": max_iter, "learning_rate": 0.1, "max_leaf_nodes": max_leaf_nodes}))
    for n_estimators in (100, 300):
        for num_leaves in (15, 31):
            grid.append(ModelSpec("lambdarank", {
                "n_estimators": n_estimators, "num_leaves": num_leaves,
                "learning_rate": 0.05,
            }))
    return grid


def _prepare_eval_inputs(
    train: list[Publication], valid: list[Publication], labels: dict[EntryId, Label]
) -> tuple[np.ndarray, np.ndarray, np.ndarray, list[EntryId]]:
    overlap = {p.arxiv_id for p in train} & {p.arxiv_id for p in valid}
    if overlap:
        raise ValueError(f"Train and valid publications overlap: {sorted(overlap)[:5]}")
    x_train, y_train, groups = training_rows_with_groups(train, labels)
    valid_keys = [(p.arxiv_id, e["citation_key"]) for p in sorted(valid, key=lambda p: p.arxiv_id) for e in p.entries]
    return x_train, y_train, groups, valid_keys


def publication_folds(
    publications: Sequence[Publication], seed: int = DEFAULT_SEED, k: int = 5,
) -> list[tuple[list[Publication], list[Publication]]]:
    """Split TRAIN into seeded GroupKFold folds with disjoint publications."""
    ordered = sorted(publications, key=lambda p: p.arxiv_id)
    ids = [p.arxiv_id for p in ordered]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate TRAIN publication IDs")
    if len(ids) < k:
        raise ValueError(
            f"GroupKFold requires at least {k} TRAIN publications"
        )
    splitter = GroupKFold(n_splits=k, shuffle=True, random_state=seed)
    return [([ordered[i] for i in fit], [ordered[i] for i in held])
            for fit, held in splitter.split(ids, groups=ids)]


def select_model(
    train: list[Publication],
    valid: list[Publication],
    labels: dict[EntryId, Label],
    grid: Sequence[ModelSpec],
    seed: int = DEFAULT_SEED,
    selection_mode: str = "valid",
) -> Selection:
    """Select by VALID (legacy API) or mean TRAIN GroupKFold MRR@5.

    Grid order resolves ties. VALID never contributes to fold selection;
    each candidate is refit on full TRAIN for its separate VALID report.
    """
    if not grid:
        raise ValueError("Model grid must not be empty")
    if selection_mode not in ("valid", "groupkfold"):
        raise ValueError(f"Unknown selection mode: {selection_mode}")
    x_train, y_train, groups, valid_keys = _prepare_eval_inputs(
        train, valid, labels
    )
    valid_block = feature_block(valid)
    candidate_reports: list[list[dict[str, Any]]] = [[] for _ in grid]
    if selection_mode == "groupkfold":
        for fit, held in publication_folds(train, seed):
            held_ids = {p.arxiv_id for p in held}
            fold_labels = {key: value for key, value in labels.items()
                           if key[0] in held_ids}
            keys = [(p.arxiv_id, e["citation_key"])
                    for p in held for e in p.entries]
            x, y, query_groups = training_rows_with_groups(fit, labels)
            block = feature_block(held)
            for spec, reports in zip(grid, candidate_reports):
                fitted = Ranker(spec, seed).fit(x, y, query_groups)
                report = mrr(predict(fitted, block), fold_labels, keys)
                report["train_publications"] = sorted(p.arxiv_id for p in fit)
                report["held_publications"] = sorted(held_ids)
                reports.append(report)
            del x, y, query_groups, block, fitted
    best_spec = None
    best_ranker = None
    best_score = -1.0
    table: list[dict[str, Any]] = []
    for spec, fold_reports in zip(grid, candidate_reports):
        ranker = Ranker(spec, seed).fit(x_train, y_train, groups)
        report = mrr(predict(ranker, valid_block), labels, valid_keys)
        score = (float(np.mean([r["mrr_at_5"] for r in fold_reports]))
                 if fold_reports else float(report["mrr_at_5"]))
        table.append({
            "name": spec.name, "kind": spec.kind, "params": dict(spec.params),
            "selection_mode": selection_mode, "selection_mrr_at_5": score,
            "fold_reports": fold_reports,
            "valid_mrr_at_5": float(report["mrr_at_5"]),
            "numerator": report["numerator"],
            "denominator": report["denominator"],
            "hits_at": report["hits_at"],
        })
        if best_ranker is None or score > best_score:
            best_score, best_spec, best_ranker = score, spec, ranker
    assert best_spec is not None and best_ranker is not None
    return Selection(best=best_spec, ranker=best_ranker, table=table)


def ablation(
    train: list[Publication],
    valid: list[Publication],
    labels: dict[EntryId, Label],
    spec: ModelSpec,
    seed: int = DEFAULT_SEED,
) -> list[dict[str, Any]]:
    """Measure validation MRR@5 when dropping each feature group in ``FEATURE_GROUPS``."""
    x_train, y_train, groups, valid_keys = _prepare_eval_inputs(
        train, valid, labels
    )
    valid_block = feature_block(valid)
    base_ranker = Ranker(spec, seed=seed).fit(x_train, y_train, groups)
    base_mrr = float(mrr(predict(base_ranker, valid_block), labels, valid_keys)["mrr_at_5"])

    rows: list[dict[str, Any]] = []
    for group, group_feats in FEATURE_GROUPS.items():
        dropped = [f for f in spec.features if f in group_feats]
        kept = tuple(f for f in spec.features if f not in group_feats)
        if not kept:
            rows.append({"group": group, "dropped_features": dropped, "valid_mrr_at_5": 0.0, "delta": -base_mrr, "numerator": 0.0, "denominator": 0})
            continue
        sub_ranker = Ranker(
            ModelSpec(spec.kind, dict(spec.params), kept), seed=seed,
        ).fit(x_train, y_train, groups)
        report = mrr(predict(sub_ranker, valid_block), labels, valid_keys)
        score = float(report["mrr_at_5"])
        rows.append({"group": group, "dropped_features": dropped, "valid_mrr_at_5": score, "delta": score - base_mrr, "numerator": report["numerator"], "denominator": report["denominator"]})
    return rows


def save_model(ranker: Ranker, spec: ModelSpec, directory: str | Path, *, seed: int, extra: dict[str, Any] | None = None) -> None:
    """Persist ``model.joblib`` and locked ``model_config.json`` to ``directory``."""
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    joblib.dump(ranker, out / "model.joblib")
    config = {
        "schema": MODEL_CONFIG_SCHEMA,
        "spec": {"kind": spec.kind, "params": dict(spec.params), "features": list(spec.features)},
        "features": list(spec.features),
        "tie_break": "score desc, ref_arxiv_id asc",
        "top_k": 5,
        "seed": int(seed),
        "versions": {"sklearn": sklearn.__version__, "numpy": np.__version__,
                     "lightgbm": lightgbm.__version__},
        "extra": dict(extra or {}),
    }
    (out / "model_config.json").write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_model_spec(path: str | Path) -> tuple[ModelSpec, int]:
    """Load a locked ``(ModelSpec, seed)`` from ``model_config.json`` or its directory."""
    target = Path(path)
    cfg_path = target / "model_config.json" if target.is_dir() else target
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    if data.get("schema") != MODEL_CONFIG_SCHEMA:
        raise ValueError(f"Unsupported model config schema {data.get('schema')!r}; expected {MODEL_CONFIG_SCHEMA}")
    spec_data = data["spec"]
    spec = ModelSpec(
        kind=spec_data["kind"],
        params=dict(spec_data.get("params") or {}),
        features=tuple(spec_data.get("features") or data["features"]),
    )
    return spec, int(data["seed"])
