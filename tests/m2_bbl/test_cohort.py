from __future__ import annotations

"""Kiểm thử ngoại tuyến cho điều phối BBL -> BibTeX Nhóm A trên các cohort (src/m2/bbl_cohort.py)."""

import csv
import hashlib
import json
import tarfile
from pathlib import Path

from scripts.run_m2_bbl import main as run_bbl_qa_cli
from src.bbl_handling import apply_bbl_source_policy
from src.id_ranges import arxiv_id_to_folder_key
from src.m2 import bbl_cohort as bbl_qa
from src.m2 import runner


BBL_BIBITEM = (
    r"\begin{thebibliography}{1}"
    r"\bibitem{k1}Alice.\newblock Corpus paper.\newblock Venue, 2020."
    r"\end{thebibliography}"
)

BBL_BIBLATEX = (
    r"\refsection{0}\datalist[entry]{none}"
    r"\entry{k2}{article}{}\field{title}{Artifact paper}\field{year}{2021}"
    r"\endentry\enddatalist\endrefsection"
)

BBL_AMBIGUOUS = (
    r"\begin{thebibliography}{1}"
    r"\bibitem{k3}Bob.\newblock Ambiguous.\newblock Conf, 2022."
    r"\end{thebibliography}"
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_paper(corpus: Path, aid: str, versions_files: dict[int, dict[str, str]], *, mssv: str) -> Path:
    paper = corpus / arxiv_id_to_folder_key(aid)
    versions_meta = {}
    for ver, files in versions_files.items():
        vdir = paper / f"v{ver}"
        vdir.mkdir(parents=True, exist_ok=True)
        checksums = {}
        for rel, content in files.items():
            target = vdir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            data = content.encode("utf-8")
            target.write_bytes(data)
            checksums[rel] = _sha256(data)
        versions_meta[f"v{ver}"] = dict(status="success", files=sorted(files), file_checksums=checksums)
    identity = dict(contract_version=2, arxiv_id=aid, mssv=mssv)
    (paper / "metadata.json").write_text(json.dumps(identity), encoding="utf-8")
    (paper / "manifest.json").write_text(json.dumps(dict(identity, versions=versions_meta)), encoding="utf-8")
    return paper


def _pack_cohort_corpus(
    staging_corpus: Path,
    archives_dir: Path,
    cohort_num: int,
    expected_ids: list[str],
    included_ids: list[str],
) -> Path:
    archives_dir.mkdir(parents=True, exist_ok=True)
    name = f"cohort_{cohort_num:04d}_corpus.tar.gz"
    archive_path = archives_dir / name
    with tarfile.open(archive_path, "w:gz") as tar:
        for aid in sorted(included_ids):
            folder = staging_corpus / arxiv_id_to_folder_key(aid)
            tar.add(folder, arcname=folder.name)
    archive_sha = _sha256(archive_path.read_bytes())
    (archives_dir / f"{name}.sha256").write_text(f"{archive_sha}  {name}\n", encoding="utf-8")
    manifest = {
        "cohort_number": cohort_num,
        "archive_filename": name,
        "archive_sha256": archive_sha,
        "expected_ids": expected_ids,
        "expected_count": len(expected_ids),
        "included_ids": included_ids,
        "included_count": len(included_ids),
        "omitted_count": len(expected_ids) - len(included_ids),
    }
    (archives_dir / f"cohort_{cohort_num:04d}_corpus.manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    return archive_path


def _pack_cohort_artifacts(
    staging_corpus: Path,
    archives_dir: Path,
    cohort_num: int,
    papers_versions: list[tuple[str, int]],
    *,
    mssv: str,
) -> Path:
    stage = archives_dir / f"_tmp_stage_{cohort_num}"
    stage.mkdir(parents=True, exist_ok=True)
    archive_files: dict[str, str] = {}
    for aid, ver in papers_versions:
        paper = staging_corpus / arxiv_id_to_folder_key(aid)
        vdir = paper / f"v{ver}"
        manifest = json.loads((paper / "manifest.json").read_text(encoding="utf-8"))
        old_files = list(manifest["versions"][f"v{ver}"]["files"])
        remaining, policy = apply_bbl_source_policy(
            vdir, old_files, artifact_root=stage, mssv=mssv, arxiv_id=aid, version=f"v{ver}",
        )
        manifest["versions"][f"v{ver}"].update(
            files=remaining,
            file_checksums={f: _sha256((vdir / f).read_bytes()) for f in remaining},
            bbl_policy=policy,
        )
        (paper / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        if policy.get("index_path"):
            rel_list = [policy["index_path"]]
            for item in policy["items"]:
                for key in ("source_evidence_path", "derived_bib_path"):
                    if item.get(key):
                        rel_list.append(item[key])
            for rel in rel_list:
                archive_files[rel] = _sha256((stage / rel).read_bytes())
    name = f"cohort_{cohort_num:04d}_bbl_artifacts.tar.gz"
    archive_path = archives_dir / name
    with tarfile.open(archive_path, "w:gz") as tar:
        for rel in sorted(archive_files):
            tar.add(stage / rel, arcname=rel, recursive=False)
    archive_sha = _sha256(archive_path.read_bytes())
    (archives_dir / f"{name}.sha256").write_text(f"{archive_sha}  {name}\n", encoding="utf-8")
    (archives_dir / f"cohort_{cohort_num:04d}_bbl_artifacts.manifest.json").write_text(
        json.dumps({
            "cohort_number": cohort_num,
            "archive_filename": name,
            "archive_sha256": archive_sha,
            "files": dict(sorted(archive_files.items())),
            "file_count": len(archive_files),
        }),
        encoding="utf-8",
    )
    import shutil
    shutil.rmtree(stage)
    return archive_path


def test_bbl_qa_two_layouts_aggregation_and_resume(tmp_path, monkeypatch):
    assignments = bbl_qa.member_cohort_assignments()

    # 1. MSSV 24120260 (corpus layout, cohort 151): 1 converted + 1 not_converted + 1 non-Group-A (.bib)
    src_260 = tmp_path / "src_24120260"
    stage_260 = tmp_path / "_stage_260"
    c151_ids = assignments["24120260"]["cohorts"][0][1]
    _write_paper(stage_260, c151_ids[0], {
        1: {"main.tex": r"\documentclass{article}\begin{document}Hi \cite{k1}.\end{document}", "main.bbl": BBL_BIBITEM},
        2: {"main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}",
            "a.bbl": BBL_AMBIGUOUS, "b.bbl": BBL_AMBIGUOUS},
    }, mssv="24120260")
    _write_paper(stage_260, c151_ids[1], {
        1: {"main.tex": r"\documentclass{article}\begin{document}Bib \cite{b}.\bibliography{refs}\end{document}",
            "refs.bib": "@article{b, title={Has Bib}, year={2020}}", "main.bbl": BBL_BIBITEM},
    }, mssv="24120260")
    _pack_cohort_corpus(stage_260, src_260, 151, c151_ids, c151_ids[:2])
    # Thêm tệp .lock để xác nhận bị bỏ qua
    (src_260 / ".cohort_0151_corpus.tar.gz.lock").write_text("1234", encoding="utf-8")

    # 2. MSSV 24120035 (artifact layout, cohort 51 và 52): 1 bbl_fallback + 1 cohort 0 Nhóm A
    src_035 = tmp_path / "src_24120035"
    stage_035 = tmp_path / "_stage_035"
    c051_ids = assignments["24120035"]["cohorts"][0][1]
    c052_ids = assignments["24120035"]["cohorts"][1][1]
    _write_paper(stage_035, c051_ids[0], {
        1: {"main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}", "only.bbl": BBL_BIBLATEX},
    }, mssv="24120035")
    _pack_cohort_artifacts(stage_035, src_035, 51, [(c051_ids[0], 1)], mssv="24120035")
    _pack_cohort_corpus(stage_035, src_035, 51, c051_ids, [c051_ids[0]])
    (src_035 / ".cohort_0051_bbl_artifacts.tar.gz.lock").write_text("", encoding="utf-8")

    # Cohort 52 không có phiên bản Nhóm A (chỉ có .bib)
    _write_paper(stage_035, c052_ids[0], {
        1: {"main.tex": r"\documentclass{article}\begin{document}Ok.\end{document}",
            "refs.bib": "@article{x, title={Only bib}, year={2022}}"},
    }, mssv="24120035")
    _pack_cohort_artifacts(stage_035, src_035, 52, [], mssv="24120035")
    _pack_cohort_corpus(stage_035, src_035, 52, c052_ids, [c052_ids[0]])

    source_snapshot = {
        str(p): _sha256(p.read_bytes())
        for d in (src_260, src_035) for p in sorted(d.rglob("*")) if p.is_file()
    }
    output = tmp_path / "output"
    scratch = tmp_path / "scratch"

    exit_code = run_bbl_qa_cli([
        "--source", f"24120260={src_260}",
        "--source", f"24120035={src_035}",
        "--output", str(output),
        "--scratch", str(scratch),
        "--cohorts", "51-52,151",
        "--quiet",
    ])
    assert exit_code == 0

    # Scratch sạch hoàn toàn sau khi chạy xong
    assert not any(scratch.rglob("*"))

    # Nguồn không bị ghi hoặc sửa
    assert {
        str(p): _sha256(p.read_bytes())
        for d in (src_260, src_035) for p in sorted(d.rglob("*")) if p.is_file()
    } == source_snapshot

    # Kiểm tra summary theo MSSV và tổng hợp group
    s260 = json.loads((output / "24120260/summary.json").read_text(encoding="utf-8"))
    s035 = json.loads((output / "24120035/summary.json").read_text(encoding="utf-8"))
    assert s260["group_a_versions"] == 2
    assert s260["converted"] == 1 and s260["not_converted"] == 1 and s260["bibtex_entries"] == 1
    assert s035["group_a_versions"] == 1
    assert s035["bbl_fallback"] == 1 and s035["cohorts_completed"] == 2 and s035["bibtex_entries"] == 1

    gs = json.loads((output / "group/group_summary.json").read_text(encoding="utf-8"))
    assert gs["totals"]["group_a_versions"] == 3
    assert gs["totals"]["converted"] == 1
    assert gs["totals"]["bbl_fallback"] == 1
    assert gs["totals"]["not_converted"] == 1
    assert gs["totals"]["bibtex_entries"] == 2
    assert gs["totals"]["cohorts_blocked"] == 0
    assert gs["not_converted_reasons"] == {"Ambiguous .bbl files": 1}

    with (output / "group/bbl_conversion_notes.csv").open(encoding="utf-8", newline="") as stream:
        notes = list(csv.DictReader(stream))
    assert len(notes) == 3
    assert set(notes[0]) == set(bbl_qa.NOTES_COLUMNS)
    assert [(r["mssv"], r["version"], r["source_layout"], r["status"]) for r in notes] == [
        ("24120035", "1", "artifact", "bbl_fallback"),
        ("24120260", "1", "corpus", "converted"),
        ("24120260", "2", "corpus", "not_converted"),
    ]
    note_vi = (output / "group/jupyter_book_note_vi.md").read_text(encoding="utf-8")
    assert "24120035" in note_vi and "24120260" in note_vi and "Ambiguous .bbl files" in note_vi

    # Resume không giải nén lại hay gọi runner.run lại
    extract_calls = []
    run_calls = []
    monkeypatch.setattr(bbl_qa, "_extract_corpus_archive", lambda *a, **kw: extract_calls.append(a))
    monkeypatch.setattr(runner, "run", lambda *a, **kw: run_calls.append(a))

    resumed = bbl_qa.run_bbl_qa(
        {"24120260": src_260, "24120035": src_035},
        output,
        scratch=scratch,
        cohorts="51-52,151",
    )
    assert extract_calls == []
    assert run_calls == []
    assert resumed["totals"]["cohorts_reused"] == 3
    assert resumed["totals"]["bibtex_entries"] == 2


def test_bbl_qa_sha_mismatch_marks_blocked_and_continues(tmp_path):
    assignments = bbl_qa.member_cohort_assignments()
    src_260 = tmp_path / "src_24120260"
    stage_260 = tmp_path / "_stage_260"
    c151_ids = assignments["24120260"]["cohorts"][0][1]
    c152_ids = assignments["24120260"]["cohorts"][1][1]

    _write_paper(stage_260, c151_ids[0], {
        1: {"main.tex": r"\documentclass{article}\begin{document}Bad \cite{k1}.\end{document}", "main.bbl": BBL_BIBITEM},
    }, mssv="24120260")
    _pack_cohort_corpus(stage_260, src_260, 151, c151_ids, [c151_ids[0]])
    # Làm sai sha256 sidecar của cohort 151 -> blocked
    sha_file = src_260 / "cohort_0151_corpus.tar.gz.sha256"
    good_sha_text = sha_file.read_text(encoding="utf-8")
    sha_file.write_text("0" * 64 + "  cohort_0151_corpus.tar.gz\n", encoding="utf-8")

    # Cohort 152 vẫn hợp lệ và phải được chạy tiếp
    _write_paper(stage_260, c152_ids[0], {
        1: {"main.tex": r"\documentclass{article}\begin{document}Good \cite{k1}.\end{document}", "main.bbl": BBL_BIBITEM},
    }, mssv="24120260")
    _pack_cohort_corpus(stage_260, src_260, 152, c152_ids, [c152_ids[0]])

    output = tmp_path / "out"
    scratch = tmp_path / "scratch"
    exit_code = run_bbl_qa_cli([
        "--source", f"24120260={src_260}",
        "--output", str(output),
        "--scratch", str(scratch),
        "--limit-cohorts", "2",
        "--quiet",
    ])
    assert exit_code == 1
    assert not any(scratch.rglob("*"))

    gs = json.loads((output / "group/group_summary.json").read_text(encoding="utf-8"))
    assert gs["totals"]["cohorts_blocked"] == 1
    assert gs["totals"]["cohorts_completed"] == 1
    assert gs["totals"]["converted"] == 1
    assert gs["blocked_cohorts"][0]["cohort"] == "cohort_0151"
    assert "sha256" in gs["blocked_cohorts"][0]["reason"].lower()

    # Sửa lại sha256 rồi chạy lại -> cohort 151 được xử lý, cohort 152 được reuse
    sha_file.write_text(good_sha_text, encoding="utf-8")
    exit_code_2 = run_bbl_qa_cli([
        "--source", f"24120260={src_260}",
        "--output", str(output),
        "--scratch", str(scratch),
        "--limit-cohorts", "2",
        "--quiet",
    ])
    assert exit_code_2 == 0
    gs2 = json.loads((output / "group/group_summary.json").read_text(encoding="utf-8"))
    assert gs2["totals"]["cohorts_blocked"] == 0
    assert gs2["totals"]["cohorts_completed"] == 2
    assert gs2["totals"]["cohorts_reused"] == 1
    assert gs2["totals"]["converted"] == 2


def test_bbl_qa_notebook_is_thin_and_clean():
    nb_path = Path(__file__).resolve().parents[2] / "notebooks/m2/m2_bbl_convert.ipynb"
    nb = json.loads(nb_path.read_text(encoding="utf-8"))
    assert nb["nbformat"] == 4
    joined = "\n".join("".join(cell.get("source", [])) for cell in nb["cells"])
    assert "drive.mount" in joined
    assert "SOURCES =" in joined
    assert "OUTPUT_ROOT =" in joined
    assert "run_bbl_qa" in joined
    assert "drive_mounts" not in joined and "local_runs" not in joined
    for cell in nb["cells"]:
        assert cell.get("outputs", []) == []


def test_bbl_qa_artifact_sha_mismatch_and_path_guards(tmp_path):
    assignments = bbl_qa.member_cohort_assignments()
    src_035 = tmp_path / "src_24120035"
    stage_035 = tmp_path / "_stage_035"
    c051_ids = assignments["24120035"]["cohorts"][0][1]
    _write_paper(stage_035, c051_ids[0], {
        1: {"main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}", "only.bbl": BBL_BIBLATEX},
    }, mssv="24120035")
    art_tar = _pack_cohort_artifacts(stage_035, src_035, 51, [(c051_ids[0], 1)], mssv="24120035")
    _pack_cohort_corpus(stage_035, src_035, 51, c051_ids, [c051_ids[0]])
    # Corrupt archive bytes after generating sidecar -> blocked at sha256 check before stage_bbl_artifacts
    art_tar.write_bytes(art_tar.read_bytes() + b"\x00")

    output = tmp_path / "out"
    scratch = tmp_path / "scratch"
    assert run_bbl_qa_cli([
        "--source", f"24120035={src_035}",
        "--output", str(output),
        "--scratch", str(scratch),
        "--cohorts", "51",
        "--quiet",
    ]) == 1
    gs = json.loads((output / "group/group_summary.json").read_text(encoding="utf-8"))
    assert gs["totals"]["cohorts_blocked"] == 1
    assert "sha256" in gs["blocked_cohorts"][0]["reason"].lower()
    assert not any(scratch.rglob("*"))

    # Guard: output inside source -> exit 2
    assert run_bbl_qa_cli([
        "--source", f"24120035={src_035}",
        "--output", str(src_035 / "bad_out"),
        "--quiet",
    ]) == 2


def test_bbl_qa_aggregate_only_from_checkpoints_and_quality_stats(tmp_path, monkeypatch):
    assignments = bbl_qa.member_cohort_assignments()
    src_260 = tmp_path / "src_24120260"
    stage_260 = tmp_path / "_stage_260"
    c151_ids = assignments["24120260"]["cohorts"][0][1]
    _write_paper(stage_260, c151_ids[0], {
        1: {"main.tex": r"\documentclass{article}\begin{document}Hi \cite{k1}.\end{document}", "main.bbl": BBL_BIBITEM},
        2: {"main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}",
            "a.bbl": BBL_AMBIGUOUS, "b.bbl": BBL_AMBIGUOUS},
    }, mssv="24120260")
    _pack_cohort_corpus(stage_260, src_260, 151, c151_ids, [c151_ids[0]])

    src_035 = tmp_path / "src_24120035"
    stage_035 = tmp_path / "_stage_035"
    c051_ids = assignments["24120035"]["cohorts"][0][1]
    _write_paper(stage_035, c051_ids[0], {
        1: {"main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}", "only.bbl": BBL_BIBLATEX},
    }, mssv="24120035")
    _pack_cohort_artifacts(stage_035, src_035, 51, [(c051_ids[0], 1)], mssv="24120035")
    _pack_cohort_corpus(stage_035, src_035, 51, c051_ids, [c051_ids[0]])

    output = tmp_path / "output"
    scratch = tmp_path / "scratch"
    assert run_bbl_qa_cli([
        "--source", f"24120260={src_260}",
        "--source", f"24120035={src_035}",
        "--output", str(output),
        "--scratch", str(scratch),
        "--cohorts", "51,151",
        "--quiet",
    ]) == 0

    # --aggregate-only không chạm nguồn hay chạy lại parser
    def _forbid(*_a, **_kw):
        raise AssertionError("Không được đọc nguồn hoặc chạy lại parser khi --aggregate-only")

    monkeypatch.setattr(bbl_qa, "_cohort_input_fingerprint", _forbid)
    monkeypatch.setattr(bbl_qa, "_process_cohort", _forbid)
    monkeypatch.setattr(runner, "run", _forbid)

    agg_out = tmp_path / "agg_out"
    assert run_bbl_qa_cli([
        "--aggregate-only",
        "--output", str(output),
        "--aggregate-output", str(agg_out),
        "--cohorts", "51,151",
        "--quiet",
    ]) == 0

    gs = json.loads((agg_out / "group/group_summary.json").read_text(encoding="utf-8"))
    assert gs["totals"]["group_a_versions"] == 3
    assert gs["totals"]["converted"] == 1
    assert gs["totals"]["bbl_fallback"] == 1
    assert gs["totals"]["not_converted"] == 1
    assert gs["totals"]["bibtex_entries"] == 2
    q = gs["bibtex_quality"]
    assert q["bibtex_entries"] == 2
    assert q["version_evidence_entries"] == 2
    assert q["by_format"]["bibitem"]["entries"] == 1
    assert q["by_format"]["biblatex"]["entries"] == 1
    assert "title" in q["field_methods"] and "authors" in q["field_methods"] and "year" in q["field_methods"]

    s260 = json.loads((agg_out / "24120260/summary.json").read_text(encoding="utf-8"))
    s035 = json.loads((agg_out / "24120035/summary.json").read_text(encoding="utf-8"))
    assert s260["bibtex_quality"]["by_format"]["bibitem"]["entries"] == 1
    assert s035["bibtex_quality"]["by_format"]["biblatex"]["entries"] == 1


def test_bbl_qa_aggregate_only_rejects_missing_or_corrupt_checkpoint(tmp_path):
    assignments = bbl_qa.member_cohort_assignments()
    src_260 = tmp_path / "src_24120260"
    stage_260 = tmp_path / "_stage_260"
    c151_ids = assignments["24120260"]["cohorts"][0][1]
    _write_paper(stage_260, c151_ids[0], {
        1: {"main.tex": r"\documentclass{article}\begin{document}Hi \cite{k1}.\end{document}", "main.bbl": BBL_BIBITEM},
    }, mssv="24120260")
    _pack_cohort_corpus(stage_260, src_260, 151, c151_ids, [c151_ids[0]])

    output = tmp_path / "output"
    assert run_bbl_qa_cli([
        "--source", f"24120260={src_260}",
        "--output", str(output),
        "--cohorts", "151",
        "--quiet",
    ]) == 0

    # Hỏng checksum của result.json -> --aggregate-only phải báo lỗi (exit 2)
    result_file = next((output / "24120260/cohort_0151").glob("run-*/papers/*/result.json"))
    orig = result_file.read_text(encoding="utf-8")
    env = json.loads(orig)
    env["sha256"] = "0" * 64
    result_file.write_text(json.dumps(env), encoding="utf-8")
    assert run_bbl_qa_cli([
        "--aggregate-only",
        "--output", str(output),
        "--cohorts", "151",
        "--quiet",
    ]) == 2

    # Khôi phục result.json nhưng xóa qa_checkpoint.json -> exit 2
    result_file.write_text(orig, encoding="utf-8")
    (output / "24120260/cohort_0151/qa_checkpoint.json").unlink()
    assert run_bbl_qa_cli([
        "--aggregate-only",
        "--output", str(output),
        "--cohorts", "151",
        "--quiet",
    ]) == 2


def test_m2_directory_has_no_nested_py_subpackages():
    """Fingerprint phẳng của runner chỉ quét `src/m2/*.py`, nên không được có thư mục con chứa `.py`."""
    m2_dir = Path(__file__).resolve().parents[2] / "src/m2"
    nested = [
        p.relative_to(m2_dir).as_posix()
        for p in sorted(m2_dir.rglob("*.py"))
        if p.parent != m2_dir
    ]
    assert nested == []


def test_editing_bbl_module_changes_runner_and_cohort_fingerprint(tmp_path, monkeypatch):
    """Sửa một module `bbl_*.py` phải làm đổi cả `parser_fingerprint` của runner và `_code_fingerprint` của cohort."""
    import shutil

    real_m2 = Path(__file__).resolve().parents[2] / "src/m2"
    fake_m2 = tmp_path / "repo/src/m2"
    fake_m2.mkdir(parents=True)
    for py_file in real_m2.glob("*.py"):
        shutil.copy2(py_file, fake_m2 / py_file.name)
    monkeypatch.setattr(runner, "__file__", str(fake_m2 / "runner.py"))

    corpus = tmp_path / "corpus"
    vdir = corpus / "2501-00001/v1"
    vdir.mkdir(parents=True)
    tex_bytes = br"\documentclass{article}\begin{document}Hi.\end{document}"
    (vdir / "main.tex").write_bytes(tex_bytes)
    identity = dict(contract_version=2, arxiv_id="2501.00001", mssv="24120260")
    checksums = {"main.tex": _sha256(tex_bytes)}
    (corpus / "2501-00001/metadata.json").write_bytes(runner.encoded(identity))
    (corpus / "2501-00001/manifest.json").write_bytes(
        runner.encoded(dict(identity, versions={"v1": dict(status="success", files=["main.tex"], file_checksums=checksums)}))
    )

    before_fp = runner.parser_fingerprint()
    assert bbl_qa._code_fingerprint() == before_fp
    before_res = runner.run(corpus, tmp_path / "out_before")
    before_def = json.loads((Path(before_res["run_root"]) / "definition.json").read_text(encoding="utf-8"))
    assert before_def["parser_fingerprint"] == before_fp

    target = fake_m2 / "bbl_fields.py"
    target.write_text(target.read_text(encoding="utf-8") + "\n# fingerprint regression check\n", encoding="utf-8")

    after_fp = runner.parser_fingerprint()
    assert after_fp != before_fp
    assert bbl_qa._code_fingerprint() == after_fp
    after_res = runner.run(corpus, tmp_path / "out_after")
    after_def = json.loads((Path(after_res["run_root"]) / "definition.json").read_text(encoding="utf-8"))
    assert after_def["parser_fingerprint"] == after_fp
    assert after_res["run_root"] != before_res["run_root"]

