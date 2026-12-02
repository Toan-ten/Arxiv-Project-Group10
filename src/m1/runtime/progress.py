"""Đếm tiến độ cohort trên corpus local và mở lại xung đột archive có thể phục hồi."""

from __future__ import annotations

import json
import re
from typing import Any, Dict

from src.m1.runtime.cohort import cohort_pairs
from src.m1.storage.corpus import arxiv_id_to_folder_key
from src.m1.storage.safe_io import _inspect_path, _read_bytes_safely


class CohortProgressMixin:
    """Đếm tiến độ cohort trên corpus local và mở lại xung đột archive có thể phục hồi.

    Mixin của ``FastProductionRunner``; dùng thuộc tính do ``__init__`` của lớp đó tạo.
    """

    def _reset_recoverable_archive_conflicts(self, number: int) -> int:
        """Reset versions previously marked unsafe_archive due to duplicate non-TeX/non-Bib files."""
        from src.m1.storage.corpus import arxiv_id_to_folder_key
        reset_count = 0
        for mssv, arxiv_id in cohort_pairs(number):
            folder_key = arxiv_id_to_folder_key(arxiv_id)
            manifest_path = self.corpus_dir / folder_key / "manifest.json"
            try:
                is_link, _, is_f = _inspect_path(manifest_path)
                if is_link or not is_f:
                    continue
                manifest = self.store.read_manifest(mssv, arxiv_id)
                changed = False
                for ver_name, rec in list(manifest.get("versions", {}).items()):
                    err_msg = (rec.get("error") or {}).get("message") or ""
                    if rec.get("status") == "unsafe_archive" and err_msg.startswith("Conflicting path:"):
                        ver_dir = self.corpus_dir / folder_key / ver_name
                        try:
                            is_l_v, is_d_v, _ = _inspect_path(ver_dir)
                            if not is_l_v and is_d_v:
                                continue
                        except FileNotFoundError:
                            pass
                        manifest["versions"][ver_name] = self.store._pending(arxiv_id, ver_name)
                        changed = True
                if changed:
                    self.store._commit(manifest)
                    reset_count += 1
            except Exception:
                pass
        if reset_count > 0:
            print(f"Lô {number}: Đã phục hồi {reset_count} phiên bản bị xung đột tệp không-TeX trước đó.")
        return reset_count


    def count_source_completed_papers(self, number: int) -> int:
        """Count how many papers in the cohort have verified source terminal completion.

        Enforces the Storage Contract by verifying (R10):
        1. Reject any paper directory that is a symlink or resolves outside the corpus root.
        2. Verify manifest.json is a regular file with st_nlink == 1 (safely opened with O_NOFOLLOW).
        3. Validate manifest schema and arXiv identity before trusting any status field.
        4. Negative terminal discovery (not_found): verifies manifest.status is terminal ('not_found'),
           no versions recorded in manifest, and no version directories exist on disk.
        5. Resolved terminal versions (found): all versions are terminal (TERMINAL = {'success', 'no_tex_source'})
           and pass full cryptographic checksum and source audit via audit_version_integrity.
        """
        import os
        import re
        import stat
        from src.m1.storage.corpus import (
            CONTRACT_VERSION,
            DISCOVERY_STATES,
            PAPER_STATES,
            TERMINAL,
            arxiv_id_to_folder_key,
        )
        from src.m1.validation.version import audit_version_integrity

        done = 0
        try:
            is_link, is_dir, _ = _inspect_path(self.corpus_dir)
            if is_link or not is_dir:
                return 0
            corpus_resolved = self.corpus_dir.resolve()
            if not corpus_resolved.is_dir():
                return 0
        except (OSError, RuntimeError):
            return 0

        for mssv, arxiv_id in cohort_pairs(number):
            try:
                folder_key = arxiv_id_to_folder_key(arxiv_id)
            except Exception:
                continue

            paper_dir = self.corpus_dir / folder_key
            try:
                is_link, is_dir, _ = _inspect_path(paper_dir)
                if is_link or not is_dir:
                    continue
                if not paper_dir.resolve().is_relative_to(corpus_resolved):
                    continue
            except (OSError, RuntimeError):
                continue

            manifest_path = paper_dir / "manifest.json"
            try:
                is_link, _, is_file = _inspect_path(manifest_path)
                if is_link or not is_file:
                    continue
                m_bytes = _read_bytes_safely(manifest_path)
                m = json.loads(m_bytes.decode("utf-8"))
            except Exception:
                continue

            # 3. Kiểm tra schema manifest và định danh arXiv trước khi tin cậy bất kỳ trường trạng thái nào (R10, R13).
            if not isinstance(m, dict):
                continue
            try:
                self.store._manifest(m, mssv, arxiv_id)
            except Exception:
                continue

            status = m.get("status")
            disc = m.get("discovery_status")

            # 4. Kết quả discovery âm đã kết thúc: not_found (R10, R14).
            if disc == "not_found":
                if status != "not_found":
                    continue
                versions = m.get("versions")
                if not isinstance(versions, dict) or versions:
                    continue
                # Xác minh trên đĩa không có thư mục phiên bản.
                try:
                    has_version_dir = False
                    for p in paper_dir.iterdir():
                        if re.match(r"^v\d+$", p.name):
                            try:
                                is_l_p, is_d_p, _ = _inspect_path(p)
                                if not is_l_p and is_d_p:
                                    has_version_dir = True
                                    break
                            except Exception:
                                has_version_dir = True
                                break
                    if has_version_dir:
                        continue
                except OSError:
                    continue
                done += 1
                continue

            # 5. Các phiên bản đã xác định và kết thúc: found (R10).
            versions = m.get("versions")
            if disc == "found" and isinstance(versions, dict) and versions and m.get("version_status") == "resolved":
                if not all(isinstance(v, dict) and v.get("status") in TERMINAL for v in versions.values()):
                    continue
                paper_ok = True
                for v_name, v_info in versions.items():
                    if not isinstance(v_info, dict):
                        paper_ok = False
                        break
                    v_violations = audit_version_integrity(paper_dir, arxiv_id, v_name, v_info)
                    if v_violations:
                        paper_ok = False
                        break
                if paper_ok:
                    done += 1

        return done


    def count_completed_papers(self, number: int) -> int:
        """Alias to count_source_completed_papers for backward compatibility."""
        return self.count_source_completed_papers(number)


    def count_m1_completed_papers(self, number: int) -> Dict[str, Any]:
        """Count papers in cohort that satisfy full M1 completion, confirmed not-found, etc.

        Reuses audit_paper_integrity from storage_integrity.py.
        Returns:
            {
                "found_m1_complete": int,
                "confirmed_not_found": int,
                "discovery_failed": int,
                "unprocessed": int,
                "integrity_failures": int,
                "is_cohort_complete": bool,
            }
        """
        from src.m1.validation.paper import audit_paper_integrity
        from src.m1.storage.corpus import arxiv_id_to_folder_key

        pairs = cohort_pairs(number)
        found_m1_complete = 0
        confirmed_not_found = 0
        discovery_failed = 0
        unprocessed = 0
        integrity_failures = 0

        for mssv, arxiv_id in pairs:
            try:
                res = audit_paper_integrity(self.store, mssv, arxiv_id)
                if res.has_integrity_failure:
                    integrity_failures += 1
                elif res.is_m1_complete:
                    found_m1_complete += 1
                elif res.status == "valid":
                    folder_key = arxiv_id_to_folder_key(arxiv_id)
                    manifest_path = self.corpus_dir / folder_key / "manifest.json"
                    if manifest_path.is_file():
                        try:
                            m = json.loads(_read_bytes_safely(manifest_path).decode("utf-8"))
                            if m.get("discovery_status") == "not_found" and m.get("status") == "not_found":
                                confirmed_not_found += 1
                            else:
                                unprocessed += 1
                        except Exception:
                            integrity_failures += 1
                    else:
                        unprocessed += 1
                elif res.status in {"unprocessed", "incomplete", "missing"}:
                    unprocessed += 1
                elif res.status == "failed":
                    discovery_failed += 1
                else:
                    integrity_failures += 1
            except Exception:
                integrity_failures += 1

        is_cohort_complete = (
            discovery_failed == 0
            and unprocessed == 0
            and integrity_failures == 0
            and (found_m1_complete + confirmed_not_found == len(pairs))
        )

        return {
            "found_m1_complete": found_m1_complete,
            "confirmed_not_found": confirmed_not_found,
            "discovery_failed": discovery_failed,
            "unprocessed": unprocessed,
            "integrity_failures": integrity_failures,
            "is_cohort_complete": is_cohort_complete,
        }
