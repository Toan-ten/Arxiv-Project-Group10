"""Chuẩn hóa và kiểm tra hai bảng công bố M1 (`papers`, `references`).

Module này chỉ làm việc trên giá trị trong bộ nhớ: không đọc mạng, không sửa
corpus. Bằng chứng gốc (datetime arXiv, tiêu đề S2 thô) vẫn nằm nguyên trong
corpus và checkpoint; các hàm ở đây chỉ chiếu chúng sang dạng công bố.

Quy tắc chiếu (hợp đồng `m1-tables-v3`):

- Ngày công bố: ``YYYY-MM-DD`` theo UTC. Datetime có múi giờ được đổi về UTC
  rồi lấy ngày; chuỗi không phải ISO bị từ chối thay vì cắt bừa.
- Văn bản: gộp mọi khoảng trắng (kể cả xuống dòng, tab) thành một dấu cách,
  bỏ ký tự điều khiển, strip. Không xóa LaTeX hay ký hiệu toán.
- ``venue``: ``journal-ref`` của arXiv/Kaggle, rồi S2 ``journal.name``,
  ``venue``, ``publicationVenue.name``; không có nguồn thì ``None``. Giá trị
  S2 được giải mã thực thể HTML (``&amp;`` → ``&``); tên máy chủ preprint mà S2
  ghi vào ô venue (``ArXiv``, ``arXiv.org``, ``CoRR``) không phải nơi công bố nên
  bị bỏ qua và chuyển sang nguồn kế tiếp (thêm ở v3).
- Khóa ``arxiv_id``/``ref_arxiv_id`` khai báo ``nullable=False``.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import html
import re
from pathlib import Path
from typing import Any, Iterable

TABLES_CONTRACT = "m1-tables-v3"
DEFAULT_ROWS_PER_SHARD = 50_000

_CONTROL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")
_SPACE = re.compile(r"\s+")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
_NEW_ID = re.compile(r"\d{4}\.\d{4,5}")
_OLD_ID = re.compile(r"[a-z][a-z\-]*(\.[A-Z]{2})?/\d{7}")

PAPER_COLUMNS = ("arxiv_id", "title", "authors", "submission_date", "revised_dates", "venue")
REFERENCE_COLUMNS = ("arxiv_id", "ref_arxiv_id", "ref_title", "ref_authors",
                     "ref_submission_date", "ref_s2_id")


def papers_schema():
    """Schema Arrow tường minh của bảng ``papers``."""
    import pyarrow as pa
    return pa.schema([
        pa.field("arxiv_id", pa.string(), nullable=False),
        pa.field("title", pa.string()),
        pa.field("authors", pa.list_(pa.string())),
        pa.field("submission_date", pa.string()),
        pa.field("revised_dates", pa.list_(pa.string())),
        pa.field("venue", pa.string()),
    ])


def references_schema():
    """Schema Arrow tường minh của bảng ``references``."""
    import pyarrow as pa
    return pa.schema([
        pa.field("arxiv_id", pa.string(), nullable=False),
        pa.field("ref_arxiv_id", pa.string(), nullable=False),
        pa.field("ref_title", pa.string()),
        pa.field("ref_authors", pa.list_(pa.string())),
        pa.field("ref_submission_date", pa.string()),
        pa.field("ref_s2_id", pa.string()),
    ])


def schema_for(table: str):
    """Trả schema theo tên bảng; tên lạ là lỗi."""
    if table == "papers":
        return papers_schema()
    if table == "references":
        return references_schema()
    raise ValueError(f"Unknown M1 table: {table!r}")


def normalize_iso_date(value: Any) -> str | None:
    """Đổi ngày/datetime ISO sang ``YYYY-MM-DD`` (UTC); ``None`` giữ nguyên.

    Datetime không có múi giờ được coi là UTC (arXiv và Kaggle đều ghi UTC).
    Giá trị không phải chuỗi ISO hợp lệ gây ``ValueError``.
    """
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Invalid ISO date: {value!r}")
    text = value.strip()
    if len(text) == 10 and _DATE.fullmatch(text):
        return date.fromisoformat(text).isoformat()
    try:
        moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"Invalid ISO date: {value!r}") from None
    if moment.tzinfo is not None:
        moment = moment.astimezone(timezone.utc)
    return moment.date().isoformat()


def clean_text(value: Any) -> str | None:
    """Gộp khoảng trắng, bỏ ký tự điều khiển; chuỗi rỗng sau làm sạch thành ``None``."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"Expected text, got {type(value).__name__}")
    text = _SPACE.sub(" ", _CONTROL.sub(" ", value)).strip()
    return text or None


def clean_authors(values: Any) -> list[str] | None:
    """Làm sạch từng tên; giữ ``None`` (chưa quan sát) khác ``[]`` (rỗng thật)."""
    if values is None:
        return None
    if not isinstance(values, list):
        raise ValueError("Authors must be a list or None")
    cleaned = [clean_text(name) for name in values]
    return [name for name in cleaned if name]


def text_needs_cleaning(value: Any) -> bool:
    """True khi ``clean_text`` sẽ đổi giá trị (dùng để đếm dòng bị ảnh hưởng)."""
    return isinstance(value, str) and clean_text(value) != value


def select_venue(journal_ref: Any = None, s2_paper: dict | None = None) -> tuple[str | None, str | None]:
    """Chọn venue theo thứ tự ưu tiên đã chốt; trả ``(venue, nguồn)``."""
    candidate = clean_text(journal_ref) if isinstance(journal_ref, str) else None
    if candidate:
        return candidate, "arxiv_journal_ref"
    paper = s2_paper if isinstance(s2_paper, dict) else {}
    journal = paper.get("journal") if isinstance(paper.get("journal"), dict) else {}
    publication_venue = (paper.get("publicationVenue")
                         if isinstance(paper.get("publicationVenue"), dict) else {})
    for source, raw in (("s2_journal", journal.get("name")),
                        ("s2_venue", paper.get("venue")),
                        ("s2_publication_venue", publication_venue.get("name"))):
        candidate = clean_text(html.unescape(raw)) if isinstance(raw, str) else None
        if candidate and not is_preprint_placeholder(candidate):
            return candidate, source
    return None, None


_PREPRINT_PLACEHOLDERS = frozenset({"arxiv", "arxivorg", "corr"})
_HTML_ENTITY = re.compile(r"&(?:[A-Za-z]+|#\d+|#x[0-9A-Fa-f]+);")


def _venue_key(value: str) -> str:
    return "".join(ch for ch in value.casefold() if ch.isalnum())


def is_preprint_placeholder(value: Any) -> bool:
    """True khi venue chỉ là tên máy chủ preprint S2 ghi cho bài chưa công bố."""
    return isinstance(value, str) and _venue_key(value) in _PREPRINT_PLACEHOLDERS


def is_arxiv_identifier(value: Any) -> bool:
    """ID arXiv gốc không hậu tố phiên bản, kiểu mới hoặc kiểu cũ."""
    return isinstance(value, str) and bool(_NEW_ID.fullmatch(value) or _OLD_ID.fullmatch(value))


def paper_row(metadata: dict, *, venue: str | None) -> dict:
    """Chiếu metadata hiệu lực của một bài sang hàng ``papers``."""
    revised = metadata.get("revised_dates")
    return {
        "arxiv_id": str(metadata["arxiv_id"]),
        "title": clean_text(metadata.get("title")),
        "authors": clean_authors(metadata.get("authors")),
        "submission_date": normalize_iso_date(metadata.get("submission_date")),
        "revised_dates": None if revised is None else [normalize_iso_date(d) for d in revised],
        "venue": venue,
    }


def reference_rows(arxiv_id: str, items: Iterable[dict], *,
                   conflicts: list | None = None) -> list[dict]:
    """Chiếu item S2 có arXiv ID sang hàng ``references``; gộp cạnh trùng.

    Ngày lấy ``submission_date`` rồi ``publication_date`` của item S2, không suy
    từ ID. Cạnh trùng giữ giá trị đầu, lấp trường trống, ghi xung đột nếu khác.
    """
    rows: dict[tuple[str, str], dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        ref_id = item.get("arxiv_id")
        if not isinstance(ref_id, str) or not ref_id.strip():
            continue
        ref_id = ref_id.strip()
        row = {
            "arxiv_id": str(arxiv_id),
            "ref_arxiv_id": ref_id,
            "ref_title": clean_text(item.get("title")),
            "ref_authors": clean_authors(item.get("authors")),
            "ref_submission_date": normalize_iso_date(
                item.get("submission_date") or item.get("publication_date")),
            "ref_s2_id": clean_text(item.get("s2_paper_id")),
        }
        key = (row["arxiv_id"], ref_id)
        if key not in rows:
            rows[key] = row
            continue
        kept = rows[key]
        for field in REFERENCE_COLUMNS[2:]:
            old, new = kept[field], row[field]
            if old in (None, []) and new not in (None, []):
                kept[field] = new
            elif old not in (None, []) and new not in (None, []) and old != new and conflicts is not None:
                conflicts.append({"arxiv_id": key[0], "ref_arxiv_id": key[1], "field": field,
                                  "kept": old, "discarded": new})
    return list(rows.values())


def validate_tables(papers: list[dict], references: list[dict], *,
                    expected_ids: Iterable[str] | None = None) -> dict:
    """Kiểm khóa, kiểu, ngày ISO, văn bản sạch và khóa ngoại của hai bảng."""
    issues: list[str] = []
    counts: dict[str, int] = {}

    def issue(kind: str, detail: str) -> None:
        counts[kind] = counts.get(kind, 0) + 1
        if len(issues) < 50:
            issues.append(f"{kind}: {detail}")

    def check_date(kind: str, value: Any, where: str) -> None:
        if value is not None and not (isinstance(value, str) and _DATE.fullmatch(value)):
            issue(kind, f"{where} -> {value!r}")

    def check_text(kind: str, value: Any, where: str) -> None:
        if value is not None and (not isinstance(value, str) or text_needs_cleaning(value)):
            issue(kind, where)

    def check_list(kind: str, value: Any, where: str) -> None:
        if value is not None and (not isinstance(value, list)
                                  or any(not isinstance(x, str) or not x for x in value)):
            issue(kind, where)

    paper_ids: set[str] = set()
    for index, row in enumerate(papers):
        if set(row) != set(PAPER_COLUMNS):
            issue("paper_columns", f"row {index}: {sorted(row)}")
            continue
        aid = row["arxiv_id"]
        if not is_arxiv_identifier(aid):
            issue("paper_invalid_arxiv_id", f"row {index}: {aid!r}")
        elif aid in paper_ids:
            issue("paper_duplicate_arxiv_id", aid)
        paper_ids.add(aid)
        check_text("paper_unclean_title", row["title"], aid)
        check_text("paper_unclean_venue", row["venue"], aid)
        if is_preprint_placeholder(row["venue"]):
            issue("paper_preprint_placeholder_venue", aid)
        if isinstance(row["venue"], str) and _HTML_ENTITY.search(row["venue"]):
            issue("paper_html_entity_venue", aid)
        check_list("paper_invalid_authors", row["authors"], aid)
        check_list("paper_invalid_revised_dates", row["revised_dates"], aid)
        check_date("paper_invalid_submission_date", row["submission_date"], aid)
        dates = row["revised_dates"] or []
        for value in dates:
            check_date("paper_invalid_revised_date", value, aid)
        if dates != sorted(dates, key=str):
            issue("paper_unsorted_revised_dates", aid)
    if expected_ids is not None:
        expected = set(expected_ids)
        for aid in sorted(paper_ids - expected):
            issue("paper_out_of_scope", aid)

    edges: set[tuple[str, str]] = set()
    for index, row in enumerate(references):
        if set(row) != set(REFERENCE_COLUMNS):
            issue("reference_columns", f"row {index}: {sorted(row)}")
            continue
        aid, ref = row["arxiv_id"], row["ref_arxiv_id"]
        if not is_arxiv_identifier(aid):
            issue("reference_invalid_arxiv_id", f"row {index}: {aid!r}")
        elif aid not in paper_ids:
            issue("reference_citing_paper_missing", aid)
        if not is_arxiv_identifier(ref):
            issue("reference_invalid_ref_arxiv_id", f"{aid} -> {ref!r}")
        if (aid, ref) in edges:
            issue("reference_duplicate_edge", f"{aid} -> {ref}")
        edges.add((aid, ref))
        check_text("reference_unclean_title", row["ref_title"], f"{aid} -> {ref}")
        check_list("reference_invalid_authors", row["ref_authors"], f"{aid} -> {ref}")
        check_date("reference_invalid_date", row["ref_submission_date"], f"{aid} -> {ref}")
    return {"is_valid": not counts, "contract": TABLES_CONTRACT,
            "papers": len(papers), "references": len(references),
            "issue_counts": counts, "issues": issues}


def to_arrow(rows: list[dict], table: str):
    """Dựng bảng Arrow theo schema; từ chối null ở cột ``nullable=False``.

    pyarrow không tự cưỡng chế ``nullable=False`` khi dựng từ list Python.
    """
    import pyarrow as pa
    schema = schema_for(table)
    arrow = pa.Table.from_pylist(rows, schema=schema)
    for field in schema:
        if not field.nullable and arrow.column(field.name).null_count:
            raise ValueError(f"{table}.{field.name} has null values but is declared NOT NULL")
    return arrow


def file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def write_table(rows: list[dict], table: str, destination: str | Path) -> dict:
    """Ghi một file Parquet với schema tường minh; trả số dòng/byte/SHA-256."""
    import pyarrow.parquet as pq
    path = Path(destination)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    pq.write_table(to_arrow(rows, table), temporary)
    temporary.replace(path)
    return {"rows": len(rows), "bytes": path.stat().st_size, "sha256": file_sha256(path)}


def write_table_shards(rows: list[dict], table: str, data_root: str | Path, *,
                       rows_per_shard: int = DEFAULT_ROWS_PER_SHARD) -> list[dict]:
    """Ghi ``data/<table>/part-XXXXX.parquet``; cùng schema ở mọi shard.

    Thư mục bảng phải chưa tồn tại để không trộn shard của lần chạy khác.
    """
    if rows_per_shard <= 0:
        raise ValueError("rows_per_shard must be positive")
    root = Path(data_root) / table
    if root.exists():
        raise FileExistsError(f"Refusing to mix shards into existing directory: {root}")
    root.mkdir(parents=True)
    shards = []
    chunks = [rows[i:i + rows_per_shard] for i in range(0, len(rows), rows_per_shard)] or [[]]
    for number, chunk in enumerate(chunks):
        relative = f"{table}/part-{number:05d}.parquet"
        info = write_table(chunk, table, Path(data_root) / relative)
        shards.append({"path": f"data/{relative}", **info})
    return shards
