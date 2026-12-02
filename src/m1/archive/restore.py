"""Khôi phục cohort từ archive Drive có rollback và đối chiếu lại manifest."""

from __future__ import annotations

import json
import os
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from typing import Optional

from src.m1.archive.errors import RestoreRollbackError
from src.m1.archive.inventory import audit_cohort_archive_payload
from src.m1.runtime.cohort import cohort_pairs
from src.storage import arxiv_id_to_folder_key
from src.m1.storage.safe_io import _inspect_path, _read_bytes_safely


class CohortRestoreMixin:
    """Khôi phục cohort từ archive Drive có rollback và đối chiếu lại manifest.

    Mixin của ``FastProductionRunner``; dùng thuộc tính do ``__init__`` của lớp đó tạo.
    """

    def _safe_replace_paper(
        self,
        src_folder: Path,
        target_folder: Path,
        *,
        expected_arxiv_id: Optional[str] = None,
    ) -> bool:
        """Validate source folder manifest and checksums before staging and replacing target folder."""
        src_mf = src_folder / "manifest.json"
        try:
            is_link, _, is_f = _inspect_path(src_mf)
            if is_link or not is_f:
                return False
            m_src = json.loads(_read_bytes_safely(src_mf).decode("utf-8"))
            if not isinstance(m_src, dict) or ("discovery_status" not in m_src and "status" not in m_src):
                return False
            if expected_arxiv_id is not None and "arxiv_id" in m_src:
                if m_src.get("arxiv_id") != expected_arxiv_id:
                    return False
        except Exception:
            return False

        # Nếu phiên bản có file_checksums, xác minh checksum tệp trong src_folder.
        versions = m_src.get("versions") or {}
        for ver_name, ver_info in versions.items():
            if isinstance(ver_info, dict) and ver_info.get("status") == "success" and ver_info.get("file_checksums"):
                ver_dir = src_folder / ver_name
                try:
                    is_l_v, is_d_v, _ = _inspect_path(ver_dir)
                    if is_l_v or not is_d_v:
                        return False
                except Exception:
                    return False
                for fname, expected_hash in ver_info["file_checksums"].items():
                    fpath = ver_dir / fname
                    try:
                        is_l_f, _, is_f_f = _inspect_path(fpath)
                        if is_l_f or not is_f_f:
                            return False
                        if self._compute_sha256(fpath) != expected_hash:
                            return False
                    except Exception:
                        return False
            if isinstance(ver_info, dict) and ver_info.get("bbl_policy") is not None:
                from src.bbl_handling import validate_bbl_source_policy

                try:
                    validate_bbl_source_policy(
                        src_folder / ver_name,
                        ver_info.get("files", []),
                        ver_info["bbl_policy"],
                        artifact_root=self.bbl_artifact_dir,
                        mssv=m_src.get("mssv"),
                        arxiv_id=m_src.get("arxiv_id"),
                        version=ver_name,
                    )
                except (OSError, ValueError, TypeError):
                    return False

        try:
            is_l_tgt, is_d_tgt, _ = _inspect_path(target_folder)
            if not is_l_tgt and is_d_tgt:
                target_mf = target_folder / "manifest.json"
                try:
                    is_l_tmf, _, is_f_tmf = _inspect_path(target_mf)
                    if not is_l_tmf and is_f_tmf:
                        m_target = json.loads(_read_bytes_safely(target_mf).decode("utf-8"))
                        src_up = str(m_src.get("updated_at", ""))
                        tgt_up = str(m_target.get("updated_at", ""))
                        if tgt_up and src_up and tgt_up >= src_up:
                            return False
                except Exception:
                    pass
        except Exception:
            pass

        # Thay thế nguyên tử: chuẩn bị dữ liệu trong thư mục tạm trên cùng hệ thống tệp.
        target_parent = target_folder.parent
        target_parent.mkdir(parents=True, exist_ok=True)
        stage_dir = Path(tempfile.mkdtemp(prefix=".stage-", dir=str(target_parent)))
        backup_dir = None
        preserve_backup = False
        try:
            stage_paper = stage_dir / target_folder.name
            shutil.copytree(src_folder, stage_paper)

            try:
                is_l_tgt, is_d_tgt, _ = _inspect_path(target_folder)
            except FileNotFoundError:
                is_l_tgt, is_d_tgt = False, False
            if not is_l_tgt and is_d_tgt:
                backup_dir = Path(tempfile.mkdtemp(prefix=".backup-", dir=str(target_parent)))
                backup_paper = backup_dir / target_folder.name
                os.replace(target_folder, backup_paper)

            os.replace(stage_paper, target_folder)

            if backup_dir and backup_dir.exists():
                shutil.rmtree(backup_dir, ignore_errors=True)
            return True
        except Exception:
            if backup_dir and (backup_dir / target_folder.name).exists() and target_folder.exists():
                preserve_backup = True
                raise RestoreRollbackError(
                    f"Restore failed; original paper preserved at {backup_dir / target_folder.name}"
                )
            if backup_dir and (backup_dir / target_folder.name).exists() and not target_folder.exists():
                try:
                    os.replace(backup_dir / target_folder.name, target_folder)
                except Exception as exc:
                    preserve_backup = True
                    raise RestoreRollbackError(
                        f"Restore rollback failed; original paper preserved at {backup_dir / target_folder.name}"
                    ) from exc
            return False
        finally:
            if stage_dir.exists():
                shutil.rmtree(stage_dir, ignore_errors=True)
            if backup_dir and backup_dir.exists() and not preserve_backup:
                shutil.rmtree(backup_dir, ignore_errors=True)


    def restore_cohort(
        self,
        number: int,
        *,
        require_manifest: bool = False,
        require_handoff: bool = False,
        verify_bbl_artifacts: bool = True,
    ) -> int:
        """Unpack an existing cohort archive or legacy Drive corpus back to local SSD safely.

        Enables seamless resumption across Colab runtime reconnects in seconds.
        Migrates verified papers from legacy drive_root / "corpus" and extracts
        tar archive members without overwriting newer local files.
        Restricts restoration strictly to the cohort's assigned papers.
        Returns the count of restored/migrated paper folders.
        """
        restored = 0
        legacy_corpus = self.drive_root / "corpus"
        from src.storage import arxiv_id_to_folder_key
        if require_manifest or require_handoff:
            from src.archive_validation import validate_archive_sidecars
            validate_archive_sidecars(
                self.archives_dir / f"cohort_{number:04d}_corpus.tar.gz",
                number, require_complete=True,
            )

        valid_pairs = cohort_pairs(number)
        allowed_folders = {arxiv_id_to_folder_key(aid): (mssv, aid) for mssv, aid in valid_pairs}

        # 1. Nếu có, chuyển đổi bố cục corpus Drive cũ.
        try:
            is_l, is_d, _ = _inspect_path(legacy_corpus)
            if not is_l and is_d:
                for folder_name, (mssv, arxiv_id) in allowed_folders.items():
                    legacy_folder = legacy_corpus / folder_name
                    local_folder = self.corpus_dir / folder_name
                    try:
                        is_l_f, is_d_f, _ = _inspect_path(legacy_folder)
                        if not is_l_f and is_d_f:
                            if self._safe_replace_paper(legacy_folder, local_folder, expected_arxiv_id=arxiv_id):
                                restored += 1
                    except RestoreRollbackError:
                        raise
                    except Exception:
                        pass
        except RestoreRollbackError:
            raise
        except Exception:
            pass

        # 2. Giải nén archive của lô từ Drive mà không ghi đè bài báo cục bộ mới hơn.
        archive_path = self.archives_dir / f"cohort_{number:04d}_corpus.tar.gz"
        try:
            is_link, _, is_f = _inspect_path(archive_path)
            if is_link or not is_f:
                if require_manifest or require_handoff:
                    raise ValueError(f"Archive not found: {archive_path.name}")
                return restored
        except FileNotFoundError:
            if require_manifest or require_handoff:
                raise ValueError(f"Archive not found: {archive_path.name}")
            return restored

        actual_sha = self._compute_sha256(archive_path)
        sha_file = archive_path.with_name(archive_path.name + ".sha256")
        try:
            is_link_sha, _, is_f_sha = _inspect_path(sha_file)
            if is_link_sha or not is_f_sha:
                if require_manifest or require_handoff:
                    raise ValueError(f"Missing checksum sidecar file for {archive_path.name}")
            else:
                expected_sha = _read_bytes_safely(sha_file).decode("utf-8").strip().split()[0]
                if expected_sha != actual_sha:
                    raise ValueError(f"Archive checksum mismatch for {archive_path.name}: expected {expected_sha}, got {actual_sha}")
        except FileNotFoundError:
            if require_manifest or require_handoff:
                raise ValueError(f"Missing checksum sidecar file for {archive_path.name}")

        manifest_name = archive_path.name.replace(".tar.gz", ".manifest.json")
        manifest_file = archive_path.with_name(manifest_name)
        m_payload = None
        try:
            is_link_mf, _, is_f_mf = _inspect_path(manifest_file)
            if is_link_mf or not is_f_mf:
                if require_manifest or require_handoff:
                    raise ValueError(f"Missing accounting manifest for {archive_path.name}")
            else:
                m_payload = json.loads(_read_bytes_safely(manifest_file).decode("utf-8"))
                if not isinstance(m_payload, dict):
                    raise ValueError(f"Invalid accounting manifest format for {archive_path.name}")
                if m_payload.get("archive_sha256") != actual_sha:
                    raise ValueError(
                        f"Archive SHA-256 mismatch with accounting manifest: expected {m_payload.get('archive_sha256')}, got {actual_sha}"
                    )
                if m_payload.get("cohort_number") != number:
                    raise ValueError(
                        f"Cohort number mismatch: manifest has {m_payload.get('cohort_number')}, expected {number}"
                    )
                if require_handoff and m_payload.get("archive_state") not in {"m1_handoff_verified", "handoff_verified"}:
                    if self.reconcile_cohort_manifest(number):
                        try:
                            m_payload = json.loads(_read_bytes_safely(manifest_file).decode("utf-8"))
                        except Exception:
                            pass
                    if m_payload.get("archive_state") not in {"m1_handoff_verified", "handoff_verified"}:
                        raise ValueError(
                            f"Archive state is '{m_payload.get('archive_state')}', required 'm1_handoff_verified'"
                        )
        except FileNotFoundError:
            if require_handoff:
                if not self.reconcile_cohort_manifest(number):
                    raise ValueError(f"Missing accounting manifest for {archive_path.name}")
                try:
                    m_payload = json.loads(_read_bytes_safely(manifest_file).decode("utf-8"))
                except Exception:
                    pass
            elif require_manifest:
                raise ValueError(f"Missing accounting manifest for {archive_path.name}")

        if verify_bbl_artifacts and isinstance(m_payload, dict) and "bbl_artifact_archive" in m_payload:
            print(f"[khôi phục] Lô {number}: đang xác minh archive artifact BBL.")
            self._validate_bbl_artifact_archive(
                number, m_payload.get("bbl_artifact_archive"), restore=True,
            )

        import tarfile
        with tempfile.TemporaryDirectory(prefix=".restore-", dir=str(self.local_root)) as temp_extract:
            temp_dir = Path(temp_extract)
            tar_top_folders = set()
            try:
                with tarfile.open(archive_path, "r:gz") as tar:
                    for m in tar.getmembers():
                        p = PurePosixPath(m.name)
                        if p.is_absolute() or ".." in p.parts:
                            raise ValueError(f"Unsafe archive member: {m.name}")
                        if m.issym() or m.islnk() or m.isdev() or m.isfifo():
                            raise ValueError(f"Special files not allowed in backup: {m.name}")
                        if not (m.isfile() or m.isdir()):
                            raise ValueError(f"Unrecognized member type in backup: {m.name}")
                        if len(p.parts) > 0:
                            tar_top_folders.add(p.parts[0])
                    tar.extractall(path=temp_dir)
            except (tarfile.TarError, OSError, EOFError) as e:
                if require_manifest or require_handoff:
                    raise ValueError(f"Corrupted or unreadable archive {archive_path.name}: {e}") from e
                return restored

            # Nếu có manifest kiểm kê, đối chiếu nghiêm ngặt nội dung archive với manifest đó.
            if m_payload is not None and "included_ids" in m_payload:
                expected_folders = {arxiv_id_to_folder_key(aid) for aid in m_payload["included_ids"]}
                if tar_top_folders != expected_folders:
                    raise ValueError(
                        f"Archive contents mismatch accounting manifest included_ids for {archive_path.name}: "
                        f"tar has {sorted(tar_top_folders)}, manifest specifies {sorted(expected_folders)}"
                    )

            for item in temp_dir.iterdir():
                if item.is_dir() and item.name in allowed_folders:
                    _, expected_aid = allowed_folders[item.name]
                    target_folder = self.corpus_dir / item.name
                    if self._safe_replace_paper(item, target_folder, expected_arxiv_id=expected_aid):
                        restored += 1
        return restored


    def reconcile_cohort_manifest(self, number: int) -> bool:
        """Reconstruct or reconcile the cohort accounting manifest from an existing valid archive.

        Handles crash scenarios where .tar.gz and .sha256 were published but the process was
        interrupted before the accounting manifest was committed or updated.
        """
        archive_name = f"cohort_{number:04d}_corpus.tar.gz"
        archive_dest = self.archives_dir / archive_name
        try:
            is_l, _, is_f = _inspect_path(archive_dest)
            if is_l or not is_f:
                return False
        except Exception:
            return False

        actual_sha = self._compute_sha256(archive_dest)
        sha_file = archive_dest.with_name(archive_dest.name + ".sha256")
        try:
            is_l_s, _, is_f_s = _inspect_path(sha_file)
            if is_l_s or not is_f_s:
                sha_tmp = archive_dest.with_name(f".{archive_dest.name}.sha256.tmp")
                sha_tmp.write_text(f"{actual_sha}  {archive_dest.name}\n", encoding="utf-8")
                os.replace(sha_tmp, sha_file)
            else:
                expected_sha = _read_bytes_safely(sha_file).decode("utf-8").strip().split()[0]
                if expected_sha != actual_sha:
                    return False
        except Exception:
            return False

        # Dùng chung bộ kiểm tra toàn diện; từ chối khi phát hiện bất kỳ vi phạm toàn vẹn nào.
        try:
            audit_res = audit_cohort_archive_payload(archive_dest, number, require_full=False)
        except Exception:
            return False

        pairs = cohort_pairs(number)
        if audit_res["is_cohort_complete"]:
            archive_state = "m1_handoff_verified"
        else:
            archive_state = "checkpoint_partial"

        from datetime import datetime, timezone
        manifest_name = archive_dest.name.replace(".tar.gz", ".manifest.json")
        manifest_file = archive_dest.with_name(manifest_name)
        manifest_tmp = archive_dest.with_name(f".{manifest_name}.tmp")
        artifact_info = None
        artifact_manifest_path = self.archives_dir / (
            f"cohort_{number:04d}_bbl_artifacts.manifest.json"
        )
        if artifact_manifest_path.is_file() and not artifact_manifest_path.is_symlink():
            try:
                artifact_payload = json.loads(
                    _read_bytes_safely(artifact_manifest_path).decode("utf-8")
                )
                artifact_info = {
                    "archive_filename": artifact_payload["archive_filename"],
                    "archive_sha256": artifact_payload["archive_sha256"],
                    "files": artifact_payload["files"],
                    "file_count": artifact_payload["file_count"],
                }
                self._validate_bbl_artifact_archive(number, artifact_info, restore=False)
            except (OSError, ValueError, KeyError, TypeError):
                return False
        accounting_payload = {
            "cohort_number": number,
            "archive_filename": archive_dest.name,
            "archive_sha256": actual_sha,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "expected_count": len(pairs),
            "expected_ids": [aid for _, aid in pairs],
            "included_count": audit_res["included_count"],
            "included_ids": audit_res["included_ids"],
            "archive_state": archive_state,
            "verified_completed_count": audit_res["found_m1_complete"],
            "source_completed_count": audit_res["found_m1_complete"],
            "m1_stats": {
                "found_m1_complete": audit_res["found_m1_complete"],
                "confirmed_not_found": audit_res["confirmed_not_found"],
                "discovery_failed": 0,
                "unprocessed": len(pairs) - audit_res["included_count"],
                "integrity_failures": 0,
                "is_cohort_complete": audit_res["is_cohort_complete"],
            },
            "bbl_policy_state": audit_res.get("bbl_policy_state", "unverified"),
            "bbl_artifact_archive": artifact_info,
            "omitted_count": audit_res["omitted_count"],
            "omitted": audit_res["omitted"],
        }
        try:
            manifest_tmp.write_text(json.dumps(accounting_payload, indent=2), encoding="utf-8")
            os.replace(manifest_tmp, manifest_file)
            return True
        except Exception:
            return False
