"""Kiểm kê archive cohort: dọn tệp tạm mồ côi và kiểm payload tar so với manifest."""

from __future__ import annotations

import hashlib
import json
import os
import re
import tarfile
from pathlib import Path, PurePosixPath
from typing import (
    Any,
    Dict,
    List,
    Set,
)

from src.m1.runtime.cohort import cohort_pairs
from src.m1.storage.corpus import arxiv_id_to_folder_key
from src.m1.storage.safe_io import _inspect_path


def _is_pid_alive(pid: int) -> bool:
    """Return True if a process with given PID is active or cannot be confirmed dead.

    Fail-safe policy:
    - PID <= 0 is invalid and cannot be confirmed dead (returns True to protect files).
    - Only confirmed ESRCH (No such process) returns False (confirmed dead).
    - EPERM, EACCES, or any other OS/probing error returns True (assumed alive / preserved).
    """
    import errno
    if not isinstance(pid, int) or pid <= 0:
        return True
    try:
        os.kill(pid, 0)
        return True
    except OSError as err:
        if err.errno == errno.ESRCH:
            return False
        # EPERM, EACCES hoặc lỗi hệ điều hành khác: an toàn khi giả định tiến trình còn sống
        return True
    except Exception:
        # Lỗi ngoài dự kiến: an toàn khi giả định tiến trình còn sống
        return True


def cleanup_orphaned_archive_tmp(
    directory: Path,
    archive_name: str,
) -> List[Path]:
    """Safely clean up orphaned temporary files for archive_name in directory.

    Guarantees:
    - Files with active PIDs are preserved.
    - Files with unparseable/unknown PID patterns are preserved (fail-safe).
    - Files with PID <= 0 are preserved (fail-safe).
    - Probing with permission denied (EPERM, EACCES) or unknown errors preserves files (fail-safe).
    - Only files belonging to confirmed dead PIDs (ESRCH) are removed.
    """
    removed: List[Path] = []
    try:
        for orphan in directory.glob(f".{archive_name}.*.tmp"):
            if not orphan.is_file():
                continue
            m = re.search(r"\.pid_(\d+)_", orphan.name)
            if not m:
                # PID không rõ hoặc không thể xác định: giữ lại để an toàn
                continue
            try:
                orphan_pid = int(m.group(1))
            except (ValueError, TypeError):
                continue
            if orphan_pid <= 0 or _is_pid_alive(orphan_pid):
                # PID không hợp lệ, tiến trình đang chạy hoặc chưa xác nhận đã dừng: không xóa
                continue
            try:
                orphan.unlink()
                removed.append(orphan)
            except OSError:
                pass
    except Exception:
        pass
    return removed


def audit_cohort_archive_payload(
    archive_path: Path,
    number: int,
    *,
    require_full: bool = True,
) -> Dict[str, Any]:
    """Audit the internal members and files of a cohort archive.

    Verifies:
    1. Safe members: no symlinks, hardlinks, device nodes, fifos, absolute paths, traversal, unsafe characters.
    2. Paper top folders belong strictly to expected cohort members.
    3. Every paper folder has valid manifest.json with matching MSSV and arxiv_id.
    4. Complete papers have metadata.json and references.json as valid JSON files in tar.
    5. Version files match file_checksums with SHA-256 computation on extracted bytes.
    6. no_tex_source contract is enforced (no .tex files, only .bib/.bbl, 0 kept bytes if empty).
    7. success versions contain at least one .tex file.
    8. Zero unmanaged files exist in any paper directory.
    9. not_found papers have valid empty version contract and only the standard
       manifest/metadata/references checkpoint files.
    """
    pairs = cohort_pairs(number)
    expected_folders = {arxiv_id_to_folder_key(aid): (mssv, aid) for mssv, aid in pairs}

    try:
        is_l, _, is_f = _inspect_path(archive_path)
        if is_l or not is_f:
            raise ValueError(f"Cohort archive not found or invalid: {archive_path}")
    except (FileNotFoundError, OSError) as e:
        raise ValueError(f"Cohort archive not found or invalid: {e}") from e

    tar_folders: Set[str] = set()
    manifests_in_tar: Dict[str, dict] = {}
    tar_members_map: Dict[str, tarfile.TarInfo] = {}
    files_by_paper: Dict[str, Set[PurePosixPath]] = {}

    try:
        with tarfile.open(archive_path, "r:gz") as tar:
            for m in tar.getmembers():
                if m.issym() or m.islnk() or m.isdev() or m.isfifo():
                    raise ValueError(f"Special files not allowed in backup: {m.name}")
                if not (m.isfile() or m.isdir()):
                    raise ValueError(f"Unrecognized member type in backup: {m.name}")
                p = PurePosixPath(m.name)
                if p.is_absolute() or m.name.startswith("/") or m.name.startswith("\\"):
                    raise ValueError(f"Unsafe archive member: {m.name}")
                if ".." in p.parts or "." in p.parts:
                    raise ValueError(f"Unsafe archive member: {m.name}")
                if len(p.parts) == 0:
                    continue
                if ":" in p.parts[0] or "\\" in m.name:
                    raise ValueError(f"Unsafe characters in archive member path: {m.name}")
                top = p.parts[0]
                if top not in expected_folders:
                    raise ValueError(f"Foreign folder in cohort archive: {top}")
                tar_folders.add(top)
                tar_members_map[m.name] = m
                if m.isfile():
                    files_by_paper.setdefault(top, set()).add(p)
                if len(p.parts) == 2 and p.parts[1] == "manifest.json" and m.isfile():
                    f = tar.extractfile(m)
                    if f is None:
                        raise ValueError(f"Cannot read manifest.json inside archive for {top}")
                    try:
                        manifests_in_tar[top] = json.loads(f.read().decode("utf-8"))
                    except Exception as e:
                        raise ValueError(f"Corrupted manifest.json in archive for {top}: {e}")

            if require_full and tar_folders != set(expected_folders.keys()):
                missing = set(expected_folders.keys()) - tar_folders
                extra = tar_folders - set(expected_folders.keys())
                raise ValueError(
                    f"Tar members mismatch expected cohort folders: missing={sorted(missing)}, extra={sorted(extra)}"
                )

            found_m1_complete = 0
            confirmed_not_found = 0
            legacy_bbl_found = False
            included_ids: List[str] = []
            omitted: List[Dict[str, str]] = []

            for folder_name, (mssv, aid) in expected_folders.items():
                if folder_name not in tar_folders:
                    if require_full:
                        raise ValueError(f"Missing expected paper {aid} ({folder_name})")
                    omitted.append({"arxiv_id": aid, "reason": "missing_from_archive"})
                    continue

                p_man = manifests_in_tar.get(folder_name)
                if p_man is None:
                    raise ValueError(f"Missing manifest.json inside archive for paper {aid} ({folder_name})")
                if p_man.get("arxiv_id") != aid or p_man.get("mssv") != mssv:
                    raise ValueError(f"Identity mismatch in manifest for {aid}")

                managed_files_for_paper = {"manifest.json"}
                disc_st = p_man.get("discovery_status")
                if disc_st == "found":
                    if p_man.get("version_status") != "resolved":
                        raise ValueError(f"Paper {aid} version_status is '{p_man.get('version_status')}', not resolved")
                    if p_man.get("metadata_status") != "complete":
                        raise ValueError(f"Paper {aid} metadata_status is '{p_man.get('metadata_status')}', not complete")

                    meta_rel = f"{folder_name}/metadata.json"
                    if meta_rel not in tar_members_map or not tar_members_map[meta_rel].isfile():
                        raise ValueError(f"Paper {aid} missing metadata.json inside archive")
                    f_meta = tar.extractfile(tar_members_map[meta_rel])
                    if f_meta is None:
                        raise ValueError(f"Cannot read metadata.json for paper {aid}")
                    try:
                        meta_payload = json.loads(f_meta.read().decode("utf-8"))
                        if not isinstance(meta_payload, dict):
                            raise ValueError("metadata.json must be a JSON object")
                    except Exception as exc:
                        raise ValueError(f"Corrupted metadata.json for paper {aid}: {exc}")
                    managed_files_for_paper.add("metadata.json")

                    if p_man.get("references_status") != "complete":
                        raise ValueError(f"Paper {aid} references_status is '{p_man.get('references_status')}', not complete")

                    ref_rel = f"{folder_name}/references.json"
                    if ref_rel not in tar_members_map or not tar_members_map[ref_rel].isfile():
                        raise ValueError(f"Paper {aid} missing references.json inside archive")
                    f_ref = tar.extractfile(tar_members_map[ref_rel])
                    if f_ref is None:
                        raise ValueError(f"Cannot read references.json for paper {aid}")
                    try:
                        ref_payload = json.loads(f_ref.read().decode("utf-8"))
                        if not isinstance(ref_payload, dict):
                            raise ValueError("references.json must be a JSON object")
                    except Exception as exc:
                        raise ValueError(f"Corrupted references.json for paper {aid}: {exc}")
                    managed_files_for_paper.add("references.json")

                    st = p_man.get("status")
                    if st not in {"complete", "complete_with_no_tex", "complete_with_withdrawn"}:
                        raise ValueError(f"Paper {aid} status is '{st}', not in complete states")

                    versions = p_man.get("versions", {})
                    if not isinstance(versions, dict) or not versions:
                        raise ValueError(f"Paper {aid} has empty or non-dict versions")

                    has_any_tex_file = False
                    has_any_no_tex_version = False
                    has_any_withdrawn_version = False

                    for v_name, v_data in versions.items():
                        if not isinstance(v_data, dict):
                            raise ValueError(f"Paper {aid} version {v_name} is not a dictionary")
                        v_st = v_data.get("status")
                        if v_st not in {"success", "no_tex_source", "withdrawn_version"}:
                            raise ValueError(f"Paper {aid} version {v_name} status '{v_st}' is not terminal")

                        checksums = v_data.get("file_checksums") or {}
                        v_files = v_data.get("files") or []
                        all_v_files = set(checksums.keys()) | set(v_files)
                        bbl_policy = v_data.get("bbl_policy")
                        if (bbl_policy is None
                                and any(PurePosixPath(name).suffix.lower() == ".bbl"
                                        for name in v_files)):
                            legacy_bbl_found = True
                        if bbl_policy is not None:
                            if (not isinstance(bbl_policy, dict)
                                    or bbl_policy.get("policy_version") != "bbl-exception-v1"
                                    or bbl_policy.get("status") != "complete"
                                    or not isinstance(bbl_policy.get("items"), list)):
                                raise ValueError(f"Paper {aid} has an invalid BBL policy in {v_name}")
                            decisions = bbl_policy["items"]
                            decision_names = [
                                item.get("bbl_path") for item in decisions if isinstance(item, dict)
                            ]
                            if (len(decision_names) != len(decisions)
                                    or any(not isinstance(name, str) for name in decision_names)
                                    or len(decision_names) != len(set(decision_names))):
                                raise ValueError(f"Paper {aid} has invalid BBL decisions in {v_name}")
                            retained_bbls = set()
                            for item in decisions:
                                name = item["bbl_path"]
                                digest = item.get("bbl_sha256")
                                if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
                                    raise ValueError(f"Paper {aid} has an invalid BBL checksum in {v_name}")
                                decision = item.get("status")
                                if decision == "retained_conversion_failed":
                                    retained_bbls.add(name)
                                    if checksums.get(name) != digest or name not in v_files:
                                        raise ValueError(f"Retained BBL checksum mismatch for {aid}/{v_name}/{name}")
                                elif decision in {
                                    "removed_bib_present", "removed_bibitem_in_tex", "converted_and_removed",
                                }:
                                    if name in all_v_files:
                                        raise ValueError(f"Removed BBL remains in corpus: {aid}/{v_name}/{name}")
                                    if not isinstance(item.get("source_evidence_path"), str):
                                        raise ValueError(f"Missing BBL source evidence path for {aid}/{v_name}/{name}")
                                    if decision == "converted_and_removed":
                                        if (not isinstance(item.get("derived_bib_path"), str)
                                                or not isinstance(item.get("derived_bib_sha256"), str)
                                                or type(item.get("entry_count")) is not int
                                                or item["entry_count"] < 1):
                                            raise ValueError(f"Missing derived BibTeX evidence for {aid}/{v_name}/{name}")
                                else:
                                    raise ValueError(f"Unknown BBL decision for {aid}/{v_name}/{name}")
                            actual_bbls = {
                                name for name in v_files
                                if PurePosixPath(name).suffix.lower() == ".bbl"
                            }
                            if retained_bbls != actual_bbls:
                                raise ValueError(f"BBL policy does not account for corpus files in {aid}/{v_name}")

                        if v_st == "withdrawn_version":
                            has_any_withdrawn_version = True
                            if all_v_files:
                                raise ValueError(f"Paper {aid} withdrawn_version in {v_name} must have empty files")
                            if checksums:
                                raise ValueError(f"Paper {aid} withdrawn_version in {v_name} has unexpected file_checksums")
                            if v_data.get("kept_bytes") != 0:
                                raise ValueError(f"Paper {aid} withdrawn_version in {v_name} kept_bytes must be 0")
                        elif v_st == "no_tex_source":
                            has_any_no_tex_version = True
                            if not all_v_files:
                                if checksums:
                                    raise ValueError(f"Paper {aid} empty no_tex_source in {v_name} has unexpected file_checksums")
                                if v_data.get("kept_bytes") != 0:
                                    raise ValueError(f"Paper {aid} empty no_tex_source in {v_name} kept_bytes must be 0")
                            else:
                                for fname in all_v_files:
                                    if fname.lower().endswith(".tex"):
                                        raise ValueError(f"Paper {aid} no_tex_source in {v_name} contains .tex file: {fname}")
                                    if Path(fname).suffix.lower() not in {".bib", ".bbl"}:
                                        raise ValueError(f"Paper {aid} no_tex_source in {v_name} contains non-bib file: {fname}")
                        elif v_st == "success":
                            v_has_tex = any(fname.lower().endswith(".tex") for fname in all_v_files)
                            if not v_has_tex:
                                raise ValueError(f"Paper {aid} version {v_name} marked success but has no .tex files")
                            has_any_tex_file = True

                        for fname in all_v_files:
                            rel_file = f"{v_name}/{fname}"
                            managed_files_for_paper.add(rel_file)
                            rel_tar_path = f"{folder_name}/{rel_file}"
                            m_file = tar_members_map.get(rel_tar_path)
                            if not m_file or not m_file.isfile():
                                raise ValueError(f"Missing file {rel_tar_path} for paper {aid} inside archive")
                            if fname in checksums:
                                exp_hash = checksums[fname]
                                f_handle = tar.extractfile(m_file)
                                if f_handle is None:
                                    raise ValueError(f"Cannot read file {rel_tar_path} for paper {aid}")
                                file_hash = hashlib.sha256(f_handle.read()).hexdigest()
                                if file_hash != exp_hash:
                                    raise ValueError(f"Checksum mismatch for {rel_tar_path}: expected {exp_hash}, got {file_hash}")

                    if st == "complete":
                        if not has_any_tex_file:
                            raise ValueError(f"Paper {aid} status is 'complete' but no .tex files found in any version")
                        if has_any_no_tex_version:
                            raise ValueError(f"Paper {aid} status is 'complete' but has no_tex_source versions")
                        if has_any_withdrawn_version:
                            raise ValueError(f"Paper {aid} status is 'complete' but has withdrawn_version versions")
                    elif st == "complete_with_no_tex":
                        if not has_any_no_tex_version:
                            raise ValueError(f"Paper {aid} status is 'complete_with_no_tex' but no no_tex_source version found")
                    elif st == "complete_with_withdrawn":
                        if not has_any_withdrawn_version:
                            raise ValueError(f"Paper {aid} status is 'complete_with_withdrawn' but no withdrawn_version found")

                    # Xác minh thư mục bài báo không có tệp ngoài manifest.
                    for p_member in files_by_paper.get(folder_name, set()):
                        rel_to_paper = "/".join(p_member.parts[1:])
                        if rel_to_paper not in managed_files_for_paper:
                            raise ValueError(f"Paper {aid} contains unmanaged file outside manifest: {p_member.as_posix()}")

                    found_m1_complete += 1
                    included_ids.append(aid)

                elif disc_st == "not_found":
                    if p_man.get("status") != "not_found" or p_man.get("versions") != {}:
                        raise ValueError(f"Paper {aid} has invalid not_found contract")
                    for p_member in files_by_paper.get(folder_name, set()):
                        rel_to_paper = "/".join(p_member.parts[1:])
                        if rel_to_paper not in {"manifest.json", "metadata.json", "references.json"}:
                            raise ValueError(f"not_found Paper {aid} contains unmanaged file: {p_member.as_posix()}")
                    confirmed_not_found += 1
                    included_ids.append(aid)
                else:
                    if require_full:
                        raise ValueError(f"Paper {aid} discovery_status is incomplete: '{disc_st}'")
                    omitted.append({"arxiv_id": aid, "reason": f"incomplete_status_{disc_st}"})

            is_cohort_complete = (
                len(included_ids) == len(pairs)
                and (found_m1_complete + confirmed_not_found) == len(pairs)
            )
            if require_full and not is_cohort_complete:
                raise ValueError(
                    f"Cohort {number} is incomplete: {len(included_ids)}/{len(pairs)} included, "
                    f"m1_complete={found_m1_complete}, not_found={confirmed_not_found}"
                )

            return {
                "cohort_number": number,
                "archive_path": str(archive_path),
                "inspected_papers": len(tar_folders),
                "found_m1_complete": found_m1_complete,
                "confirmed_not_found": confirmed_not_found,
                "included_ids": sorted(included_ids),
                "included_count": len(included_ids),
                "expected_count": len(pairs),
                "omitted": omitted,
                "omitted_count": len(omitted),
                "is_cohort_complete": is_cohort_complete,
                "bbl_policy_state": (
                    "legacy_unverified" if legacy_bbl_found else "complete"
                ),
            }

    except (tarfile.TarError, OSError, EOFError) as e:
        raise ValueError(f"Corrupted or unreadable archive: {e}") from e
