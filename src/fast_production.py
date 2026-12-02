"""Shim tương thích: điều phối cohort M1 đã chuyển sang ``src.m1.runtime`` (phân lô, lớp chạy, đếm tiến độ) và ``src.m1.archive`` (đóng gói, kiểm kê, khôi phục, bàn giao).

Module này chỉ re-export cùng các đối tượng để notebook, test và M2/M3 không phải đổi import.
"""

import os  # noqa: F401

from src.m1.archive.backup import (  # noqa: F401
    CohortArchiveMixin,
)
from src.m1.archive.errors import (  # noqa: F401
    RestoreRollbackError,
)
from src.m1.archive.handoff import (  # noqa: F401
    verify_cohort_handoff,
)
from src.m1.archive.inventory import (  # noqa: F401
    _is_pid_alive,
    cleanup_orphaned_archive_tmp,
    audit_cohort_archive_payload,
)
from src.m1.archive.restore import (  # noqa: F401
    CohortRestoreMixin,
)
from src.m1.runtime.cohort import (  # noqa: F401
    COHORT_SIZE,
    _CACHED_ASSIGNED_PAIRS,
    cohort_pairs,
    member_cohort_range,
)
from src.m1.runtime.cohort_runner import (  # noqa: F401
    FastProductionRunner,
)
from src.m1.runtime.progress import (  # noqa: F401
    CohortProgressMixin,
)
