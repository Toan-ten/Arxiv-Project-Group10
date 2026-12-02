"""Mô hình kết quả kiểm toàn vẹn: mã vi phạm, vi phạm, kết quả từng bài và báo cáo cohort."""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from typing import (
    Any,
    Dict,
    List,
    Optional,
)


class IntegrityCode:
    GENERIC = "GENERIC"

    # Định dạng phiên bản và định danh
    INVALID_VERSION_NAME = "INVALID_VERSION_NAME"
    VERSION_ID_MISMATCH = "VERSION_ID_MISMATCH"
    UNKNOWN_VERSION_STATUS = "UNKNOWN_VERSION_STATUS"
    SOURCE_STATUS_MISMATCH = "SOURCE_STATUS_MISMATCH"
    MISSING_COMPLETED_AT = "MISSING_COMPLETED_AT"
    WITHDRAWAL_EVIDENCE_INVALID = "WITHDRAWAL_EVIDENCE_INVALID"

    # An toàn đường dẫn và hệ thống tệp
    PATH_SAFETY_VIOLATION = "PATH_SAFETY_VIOLATION"
    SYMLINK_VERSION_DIR = "SYMLINK_VERSION_DIR"
    SYMLINK_SUBDIR = "SYMLINK_SUBDIR"
    SYMLINK_SOURCE_FILE = "SYMLINK_SOURCE_FILE"
    SYMLINK_PAPER_ENTRY = "SYMLINK_PAPER_ENTRY"
    PATH_TRAVERSAL = "PATH_TRAVERSAL"
    FILESYSTEM_TRAVERSAL_ERROR = "FILESYSTEM_TRAVERSAL_ERROR"
    FILESYSTEM_ERROR = "FILESYSTEM_ERROR"

    # Tệp và thư mục mã nguồn
    MISSING_SOURCE_DIR = "MISSING_SOURCE_DIR"
    NON_DIR_SOURCE_PATH = "NON_DIR_SOURCE_PATH"
    MISSING_FILES_LIST = "MISSING_FILES_LIST"
    FORBIDDEN_SOURCE_EXTENSION = "FORBIDDEN_SOURCE_EXTENSION"
    SOURCE_VALIDATION_FAILED = "SOURCE_VALIDATION_FAILED"
    NO_TEX_IN_SUCCESS = "NO_TEX_IN_SUCCESS"
    MISSING_SOURCE_FILES = "MISSING_SOURCE_FILES"
    UNMANAGED_SOURCE_FILES = "UNMANAGED_SOURCE_FILES"
    UNEXPECTED_SOURCE_FILES = "UNEXPECTED_SOURCE_FILES"
    UNEXPECTED_VERSION_DIR = "UNEXPECTED_VERSION_DIR"
    NON_BIB_IN_NO_TEX = "NON_BIB_IN_NO_TEX"

    # Mã kiểm tra và số byte
    FILE_CHECKSUMS_NOT_DICT = "FILE_CHECKSUMS_NOT_DICT"
    MALFORMED_CHECKSUM = "MALFORMED_CHECKSUM"
    MISSING_CHECKSUM_ENTRIES = "MISSING_CHECKSUM_ENTRIES"
    UNEXPECTED_CHECKSUM_ENTRIES = "UNEXPECTED_CHECKSUM_ENTRIES"
    CHECKSUM_MISMATCH = "CHECKSUM_MISMATCH"
    CHECKSUM_IO_ERROR = "CHECKSUM_IO_ERROR"
    MISSING_KEPT_BYTES = "MISSING_KEPT_BYTES"
    INVALID_KEPT_BYTES = "INVALID_KEPT_BYTES"
    NEGATIVE_KEPT_BYTES = "NEGATIVE_KEPT_BYTES"
    NONZERO_KEPT_BYTES_EMPTY = "NONZERO_KEPT_BYTES_EMPTY"
    KEPT_BYTES_MISMATCH = "KEPT_BYTES_MISMATCH"

    # Điểm khôi phục và schema
    INVALID_ARXIV_ID = "INVALID_ARXIV_ID"
    MISSING_PAPER_DIR = "MISSING_PAPER_DIR"
    MISSING_MANIFEST = "MISSING_MANIFEST"
    MANIFEST_CORRUPTED = "MANIFEST_CORRUPTED"
    MANIFEST_SCHEMA_VIOLATION = "MANIFEST_SCHEMA_VIOLATION"
    MANIFEST_UNPARSEABLE = "MANIFEST_UNPARSEABLE"
    MISSING_METADATA = "MISSING_METADATA"
    METADATA_VALIDATION_FAILED = "METADATA_VALIDATION_FAILED"
    METADATA_UNPARSEABLE = "METADATA_UNPARSEABLE"
    MISSING_REFERENCES = "MISSING_REFERENCES"
    REFERENCES_VALIDATION_FAILED = "REFERENCES_VALIDATION_FAILED"
    REFERENCES_UNPARSEABLE = "REFERENCES_UNPARSEABLE"

    # Discovery âm
    NOT_FOUND_HAS_VERSIONS = "NOT_FOUND_HAS_VERSIONS"
    NOT_FOUND_VERSION_DIR_EXISTS = "NOT_FOUND_VERSION_DIR_EXISTS"
    UNMANAGED_PAPER_ENTRY = "UNMANAGED_PAPER_ENTRY"

    # Tính nhất quán giữa các tệp
    CROSS_FILE_METADATA_STATUS_MISMATCH = "CROSS_FILE_METADATA_STATUS_MISMATCH"
    CROSS_FILE_VERSION_STATUS_MISMATCH = "CROSS_FILE_VERSION_STATUS_MISMATCH"
    CROSS_FILE_VERSIONS_MISMATCH = "CROSS_FILE_VERSIONS_MISMATCH"
    CROSS_FILE_REFERENCES_STATUS_MISMATCH = "CROSS_FILE_REFERENCES_STATUS_MISMATCH"
    REFERENCES_COVERAGE_INCOMPLETE = "REFERENCES_COVERAGE_INCOMPLETE"
    REFERENCES_CONTINUATION_NOT_NULL = "REFERENCES_CONTINUATION_NOT_NULL"


INTEGRITY_FAILURE_CODES = {
    # Mã kiểm tra và số liệu
    IntegrityCode.CHECKSUM_MISMATCH,
    IntegrityCode.MALFORMED_CHECKSUM,
    IntegrityCode.FILE_CHECKSUMS_NOT_DICT,
    IntegrityCode.MISSING_CHECKSUM_ENTRIES,
    IntegrityCode.UNEXPECTED_CHECKSUM_ENTRIES,
    IntegrityCode.CHECKSUM_IO_ERROR,
    IntegrityCode.KEPT_BYTES_MISMATCH,
    IntegrityCode.INVALID_KEPT_BYTES,
    IntegrityCode.NEGATIVE_KEPT_BYTES,
    IntegrityCode.NONZERO_KEPT_BYTES_EMPTY,
    IntegrityCode.MISSING_KEPT_BYTES,
    IntegrityCode.MISSING_COMPLETED_AT,
    IntegrityCode.WITHDRAWAL_EVIDENCE_INVALID,

    # An toàn đường dẫn và symlink
    IntegrityCode.PATH_SAFETY_VIOLATION,
    IntegrityCode.SYMLINK_VERSION_DIR,
    IntegrityCode.SYMLINK_SUBDIR,
    IntegrityCode.SYMLINK_SOURCE_FILE,
    IntegrityCode.SYMLINK_PAPER_ENTRY,
    IntegrityCode.PATH_TRAVERSAL,
    IntegrityCode.FILESYSTEM_TRAVERSAL_ERROR,
    IntegrityCode.FILESYSTEM_ERROR,

    # Tệp mã nguồn và phiên bản
    IntegrityCode.INVALID_VERSION_NAME,
    IntegrityCode.VERSION_ID_MISMATCH,
    IntegrityCode.UNKNOWN_VERSION_STATUS,
    IntegrityCode.SOURCE_STATUS_MISMATCH,
    IntegrityCode.MISSING_SOURCE_DIR,
    IntegrityCode.NON_DIR_SOURCE_PATH,
    IntegrityCode.MISSING_FILES_LIST,
    IntegrityCode.FORBIDDEN_SOURCE_EXTENSION,
    IntegrityCode.SOURCE_VALIDATION_FAILED,
    IntegrityCode.NO_TEX_IN_SUCCESS,
    IntegrityCode.MISSING_SOURCE_FILES,
    IntegrityCode.UNMANAGED_SOURCE_FILES,
    IntegrityCode.UNEXPECTED_SOURCE_FILES,
    IntegrityCode.UNEXPECTED_VERSION_DIR,
    IntegrityCode.NON_BIB_IN_NO_TEX,

    # Schema và tệp
    IntegrityCode.MANIFEST_CORRUPTED,
    IntegrityCode.MANIFEST_SCHEMA_VIOLATION,
    IntegrityCode.MANIFEST_UNPARSEABLE,
    IntegrityCode.METADATA_VALIDATION_FAILED,
    IntegrityCode.METADATA_UNPARSEABLE,
    IntegrityCode.REFERENCES_VALIDATION_FAILED,
    IntegrityCode.REFERENCES_UNPARSEABLE,
    IntegrityCode.MISSING_MANIFEST,

    # Discovery âm
    IntegrityCode.NOT_FOUND_HAS_VERSIONS,
    IntegrityCode.NOT_FOUND_VERSION_DIR_EXISTS,
    IntegrityCode.UNMANAGED_PAPER_ENTRY,

    # Tuyên bố về độ đầy đủ của references
    IntegrityCode.REFERENCES_COVERAGE_INCOMPLETE,
    IntegrityCode.REFERENCES_CONTINUATION_NOT_NULL,
}

CROSS_FILE_INCONSISTENCY_CODES = {
    IntegrityCode.CROSS_FILE_METADATA_STATUS_MISMATCH,
    IntegrityCode.CROSS_FILE_VERSION_STATUS_MISMATCH,
    IntegrityCode.CROSS_FILE_VERSIONS_MISMATCH,
    IntegrityCode.CROSS_FILE_REFERENCES_STATUS_MISMATCH,
}


@dataclass
class IntegrityViolation:
    """Represents a specific contract violation or integrity error."""
    arxiv_id: str
    category: str  # "missing", "corrupted", "invalid", "incomplete", "unmanaged", "stale"
    severity: str  # "error", "warning"
    file_path: Optional[str] = None
    version: Optional[str] = None
    expected: Any = None
    actual: Any = None
    message: str = ""
    code: str = IntegrityCode.GENERIC

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass
class PaperIntegrityResult:
    """Comprehensive integrity audit assessment for a single paper."""
    arxiv_id: str
    mssv: str
    status: str  # "valid", "invalid", "missing", "incomplete", "corrupted"
    is_source_complete: bool
    is_m1_complete: bool
    manifest_status: Optional[str] = None
    metadata_status: Optional[str] = None
    references_status: Optional[str] = None
    discovery_status: Optional[str] = None
    version_status: Optional[str] = None
    versions: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    violations: List[IntegrityViolation] = field(default_factory=list)
    warnings: List[IntegrityViolation] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return len(self.violations) == 0

    @property
    def has_integrity_failure(self) -> bool:
        """Return True if this paper has actual corruption or integrity failure.

        Distinguishes genuine integrity corruption (corrupted files, hash mismatches,
        unmanaged files, symlinks, missing declared source files, schema violations,
        missing checksum entries, source_status mismatch, missing completed_at, filesystem errors)
        from normal pipeline incomplete states (e.g. metadata or references not yet
        attempted/created, in_progress, not_attempted, missing uncreated paper dir).

        Fail-closed policy:
        - Any violation with category in {'corrupted', 'unmanaged'} is an integrity failure.
        - Any explicit integrity code in INTEGRITY_FAILURE_CODES is an integrity failure.
        - Any cross-file inconsistency code is an integrity failure if a stage/manifest claimed complete.
        - MISSING_METADATA is an integrity failure if manifest or metadata claimed complete.
        - MISSING_REFERENCES is an integrity failure if manifest or references claimed complete.
        - MISSING_PAPER_DIR is an integrity failure if any stage/paper completion was claimed (contradictory state).
        - Any non-warning violation with invalid/unrecognized severity is treated fail-closed as an integrity failure.
        - Any other violation (including GENERIC or unknown/unrecognized codes) fails closed.
        """
        if self.status == "corrupted":
            return True
        for v in self.violations:
            if v.severity == "warning":
                continue

            # Từ chối an toàn nếu metadata mức độ lỗi không hợp lệ hoặc sai định dạng.
            if v.severity != "error":
                return True

            if v.category in {"corrupted", "unmanaged"}:
                return True
            if v.code in INTEGRITY_FAILURE_CODES:
                return True
            if v.code in CROSS_FILE_INCONSISTENCY_CODES:
                if (
                    self.manifest_status in {"complete", "complete_with_no_tex", "complete_with_withdrawn"}
                    or self.metadata_status == "complete"
                    or self.references_status == "complete"
                ):
                    return True
                continue
            if v.code == IntegrityCode.MISSING_METADATA:
                if (
                    self.manifest_status in {"complete", "complete_with_no_tex", "complete_with_withdrawn"}
                    or self.metadata_status == "complete"
                ):
                    return True
                continue
            if v.code == IntegrityCode.MISSING_REFERENCES:
                if (
                    self.manifest_status in {"complete", "complete_with_no_tex", "complete_with_withdrawn"}
                    or self.references_status == "complete"
                ):
                    return True
                continue
            if v.code == IntegrityCode.MISSING_PAPER_DIR:
                if (
                    self.is_m1_complete
                    or self.is_source_complete
                    or self.manifest_status in {"complete", "complete_with_no_tex", "complete_with_withdrawn"}
                    or self.metadata_status == "complete"
                    or self.references_status == "complete"
                ):
                    return True
                continue

            # Phương án từ chối an toàn: mọi mã không nhận diện được hoặc vi phạm GENERIC
            # có severity="error" BẮT BUỘC phải được xem là lỗi toàn vẹn để không thể
            # âm thầm vượt qua bước kiểm tra toàn vẹn.
            return True

        return False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "arxiv_id": self.arxiv_id,
            "mssv": self.mssv,
            "status": self.status,
            "is_valid": self.is_valid,
            "has_integrity_failure": self.has_integrity_failure,
            "is_source_complete": self.is_source_complete,
            "is_m1_complete": self.is_m1_complete,
            "manifest_status": self.manifest_status,
            "metadata_status": self.metadata_status,
            "references_status": self.references_status,
            "discovery_status": self.discovery_status,
            "version_status": self.version_status,
            "versions": self.versions,
            "violations": [v.to_dict() for v in self.violations],
            "warnings": [w.to_dict() for w in self.warnings],
        }


@dataclass
class CohortIntegrityReport:
    """Aggregated integrity report across an entire cohort or set of papers."""
    cohort_number: Optional[int]
    total_candidates: int
    valid_count: int
    invalid_count: int
    missing_count: int
    incomplete_count: int
    corrupted_count: int
    source_complete_count: int
    m1_complete_count: int
    papers: Dict[str, PaperIntegrityResult] = field(default_factory=dict)
    violations_by_category: Dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "cohort_number": self.cohort_number,
            "total_candidates": self.total_candidates,
            "valid_count": self.valid_count,
            "invalid_count": self.invalid_count,
            "missing_count": self.missing_count,
            "incomplete_count": self.incomplete_count,
            "corrupted_count": self.corrupted_count,
            "source_complete_count": self.source_complete_count,
            "m1_complete_count": self.m1_complete_count,
            "violations_by_category": self.violations_by_category,
            "papers": {aid: res.to_dict() for aid, res in self.papers.items()},
        }
