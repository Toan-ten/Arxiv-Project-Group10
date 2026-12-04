"""Bố cục thư mục Drive của một thành viên M1 — nguồn duy nhất cho mọi đường dẫn.

Thư mục đánh số theo thứ tự luồng xử lý để mở Drive là đọc được::

    <drive>/<MSSV>/
      README.md                 tự sinh: trạng thái pha, phiên gần nhất, nơi lấy bảng
      00_inputs/                chỉ mục Kaggle và biên bản chuẩn bị Kaggle theo phiên
      01_archives/              cohort_XXXX_corpus.tar.gz (+ .sha256, .manifest.json), BBL archive
      02_bbl_artifacts/         BBL ngoài corpus theo chính sách (bbl-exception-v1/<paper>/...)
      03_sessions/              mỗi phiên một thư mục <YYYYMMDD-HHMMSS>_<pha>_<8 ký tự cuối ID>/
      04_arxiv_batches/         logs/<batch>/ (batch.json, attempts/) để resume; experiments/ báo cáo đo
      05_checkpoints/           checkpoint pha theo phạm vi chọn c<đầu>-<cuối>_<fp12>/
      06_validation/            báo cáo kiểm định và xử lý BBL theo phạm vi
      07_tables/                bảng papers/references: working/ và official/
      .locks/                   khóa một-writer, tách khỏi dữ liệu
    <drive>/shared/kaggle_snapshot/   snapshot Kaggle dùng chung cả nhóm

Tên tệp archive giữ dạng ``cohort_XXXX_corpus.tar.gz`` vì M2 nhận đúng bộ ba tệp này.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BBL_POLICY_DIR = "bbl-exception-v1"


def selection_label(selection: dict[str, Any]) -> str:
    """Tên thư mục đọc được cho một phạm vi chọn: ``c0151-0200_<fp12>``."""
    cohorts = selection["cohorts"]
    return f"c{min(cohorts):04d}-{max(cohorts):04d}_{selection['fingerprint'][:12]}"


def session_folder_name(started_at_utc: str, stage: str, session_id: str) -> str:
    """``20261210-093000_arxiv_1a2b3c4d`` từ thời điểm ISO UTC, pha và ID phiên."""
    stamp = (started_at_utc[:19].replace("-", "").replace(":", "").replace("T", "-"))
    return f"{stamp}_{stage}_{session_id[-8:]}"


@dataclass(frozen=True)
class DriveLayout:
    """Mọi đường dẫn Drive của một thành viên; không tạo thư mục khi khởi tạo."""

    root: Path

    def __init__(self, root: str | Path):
        object.__setattr__(self, "root", Path(root).resolve())

    # Thư mục cấp một -------------------------------------------------------
    @property
    def readme(self) -> Path:
        return self.root / "README.md"

    @property
    def inputs(self) -> Path:
        return self.root / "00_inputs"

    @property
    def kaggle_indices(self) -> Path:
        return self.inputs / "kaggle_indices"

    @property
    def kaggle_preparation(self) -> Path:
        return self.inputs / "kaggle_preparation"

    @property
    def archives(self) -> Path:
        return self.root / "01_archives"

    @property
    def bbl_artifacts(self) -> Path:
        return self.root / "02_bbl_artifacts" / BBL_POLICY_DIR

    @property
    def sessions(self) -> Path:
        return self.root / "03_sessions"

    @property
    def arxiv_batches(self) -> Path:
        return self.root / "04_arxiv_batches"

    @property
    def arxiv_batch_logs(self) -> Path:
        return self.arxiv_batches / "logs"

    @property
    def arxiv_experiments(self) -> Path:
        return self.arxiv_batches / "experiments"

    @property
    def checkpoints(self) -> Path:
        return self.root / "05_checkpoints"

    @property
    def validation(self) -> Path:
        return self.root / "06_validation"

    @property
    def tables(self) -> Path:
        return self.root / "07_tables"

    @property
    def locks(self) -> Path:
        return self.root / ".locks"

    @property
    def shared_kaggle_snapshot(self) -> Path:
        return self.root.parent / "shared" / "kaggle_snapshot"

    # Tệp/thư mục theo cohort, phiên, phạm vi -----------------------------------
    def corpus_archive(self, cohort: int) -> Path:
        return self.archives / f"cohort_{cohort:04d}_corpus.tar.gz"

    def bbl_archive(self, cohort: int) -> Path:
        return self.archives / f"cohort_{cohort:04d}_bbl_artifacts.tar.gz"

    def lock(self, name: str) -> Path:
        return self.locks / f"{name}.lock"

    def kaggle_preparation_report(self, session_id: str) -> Path:
        return self.kaggle_preparation / f"{session_id}.json"

    def checkpoint_dir(self, selection: dict[str, Any]) -> Path:
        return self.checkpoints / selection_label(selection)

    def validation_dir(self, selection: dict[str, Any]) -> Path:
        return self.validation / selection_label(selection)

    def validation_report(self, selection: dict[str, Any]) -> Path:
        return self.validation_dir(selection) / "validation_report.json"

    def bbl_handling_report(self, selection: dict[str, Any]) -> Path:
        return self.validation_dir(selection) / "bbl_handling.json"

    def derived_bibliography(self, selection: dict[str, Any]) -> Path:
        return self.validation_dir(selection) / "derived_bibliography"

    def tables_dir(self, selection: dict[str, Any]) -> Path:
        return self.tables / selection_label(selection)

    def session_dir(self, session_id: str) -> Path | None:
        """Tìm thư mục phiên theo ID đầy đủ; ``None`` khi chưa có."""
        if not self.sessions.is_dir():
            return None
        for candidate in sorted(self.sessions.glob(f"*_{session_id[-8:]}")):
            envelope = candidate / "session.json"
            try:
                value = json.loads(envelope.read_text(encoding="utf-8"))
            except (OSError, UnicodeError, ValueError):
                continue
            if isinstance(value, dict) and value.get("session_id") == session_id:
                return candidate
        return None


_SECTIONS = (
    ("00_inputs", "Chỉ mục Kaggle và biên bản chuẩn bị Kaggle theo phiên."),
    ("01_archives", "Archive corpus theo cohort (`cohort_XXXX_corpus.tar.gz` + `.sha256` + `.manifest.json`) "
                    "và archive BBL. Đây là dữ liệu bàn giao cho M2."),
    ("02_bbl_artifacts", "BBL đưa ra ngoài corpus theo chính sách `bbl-exception-v1`."),
    ("03_sessions", "Mỗi lần chạy một pha là một thư mục `<thời điểm UTC>_<pha>_<8 ký tự cuối ID>/`: "
                    "`session.json` (trạng thái, thời lượng) và `stages/` (đo từng stage)."),
    ("04_arxiv_batches", "Nhật ký batch arXiv dùng để resume (`logs/`) và báo cáo đo (`experiments/`)."),
    ("05_checkpoints", "Checkpoint pha arXiv/S2 theo phạm vi `c<đầu>-<cuối>_<fp12>/`."),
    ("06_validation", "Báo cáo kiểm định (`validation_report.json`) và xử lý BBL theo phạm vi."),
    ("07_tables", "Bảng `papers`/`references`: `working/` (làm việc) và `official/` (bàn giao)."),
)


def _read_json_quiet(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, ValueError):
        return None


def _duration(seconds: float) -> str:
    total = int(round(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours} giờ {minutes:02d} phút {secs:02d} giây" if hours else f"{minutes} phút {secs:02d} giây"


def render_member_readme(layout: DriveLayout) -> str:
    """Tạo nội dung README tiếng Việt từ chính các tệp trên Drive (không suy đoán)."""
    lines = [f"# Dữ liệu M1 — {layout.root.name}", "",
             "Tệp này được sinh tự động sau mỗi phiên; không sửa tay.", "",
             "## Thư mục", "", "| Thư mục | Nội dung |", "|---|---|"]
    lines += [f"| `{name}/` | {text} |" for name, text in _SECTIONS]
    archives = sorted(layout.archives.glob("cohort_*_corpus.tar.gz")) if layout.archives.is_dir() else []
    lines += ["", "## Archive", "", f"- Số archive corpus: {len(archives)}"]
    if archives:
        lines.append(f"- Cohort: {archives[0].name[7:11]}–{archives[-1].name[7:11]}")
    lines += ["", "## Phiên gần nhất", ""]
    sessions = sorted(layout.sessions.glob("*/session.json")) if layout.sessions.is_dir() else []
    if not sessions:
        lines.append("Chưa có phiên nào.")
    else:
        lines += ["| Phiên | Pha | Trạng thái | Bắt đầu (UTC) | Thời lượng |", "|---|---|---|---|---|"]
        status_text = {"finished": "xong", "running": "đang chạy hoặc bị ngắt"}
        for path in sessions[-15:]:
            value = _read_json_quiet(path) or {}
            wall = value.get("wall_seconds")
            started = value.get("started_at")
            lines.append("| `{}` | {} | {} | {} | {} |".format(
                path.parent.name, value.get("stage", "?"),
                status_text.get(value.get("status"), value.get("status") or "không đọc được"),
                started[:19].replace("T", " ") if isinstance(started, str) else "?",
                _duration(wall) if isinstance(wall, (int, float)) else "—"))
    lines += ["", "## Bảng", ""]
    tables = sorted(layout.tables.glob("*/*/")) if layout.tables.is_dir() else []
    if not tables:
        lines.append("Chưa xuất bảng.")
    for directory in tables:
        manifest = _read_json_quiet(directory / "manifest.json")
        if isinstance(manifest, dict) and isinstance(manifest.get("rows"), dict):
            rows = ", ".join(f"{k}: {v}" for k, v in sorted(manifest["rows"].items()))
            lines.append(f"- `{directory.relative_to(layout.root)}` — {manifest.get('status')}, {rows}")
        else:
            lines.append(f"- `{directory.relative_to(layout.root)}`")
    return "\n".join(lines) + "\n"


def write_member_readme(layout: DriveLayout) -> Path:
    """Ghi README.md tóm tắt Drive của thành viên; thay thế nguyên tử."""
    target = layout.readme
    temporary = target.with_name(f".{target.name}.tmp")
    temporary.write_text(render_member_readme(layout), encoding="utf-8")
    temporary.replace(target)
    return target
