"""Read verified, publication-bound M1 BBL evidence without modifying the corpus."""
from __future__ import annotations

import hashlib
import json
import re
import tarfile
from pathlib import Path, PurePosixPath

from ..bbl_handling import BblConversionError, validate_bbl_source_policy
from ..id_ranges import arxiv_id_to_folder_key
from .latex import BblIntegrityError, ParseError, safe_path

MAX_ARTIFACT_FILES = 500000
MAX_ARTIFACT_BYTES = 20 * 1024 * 1024 * 1024


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _verify_and_extract_bbl_archive(archive: Path, destination: Path, staged_hashes: dict[str, str]) -> None:
    """Verify cohort_XXXX_bbl_artifacts.tar.gz (+ .manifest.json + .tar.gz.sha256) and extract safely."""
    if archive.is_symlink() or not archive.is_file():
        raise BblIntegrityError(f"Missing or unsafe BBL artifact archive: {archive}")
    sidecar = archive.with_name(archive.name + ".sha256")
    manifest_name = (archive.name[:-len(".tar.gz")] + ".manifest.json"
                     if archive.name.endswith(".tar.gz") else archive.stem + ".manifest.json")
    manifest_path = archive.with_name(manifest_name)
    if (sidecar.is_symlink() or not sidecar.is_file()
            or manifest_path.is_symlink() or not manifest_path.is_file()):
        raise BblIntegrityError(f"Missing BBL artifact manifest/sha256 sidecar for {archive.name}")
    parts = sidecar.read_text(encoding="utf-8-sig").strip().split()
    actual_sha = _sha256_bytes(archive.read_bytes())
    if (len(parts) != 2 or parts[1].lstrip("*") != archive.name
            or not re.fullmatch(r"[0-9a-f]{64}", parts[0]) or parts[0] != actual_sha):
        raise BblIntegrityError(f"BBL artifact archive checksum mismatch: {archive.name}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise BblIntegrityError(f"Invalid BBL artifact manifest: {manifest_path.name}") from exc
    files = manifest.get("files")
    if (manifest.get("archive_filename") != archive.name
            or manifest.get("archive_sha256") != actual_sha
            or not isinstance(files, dict)
            or manifest.get("file_count") != len(files)
            or any(not isinstance(k, str) or not isinstance(v, str)
                   or not re.fullmatch(r"[0-9a-f]{64}", v) for k, v in files.items())):
        raise BblIntegrityError(f"BBL artifact manifest mismatch: {manifest_path.name}")
    extracted = {}
    total_bytes = 0
    with tarfile.open(archive, "r:gz") as stream:
        for member in stream:
            relative = PurePosixPath(member.name)
            if (relative.is_absolute() or ".." in relative.parts or "\\" in member.name
                    or ":" in member.name or "\x00" in member.name or not relative.parts
                    or any(part in {"", ".", ".."} or part.startswith(".") for part in relative.parts)):
                raise BblIntegrityError(f"Unsafe BBL artifact archive path: {member.name}")
            if member.isdir():
                continue
            if not member.isfile() or member.name in extracted:
                raise BblIntegrityError(f"Link/special/duplicate BBL artifact member: {member.name}")
            total_bytes += member.size
            if len(extracted) >= MAX_ARTIFACT_FILES or total_bytes > MAX_ARTIFACT_BYTES:
                raise BblIntegrityError("BBL artifact archive exceeds safety budget")
            handle = stream.extractfile(member)
            if handle is None:
                raise BblIntegrityError(f"Unreadable BBL artifact member: {member.name}")
            with handle:
                data = handle.read()
            if len(data) != member.size:
                raise BblIntegrityError(f"BBL artifact member size mismatch: {member.name}")
            member_sha = _sha256_bytes(data)
            if files.get(member.name) != member_sha:
                raise BblIntegrityError(f"BBL artifact member checksum mismatch: {member.name}")
            if member.name in staged_hashes and staged_hashes[member.name] != member_sha:
                raise BblIntegrityError(f"Conflicting BBL artifact member across archives: {member.name}")
            target = safe_path(destination, member.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                target.write_bytes(data)
            extracted[member.name] = member_sha
            staged_hashes[member.name] = member_sha
    if set(extracted) != set(files):
        raise BblIntegrityError(f"BBL artifact archive contents differ from manifest: {archive.name}")


def stage_bbl_artifacts(sources, staging_dir: Path) -> tuple[Path, str]:
    """Verify external BBL artifact archives/directories and stage them read-only for a run."""
    items = [sources] if isinstance(sources, (str, Path)) else list(sources)
    if not items:
        raise BblIntegrityError("Empty BBL artifact source list")
    staging_dir = Path(staging_dir).resolve()
    staging_dir.mkdir(parents=True, exist_ok=True)
    staged_hashes: dict[str, str] = {}
    resolved_dirs: list[Path] = []
    for raw in items:
        source = Path(raw).resolve()
        if source.is_symlink() or not source.exists():
            raise BblIntegrityError(f"Missing or unsafe BBL artifact source: {raw}")
        if source.is_file():
            if not source.name.endswith(".tar.gz"):
                raise BblIntegrityError(f"Unsupported BBL artifact file: {source.name}")
            _verify_and_extract_bbl_archive(source, staging_dir, staged_hashes)
            continue
        if not source.is_dir():
            raise BblIntegrityError(f"Invalid BBL artifact source: {source}")
        archives = sorted(p for p in source.iterdir()
                          if p.name.endswith("_bbl_artifacts.tar.gz") and p.is_file())
        if archives:
            for archive in archives:
                _verify_and_extract_bbl_archive(archive, staging_dir, staged_hashes)
            continue
        # Extracted directory (e.g. bbl-exception-v1/)
        dir_files = 0
        for path in sorted(source.rglob("*")):
            if path.is_symlink():
                raise BblIntegrityError(f"Symlink in BBL artifact directory: {path}")
            if not path.is_file():
                continue
            dir_files += 1
            rel = path.relative_to(source).as_posix()
            file_sha = _sha256_bytes(path.read_bytes())
            if rel in staged_hashes and staged_hashes[rel] != file_sha:
                raise BblIntegrityError(f"Conflicting BBL artifact file across inputs: {rel}")
            staged_hashes[rel] = file_sha
        if dir_files == 0:
            raise BblIntegrityError(f"No BBL artifacts found in directory: {source}")
        resolved_dirs.append(source)
    if len(resolved_dirs) == 1 and not any(staging_dir.iterdir()):
        fingerprint = _sha256_bytes(json.dumps(staged_hashes, sort_keys=True).encode("utf-8"))
        return resolved_dirs[0], fingerprint
    for source in resolved_dirs:
        for path in sorted(source.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(source).as_posix()
            target = safe_path(staging_dir, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                target.write_bytes(path.read_bytes())
    fingerprint = _sha256_bytes(json.dumps(staged_hashes, sort_keys=True).encode("utf-8"))
    return staging_dir, fingerprint


def verified_bbl_artifacts(version_root, arxiv_id, version, *, artifact_root=None):
    """Resolve the existing Safe-Plus staging root or external M1 artifact root using per-file index.

    ``<paper>/bbl`` is the default staging root when ``artifact_root`` is omitted.
    Keep all paths from M1's index below it; a tar/zip download hash cannot replace
    ``bbl_sha256``. The index may retain M1's <paper-key>/vN prefix or be staged as vN.
    Neither placement permits a different publication/version's evidence.
    """
    paper = version_root.parent
    try:
        local_root = safe_path(paper, "bbl")
        if artifact_root is None:
            resolved_root = local_root
            if not resolved_root.exists():
                manifest_path = paper / "manifest.json"
                if manifest_path.is_file() and isinstance(arxiv_id, str) and type(version) is int and version >= 1:
                    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                    policy = (manifest.get("versions", {}).get(f"v{version}", {}) or {}).get("bbl_policy")
                    if (isinstance(policy, dict) and policy.get("index_path")
                            and any(item.get("status") != "retained_conversion_failed"
                                    for item in policy.get("items", []))):
                        raise BblIntegrityError("External BBL artifact root is missing")
                return {}
            if not resolved_root.is_dir():
                raise BblIntegrityError("BBL artifact root is not a directory")
        else:
            if local_root.exists():
                raise BblIntegrityError("Ambiguous dual BBL artifact roots for paper")
            resolved_root = Path(artifact_root)
            if resolved_root.is_symlink() or not resolved_root.is_dir():
                raise BblIntegrityError("External BBL artifact root is missing or unsafe")
        if not isinstance(arxiv_id, str) or type(version) is not int or version < 1:
            raise BblIntegrityError("External BBL requires expected arXiv ID/version")
        name = f"v{version}"
        if version_root.name != name:
            raise BblIntegrityError("External BBL version directory mismatch")
        manifest = json.loads(safe_path(paper, "manifest.json").read_text(encoding="utf-8"))
        metadata = json.loads(safe_path(paper, "metadata.json").read_text(encoding="utf-8"))
        owner = manifest.get("mssv")
        if (not isinstance(owner, str) or not owner
                or any(obj.get("contract_version") != 2 or obj.get("arxiv_id") != arxiv_id
                       or obj.get("mssv") != owner for obj in (manifest, metadata))):
            raise BblIntegrityError("External BBL metadata/manifest identity mismatch")
        record = manifest["versions"][name]
        files, hashes = record["files"], record["file_checksums"]
        if (record.get("status") != "success" or not isinstance(files, list)
                or not isinstance(hashes, dict) or not hashes or set(files) != set(hashes)
                or {p.relative_to(version_root).as_posix() for p in version_root.rglob("*")
                    if p.is_file()} != set(files)):
            raise BblIntegrityError("External BBL source manifest mismatch")
        for file in files:
            source = safe_path(version_root, file)
            if hashlib.sha256(source.read_bytes()).hexdigest() != hashes[file]:
                raise BblIntegrityError("External BBL source checksum mismatch: " + file)
        policy = record.get("bbl_policy")
        if not isinstance(policy, dict) or not policy.get("index_path"):
            # M1 recorded no bibliography for this version at all. That is an absence
            # of evidence, not invalid evidence: the version must keep its own failure
            # (for example missing citations) instead of an integrity error, otherwise
            # carrying artefacts would make results worse than carrying none.
            return {}
        # Validate exact paths before the M1 validator; include Windows drive/ADS
        # syntax and symlink ancestors, not just POSIX traversal.
        prefix = {name, arxiv_id_to_folder_key(arxiv_id) + "/" + name}
        index_path = policy.get("index_path")
        if not isinstance(index_path, str) or index_path not in {p + "/index.json" for p in prefix}:
            raise BblIntegrityError("External BBL index path is not bound to this version")
        safe_path(resolved_root, index_path)
        entries = policy.get("items")
        if not isinstance(entries, list):
            raise BblIntegrityError("Invalid external BBL policy items")
        candidates = {}
        for item in entries:
            bbl_path = item["bbl_path"]
            safe_path(version_root, bbl_path)
            if item.get("status") == "retained_conversion_failed":
                continue  # The original is already inside the version, not external.
            evidence = item.get("source_evidence_path")
            if not isinstance(evidence, str) or evidence not in {
                    p + "/source_bbl/" + bbl_path for p in prefix}:
                raise BblIntegrityError("External BBL evidence path is not bound to this paper/version")
            source = safe_path(resolved_root, evidence)
            derived = item.get("derived_bib_path")
            if derived is not None:
                if derived not in {p + "/derived_bib/" + filename
                                   for p in prefix for filename in
                                   (bbl_path + ".bib", Path(bbl_path).with_suffix(".bib").as_posix())}:
                    raise BblIntegrityError("External BBL derived path is not bound to this paper/version")
                safe_path(resolved_root, derived)
            candidates[source] = dict(bbl_path=bbl_path, sha256=item.get("bbl_sha256"),
                                      source_evidence_path=evidence)
        validation = validate_bbl_source_policy(
            version_root, files, policy, artifact_root=resolved_root,
            mssv=owner, arxiv_id=arxiv_id, version=name)
        if validation["status"] != "verified":
            raise BblIntegrityError("External BBL evidence is not verified")
        return candidates
    except BblIntegrityError:
        raise
    except (BblConversionError, ParseError, OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise BblIntegrityError("External BBL verification failed: " + str(exc)) from exc
