"""Đóng gói cohort và artifact BBL lên Drive kèm manifest, sidecar SHA-256 và bản sao lưu."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from typing import (
    Any,
    Dict,
    List,
    Optional,
)

from src.m1.common import file_sha256 as _file_sha256, log_progress
from src.m1.archive.inventory import cleanup_orphaned_archive_tmp
from src.m1.runtime.cohort import cohort_pairs
from src.m1.storage.contract import _atomic_json
from src.id_ranges import arxiv_id_to_folder_key
from src.m1.storage.safe_io import _inspect_path, _read_bytes_safely


class CohortArchiveMixin:
    """Đóng gói cohort và artifact BBL lên Drive kèm manifest, sidecar SHA-256 và bản sao lưu.

    Mixin của ``FastProductionRunner``; dùng thuộc tính do ``__init__`` của lớp đó tạo.
    """

    @staticmethod
    def _compute_sha256(file_path: Path) -> str:
        """Băm archive theo từng khối 64 KiB."""
        return _file_sha256(file_path, chunk_size=65536)


    def backup_cohort_archive(self, number: int, *, require_sidecars: bool = False) -> Optional[Dict[str, Any]]:
        """Sao lưu archive cohort, sidecar `.sha256` và `.manifest.json` hiện có trước khi cập nhật snapshot.

        Tạo bản sao bất biến, tránh trùng tên và không ghi đè trong `self.archives_dir`:
          `cohort_{number:04d}_corpus.tar.gz` -> `cohort_{number:04d}_corpus.bak_<timestamp>_<sha256[:12]>[_<counter>].tar.gz`
        kèm các sidecar `.sha256` và `.manifest.json` đã kiểm chứng. Trả về dict gồm các đường dẫn sao lưu
        và SHA-256 của archive, hoặc `None` nếu chưa có archive trước đó. Thất bại an toàn (fail-closed)
        khi phát hiện hỏng dữ liệu hay sai khớp và dọn sạch các tệp sao lưu dở dang.
        """
        import shutil
        import tarfile
        import re

        archive_name = f"cohort_{number:04d}_corpus.tar.gz"
        archive_path = self.archives_dir / archive_name
        if not archive_path.exists():
            return None

        # Trước tiên xác minh có thể đọc archive mã nguồn.
        try:
            with tarfile.open(archive_path, "r:gz") as test_tar:
                _ = test_tar.getmembers()
        except Exception as exc:
            raise ValueError(f"Cannot backup unreadable or corrupt archive {archive_path}: {exc}") from exc

        sha256_cur = self._compute_sha256(archive_path)
        from src.m1.archive.sidecars import validate_archive_sidecars
        # Phải chạy TRƯỚC nhánh dùng lại bản sao lưu. Archive cũ có thể
        # thiếu sidecar chỉ khi bên gọi cho phép tường minh.
        validate_archive_sidecars(archive_path, number,
                                  require_complete=require_sidecars,
                                  expected_digest=sha256_cur)
        timestamp = int(archive_path.stat().st_mtime)

        # Dùng lại bản sao lưu đã xác minh nếu nó chứa đúng các byte này.
        # Việc này ngăn các lần tiếp tục Colab tạo thêm archive trùng lặp.
        existing_prefix = f"cohort_{number:04d}_corpus.bak_"
        for existing in sorted(self.archives_dir.glob(f"{existing_prefix}*.tar.gz")):
            try:
                if self._compute_sha256(existing) != sha256_cur:
                    continue
                with tarfile.open(existing, "r:gz") as test_tar:
                    _ = test_tar.getmembers()
                existing_sha = existing.with_name(existing.name + ".sha256")
                sha_text = existing_sha.read_text(encoding="utf-8") if existing_sha.exists() else ""
                sha_match = re.search(r"[0-9a-f]{64}", sha_text)
                if not sha_match or sha_match.group(0) != sha256_cur:
                    continue
                validate_archive_sidecars(existing, number,
                                          require_complete=True,
                                          expected_digest=sha256_cur,
                                          require_backup=True)
                return {
                    "cohort": number,
                    "original_archive": str(archive_path),
                    "backup_archive": str(existing),
                    "backup_sha256_file": str(existing_sha),
                    "backup_manifest_file": str(existing.with_name(existing.name.replace(".tar.gz", ".manifest.json"))),
                    "archive_path": str(existing),
                    "sha256_path": str(existing_sha),
                    "manifest_path": str(existing.with_name(existing.name.replace(".tar.gz", ".manifest.json"))),
                    "archive_sha256": sha256_cur,
                    "reused": True,
                }
            except (OSError, ValueError, tarfile.TarError):
                # Không dùng lại bản sao lưu cũ nếu không đọc hoặc xác minh được.
                continue

        # Nếu có sidecar .sha256 gốc thì xác minh nó.
        sha_cur_file = archive_path.with_name(archive_name + ".sha256")
        if sha_cur_file.exists():
            sha_text = sha_cur_file.read_text(encoding="utf-8").strip()
            match = re.search(r"[0-9a-f]{64}", sha_text)
            if not match or match.group(0).lower() != sha256_cur.lower():
                raise ValueError(
                    f"Original sha256 sidecar is corrupt or mismatched ({match.group(0) if match else 'None'} != {sha256_cur})"
                )

        # Nếu có sidecar .manifest.json gốc thì xác minh nó.
        manifest_cur_file = archive_path.with_name(archive_name.replace(".tar.gz", ".manifest.json"))
        manifest_data = None
        if manifest_cur_file.exists():
            try:
                manifest_data = json.loads(manifest_cur_file.read_text(encoding="utf-8"))
            except Exception as exc:
                raise ValueError(f"Original manifest sidecar is corrupt JSON: {exc}") from exc
            if not isinstance(manifest_data, dict):
                raise ValueError("Original manifest sidecar is not a JSON object")
            if manifest_data.get("archive_sha256") and manifest_data["archive_sha256"] != sha256_cur:
                raise ValueError(
                    f"Original manifest sidecar archive_sha256 mismatch ({manifest_data.get('archive_sha256')} != {sha256_cur})"
                )
            if manifest_data.get("cohort_number") and manifest_data["cohort_number"] != number:
                raise ValueError(
                    f"Original manifest sidecar cohort mismatch ({manifest_data.get('cohort_number')} != {number})"
                )

        # Tạo tên gốc duy nhất, tránh va chạm.
        short_sha = sha256_cur[:12]
        base_prefix = f"cohort_{number:04d}_corpus.bak_{timestamp}_{short_sha}"
        counter = 0
        fd = -1
        candidate_tar = None
        candidate_sha = None
        candidate_manifest = None

        while True:
            suffix = f"_{counter}" if counter > 0 else ""
            candidate_base = f"{base_prefix}{suffix}"
            candidate_tar = self.archives_dir / f"{candidate_base}.tar.gz"
            candidate_sha = self.archives_dir / f"{candidate_base}.tar.gz.sha256"
            candidate_manifest = self.archives_dir / f"{candidate_base}.manifest.json"

            # Kiểm tra trước rằng tệp chưa tồn tại.
            if candidate_tar.exists() or candidate_sha.exists() or candidate_manifest.exists():
                counter += 1
                continue

            try:
                fd = os.open(str(candidate_tar), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                break
            except FileExistsError:
                counter += 1
                continue

        created_files: List[Path] = [candidate_tar]
        try:
            # 1. Ghi tuần tự nội dung archive vào tệp được tạo độc quyền.
            with open(archive_path, "rb") as f_in, os.fdopen(fd, "wb") as f_out:
                shutil.copyfileobj(f_in, f_out, length=65536)
                f_out.flush()
                os.fsync(f_out.fileno())

            # 2. Xác minh SHA-256 của archive sao lưu bằng thuật toán băm.
            backup_sha256 = self._compute_sha256(candidate_tar)
            if backup_sha256 != sha256_cur:
                raise RuntimeError(
                    f"Backup archive verification failed: SHA-256 mismatch ({backup_sha256} != {sha256_cur})"
                )

            # 3. Xác minh archive sao lưu hợp lệ và đọc được.
            with tarfile.open(candidate_tar, "r:gz") as test_tar:
                _ = test_tar.getmembers()

            # 4. Tạo nguyên tử sidecar .sha256 đã xác minh.
            sha_fd = os.open(str(candidate_sha), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            with os.fdopen(sha_fd, "w", encoding="utf-8") as f_sha:
                f_sha.write(f"{sha256_cur}  {candidate_tar.name}\n")
                f_sha.flush()
                os.fsync(f_sha.fileno())
            created_files.append(candidate_sha)

            # Kiểm tra lại nội dung sidecar.
            sha_content = candidate_sha.read_text(encoding="utf-8")
            if not (sha256_cur in sha_content and candidate_tar.name in sha_content):
                raise RuntimeError("Backup sha256 sidecar verification failed")

            # 5. Nếu bản gốc có sidecar .manifest.json thì tạo bản đã xác minh theo cách nguyên tử.
            if manifest_data is not None:
                backup_manifest_data = dict(manifest_data)
                backup_manifest_data["archive_filename"] = candidate_tar.name
                backup_manifest_data["is_backup"] = True
                backup_manifest_data["original_archive"] = archive_path.name
                mf_fd = os.open(str(candidate_manifest), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
                with os.fdopen(mf_fd, "w", encoding="utf-8") as f_mf:
                    json.dump(backup_manifest_data, f_mf, indent=2)
                    f_mf.write("\n")
                    f_mf.flush()
                    os.fsync(f_mf.fileno())
                created_files.append(candidate_manifest)

            return {
                "cohort": number,
                "original_archive": str(archive_path),
                "backup_archive": str(candidate_tar),
                "backup_sha256_file": str(candidate_sha),
                "backup_manifest_file": str(candidate_manifest) if manifest_data is not None else None,
                "archive_sha256": sha256_cur,
                "timestamp": timestamp,
            }
        except Exception:
            for f in created_files:
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass
            raise


    def _archive_cohort(self, number: int, destination: Path) -> None:
        """Tạo archive nén cho cohort và lưu vào Google Drive theo kiểu nguyên tử."""
        pairs = cohort_pairs(number)
        import tarfile
        import fcntl
        import uuid
        import re
        from datetime import datetime, timezone
        from src.m1.storage.corpus import arxiv_id_to_folder_key

        destination.parent.mkdir(parents=True, exist_ok=True)
        self.layout.locks.mkdir(parents=True, exist_ok=True)
        lock_path = self.layout.lock(destination.name)
        lock_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            try:
                os.ftruncate(lock_fd, 0)
                os.lseek(lock_fd, 0, os.SEEK_SET)
                os.write(lock_fd, f"{os.getpid()}\n".encode("utf-8"))
            except OSError:
                pass

            # Chỉ dọn an toàn tệp tạm mồ côi do tiến trình đã dừng để lại.
            cleanup_orphaned_archive_tmp(destination.parent, destination.name)

            pid = os.getpid()
            tmp_filename = f".{destination.name}.pid_{pid}_{uuid.uuid4().hex[:8]}.tmp"
            tmp_path = destination.parent / tmp_filename
            fd = os.open(str(tmp_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
            included_ids: List[str] = []
            omitted: List[Dict[str, str]] = []
            try:
                with os.fdopen(fd, "wb") as f_out:
                    with tarfile.open(fileobj=f_out, mode="w:gz") as tar:
                        for _, arxiv_id in pairs:
                            safe_folder = arxiv_id_to_folder_key(arxiv_id)
                            paper_path = self.corpus_dir / safe_folder
                            try:
                                is_link, is_d, _ = _inspect_path(paper_path)
                                if is_link or not is_d:
                                    omitted.append({"arxiv_id": arxiv_id, "reason": "missing_paper_dir"})
                                    continue
                            except Exception as exc:
                                omitted.append({"arxiv_id": arxiv_id, "reason": f"uninspectable_paper_dir: {exc}"})
                                continue

                            mf = paper_path / "manifest.json"
                            try:
                                is_link_mf, _, is_f_mf = _inspect_path(mf)
                                if is_link_mf or not is_f_mf:
                                    omitted.append({"arxiv_id": arxiv_id, "reason": "missing_manifest"})
                                    continue
                                m_data = json.loads(_read_bytes_safely(mf).decode("utf-8"))
                                if not isinstance(m_data, dict):
                                    omitted.append({"arxiv_id": arxiv_id, "reason": "invalid_manifest_type"})
                                    continue
                            except Exception as exc:
                                omitted.append({"arxiv_id": arxiv_id, "reason": f"corrupt_manifest: {exc}"})
                                continue

                            has_unsafe = False
                            for root, dirs, files in os.walk(paper_path):
                                for name in dirs + files:
                                    full_p = Path(root) / name
                                    try:
                                        is_l_sub, is_d_sub, is_f_sub = _inspect_path(full_p)
                                        if is_l_sub or not (is_d_sub or is_f_sub):
                                            has_unsafe = True
                                            break
                                    except Exception:
                                        has_unsafe = True
                                        break
                                if has_unsafe:
                                    break
                            if has_unsafe:
                                omitted.append({"arxiv_id": arxiv_id, "reason": "unsafe_filesystem_entry"})
                                continue

                            tar.add(paper_path, arcname=safe_folder, recursive=True)
                            included_ids.append(arxiv_id)
                    f_out.flush()
                    os.fsync(f_out.fileno())

                # Xác minh archive mới đọc được trước khi thay thế nguyên tử.
                with tarfile.open(tmp_path, "r:gz") as test_tar:
                    _ = test_tar.getmembers()

                archive_sha256 = self._compute_sha256(tmp_path)
                os.replace(tmp_path, destination)

                # Công bố nguyên tử tệp mã kiểm tra SHA-256.
                sha_file = destination.with_name(destination.name + ".sha256")
                sha_tmp = destination.with_name(f".{destination.name}.sha256.tmp")
                sha_tmp.write_text(f"{archive_sha256}  {destination.name}\n", encoding="utf-8")
                os.replace(sha_tmp, sha_file)

                # Xác định archive_state và verified_completed_count.
                m1_stats = self.count_m1_completed_papers(number)
                source_count = self.count_source_completed_papers(number)
                if len(included_ids) < len(pairs):
                    archive_state = "checkpoint_partial"
                elif m1_stats["is_cohort_complete"]:
                    archive_state = "m1_handoff_verified"
                elif source_count == len(pairs):
                    archive_state = "source_verified"
                else:
                    archive_state = "checkpoint_partial"

                # Công bố nguyên tử manifest kiểm kê archive của lô.
                manifest_name = destination.name.replace(".tar.gz", ".manifest.json")
                manifest_file = destination.with_name(manifest_name)
                manifest_tmp = destination.with_name(f".{manifest_name}.tmp")
                bbl_artifacts = self._archive_bbl_artifacts(number)
                bbl_policy_state = self._cohort_bbl_policy_state(number)
                accounting_payload = {
                    "cohort_number": number,
                    "archive_filename": destination.name,
                    "archive_sha256": archive_sha256,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "expected_count": len(pairs),
                    "expected_ids": [aid for _, aid in pairs],
                    "included_count": len(included_ids),
                    "included_ids": sorted(included_ids),
                    "archive_state": archive_state,
                    "verified_completed_count": m1_stats["found_m1_complete"],
                    "source_completed_count": source_count,
                    "m1_stats": m1_stats,
                    "bbl_policy_state": bbl_policy_state,
                    "bbl_artifact_archive": bbl_artifacts,
                    "omitted_count": len(omitted),
                    "omitted": omitted,
                }
                manifest_tmp.write_text(json.dumps(accounting_payload, indent=2), encoding="utf-8")
                os.replace(manifest_tmp, manifest_file)
            finally:
                if tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
        finally:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            except OSError:
                pass
            try:
                os.close(lock_fd)
            except OSError:
                pass


    def _cohort_bbl_policy_state(self, number: int) -> str:
        """Báo cáo xem mọi tệp BBL giữ lại có bản ghi chính sách đã xác minh hay chưa."""
        from src.m1.storage.corpus import arxiv_id_to_folder_key

        for mssv, arxiv_id in cohort_pairs(number):
            manifest_path = self.corpus_dir / arxiv_id_to_folder_key(arxiv_id) / "manifest.json"
            if not manifest_path.is_file() or manifest_path.is_symlink():
                continue
            try:
                manifest = self.store.read_manifest(mssv, arxiv_id)
            except (OSError, ValueError):
                return "unverified"
            for version, record in manifest.get("versions", {}).items():
                if (any(PurePosixPath(name).suffix.lower() == ".bbl"
                        for name in record.get("files", []))
                        and record.get("bbl_policy") is None):
                    return "legacy_unverified"
                if record.get("bbl_policy") is not None:
                    try:
                        is_valid = self.store.should_skip_version(mssv, arxiv_id, version)
                    except (OSError, ValueError):
                        return "unverified"
                    if not is_valid:
                        return "unverified"
        return "complete"


    def _archive_bbl_artifacts(self, number: int) -> dict | None:
        """Đóng gói các chỉ mục và bằng chứng BBL ngoài corpus kèm bảng checksum đã kiểm chứng."""
        import fcntl
        import uuid
        from src.m1.archive.bbl import validate_bbl_source_policy
        from src.m1.storage.corpus import arxiv_id_to_folder_key

        files: dict[str, str] = {}
        for mssv, arxiv_id in cohort_pairs(number):
            paper_key = arxiv_id_to_folder_key(arxiv_id)
            try:
                manifest = self.store.read_manifest(mssv, arxiv_id)
            except (OSError, ValueError):
                continue
            for version, record in manifest.get("versions", {}).items():
                policy = record.get("bbl_policy")
                if policy is None:
                    continue
                version_dir = self.corpus_dir / paper_key / version
                validate_bbl_source_policy(
                    version_dir,
                    record.get("files", []),
                    policy,
                    artifact_root=self.bbl_artifact_dir,
                    mssv=mssv,
                    arxiv_id=arxiv_id,
                    version=version,
                )
                relatives = [policy.get("index_path")]
                for item in policy.get("items", []):
                    relatives.extend((item.get("source_evidence_path"),
                                      item.get("derived_bib_path")))
                for relative in relatives:
                    if relative is None:
                        continue
                    path = self.bbl_artifact_dir / relative
                    is_link, _, is_file = _inspect_path(path)
                    if is_link or not is_file:
                        raise ValueError(f"BBL artifact is missing or unsafe: {relative}")
                    files[relative] = self._compute_sha256(path)
        if not files:
            return None

        self.archives_dir.mkdir(parents=True, exist_ok=True)
        name = f"cohort_{number:04d}_bbl_artifacts.tar.gz"
        destination = self.archives_dir / name
        self.layout.locks.mkdir(parents=True, exist_ok=True)
        lock_path = self.layout.lock(name)
        lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o644)
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            temporary = self.archives_dir / f".{name}.pid_{os.getpid()}_{uuid.uuid4().hex[:8]}.tmp"
            try:
                with tarfile.open(temporary, "w:gz") as tar:
                    for relative in sorted(files):
                        tar.add(self.bbl_artifact_dir / relative, arcname=relative, recursive=False)
                with tarfile.open(temporary, "r:gz") as check:
                    members = check.getmembers()
                    if any(not member.isfile() for member in members):
                        raise ValueError("BBL artifact archive contains a non-file member")
                    if {member.name for member in members} != set(files):
                        raise ValueError("BBL artifact archive contents do not match its index")
                archive_sha = self._compute_sha256(temporary)
                os.replace(temporary, destination)
                sha_path = destination.with_name(destination.name + ".sha256")
                sha_tmp = sha_path.with_name(f".{sha_path.name}.tmp")
                sha_tmp.write_text(f"{archive_sha}  {destination.name}\n", encoding="utf-8")
                os.replace(sha_tmp, sha_path)
                manifest_path = destination.with_name(
                    destination.name.replace(".tar.gz", ".manifest.json")
                )
                _atomic_json(manifest_path, {
                    "cohort_number": number,
                    "archive_filename": destination.name,
                    "archive_sha256": archive_sha,
                    "files": dict(sorted(files.items())),
                    "file_count": len(files),
                })
                return {
                    "archive_filename": destination.name,
                    "archive_sha256": archive_sha,
                    "files": dict(sorted(files.items())),
                    "file_count": len(files),
                }
            finally:
                temporary.unlink(missing_ok=True)
        finally:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_UN)
            finally:
                os.close(lock_fd)


    def _validate_bbl_artifact_archive(
        self,
        number: int,
        artifact_info: dict | None,
        *,
        restore: bool = False,
    ) -> dict:
        """Kiểm chứng gói BBL ngoài corpus và tùy chọn khôi phục các tệp còn thiếu."""
        if artifact_info is None:
            return {"status": "not_present", "file_count": 0}
        if not isinstance(artifact_info, dict):
            raise ValueError("Invalid BBL artifact archive record")
        expected_name = f"cohort_{number:04d}_bbl_artifacts.tar.gz"
        if artifact_info.get("archive_filename") != expected_name:
            raise ValueError("Unexpected BBL artifact archive filename")
        files = artifact_info.get("files")
        if (not isinstance(files, dict)
                or type(artifact_info.get("file_count")) is not int
                or artifact_info["file_count"] != len(files)):
            raise ValueError("Invalid BBL artifact checksum map")
        for relative, digest in files.items():
            if not isinstance(relative, str):
                raise ValueError("Unsafe BBL artifact checksum entry")
            path = PurePosixPath(relative)
            if (path.is_absolute() or "\\" in relative
                    or any(part in {"", ".", ".."} for part in path.parts)
                    or not isinstance(digest, str)
                    or not re.fullmatch(r"[0-9a-f]{64}", digest)):
                raise ValueError("Unsafe BBL artifact checksum entry")

        archive_path = self.archives_dir / expected_name
        is_link, _, is_file = _inspect_path(archive_path)
        if is_link or not is_file:
            raise ValueError(f"Missing BBL artifact archive {expected_name}")
        log_progress(f"[BBL/kiểm định] Lô {number}: xác minh archive {len(files)} tệp ({archive_path.stat().st_size} byte).")
        actual_sha = self._compute_sha256(archive_path)
        if actual_sha != artifact_info.get("archive_sha256"):
            raise ValueError("BBL artifact archive checksum mismatch")
        sha_path = archive_path.with_name(archive_path.name + ".sha256")
        is_link, _, is_file = _inspect_path(sha_path)
        if is_link or not is_file:
            raise ValueError("Missing BBL artifact checksum sidecar")
        sidecar = _read_bytes_safely(sha_path).decode("utf-8").strip().split()
        if not sidecar or sidecar[0] != actual_sha:
            raise ValueError("BBL artifact checksum sidecar mismatch")

        import tarfile

        payloads = {}
        with tarfile.open(archive_path, "r:gz") as archive:
            members = archive.getmembers()
            if any(not member.isfile() for member in members):
                raise ValueError("BBL artifact archive contains unsafe member types")
            if {member.name for member in members} != set(files):
                raise ValueError("BBL artifact archive member list mismatch")
            for member_index, member in enumerate(members, start=1):
                if member_index == 1 or member_index % 100 == 0 or member_index == len(members):
                    log_progress(f"[BBL/kiểm định] Lô {number}: đọc archive {member_index}/{len(members)} tệp.")
                stream = archive.extractfile(member)
                if stream is None:
                    raise ValueError("Cannot read BBL artifact archive member")
                data = stream.read()
                if hashlib.sha256(data).hexdigest() != files[member.name]:
                    raise ValueError(f"BBL artifact member checksum mismatch: {member.name}")
                payloads[member.name] = data

        for file_index, (relative, data) in enumerate(payloads.items(), start=1):
            if file_index == 1 or file_index % 100 == 0 or file_index == len(payloads):
                log_progress(f"[BBL/kiểm định] Lô {number}: kiểm tra đường dẫn {file_index}/{len(payloads)} tệp.")
            relative_path = PurePosixPath(relative)
            target = self.bbl_artifact_dir.joinpath(*relative_path.parts)
            current = self.bbl_artifact_dir
            for part in relative_path.parts:
                current = current / part
                if current.is_symlink():
                    raise ValueError(f"BBL artifact path contains a symlink: {relative}")
            if target.exists():
                if not target.is_file() or self._compute_sha256(target) != files[relative]:
                    raise ValueError(f"Existing BBL artifact conflicts with archive: {relative}")
                continue
            if not restore:
                raise ValueError(f"BBL artifact is missing from the index: {relative}")
            target.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary = tempfile.mkstemp(
                prefix=f".{target.name}.", suffix=".restore.tmp", dir=target.parent,
            )
            temporary_path = Path(temporary)
            try:
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    os.link(temporary_path, target)
                except FileExistsError:
                    if not target.is_file() or self._compute_sha256(target) != files[relative]:
                        raise ValueError(f"Concurrent BBL artifact conflict: {relative}")
            finally:
                temporary_path.unlink(missing_ok=True)
        return {"status": "verified", "file_count": len(files)}
