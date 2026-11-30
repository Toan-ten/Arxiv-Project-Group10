"""Đoạn nguồn thật khóa sáu lỗi; chỉ giữ xfail cho milestone chưa xử lý."""
import hashlib
import json
from pathlib import Path
import re

import pytest

from src.m2.bibliography import parse_bbl
from src.m2.latex import ParseError
from src.m2.parser import parse_versions

FIXTURES = Path(__file__).parent / "fixtures/m2_bibliography"
CASES = json.loads((FIXTURES / "manifest.json").read_text(encoding="utf-8"))
REASONS = {
    1: "MS4: thân TeX lỗi làm mất bibliography đọc được",
    2: "MS2: thiếu ranh giới newblock ở title IEEEtran",
    3: "MS2: year lấy số trong định danh thay năm xuất bản",
    4: "MS2: title còn lệnh LaTeX định dạng",
    5: "MS3: setup BBL tĩnh chưa được hỗ trợ",
    6: "MS3: title có nhãn bibinfo vẫn bị mất",
}


def test_real_fixture_inventory_and_checksums():
    for issue in range(1, 7):
        cases = [c for c in CASES if c["issue"] == issue]
        assert len(cases) >= 3
        assert len({c["source"]["path"] + "|" + c["key"] for c in cases}) >= 3
    for case in CASES:
        raw = (FIXTURES / case["fixture"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == case["fixture_sha256"]
        assert len(raw) < 15000
        assert len(case["source"]["sha256"]) == 64
        assert case["key"]


@pytest.mark.parametrize("case", [
    pytest.param(c, id=c["fixture"], marks=[] if c["issue"] in {2, 3, 4, 5, 6} else pytest.mark.xfail(
        strict=True, reason=REASONS[c["issue"]], raises=(AssertionError, ParseError)))
    for c in CASES
])
def test_real_bibliography_recovery(case, tmp_path):
    text = (FIXTURES / case["fixture"]).read_text(encoding="utf-8")
    if case["issue"] == 1:
        (tmp_path / "main.bbl").write_text(text, encoding="utf-8")
        (tmp_path / "main.tex").write_text(
            r"\documentclass{article}\begin{document}" + case["body"]
            + r"\input{main.bbl}\end{document}", encoding="utf-8")
        result = parse_versions(case["source"]["arxiv_id"], [(1, tmp_path)])
        assert result["versions"][0]["status"] == "bibliography_only"
        assert result["bibtex"] and result["bibtex"][0]["citation_key"] == case["key"]
        assert result["elements"] == []
        assert result["hierarchy"] == []
        return
    entries = parse_bbl(text, enriched=True)
    assert len(entries) == 1
    entry = entries[0]
    assert entry["key"] == case["key"]
    if case["issue"] == 2:
        expected = re.sub(r"\s+", " ", case["expected_title_source"]).strip()
        assert entry["title"] == expected
        assert entry["authors"]
    elif case["issue"] == 3:
        assert entry["year"] == case["expected_year"]
    elif case["issue"] == 4:
        assert entry["title"]
        assert all(command not in entry["title"] for command in case["forbidden_commands"])
        assert all(fragment in entry["title"] for fragment in case["expected_title_fragments"])
    elif case["issue"] == 5:
        assert entry["key"] == case["expected_key"]
    elif case["issue"] == 6:
        assert entry["title"]
        assert entry["field_evidence"]["title"]["method"] == "labelled_macro"
        assert all(fragment in entry["title"] for fragment in case["expected_title_fragments"])
