"""Runtime M1 chốt cho từng thành viên, đọc từ ``config/m1_final_runtimes.json``.

Các công cụ thống kê/benchmark ngoại tuyến dùng cấu hình này thay cho một SHA
ghim cứng: bộ official của mỗi thành viên phải đúng runtime khai báo cho thành
viên đó, còn các phiên Colab chỉ cần thuộc tập runtime được chấp nhận.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "config" / "m1_final_runtimes.json"
_SHA = re.compile(r"[0-9a-f]{40}")


@dataclass(frozen=True)
class FinalRuntimes:
    """Runtime official theo MSSV và tập runtime phiên được chấp nhận."""

    member_runtimes: dict[str, str]
    accepted_session_runtimes: frozenset[str]
    tables_contract: str
    source: Path

    def member_runtime(self, mssv: str) -> str:
        """Runtime official của một thành viên; thiếu khai báo là lỗi."""
        try:
            return self.member_runtimes[str(mssv)]
        except KeyError as exc:
            raise ValueError(f"Chưa khai báo runtime chốt cho {mssv}") from exc

    def accepts_session_commit(self, commit: str) -> bool:
        """Commit phiên (đầy đủ hoặc tiền tố >= 7 ký tự) thuộc tập chấp nhận."""
        return (isinstance(commit, str) and len(commit) >= 7
                and any(sha.startswith(commit) for sha in self.accepted_session_runtimes))

    def provenance(self) -> dict:
        return {"config": str(self.source), "member_runtimes": dict(self.member_runtimes),
                "accepted_session_runtimes": sorted(self.accepted_session_runtimes),
                "tables_contract": self.tables_contract}


def load_final_runtimes(path: str | Path = DEFAULT_PATH) -> FinalRuntimes:
    """Đọc và kiểm cấu hình: SHA đầy đủ, runtime official nằm trong tập chấp nhận."""
    path = Path(path)
    data = json.loads(path.read_text(encoding="utf-8"))
    members = {str(k): v for k, v in data["member_runtimes"].items()}
    accepted = frozenset(data["accepted_session_runtimes"])
    for sha in [*members.values(), *accepted]:
        if not isinstance(sha, str) or not _SHA.fullmatch(sha):
            raise ValueError(f"Runtime không phải SHA đầy đủ: {sha!r}")
    if not set(members.values()) <= accepted:
        raise ValueError("Runtime official của thành viên phải nằm trong accepted_session_runtimes")
    contract = data["tables_contract"]
    if not isinstance(contract, str) or not contract:
        raise ValueError("Thiếu tables_contract")
    return FinalRuntimes(members, accepted, contract, path)
