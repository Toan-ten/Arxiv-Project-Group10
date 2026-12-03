"""Hợp đồng lưu trữ M1 v2: hằng trạng thái, chính sách, ngoại lệ và helper thuần (kiểm giá trị, đường dẫn, ghi JSON atomic).

Module lá: không import module M1 nào khác ngoài ``src.id_ranges``, nên validation/BBL/arXiv có thể dùng mà không tạo vòng với ``src.storage``.
"""

import json
import os
import re
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path, PurePosixPath


CONTRACT_VERSION = 2
STAGES = {
    "not_attempted", "in_progress", "partial", "complete",
    "not_found", "failed", "interrupted",
}
SOURCE_ERRORS = {
    "timeout", "dns_error", "connection_error", "tls_error", "http_error",
    "rate_limited", "server_error", "archive_error", "unsafe_archive",
    "unsupported_source", "invalid_response", "size_limit", "storage_error",
    "output_exists", "validation_failed",
    "http_error_404_unverified", "version_not_found", "transient_error", "permanent_error",
}
DISCOVERY_STATES = SOURCE_ERRORS | {
    "not_attempted", "found", "not_found", "api_error", "invalid_xml",
}
TERMINAL = {"success", "no_tex_source", "withdrawn_version"}
VERSION_STATES = TERMINAL | SOURCE_ERRORS | {"pending", "in_progress", "interrupted"}
RETRYABLE = {
    "pending", "interrupted", "timeout", "dns_error", "connection_error",
    "rate_limited", "server_error", "transient_error",
}
# Chính sách xử lý source được ghi vào từng bản ghi phiên bản làm xuất xứ.
# Bản ghi lỗi dưới chính sách khác không được tự mở lại: corpus cũ phải chạy lại.
SOURCE_EXTRACTION_POLICY = "source-extract-v2"
# Trạng thái source được chấp nhận là ngoại lệ vĩnh viễn có ghi chú (Q&A 23.2):
# lỗi đã thử lại dưới chính sách hiện hành và không thể sửa bằng thử lại thêm.
# Dùng chung giữa paper_pipeline._run_history() và phases.audit._source_exception()
# để một nơi duy nhất quyết định trạng thái nào được coi là "đã chốt, không
# cần audit thêm" (khác ``validation_failed``/``output_exists``, vẫn cần người
# kiểm tra vì có thể là dữ liệu đã hỏng, không chỉ là lỗi tải nguồn).
PERMANENT_SOURCE_FAILURES = {"http_error_404_unverified", "unsupported_source",
                             "size_limit", "unsafe_archive"}


def is_accepted_permanent_source_failure(record):
    """True khi bản ghi version bị chặn (``blocked``) là lỗi vĩnh viễn đã được
    chính sách hiện hành chấp nhận, không cần audit thêm trước khi hệ thống
    tiếp tục lấy lịch sử phiên bản hoặc gọi S2 cho bài chứa nó: 404 xác nhận
    qua ``http_error``/``http_error_404_unverified``, hoặc một trạng thái
    trong ``PERMANENT_SOURCE_FAILURES`` ghi dưới ``SOURCE_EXTRACTION_POLICY``
    hiện hành. Trạng thái khác vẫn chặn vì có thể là dữ liệu đã hỏng.
    """
    status = record.get("status")
    if status in {"http_error", "http_error_404_unverified"}:
        return record.get("http_status") == 404
    if status in PERMANENT_SOURCE_FAILURES:
        return record.get("extraction_policy") == SOURCE_EXTRACTION_POLICY
    return False
HTML_SUBMISSION_POLICY = "html-submission-v1"
ZIP_SIGNATURE_POLICY = "zip-signature-v1"
PAPER_STATES = {
    "not_attempted", "in_progress", "partial", "failed", "interrupted",
    "not_found", "complete", "complete_with_no_tex", "complete_with_withdrawn",
}


class StorageError(ValueError):
    """Đầu vào, danh tính, hợp đồng hoặc checkpoint không hợp lệ."""


class IntegrityError(StorageError):
    """Đầu ra hiện có không đủ tin cậy để dùng hoặc ghi đè an toàn."""


def _now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _require(condition, message):
    if not condition:
        raise StorageError(message)


def _state(value, choices, field):
    _require(isinstance(value, str) and value in choices,
             f"Invalid {field}: expected a supported state string")


def _clone(value):
    try:
        return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))
    except (TypeError, ValueError) as exc:
        raise StorageError("Expected finite, JSON-serializable data") from exc


def _keys(value, names):
    _require(isinstance(value, dict) and set(names) <= value.keys(),
             "Missing fields or invalid JSON object")


def _strings(value):
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _valid_date(value):
    if not isinstance(value, str):
        return False
    try:
        if len(value) == 10:
            date.fromisoformat(value)
        else:
            datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return True


_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {
    f"{prefix}{n}" for prefix in ("COM", "LPT") for n in range(1, 10)
}


def _relative(value, *, portable=False):
    """Kiểm đường dẫn tương đối POSIX an toàn.

    ``portable=True`` còn từ chối tên thiết bị Windows (dùng cho thư mục output
    do người dùng chọn). Tệp source arXiv như ``con.tex`` là tên hợp lệ trên
    POSIX/Colab/Drive nên không bị từ chối theo mặc định (source-extract-v2).
    """
    _require(isinstance(value, str) and value and "\\" not in value,
             "Source paths must use relative POSIX notation")
    parts = value.split("/")
    _require(
        all(part not in {"", ".", ".."} and not part.endswith((" ", "."))
            and not any(ord(char) < 32 or char in ':*?"<>|' for char in part)
            and not (portable and part.split(".")[0].upper() in _RESERVED)
            for part in parts),
        "Unsafe source path",
    )
    _require(not PurePosixPath(value).is_absolute(), "Absolute source path")
    return parts


def _version(value):
    _require(isinstance(value, str) and re.fullmatch(r"v[1-9][0-9]*", value),
             "Expected version name v1, v2, ...")
    return value


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result, "Duplicate JSON key")
        result[key] = value
    return result


def _atomic_json(path, payload):
    """Ghi/thay thế nguyên tử; nếu thất bại thì tệp JSON trước đó vẫn nguyên vẹn."""
    descriptor, temporary = tempfile.mkstemp(
        prefix=f".{path.name}.", suffix=".tmp", dir=path.parent,
    )
    temporary = Path(temporary)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        if os.name != "nt":
            # Không phải hệ thống tệp nào cũng hỗ trợ fsync thư mục.
            try:
                directory = os.open(path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory)
                finally:
                    os.close(directory)
            except OSError:
                pass
    finally:
        temporary.unlink(missing_ok=True)
