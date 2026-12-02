"""Local two-history integration qualification; never a published runtime repin."""
from __future__ import annotations
import argparse
import hashlib
import re
import json
from pathlib import Path
import subprocess
from scripts import m2_b2_coverage as coverage, m2_b2_release as release
from scripts import m2_b2_bbl_audit as native, m2_colab_benchmark as diagnostics
from src.m2 import runner

SELF = "scripts/m2_b2_bbl_qualification.py"
PARENTS = {"b2": "ccd841c857537f750eec4a835959cfec49ad3967",
           "bbl": "4e02707351a097b8e4f3e19d9a2148de0b188af5"}

def _git_bytes(*args):
    return subprocess.check_output(["git", "-c", "safe.directory="+release.REPO.as_posix(),
                                    "-C", str(release.REPO), *args])

def _git(*args):
    return _git_bytes(*args).decode("utf8").strip()

def published_snapshot(commit, paths):
    """Read genuine immutable Git blobs without claiming current compatibility."""
    if not re.fullmatch(r"[0-9a-f]{40}", commit or ""):
        raise ValueError("Published context needs an exact commit SHA")
    _git("cat-file", "-e", commit + "^{commit}")
    blobs = {rel: hashlib.sha256(_git_bytes("show", commit+":"+rel)).hexdigest() for rel in paths}
    current = release.inventory(release.REPO, paths)
    return dict(commit=commit, source_sha256=blobs, matches_current_bytes=current==blobs,
                context="historical_published", candidate_compatibility_claim=False)

def _integration_identity():
    head = _git("rev-parse", "HEAD")
    try:
        merge_head = _git("rev-parse", "MERGE_HEAD")
    except subprocess.CalledProcessError:
        lineage = _git("rev-list", "--parents", "-n", "1", "HEAD").split()
        if lineage != [head, PARENTS["b2"], PARENTS["bbl"]]:
            raise ValueError("Integration parent identity differs; requalification required")
        return head, dict(PARENTS), "committed_two_parent_merge"
    parents = dict(b2=head, bbl=merge_head)
    if parents != PARENTS:
        raise ValueError("Integration parent identity differs; requalification required")
    return head, parents, "uncommitted_two_history_merge"

def candidate_profile():
    """Hash real bytes and both merge parents, independently of published pins."""
    head, parents, context = _integration_identity()
    value = coverage.candidate_profile()
    if value["base_commit"] != head:
        raise ValueError("Git HEAD changed during integration snapshot")
    helpers = { *value["helper_files"], SELF, "scripts/m2_colab_export.py",
                "scripts/m2_colab_benchmark.py", "scripts/m2_colab_recovery.py" }
    value.update(workflow="b2-bbl-integration-qualification-v1", integration_parents=parents,
                 helper_files=release.inventory(release.REPO, sorted(helpers)),
                 context=context, production_release=False)
    return value

def freeze_candidate(path):
    path = coverage.archive.no_links(path).resolve()
    if path.is_relative_to(release.REPO.resolve()):
        raise ValueError("Qualification profile must remain outside the repository")
    value = candidate_profile()
    release.publish(path, runner.encoded(value))
    return value

def verify_candidate(path):
    value = native.read(path)
    if value != candidate_profile():
        raise ValueError("Integration source/helper/parent profile differs")
    return value

def audit_native_attempt(attempt, rows, *, expected_parser_commit):
    """Keep all strict checks; attach the existing typed diagnostic on mismatch."""
    try:
        return native.audit_attempt(attempt, rows, runner, expected_parser_commit=expected_parser_commit)
    except ValueError as exc:
        if str(exc) == "Attempt differs from checkpoints":
            try:
                note = diagnostics.attempt_mismatch_diagnostic(attempt, rows)
                exc.add_note("Audit mismatch: " + json.dumps(note, ensure_ascii=False, sort_keys=True))
            except (OSError, ValueError, TypeError, KeyError) as error:
                exc.add_note("Audit mismatch diagnostic unavailable: " + type(error).__name__)
        raise

def audit_candidate(attempt, rows, profile):
    value = verify_candidate(profile)
    if attempt["provenance"]["parser_fingerprint"] != value["parser_fingerprint"]:
        raise ValueError("Native parser fingerprint differs from integration profile")
    return audit_native_attempt(attempt, rows, expected_parser_commit=value["base_commit"])

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["freeze", "verify"])
    parser.add_argument("profile", type=Path)
    args = parser.parse_args()
    value = freeze_candidate(args.profile) if args.action == "freeze" else verify_candidate(args.profile)
    print(json.dumps(dict(verified=True, production_release=False,
                         parser_fingerprint=value["parser_fingerprint"],
                         integration_parents=value["integration_parents"]), indent=2))

if __name__ == "__main__":
    main()
