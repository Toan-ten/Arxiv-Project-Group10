"""Cấu hình chạy M1 — nguồn duy nhất cho mọi tham số có thể chỉnh.

Notebook tạo một ``M1Config`` rồi truyền cho từng pha; mỗi phiên ghi
``config.to_record()`` vào ``session.json``. Giá trị mặc định là cấu hình
production đã chọn (xem ``docs/operations/m1_parameters.md``). Không chứa
thông tin xác thực: token/khóa API vẫn truyền riêng.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field, fields, replace
from typing import Any

CONFIG_SCHEMA = "m1-config-v1"
REFERENCE_STRATEGIES = ("batch_m1", "paginated")


def _positive(name: str, value: Any, *, integer: bool = False, allow_zero: bool = False) -> None:
    kinds = (int,) if integer else (int, float)
    if isinstance(value, bool) or not isinstance(value, kinds):
        raise ValueError(f"{name} phải là số{' nguyên' if integer else ''}")
    if not math.isfinite(value) or value < 0 or (value == 0 and not allow_zero):
        raise ValueError(f"{name} phải {'không âm' if allow_zero else 'dương'} và hữu hạn")


@dataclass(frozen=True)
class ArxivSettings:
    """Pha arXiv: discovery Atom, lịch sử phiên bản, tải source."""

    timeout_seconds: float = 30.0
    discovery_batch_size: int = 20          # ID mỗi request Atom (giới hạn nội bộ, không phải quy định arXiv)
    retry_wait_budget_seconds: float = 300.0
    revision_history: bool = True
    force_discovery_refresh: bool = True

    def __post_init__(self) -> None:
        _positive("arxiv.timeout_seconds", self.timeout_seconds)
        _positive("arxiv.discovery_batch_size", self.discovery_batch_size, integer=True)
        _positive("arxiv.retry_wait_budget_seconds", self.retry_wait_budget_seconds, allow_zero=True)


@dataclass(frozen=True)
class S2Settings:
    """Pha Semantic Scholar: metadata và references."""

    reference_strategy: str = "batch_m1"     # batch_m1; phân trang chỉ dùng khi chưa xác minh đủ
    metadata_batch_size: int = 50
    enrichment_batch_size: int = 100
    timeout_seconds: float = 30.0
    max_attempts: int = 8
    min_interval_seconds: float = 1.0
    reference_page_limit: int = 100
    max_pages: int = 1000
    max_response_bytes: int = 10_000_000
    max_retry_wait_seconds: float = 600.0
    backoff_base_seconds: float = 3.0
    backoff_cap_seconds: float = 60.0

    def __post_init__(self) -> None:
        if self.reference_strategy not in REFERENCE_STRATEGIES:
            raise ValueError("reference_strategy must be paginated or batch_m1")
        for name in ("metadata_batch_size", "enrichment_batch_size", "max_attempts",
                     "reference_page_limit", "max_pages", "max_response_bytes"):
            _positive(f"s2.{name}", getattr(self, name), integer=True)
        for name in ("timeout_seconds", "min_interval_seconds", "max_retry_wait_seconds",
                     "backoff_base_seconds", "backoff_cap_seconds"):
            _positive(f"s2.{name}", getattr(self, name))

    def client_defaults(self) -> dict[str, Any]:
        """Dạng khóa mà ``s2_integration.configuration`` nhận."""
        return {"timeout": self.timeout_seconds, "max_attempts": self.max_attempts,
                "min_interval": self.min_interval_seconds, "reference_limit": self.reference_page_limit,
                "max_pages": self.max_pages, "max_response_bytes": self.max_response_bytes,
                "max_retry_wait": self.max_retry_wait_seconds, "backoff_base": self.backoff_base_seconds,
                "backoff_cap": self.backoff_cap_seconds}


@dataclass(frozen=True)
class AutoResume429:
    """Tự tiếp tục có giới hạn sau HTTP 429 khi checkpoint đã xác minh."""

    enabled: bool = True
    max_per_cohort: int = 1
    max_per_session: int = 2
    cooldown_min_seconds: float = 300.0
    cooldown_max_seconds: float = 600.0


@dataclass(frozen=True)
class M1Config:
    """Toàn bộ tham số chạy M1 của một thành viên."""

    session_budget_seconds: float = 10 * 60 * 60
    arxiv: ArxivSettings = field(default_factory=ArxivSettings)
    s2: S2Settings = field(default_factory=S2Settings)
    auto_resume_429: AutoResume429 = field(default_factory=AutoResume429)

    def __post_init__(self) -> None:
        _positive("session_budget_seconds", self.session_budget_seconds)

    def to_record(self) -> dict[str, Any]:
        """Bản ghi JSON-hóa để lưu cùng phiên."""
        return {"schema": CONFIG_SCHEMA, **asdict(self)}

    @classmethod
    def from_options(cls, base: "M1Config | None" = None, **options: Any) -> "M1Config":
        """Tạo cấu hình từ tên phẳng: ``budget_seconds``, ``reference_strategy``,
        ``auto_resume_429``, ``auto_resume_429_<trường>``, ``arxiv_<trường>``, ``s2_<trường>``."""
        config = base or cls()
        top: dict[str, Any] = {}
        sections: dict[str, dict[str, Any]] = {"arxiv": {}, "s2": {}, "auto_resume_429": {}}
        names = {section: {f.name for f in fields(type(getattr(config, section)))} for section in sections}
        for key, value in options.items():
            if key in ("budget_seconds", "session_budget_seconds"):
                top["session_budget_seconds"] = value
            elif key == "reference_strategy":
                sections["s2"]["reference_strategy"] = value
            elif key == "auto_resume_429":
                sections["auto_resume_429"]["enabled"] = value
            elif key.startswith("auto_resume_429_") and key[16:] in names["auto_resume_429"]:
                sections["auto_resume_429"][key[16:]] = value
            elif key.startswith("arxiv_") and key[6:] in names["arxiv"]:
                sections["arxiv"][key[6:]] = value
            elif key.startswith("s2_") and key[3:] in names["s2"]:
                sections["s2"][key[3:]] = value
            else:
                raise TypeError(f"Tham số cấu hình M1 không hợp lệ: {key}")
        updates = {section: replace(getattr(config, section), **values)
                   for section, values in sections.items() if values}
        return replace(config, **top, **updates)
