"""Kiểm toàn vẹn một bài: metadata, references, manifest, lịch sử phiên bản và nhất quán chéo tệp."""

from __future__ import annotations

import re
from typing import (
    Any,
    Dict,
    List,
    Optional,
)

from src.id_ranges import ConfigError, arxiv_id_to_folder_key
from src.m1.storage.safe_io import _inspect_path
from src.m1.validation.models import IntegrityCode, IntegrityViolation, PaperIntegrityResult
from src.m1.validation.version import audit_version_integrity
from src.m1.storage.contract import IntegrityError, StorageError, TERMINAL


def audit_paper_integrity(
    store: Any,
    mssv: str,
    arxiv_id: str,
) -> PaperIntegrityResult:
    """Perform exhaustive Storage Contract and cross-file integrity verification on a paper."""
    violations: List[IntegrityViolation] = []
    warnings: List[IntegrityViolation] = []

    try:
        folder_key = arxiv_id_to_folder_key(arxiv_id)
    except ConfigError as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                message=f"Invalid assigned arXiv ID format: {exc}",
                code=IntegrityCode.INVALID_ARXIV_ID,
            )
        )
        return PaperIntegrityResult(
            arxiv_id=arxiv_id,
            mssv=mssv,
            status="invalid",
            is_source_complete=False,
            is_m1_complete=False,
            violations=violations,
        )

    paper_dir = store.root / folder_key

    # 1. Kiểm tra sự tồn tại của thư mục bài báo.
    try:
        p_link, p_dir_is_d, _ = _inspect_path(paper_dir)
    except FileNotFoundError:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="missing",
                severity="error",
                file_path=str(paper_dir),
                message="Paper directory does not exist in corpus root",
                code=IntegrityCode.MISSING_PAPER_DIR,
            )
        )
        return PaperIntegrityResult(
            arxiv_id=arxiv_id,
            mssv=mssv,
            status="missing",
            is_source_complete=False,
            is_m1_complete=False,
            violations=violations,
        )
    except PermissionError as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                file_path=str(paper_dir),
                message=f"Permission denied accessing paper directory: {exc}",
                code=IntegrityCode.FILESYSTEM_ERROR,
            )
        )
        return PaperIntegrityResult(
            arxiv_id=arxiv_id,
            mssv=mssv,
            status="invalid",
            is_source_complete=False,
            is_m1_complete=False,
            violations=violations,
        )
    except (OSError, RuntimeError) as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                file_path=str(paper_dir),
                message=f"Filesystem error inspecting paper directory: {exc}",
                code=IntegrityCode.FILESYSTEM_ERROR,
            )
        )
        return PaperIntegrityResult(
            arxiv_id=arxiv_id,
            mssv=mssv,
            status="invalid",
            is_source_complete=False,
            is_m1_complete=False,
            violations=violations,
        )

    # 2. Kiểm tra an toàn đường dẫn (symlink, junction).
    if p_link:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                file_path=str(paper_dir),
                message="Paper directory is a symlink",
                code=IntegrityCode.SYMLINK_PAPER_ENTRY,
            )
        )
        return PaperIntegrityResult(
            arxiv_id=arxiv_id,
            mssv=mssv,
            status="invalid",
            is_source_complete=False,
            is_m1_complete=False,
            violations=violations,
        )
    if not p_dir_is_d:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                file_path=str(paper_dir),
                message="Paper directory is not a directory",
                code=IntegrityCode.FILESYSTEM_ERROR,
            )
        )
        return PaperIntegrityResult(
            arxiv_id=arxiv_id,
            mssv=mssv,
            status="invalid",
            is_source_complete=False,
            is_m1_complete=False,
            violations=violations,
        )

    try:
        store._safe(paper_dir)
    except (StorageError, IntegrityError) as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                file_path=str(paper_dir),
                message=f"Path safety violation: {exc}",
                code=IntegrityCode.PATH_SAFETY_VIOLATION,
            )
        )
        return PaperIntegrityResult(
            arxiv_id=arxiv_id,
            mssv=mssv,
            status="invalid",
            is_source_complete=False,
            is_m1_complete=False,
            violations=violations,
        )

    # 3. Đọc và xác thực các điểm khôi phục JSON chính.
    manifest: Optional[Dict[str, Any]] = None
    metadata: Optional[Dict[str, Any]] = None
    references: Optional[Dict[str, Any]] = None

    manifest_path = paper_dir / "manifest.json"
    metadata_path = paper_dir / "metadata.json"
    references_path = paper_dir / "references.json"

    # Xác thực manifest.json.
    try:
        m_link, _, m_file = _inspect_path(manifest_path)
    except FileNotFoundError:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="missing",
                severity="error",
                file_path=str(manifest_path),
                message="manifest.json does not exist",
                code=IntegrityCode.MISSING_MANIFEST,
            )
        )
    except PermissionError as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                file_path=str(manifest_path),
                message=f"Permission denied accessing manifest.json: {exc}",
                code=IntegrityCode.FILESYSTEM_ERROR,
            )
        )
    except (OSError, RuntimeError) as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                file_path=str(manifest_path),
                message=f"Filesystem error inspecting manifest.json: {exc}",
                code=IntegrityCode.FILESYSTEM_ERROR,
            )
        )
    else:
        if m_link or not m_file:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    file_path=str(manifest_path),
                    message="manifest.json is a symlink or not a regular file",
                    code=IntegrityCode.MANIFEST_SCHEMA_VIOLATION,
                )
            )
        else:
            try:
                manifest = store.read_manifest(mssv, arxiv_id)
            except IntegrityError as exc:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="corrupted",
                        severity="error",
                        file_path=str(manifest_path),
                        message=f"manifest.json corrupted or invalid checkpoint: {exc}",
                        code=IntegrityCode.MANIFEST_CORRUPTED,
                    )
                )
            except StorageError as exc:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        file_path=str(manifest_path),
                        message=f"manifest.json schema violation: {exc}",
                        code=IntegrityCode.MANIFEST_SCHEMA_VIOLATION,
                    )
                )
            except PermissionError as exc:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        file_path=str(manifest_path),
                        message=f"Permission denied reading manifest.json: {exc}",
                        code=IntegrityCode.FILESYSTEM_ERROR,
                    )
                )
            except Exception as exc:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="corrupted",
                        severity="error",
                        file_path=str(manifest_path),
                        message=f"manifest.json unparseable JSON: {exc}",
                        code=IntegrityCode.MANIFEST_UNPARSEABLE,
                    )
                )

    # Xác thực metadata.json.
    disc_status = manifest.get("discovery_status") if manifest is not None else None
    try:
        meta_link, _, meta_file = _inspect_path(metadata_path)
    except FileNotFoundError:
        if disc_status != "not_found":
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="missing",
                    severity="error",
                    file_path=str(metadata_path),
                    message="metadata.json does not exist",
                    code=IntegrityCode.MISSING_METADATA,
                )
            )
    except PermissionError as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                file_path=str(metadata_path),
                message=f"Permission denied accessing metadata.json: {exc}",
                code=IntegrityCode.FILESYSTEM_ERROR,
            )
        )
    except (OSError, RuntimeError) as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                file_path=str(metadata_path),
                message=f"Filesystem error inspecting metadata.json: {exc}",
                code=IntegrityCode.FILESYSTEM_ERROR,
            )
        )
    else:
        if meta_link or not meta_file:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    file_path=str(metadata_path),
                    message="metadata.json is a symlink or not a regular file",
                    code=IntegrityCode.METADATA_VALIDATION_FAILED,
                )
            )
        else:
            try:
                metadata = store.read_metadata(mssv, arxiv_id)
            except (IntegrityError, StorageError) as exc:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        file_path=str(metadata_path),
                        message=f"metadata.json validation failed: {exc}",
                        code=IntegrityCode.METADATA_VALIDATION_FAILED,
                    )
                )
            except PermissionError as exc:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        file_path=str(metadata_path),
                        message=f"Permission denied reading metadata.json: {exc}",
                        code=IntegrityCode.FILESYSTEM_ERROR,
                    )
                )
            except Exception as exc:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="corrupted",
                        severity="error",
                        file_path=str(metadata_path),
                        message=f"metadata.json unparseable JSON: {exc}",
                        code=IntegrityCode.METADATA_UNPARSEABLE,
                    )
                )

    # Xác thực references.json.
    try:
        ref_link, _, ref_file = _inspect_path(references_path)
    except FileNotFoundError:
        if disc_status != "not_found":
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="missing",
                    severity="error",
                    file_path=str(references_path),
                    message="references.json does not exist",
                    code=IntegrityCode.MISSING_REFERENCES,
                )
            )
    except PermissionError as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                file_path=str(references_path),
                message=f"Permission denied accessing references.json: {exc}",
                code=IntegrityCode.FILESYSTEM_ERROR,
            )
        )
    except (OSError, RuntimeError) as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="invalid",
                severity="error",
                file_path=str(references_path),
                message=f"Filesystem error inspecting references.json: {exc}",
                code=IntegrityCode.FILESYSTEM_ERROR,
            )
        )
    else:
        if ref_link or not ref_file:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    file_path=str(references_path),
                    message="references.json is a symlink or not a regular file",
                    code=IntegrityCode.REFERENCES_VALIDATION_FAILED,
                )
            )
        else:
            try:
                references = store.read_references(mssv, arxiv_id)
            except (IntegrityError, StorageError) as exc:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        file_path=str(references_path),
                        message=f"references.json validation failed: {exc}",
                        code=IntegrityCode.REFERENCES_VALIDATION_FAILED,
                    )
                )
            except PermissionError as exc:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        file_path=str(references_path),
                        message=f"Permission denied reading references.json: {exc}",
                        code=IntegrityCode.FILESYSTEM_ERROR,
                    )
                )
            except Exception as exc:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="corrupted",
                        severity="error",
                        file_path=str(references_path),
                        message=f"references.json unparseable JSON: {exc}",
                        code=IntegrityCode.REFERENCES_UNPARSEABLE,
                    )
                )

    # Nếu không tải được manifest, xác định trạng thái lỗi ban đầu.
    if manifest is None:
        has_corrupt = any(v.category == "corrupted" for v in violations)
        has_missing = any(v.category == "missing" for v in violations)
        overall_status = "corrupted" if has_corrupt else ("missing" if has_missing else "invalid")
        return PaperIntegrityResult(
            arxiv_id=arxiv_id,
            mssv=mssv,
            status=overall_status,
            is_source_complete=False,
            is_m1_complete=False,
            violations=violations,
            warnings=warnings,
        )

    # 4. Kiểm tra tính nhất quán giữa manifest, metadata và references.
    man_status = manifest.get("status")
    ver_status = manifest.get("version_status")
    meta_status = metadata.get("status") if metadata is not None else None
    ref_status = references.get("status") if references is not None else None

    # Kiểm tra bất biến hệ thống tệp cho discovery âm (FIND-REP-C).
    if disc_status == "not_found":
        manifest_versions = manifest.get("versions")
        if not isinstance(manifest_versions, dict) or len(manifest_versions) > 0:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    file_path=str(manifest_path),
                    expected={},
                    actual=manifest_versions,
                    message="Paper marked not_found but manifest has versions",
                    code=IntegrityCode.NOT_FOUND_HAS_VERSIONS,
                )
            )
        try:
            for child in paper_dir.iterdir():
                try:
                    c_link, c_is_d, _ = _inspect_path(child)
                except (PermissionError, OSError, RuntimeError) as exc:
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="corrupted",
                            severity="error",
                            file_path=str(child),
                            message=f"Filesystem error inspecting entry in not_found paper directory: {exc}",
                            code=IntegrityCode.FILESYSTEM_ERROR,
                        )
                    )
                    continue

                if c_link:
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="corrupted",
                            severity="error",
                            file_path=str(child),
                            message=f"Symbolic link found in not_found paper directory: {child.name}",
                            code=IntegrityCode.SYMLINK_PAPER_ENTRY,
                        )
                    )
                elif c_is_d and re.fullmatch(r"v[1-9][0-9]*", child.name):
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="invalid",
                            severity="error",
                            file_path=str(child),
                            expected="no version directories for not_found paper",
                            actual=child.name,
                            message=f"Paper marked not_found but version directory {child.name} exists on filesystem",
                            code=IntegrityCode.NOT_FOUND_VERSION_DIR_EXISTS,
                        )
                    )
                elif child.name not in {"manifest.json", "metadata.json", "references.json"}:
                    violations.append(
                        IntegrityViolation(
                            arxiv_id=arxiv_id,
                            category="unmanaged",
                            severity="error",
                            file_path=str(child),
                            expected="only manifest.json or checkpoint files",
                            actual=child.name,
                            message=f"Unmanaged extraneous entry in not_found paper directory: {child.name}",
                            code=IntegrityCode.UNMANAGED_PAPER_ENTRY,
                        )
                    )
        except OSError as exc:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="corrupted",
                    severity="error",
                    file_path=str(paper_dir),
                    message=f"Filesystem error inspecting not_found paper directory: {exc}",
                    code=IntegrityCode.FILESYSTEM_ERROR,
                )
            )

    if metadata is not None:
        if manifest.get("metadata_status") != meta_status:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    expected=meta_status,
                    actual=manifest.get("metadata_status"),
                    message="manifest.metadata_status disagrees with metadata.status",
                    code=IntegrityCode.CROSS_FILE_METADATA_STATUS_MISMATCH,
                )
            )

        if ver_status != metadata.get("version_status"):
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    expected=metadata.get("version_status"),
                    actual=ver_status,
                    message="manifest.version_status disagrees with metadata.version_status",
                    code=IntegrityCode.CROSS_FILE_VERSION_STATUS_MISMATCH,
                )
            )

        # Kiểm tra đồng bộ độ bao phủ phiên bản.
        manifest_versions = manifest.get("versions") or {}
        metadata_versions = [v.get("version") for v in (metadata.get("versions") or []) if isinstance(v, dict)]

        if set(manifest_versions.keys()) != set(metadata_versions):
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    expected=sorted(metadata_versions),
                    actual=sorted(manifest_versions.keys()),
                    message="Version keys in manifest do not match version list in metadata",
                    code=IntegrityCode.CROSS_FILE_VERSIONS_MISMATCH,
                )
            )

    # 5. Kiểm tra ngữ nghĩa độ bao phủ references (phân biệt null, rỗng và hoàn tất).
    cov_complete = False
    if references is not None:
        if manifest.get("references_status") != ref_status:
            violations.append(
                IntegrityViolation(
                    arxiv_id=arxiv_id,
                    category="invalid",
                    severity="error",
                    expected=ref_status,
                    actual=manifest.get("references_status"),
                    message="manifest.references_status disagrees with references.status",
                    code=IntegrityCode.CROSS_FILE_REFERENCES_STATUS_MISMATCH,
                )
            )

        ref_coverage = references.get("coverage") or {}
        cov_complete = ref_coverage.get("complete") is True
        ref_items = references.get("items") or []

        if ref_status == "complete":
            if not cov_complete:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        expected=True,
                        actual=ref_coverage.get("complete"),
                        message="references marked 'complete' but coverage.complete is False",
                        code=IntegrityCode.REFERENCES_COVERAGE_INCOMPLETE,
                    )
                )
            if ref_coverage.get("continuation") is not None:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="invalid",
                        severity="error",
                        expected=None,
                        actual=ref_coverage.get("continuation"),
                        message="references marked 'complete' but continuation token is not None",
                        code=IntegrityCode.REFERENCES_CONTINUATION_NOT_NULL,
                    )
                )

    # 6. Kiểm toán tệp mã nguồn của từng phiên bản.
    manifest_versions = manifest.get("versions") or {}
    all_versions_terminal = bool(manifest_versions)
    all_versions_verified = bool(manifest_versions)

    for v_name, v_rec in manifest_versions.items():
        v_violations = audit_version_integrity(paper_dir, arxiv_id, v_name, v_rec)
        violations.extend(v_violations)
        st = v_rec.get("status")
        if st not in TERMINAL:
            all_versions_terminal = False
            all_versions_verified = False
        elif len(v_violations) > 0:
            all_versions_verified = False

    # 7. Quét thư mục bài báo để tìm tệp thừa hoặc ngoài quản lý.
    allowed_paper_entries = {"manifest.json", "metadata.json", "references.json"}
    for v_name, v_rec in manifest_versions.items():
        if v_rec.get("status") == "success" or (v_rec.get("status") == "no_tex_source" and v_rec.get("files")):
            allowed_paper_entries.add(v_name)

    try:
        for child in paper_dir.iterdir():
            try:
                c_link, _, _ = _inspect_path(child)
            except (OSError, RuntimeError) as exc:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="corrupted",
                        severity="error",
                        file_path=str(child),
                        message=f"Filesystem error inspecting paper entry: {exc}",
                        code=IntegrityCode.FILESYSTEM_ERROR,
                    )
                )
                continue

            if c_link:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="corrupted",
                        severity="error",
                        file_path=str(child),
                        message=f"Symbolic link found in paper directory: {child.name}",
                        code=IntegrityCode.SYMLINK_PAPER_ENTRY,
                    )
                )
            elif child.name not in allowed_paper_entries:
                violations.append(
                    IntegrityViolation(
                        arxiv_id=arxiv_id,
                        category="unmanaged",
                        severity="error",
                        file_path=str(child),
                        expected="managed files or terminal version folders",
                        actual=child.name,
                        message=f"Unmanaged extraneous file or folder in paper directory: {child.name}",
                        code=IntegrityCode.UNMANAGED_PAPER_ENTRY,
                    )
                )
    except (OSError, RuntimeError) as exc:
        violations.append(
            IntegrityViolation(
                arxiv_id=arxiv_id,
                category="corrupted",
                severity="error",
                file_path=str(paper_dir),
                message=f"Filesystem error iterating paper directory: {exc}",
                code=IntegrityCode.FILESYSTEM_ERROR,
            )
        )

    # 8. Tính các cờ hoàn tất.
    is_source_complete = (
        disc_status == "found"
        and ver_status == "resolved"
        and all_versions_terminal
        and all_versions_verified
        and len(manifest_versions) > 0
    )

    is_m1_complete = (
        is_source_complete
        and meta_status == "complete"
        and ref_status == "complete"
        and cov_complete
        and man_status in {"complete", "complete_with_no_tex", "complete_with_withdrawn"}
        and len(violations) == 0
    )

    # 9. Xác định phân loại toàn vẹn tổng thể của bài báo.
    if disc_status == "not_found":
        overall_status = "valid" if len(violations) == 0 else "invalid"
    elif any(v.category == "corrupted" for v in violations):
        overall_status = "corrupted"
    elif any(v.category in {"invalid", "unmanaged"} for v in violations):
        overall_status = "invalid"
    elif any(v.category == "missing" for v in violations):
        overall_status = "missing"
    elif not is_source_complete or man_status in {"not_attempted", "in_progress", "partial", "interrupted", "failed"}:
        overall_status = "incomplete"
    else:
        overall_status = "valid"

    return PaperIntegrityResult(
        arxiv_id=arxiv_id,
        mssv=mssv,
        status=overall_status,
        is_source_complete=is_source_complete,
        is_m1_complete=is_m1_complete,
        manifest_status=man_status,
        metadata_status=meta_status,
        references_status=ref_status,
        discovery_status=disc_status,
        version_status=ver_status,
        versions=manifest_versions,
        violations=violations,
        warnings=warnings,
    )
