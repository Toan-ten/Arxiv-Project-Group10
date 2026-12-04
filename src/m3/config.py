"""Run configuration of the group M3 pipeline.

One JSON file describes one snapshot of the four members' input tables, the locked
pools, the manual label sheets and the output root. Relative paths are resolved
against the directory of the JSON file, so the same file works on every machine
that keeps the same layout.

Example (``config/m3_dev_snapshot.example.json``)::

    {
      "snapshot": "m3-dev-2026-11-30",
      "pools": "pools/pools_m3.json",
      "output": "runs",
      "seed": 20261202,
      "members": {
        "24120260": {
          "references": "snapshot/24120260/references",
          "bibtex": "snapshot/24120260/bibtex",
          "manual_labels": ["labels/labels_24120260.csv", "labels/labels_round2_24120260.csv"]
        }
      }
    }

Optional per-member keys ``papers``, ``elements`` and ``hierarchy`` are only needed by
the Hugging Face release step.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

TABLES = ("papers", "references", "elements", "hierarchy", "bibtex")
DEFAULT_SEED = 20261202
ASSIGNED_POSITIONS = 5000  # ID positions per member (config/group10_id_ranges.json)


@dataclass(frozen=True)
class MemberSource:
    """Input tables and the manual label sheet of one member."""

    member: str
    tables: dict[str, Path]
    manual_labels: tuple[Path, ...] = ()  # one or more human label sheets

    @property
    def references(self) -> Path:
        return self.tables["references"]

    @property
    def bibtex(self) -> Path:
        return self.tables["bibtex"]


@dataclass(frozen=True)
class RunConfig:
    """Everything a run reads; the pipeline never looks anywhere else."""

    snapshot: str
    members: dict[str, MemberSource]
    pools: Path
    output: Path
    seed: int = DEFAULT_SEED
    model_config: Path | None = None  # locked model_config.json (retrain without search)
    selection_mode: str = "groupkfold"
    source: Path | None = field(default=None, compare=False)


def _resolve(base: Path, value: str | None) -> Path | None:
    if value in (None, ""):
        return None
    path = Path(value)
    return path if path.is_absolute() else (base / path).resolve()


def load_run_config(path: str | Path) -> RunConfig:
    """Read and validate a run configuration JSON file."""
    path = Path(path).resolve()
    data = json.loads(path.read_text(encoding="utf-8"))
    base = path.parent
    members: dict[str, MemberSource] = {}
    for member, spec in sorted((data.get("members") or {}).items()):
        tables = {name: _resolve(base, spec.get(name)) for name in TABLES if spec.get(name)}
        missing = {"references", "bibtex"} - set(tables)
        if missing:
            raise ValueError(f"Member {member}: missing input table(s) {sorted(missing)}")
        sheets = spec.get("manual_labels") or ()
        sheets = (sheets,) if isinstance(sheets, str) else tuple(sheets)
        members[member] = MemberSource(member, tables, tuple(_resolve(base, s) for s in sheets))
    if not members:
        raise ValueError(f"{path}: no members configured")
    for key in ("snapshot", "pools", "output"):
        if not data.get(key):
            raise ValueError(f"{path}: missing '{key}'")
    selection_mode = data.get("selection_mode", "groupkfold")
    if selection_mode not in ("groupkfold", "valid"):
        raise ValueError(f"Unknown selection_mode: {selection_mode}")
    return RunConfig(
        snapshot=str(data["snapshot"]),
        members=members,
        pools=_resolve(base, data["pools"]),
        output=_resolve(base, data["output"]),
        seed=int(data.get("seed", DEFAULT_SEED)),
        model_config=_resolve(base, data.get("model_config")),
        selection_mode=selection_mode,
        source=path,
    )
