"""Trang gán nhãn và kiểm quota thủ công M3, ngoại tuyến."""

import csv
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from build_m3_review_page import build_payload  # noqa: E402


def _package(tmp_path, entries=20, papers=("2501.02649",)):
    review = tmp_path / "manual_review"
    review.mkdir()
    source, rows = {}, []
    for aid in papers:
        bib = [{"arxiv_id": aid, "citation_key": f"k{i:02d}", "title": f"Paper title {i}",
                "authors": ["A. Smith"], "year": 2020} for i in range(entries)]
        refs = [{"arxiv_id": aid, "ref_arxiv_id": f"2401.{i:05d}", "ref_title": f"Paper title {i}",
                 "ref_authors": ["Alice Smith"], "ref_submission_date": "2020-01-01"} for i in range(entries)]
        refs.append({"arxiv_id": aid, "ref_arxiv_id": "2301.00001", "ref_title": "</script><b>x</b>",
                     "ref_authors": [], "ref_submission_date": None})
        source[aid] = {"entries": bib, "references": refs}
        rows += [{"arxiv_id": aid, "citation_key": b["citation_key"], "groundtruth_arxiv_id": "",
                  "reviewer": "", "evidence": "", "input_fingerprint": "fp-" + aid} for b in bib]
    (review / "source.json").write_text(json.dumps(source), encoding="utf-8")
    with (review / "labels.csv").open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    (tmp_path / "run_manifest.json").write_text(json.dumps({"manual_pool": list(papers)}), encoding="utf-8")
    return review


def test_payload_lists_every_candidate_without_preselecting(tmp_path):
    review = _package(tmp_path)
    paper = build_payload(review)["papers"][0]
    assert len(paper["entries"]) == 20
    entry = paper["entries"][3]
    assert len(entry["candidates"]) == 21
    assert entry["candidates"][0]["id"] == "2401.00003" and entry["candidates"][0]["sim"] == 1.0
    assert entry["prefill"]["groundtruth_arxiv_id"] == ""
    assert entry["fingerprint"] == "fp-2501.02649"


def test_page_escapes_script_end_in_data(tmp_path):
    review = _package(tmp_path)
    subprocess.run([sys.executable, str(ROOT / "scripts" / "build_m3_review_page.py"), str(review),
                    "--title", "24120260"], check=True, capture_output=True)
    html = (review / "review.html").read_text(encoding="utf-8")
    data = html.split('<script id="data" type="application/json">', 1)[1].split("</script>", 1)[0]
    assert json.loads(data.replace("<\\/", "</"))["papers"][0]["arxiv_id"] == "2501.02649"
    assert "labels_24120260.csv" in html


def _quota(tmp_path, review, decide):
    with (review / "labels.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    for i, row in enumerate(rows):
        row.update(decide(i, row))
    filled = tmp_path / "filled.csv"
    with filled.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    out = tmp_path / "quota.json"
    subprocess.run([sys.executable, str(ROOT / "scripts" / "check_m3_manual_quota.py"),
                    "--member", f"24120260={filled}", "--manifest", f"24120260={tmp_path / 'run_manifest.json'}",
                    "--output", str(out)], check=True, capture_output=True)
    return json.loads(out.read_text())


def test_quota_counts_only_decided_entries_with_provenance(tmp_path):
    papers = tuple(f"2501.0{2650 + i}" for i in range(5))
    review = _package(tmp_path, papers=papers)
    full = _quota(tmp_path, review, lambda i, r: {"groundtruth_arxiv_id": "NO_MATCH" if i % 4 else "2401.00000",
                                                  "reviewer": "Anh", "evidence": "checked"})
    member = full["members"]["24120260"]
    assert member["passed"] and full["group"]["passed"] is False  # one member cannot meet the group rule
    assert member["labelled_entries"] == {"numerator": 100, "denominator": 100}
    assert member["no_match_share"] == {"numerator": 75, "denominator": 100}
    partial = _quota(tmp_path, review, lambda i, r: {
        "groundtruth_arxiv_id": "UNRESOLVED" if i == 0 else ("NO_MATCH" if i == 1 else "2401.00000"),
        "reviewer": "Anh", "evidence": "" if i == 2 else "checked"})
    member = partial["members"]["24120260"]
    assert not member["passed"] and member["qualifying_publications"] == 4
    first = member["publications"][0]
    assert first["unresolved"] == 1 and first["missing_provenance"] == 1 and first["labelled"] == 18
