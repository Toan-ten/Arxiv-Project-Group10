"""Shim tương thích: API kiểm toàn vẹn corpus M1 đã chuyển sang ``src.m1.validation`` (mô hình, kiểm version/paper/cohort, withdrawn, Markdown) và ``src.m1.storage.safe_io`` (đọc/băm tệp an toàn).

Module này chỉ re-export đúng các đối tượng đó để mã và test cũ, kể cả M2/M3, không phải đổi import.
"""

from src.m1.validation.models import (  # noqa: F401
    IntegrityCode,
    INTEGRITY_FAILURE_CODES,
    CROSS_FILE_INCONSISTENCY_CODES,
    IntegrityViolation,
    PaperIntegrityResult,
    CohortIntegrityReport,
)
from src.m1.storage.safe_io import (  # noqa: F401
    SHA256_HEX_RE,
    _inspect_path,
    _read_bytes_safely,
    _open_and_hash_source_file,
    _compute_sha256,
)
from src.m1.validation.version import (  # noqa: F401
    audit_version_integrity,
)
from src.m1.validation.paper import (  # noqa: F401
    audit_paper_integrity,
)
from src.m1.validation.cohort import (  # noqa: F401
    audit_cohort_integrity,
)
from src.m1.validation.markdown import (  # noqa: F401
    format_integrity_report_markdown,
)
from src.m1.validation.withdrawn import (  # noqa: F401
    reconcile_withdrawn_version_evidence,
)
