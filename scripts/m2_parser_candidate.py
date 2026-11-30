"""Local Parser B qualification only; never a production/legacy migration gate.

The manifest pins reviewed source bytes, not a nonexistent release commit.
Parser A's published runtime and legacy compatibility guards remain unchanged.
"""
from __future__ import annotations

import json
from pathlib import Path
import subprocess

from scripts import m2_colab_recovery as recovery
from src.m2 import runner


def verify_candidate(repo, manifest_path):
    repo = Path(repo).resolve()
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf8"))
    if (manifest.get("format_version") != 1 or manifest.get("status") != "uncommitted_candidate"
            or manifest.get("allow_a_checkpoint_reuse") is not False
            or manifest.get("candidate") != "parser-b-local-rc1"):
        raise ValueError("Unsupported candidate identity; no legacy checkpoint reuse")
    if Path(runner.__file__).resolve() != repo / "src/m2/runner.py":
        raise ValueError("Candidate parser imported from another checkout")
    head = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    if head != manifest["base_commit"]:
        raise ValueError("Candidate base differs; explicit requalification required")
    actual = {p.relative_to(repo).as_posix(): recovery.sha(p)
              for p in sorted((repo / "src/m2").glob("*.py"))}
    if actual != manifest["source_files"] or recovery.fingerprint(repo) != manifest["parser_fingerprint"]:
        raise ValueError("Candidate source bytes/fingerprint differ")
    helpers = {name: recovery.sha(repo / name) for name in (
        "scripts/m2_colab_recovery.py", "scripts/m2_colab_export.py",
        "scripts/m2_parser_candidate.py")}
    if helpers != manifest.get("qualification_helpers"):
        raise ValueError("Candidate qualification helper bytes differ")
    return dict(candidate=manifest["candidate"], base_commit=head,
                parser_fingerprint=manifest["parser_fingerprint"],
                manifest_sha256=recovery.sha(manifest_path), development_only=True,
                production_release_commit=None, allow_a_checkpoint_reuse=False)


def audit_candidate_attempt(attempt, rows, repo, manifest_path):
    """Re-audit all native evidence; no A/B cache or publication union mixing."""
    identity = verify_candidate(repo, manifest_path)
    normalized = json.loads(runner.encoded(attempt))
    definition = recovery.read(Path(normalized["run_root"]) / "definition.json")
    if (definition["parser_fingerprint"] != identity["parser_fingerprint"]
            or normalized["provenance"]["parser_fingerprint"] != identity["parser_fingerprint"]):
        raise ValueError("Foreign parser attempt; never reuse A checkpoints for B")
    expected = [[a, owner, version] for a, owner, version, _, _ in rows]
    if definition["selection"] != expected:
        raise ValueError("Candidate selection differs")
    # Frozen strict verifier checks full checkpoint/Parquet equality, provenance,
    # checksums and citation evidence in the owning version. Never suppress errors.
    result = recovery.audit_attempt(normalized, rows, runner,
                                    expected_parser_commit=identity["base_commit"])
    if verify_candidate(repo, manifest_path) != identity:
        raise ValueError("Candidate changed during audit")
    return dict(result, candidate_identity=identity)
