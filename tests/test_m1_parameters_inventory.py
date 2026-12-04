"""Kiểm tra bảng Book và cờ hiệu lực theo chuỗi gọi M1 đã ghim."""

import ast
import csv
import hashlib
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
OPERATIONS = ROOT / "docs/operations"
BOOK_COLUMNS = [
    "name", "location", "default", "notebook_value", "unit", "group",
    "basis", "evidence_status", "experiment", "note",
]


def read_csv(name):
    with (OPERATIONS / name).open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        return reader.fieldnames, list(reader)


def source(path):
    return ast.parse((ROOT / path).read_text(encoding="utf-8"))


def function(tree, name):
    return next(node for node in ast.walk(tree)
                if isinstance(node, ast.FunctionDef) and node.name == name)


def attribute_calls(tree, name):
    return [node for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute) and node.func.attr == name]


def test_book_is_exact_key_projection_with_valid_provenance():
    columns, rows = read_csv("m1_parameters.csv")
    book_columns, book = read_csv("m1_parameters_key.csv")
    assert columns == BOOK_COLUMNS + ["in_final_flow", "key_parameter"]
    assert book_columns == BOOK_COLUMNS
    assert len({row["name"] for row in rows}) == len(rows)
    assert 20 <= len(book) <= 30
    assert book == [
        {column: row[column] for column in BOOK_COLUMNS}
        for row in rows if row["key_parameter"] == "yes"
    ]
    for row in rows:
        assert row["group"] in {"A", "B", "C", "P", "N"}
        assert row["in_final_flow"] in {"yes", "no"}
        assert row["key_parameter"] in {"yes", "no"}
        path, line = row["location"].rsplit(":", 1)
        assert 0 < int(line) <= len((ROOT / path).read_text().splitlines())
        if row["group"] == "N":
            assert row["in_final_flow"] == row["key_parameter"] == "no"
            assert "Không cần thực nghiệm" in row["experiment"]
        if row["group"] == "C":
            assert row["in_final_flow"] == row["key_parameter"] == "yes"
            assert not row["experiment"] or row["experiment"] in {"E2", "E4", "E5"}
    assert 0 < sum(row["group"] == "C" for row in rows) <= 12


def test_markdown_main_table_has_only_book_rows_and_matches_values():
    _, book = read_csv("m1_parameters_key.csv")
    text = (OPERATIONS / "m1_parameters.md").read_text(encoding="utf-8")
    table = text.split("## Bảng tham số chính dùng cho Book\n", 1)[1]
    table = table.split("## Phụ lục", 1)[0]
    lines = [line for line in table.splitlines() if line.startswith("| ")][2:]
    assert len(lines) == len(book)
    for line, row in zip(lines, book, strict=True):
        cells = [row[column].replace("|", "\\|").replace("\n", "<br>")
                 for column in BOOK_COLUMNS]
        path, number = row["location"].rsplit(":", 1)
        cells[1] = f"[{row['location']}](../../{path}#L{number})"
        assert line == "| " + " | ".join(cells) + " |"


def test_rate_limiter_inventory_distinguishes_keyed_scope_from_defaults():
    _, rows = read_csv("m1_parameters.csv")
    inventory = {row["name"]: row for row in rows}
    semantic = source("src/m1/s2/client.py")
    limiter = next(node for node in semantic.body
                   if isinstance(node, ast.ClassDef) and node.name == "RateLimiter")
    init = function(limiter, "__init__")
    defaults = dict(zip(
        [arg.arg for arg in init.args.args][-len(init.args.defaults):],
        init.args.defaults, strict=True,
    ))
    for field in ("window_seconds", "max_requests_per_window"):
        row = inventory[f"semantic_scholar.RateLimiter.__init__.{field}"]
        assert row["group"] == "A" and row["in_final_flow"] == "no"
        assert ast.literal_eval(row["default"]) == ast.literal_eval(defaults[field])
        path, line = row["location"].rsplit(":", 1)
        assert path == "src/m1/s2/client.py"
        assert field in (ROOT / path).read_text().splitlines()[int(line) - 1]
    phase = source("src/m1/phases/s2.py")
    scope = function(phase, "_s2_request_scope")
    call, = attribute_calls(scope, "RateLimiter")
    window, = [kw.value for kw in call.keywords if kw.arg == "max_requests_per_window"]
    assert ast.literal_eval(window) is None
    row = inventory["s2_phase._s2_request_scope.max_requests_per_window"]
    assert row["group"] == "A" and row["in_final_flow"] == "yes"
    assert row["notebook_value"] == "None" and row["key_parameter"] == "yes"
    run = function(phase, "run_m1_s2_member")
    assert any(isinstance(node, ast.Call)
               and isinstance(node.func, ast.Name)
               and node.func.id == "_required_m1_secret"
               and any(isinstance(arg, ast.Constant)
                       and arg.value == "SEMANTIC_SCHOLAR_API_KEY" for arg in node.args)
               for node in ast.walk(run))


def test_effective_sampler_and_metadata_branch_are_not_marked_unused():
    _, rows = read_csv("m1_parameters.csv")
    inventory = {row["name"]: row for row in rows}
    runner = function(source("src/m1/runtime/measured_run.py"), "run_benchmark")
    calls = attribute_calls(runner, "benchmark_pipeline")
    assert len(calls) == 1
    for field in ("sample_interval", "disk_interval"):
        assert field in {keyword.arg for keyword in calls[0].keywords}
        row = inventory[f"benchmark.benchmark_pipeline.{field}"]
        assert row["in_final_flow"] == "yes" and row["group"] == "P"
    assert "legacy.benchmark.join_timeout" not in inventory
    assert not any("enrich_cohort_s2" in name for name in inventory)
    phase = source("src/m1/phases/s2.py")
    metadata = function(phase, "_fetch_s2_metadata_batch")
    call, = attribute_calls(metadata, "fetch_metadata")
    batch, = [kw.value for kw in call.keywords if kw.arg == "batch_size"]
    assert ast.unparse(batch) == "_scope_settings().metadata_batch_size"
    cohort = function(phase, "_process_s2_cohort")
    batch_branch = next(node for node in ast.walk(cohort)
                        if isinstance(node, ast.If)
                        and ast.unparse(node.test) == "strategy == 'batch_m1'"
                        and any(isinstance(child, ast.Name)
                                and child.id == "_fetch_s2_metadata_batch"
                                for child in ast.walk(node)))
    assert batch_branch is not None
    assert any(isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
               and node.func.id == "fetch" for node in ast.walk(cohort))
    row = inventory["config.S2Settings.metadata_batch_size"]
    assert row["group"] == "C" and row["in_final_flow"] == "yes"


def test_source_scan_hashes_match_current_inventory_sources():
    text = (OPERATIONS / "m1_parameters.md").read_text(encoding="utf-8")
    hashes = dict(re.findall(r"\| `([^`]+)` \| `([a-f0-9]{64})` \|", text))
    expected = {path.relative_to(ROOT).as_posix() for path in (ROOT / "src").rglob("*.py")}
    expected.add("notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb")
    assert set(hashes) == expected
    for path, digest in hashes.items():
        assert hashlib.sha256((ROOT / path).read_bytes()).hexdigest() == digest
    assert "live_smoke.md" not in text


def test_every_m1config_field_has_one_inventory_row_at_its_declaration():
    from dataclasses import fields
    from src.m1.config import ArxivSettings, AutoResume429, M1Config, S2Settings
    _, rows = read_csv("m1_parameters.csv")
    inventory = {row["name"]: row for row in rows}
    lines = (ROOT / "src/m1/config.py").read_text(encoding="utf-8").splitlines()
    expected = {"config.M1Config.session_budget_seconds"} | {
        f"config.{cls.__name__}.{field.name}"
        for cls in (ArxivSettings, S2Settings, AutoResume429) for field in fields(cls)}
    assert expected == {name for name in inventory if name.startswith("config.")}
    defaults = M1Config()
    for name in expected:
        path, line = inventory[name]["location"].rsplit(":", 1)
        field = name.rsplit(".", 1)[1]
        assert path == "src/m1/config.py"
        assert lines[int(line) - 1].lstrip().startswith(f"{field}:"), name
    assert not any(name.startswith(("s2_phase.S2_DEFAULTS", "notebook.run_m1_")) for name in inventory)
    assert defaults.s2.reference_strategy == "batch_m1"


# Tên ngữ nghĩa: dòng nguồn không chứa nguyên văn tên tham số hay giá trị mặc định
# (ví dụ khóa ``Lock()``, ``random.uniform``, ``1024 * 1024``). Đã duyệt tay từng dòng.
SEMANTIC_LOCATION_ROWS = {
    "arxiv.concurrent_connections", "arxiv.backoff_jitter", "arxiv.default_exponential_schedule",
    "arxiv.single_response_bytes", "bbl.read_chunk", "sampler.join_grace",
    "fast.scratch_selection", "fast.effective_max_attempts", "kaggle.hash_chunk",
    "kaggle.progress_hash_chunk", "kaggle.progress_hash_threshold", "checkpoint.hash_chunk",
    "s2.concurrent_connections", "s2.backoff_jitter",
}


def test_every_inventory_location_points_at_its_parameter():
    """Bắt lỗi số dòng trôi sau khi sửa mã: vị trí phải chỉ đúng dòng khai báo/dùng."""
    _, rows = read_csv("m1_parameters.csv")
    cache, drifted = {}, []
    for row in rows:
        path, line_number = row["location"].rsplit(":", 1)
        lines = cache.setdefault(path, (ROOT / path).read_text(encoding="utf-8").splitlines())
        index = int(line_number) - 1
        line = lines[index] if 0 <= index < len(lines) else ""
        default = row["default"].split(" ")[0]
        if (row["name"].rsplit(".", 1)[-1] in line
                or default.replace("_", "") in line.replace("_", "")
                or row["name"] in SEMANTIC_LOCATION_ROWS):
            continue
        drifted.append(f"{row['name']} @ {row['location']}: {line.strip()[:60]}")
    assert drifted == []
