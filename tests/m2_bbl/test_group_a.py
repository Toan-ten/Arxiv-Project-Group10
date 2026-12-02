from __future__ import annotations

"""Kiểm thử hồi quy cho Nhóm A (.bbl không có .bib và không có \\bibitem trong .tex) ở cả hai layout."""

import csv
import hashlib
import json
import tarfile
from pathlib import Path

import pyarrow.parquet as pq
import pytest

from scripts import m2_colab_export as export
from scripts.run_m2 import main as run_m2_cli
from src.bbl_handling import apply_bbl_source_policy
from src.id_ranges import arxiv_id_to_folder_key
from src.m2 import runner


BBL_BIBITEM = (
    r"\begin{thebibliography}{1}"
    r"\bibitem{k}Alice.\newblock Known title.\newblock Venue, 2020."
    r"\end{thebibliography}"
)

BBL_BIBLATEX = (
    r"\refsection{0}\datalist[entry]{none}"
    r"\entry{k}{article}{}\field{title}{Artifact evidence}\field{year}{2021}"
    r"\endentry\enddatalist\endrefsection"
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _write_paper_corpus(corpus: Path, aid: str, versions_files: dict[int, dict[str, str]], *, mssv: str = "24120260") -> Path:
    paper = corpus / arxiv_id_to_folder_key(aid)
    versions_meta = {}
    for ver, files in versions_files.items():
        vdir = paper / f"v{ver}"
        vdir.mkdir(parents=True, exist_ok=True)
        checksums = {}
        for rel, content in files.items():
            target = vdir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            data = content if isinstance(content, bytes) else content.encode("utf-8")
            target.write_bytes(data)
            checksums[rel] = _sha256(data)
        versions_meta[f"v{ver}"] = dict(status="success", files=sorted(files), file_checksums=checksums)
    identity = dict(contract_version=2, arxiv_id=aid, mssv=mssv)
    (paper / "metadata.json").write_text(json.dumps(identity), encoding="utf-8")
    (paper / "manifest.json").write_text(json.dumps(dict(identity, versions=versions_meta)), encoding="utf-8")
    return paper


def _build_artifact_archive(corpus: Path, archives_dir: Path, cohort_num: int,
                            papers_versions: list[tuple[str, int, list[str]]], *, mssv: str = "24120035") -> Path:
    """Áp dụng bbl-exception-v1 trên corpus và đóng gói cohort_XXXX_bbl_artifacts.tar.gz."""
    stage = archives_dir / "_m1_stage"
    stage.mkdir(parents=True, exist_ok=True)
    archive_files: dict[str, str] = {}
    for aid, ver, bbl_names in papers_versions:
        paper = corpus / arxiv_id_to_folder_key(aid)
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
        json.dumps(dict(
            cohort_number=cohort_num,
            archive_filename=name,
            archive_sha256=archive_sha,
            files=dict(sorted(archive_files.items())),
            file_count=len(archive_files),
        )),
        encoding="utf-8",
    )
    return archive_path


def _read_notes(run_root: Path) -> list[dict[str, str]]:
    with (run_root / "bbl_conversion_notes.csv").open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def test_group_a_corpus_layout_success_and_fallback_single_bbl(tmp_path):
    corpus = tmp_path / "corpus"
    _write_paper_corpus(corpus, "2508.10001", {
        1: {
            "main.tex": r"\documentclass{article}\begin{document}Ok \cite{k}.\end{document}",
            "main.bbl": BBL_BIBITEM,
        },
        2: {
            # Lỗi đường biên dịch (thiếu \input) và chỉ có 1 BBL tên khác stem root.
            "main.tex": r"\documentclass{article}\begin{document}\input{missing_part} \cite{k}.\end{document}",
            "refs.bbl": BBL_BIBITEM,
        },
    })
    before_bytes = {str(p): p.read_bytes() for p in corpus.rglob("*.bbl")}
    result = runner.run(corpus, tmp_path / "output")
    assert result["statuses"] == {"success": 1, "bbl_fallback": 1}
    assert not result["all_versions_processed"]

    run_root = Path(result["run_root"])
    notes = _read_notes(run_root)
    assert len(notes) == 2
    assert notes[0]["status"] == "converted"
    assert notes[0]["source_layout"] == "corpus"
    assert notes[0]["bbl_path"] == "main.bbl"
    assert notes[0]["entries"] == "1"
    assert notes[1]["status"] == "bbl_fallback"
    assert notes[1]["source_layout"] == "corpus"
    assert notes[1]["bbl_path"] == "refs.bbl"
    assert notes[1]["entries"] == "1"
    assert "Missing compilation resource" in notes[1]["reason"]

    v2 = result["versions_detail"][1]
    assert v2["element_count"] == 0 and v2["edge_count"] == 0
    assert v2["bbl_provenance"]["bbl_path"] == "refs.bbl"
    assert v2["bbl_provenance"]["bbl_sha256"] == notes[1]["bbl_sha256"]
    assert v2["bbl_provenance"]["entries"] == 1
    assert "Missing compilation resource" in v2["bbl_provenance"]["tex_error"]
    assert export.version_outcome(v2)["status"] == "bbl_fallback"

    # Không sinh elements/hierarchy từ v2; v1 vẫn giữ nguyên.
    hier = pq.read_table(run_root / "data/hierarchy/part-00000.parquet").to_pylist()
    assert {row["version"] for row in hier} == {1}
    bib = pq.read_table(run_root / "data/bibtex/part-00000.parquet").to_pylist()
    assert [(r["citation_key"], r["title"]) for r in bib] == [("k", "Known title")]
    assert {str(p): p.read_bytes() for p in corpus.rglob("*.bbl")} == before_bytes


def test_group_a_artifact_layout_archive_and_cli_shared_reader(tmp_path):
    corpus = tmp_path / "corpus"
    archives = tmp_path / "archives"
    _write_paper_corpus(corpus, "2508.10002", {
        1: {
            "main.tex": r"\documentclass{article}\begin{document}Clean \cite{k}.\bibliography{refs}\end{document}",
            "main.bbl": BBL_BIBLATEX,
        },
        2: {
            "main.tex": r"\documentclass{article}\begin{document}\input{absent} \cite{k}.\end{document}",
            "other.bbl": BBL_BIBLATEX,
        },
    }, mssv="24120035")
    archive = _build_artifact_archive(corpus, archives, 1, [
        ("2508.10002", 1, ["main.bbl"]),
        ("2508.10002", 2, ["other.bbl"]),
    ], mssv="24120035")
    assert not list(corpus.rglob("*.bbl"))

    exit_code = run_m2_cli([
        "--corpus", str(corpus),
        "--output", str(tmp_path / "out"),
        "--bbl-artifacts", str(archive),
    ])
    assert exit_code == 1
    run_root = next((tmp_path / "out").glob("run-*"))
    notes = _read_notes(run_root)
    assert [(n["version"], n["source_layout"], n["status"], n["entries"]) for n in notes] == [
        ("1", "artifact", "converted", "1"),
        ("2", "artifact", "bbl_fallback", "1"),
    ]
    assert notes[1]["bbl_path"] == "2508-10002/v2/source_bbl/other.bbl"
    bib = pq.read_table(run_root / "data/bibtex/part-00000.parquet").to_pylist()
    assert [(r["citation_key"], r["title"], r["year"]) for r in bib] == [("k", "Artifact evidence", 2021)]


def test_group_a_stem_match_and_ambiguous_bbl(tmp_path):
    corpus = tmp_path / "corpus"
    _write_paper_corpus(corpus, "2508.10003", {
        # Root là main.tex và có 2 BBL: chỉ main.bbl khớp stem.
        1: {
            "main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}",
            "main.bbl": BBL_BIBITEM,
            "appendix.bbl": BBL_BIBITEM.replace(r"\bibitem{k}", r"\bibitem{app}"),
        },
        # Root là main.tex nhưng 2 BBL không khớp stem -> mơ hồ -> not_converted.
        2: {
            "main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}",
            "first.bbl": BBL_BIBITEM,
            "second.bbl": BBL_BIBITEM.replace(r"\bibitem{k}", r"\bibitem{other}"),
        },
        # Nhiều root cạnh tranh + nhiều BBL -> không đoán jobname -> not_converted.
        3: {
            "main.tex": r"\documentclass{article}\begin{document}One.\end{document}",
            "alt.tex": r"\documentclass{article}\begin{document}Two.\end{document}",
            "main.bbl": BBL_BIBITEM,
            "alt.bbl": BBL_BIBITEM.replace(r"\bibitem{k}", r"\bibitem{other}"),
        },
    })
    result = runner.run(corpus, tmp_path / "output")
    assert result["statuses"] == {"bbl_fallback": 1, "parse_error": 2}
    notes = _read_notes(Path(result["run_root"]))
    assert [(n["version"], n["status"], n["bbl_path"], n["entries"]) for n in notes] == [
        ("1", "bbl_fallback", "main.bbl", "1"),
        ("2", "not_converted", "first.bbl; second.bbl", "0"),
        ("3", "not_converted", "alt.bbl; main.bbl", "0"),
    ]
    assert "Ambiguous" in notes[1]["reason"]
    assert "Ambiguous" in notes[2]["reason"]
    bib = pq.read_table(Path(result["run_root"]) / "data/bibtex/part-00000.parquet").to_pylist()
    assert [r["citation_key"] for r in bib] == ["k"]


def test_group_a_corrupt_bbl_and_missing_artifact_are_not_converted(tmp_path):
    corpus = tmp_path / "corpus"
    _write_paper_corpus(corpus, "2508.10004", {
        1: {
            "main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}",
            "main.bbl": r"\begin{thebibliography}{1}\iftrue\bibitem{bad}Broken.\fi\end{thebibliography}",
        },
    })
    _write_paper_corpus(corpus, "2508.10005", {
        1: {
            "main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}",
            "main.bbl": BBL_BIBLATEX,
        },
    }, mssv="24120010")
    _build_artifact_archive(corpus, tmp_path / "archives", 1, [("2508.10005", 1, ["main.bbl"])], mssv="24120010")

    # Không truyền --bbl-artifacts cho 2508.10005 -> thiếu bằng chứng -> not_converted.
    result = runner.run(corpus, tmp_path / "output")
    assert result["statuses"] == {"parse_error": 2}
    notes = _read_notes(Path(result["run_root"]))
    assert [(n["arxiv_id"], n["source_layout"], n["status"], n["entries"]) for n in notes] == [
        ("2508.10004", "corpus", "not_converted", "0"),
        ("2508.10005", "artifact", "not_converted", "0"),
    ]
    assert "iftrue" in notes[0]["reason"]
    assert "missing" in notes[1]["reason"].lower()
    assert pq.read_table(Path(result["run_root"]) / "data/bibtex/part-00000.parquet").num_rows == 0


def test_group_a_corrupt_artifact_archive_and_retained_conversion_failed(tmp_path):
    corpus = tmp_path / "corpus"
    archives = tmp_path / "archives"
    _write_paper_corpus(corpus, "2508.10008", {
        1: {
            "main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}",
            "main.bbl": BBL_BIBLATEX,
        },
        2: {
            # M1 convert cục bộ thất bại (thebibliography) nên giữ nguyên .bbl trong corpus v2/.
            "main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}",
            "main.bbl": BBL_BIBITEM,
        },
    }, mssv="24120232")
    archive = _build_artifact_archive(corpus, archives, 2, [
        ("2508.10008", 1, ["main.bbl"]),
        ("2508.10008", 2, ["main.bbl"]),
    ], mssv="24120232")

    # v2 giữ nguyên .bbl trong corpus (retained_conversion_failed), v1 lấy từ archive.
    res = runner.run(corpus, tmp_path / "out_ok", bbl_artifacts=archive)
    assert res["statuses"] == {"bbl_fallback": 2}
    notes = _read_notes(Path(res["run_root"]))
    assert [(n["version"], n["source_layout"], n["status"], n["entries"]) for n in notes] == [
        ("1", "artifact", "bbl_fallback", "1"),
        ("2", "corpus", "bbl_fallback", "1"),
    ]

    # Làm sai sidecar .sha256 của archive -> bị từ chối rõ ràng trước khi chạy.
    sha_sidecar = archive.with_name(archive.name + ".sha256")
    sha_sidecar.write_text("0" * 64 + f"  {archive.name}\n", encoding="utf-8")
    with pytest.raises(runner.ParseError, match="checksum mismatch"):
        runner.run(corpus, tmp_path / "out_bad", bbl_artifacts=archive)


def test_non_group_a_with_bib_or_active_bibitem_unchanged(tmp_path):
    corpus = tmp_path / "corpus"
    _write_paper_corpus(corpus, "2508.10006", {
        1: {
            # Có .bib và .bbl nhưng TeX lỗi: không thuộc nhóm A, không fallback từ .bbl.
            "main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}",
            "refs.bib": "@article{b, title={Bib source}, year={2022}}",
            "main.bbl": BBL_BIBITEM,
        },
        2: {
            # Có \bibitem hoạt động trong .tex và có .bbl: không thuộc nhóm A.
            "main.tex": r"\documentclass{article}\begin{document}\input{missing}" + BBL_BIBITEM + r"\end{document}",
            "main.bbl": BBL_BIBITEM,
        },
        3: {
            # \bibitem nằm trong chú thích TeX vẫn thuộc nhóm A.
            "main.tex": "% \\bibitem{commented}\n\\documentclass{article}\\begin{document}\\input{missing}\\end{document}",
            "main.bbl": BBL_BIBITEM,
        },
    })
    result = runner.run(corpus, tmp_path / "output")
    assert result["statuses"] == {"parse_error": 2, "bbl_fallback": 1}
    notes = _read_notes(Path(result["run_root"]))
    assert [(n["version"], n["status"]) for n in notes] == [("3", "bbl_fallback")]


@pytest.mark.parametrize("fallback_first", [True, False])
def test_group_a_fallback_preserves_success_keys_aliases_and_resumes_cleanly(tmp_path, fallback_first):
    corpus_success_only = tmp_path / "baseline"
    v_success_files = {
        "main.tex": r"\documentclass{article}\begin{document}Body \cite{stable,conflict}.\bibliography{refs}\end{document}",
        "refs.bib": (
            "@article{stable, title={Known title}, author={Alice}, year={2020}}\n"
            "@article{conflict, title={Authoritative Bib title}, author={Bob}, year={2021}}"
        ),
    }
    _write_paper_corpus(corpus_success_only, "2508.10007", {2: v_success_files})
    baseline = runner.run(corpus_success_only, tmp_path / "out_base")

    corpus = tmp_path / "mixed"
    fallback_bbl = (
        r"\begin{thebibliography}{2}"
        r"\bibitem{old_alias}Alice.\newblock Known title.\newblock Venue, 2020."
        r"\bibitem{conflict}Mallory.\newblock Different fallback title.\newblock Other, 1999."
        r"\end{thebibliography}"
    )
    versions = (
        {
            1: {"main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}", "only.bbl": fallback_bbl},
            2: v_success_files,
        }
        if fallback_first
        else {
            2: v_success_files,
            3: {"main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}", "only.bbl": fallback_bbl},
        }
    )
    _write_paper_corpus(corpus, "2508.10007", versions)
    out = tmp_path / "out_mixed"
    first = runner.run(corpus, out)
    second = runner.run(corpus, out)
    assert second["cached_papers"] == 1
    run_root = Path(first["run_root"])
    notes = _read_notes(run_root)
    assert len(notes) == 1
    assert notes[0]["status"] == "bbl_fallback"

    # Key, alias và cây của phiên bản success không đổi.
    base_v2 = baseline["versions_detail"][0]
    mixed_by_ver = {r["version"]: r for r in first["versions_detail"]}
    assert mixed_by_ver[2]["citation_aliases"] == base_v2["citation_aliases"] == {"stable": "stable", "conflict": "conflict"}
    assert pq.read_table(run_root / "data/elements/part-00000.parquet").to_pylist() == pq.read_table(
        Path(baseline["run_root"]) / "data/elements/part-00000.parquet").to_pylist()
    fb_ver = 1 if fallback_first else 3
    assert mixed_by_ver[fb_ver]["citation_aliases"]["old_alias"] == "stable"
    assert mixed_by_ver[fb_ver]["citation_aliases"]["conflict"].startswith("conflict__")

    # Audit của m2_colab_export chấp nhận bbl_fallback.
    payload = json.loads((run_root / "papers/2508-10007/result.json").read_text(encoding="utf-8"))["payload"]
    manifest = json.loads((corpus / "2508-10007/manifest.json").read_text(encoding="utf-8"))
    rows = [("2508.10007", "24120260", v, corpus / "2508-10007", manifest["versions"][f"v{v}"])
            for v in sorted(versions)]
    attempt = dict(first)
    attempt["provenance"] = dict(first["provenance"], git_commit=export.PARSER_COMMIT)
    audited = export.audit(attempt, rows, runner)
    assert audited["verified"] and audited["partial_coverage"]


def test_group_a_source_layout_reflects_actual_bbl_location_in_mixed_version(tmp_path):
    corpus = tmp_path / "corpus"
    archives = tmp_path / "archives"
    _write_paper_corpus(corpus, "2508.10009", {
        1: {
            # main.bbl (thebibliography -> retained in corpus), extra.bbl (biblatex -> moved to artifact)
            "main.tex": r"\documentclass{article}\begin{document}Clean \cite{k}.\end{document}",
            "main.bbl": BBL_BIBITEM,
            "extra.bbl": BBL_BIBLATEX,
        },
        2: {
            # main.tex fails -> main.bbl matches stem from corpus
            "main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}",
            "main.bbl": r"\begin{thebibliography}{1}\iftrue\bibitem{bad}Broken.\fi\end{thebibliography}",
            "extra.bbl": BBL_BIBLATEX,
        },
        3: {
            # extra.tex fails -> extra.bbl matches stem from artifact
            "extra.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}",
            "main.bbl": BBL_BIBITEM,
            "extra.bbl": BBL_BIBLATEX,
        },
    }, mssv="24120035")
    archive = _build_artifact_archive(corpus, archives, 3, [
        ("2508.10009", 1, ["main.bbl", "extra.bbl"]),
        ("2508.10009", 2, ["main.bbl", "extra.bbl"]),
        ("2508.10009", 3, ["main.bbl", "extra.bbl"]),
    ], mssv="24120035")

    res = runner.run(corpus, tmp_path / "output", bbl_artifacts=archive)
    assert res["statuses"] == {"success": 1, "parse_error": 1, "bbl_fallback": 1}
    notes = _read_notes(Path(res["run_root"]))
    assert [(n["version"], n["source_layout"], n["status"]) for n in notes] == [
        ("1", "corpus", "converted"),
        ("2", "corpus", "not_converted"),
        ("3", "artifact", "bbl_fallback"),
    ]


def test_s1_rule1_mirror_subtree_and_identical_stem_copies(tmp_path):
    corpus = tmp_path / "corpus"
    main_tex = r"\documentclass{article}\begin{document}\input{part}\cite{k}.\end{document}"
    part_tex = "Body text."
    _write_paper_corpus(corpus, "2508.10010", {
        1: {
            # Thư mục con mirror giống hệt từng byte (có \input) -> Rule 1 converted
            "main.tex": main_tex,
            "part.tex": part_tex,
            "main.bbl": BBL_BIBITEM,
            "mirror_arXiv/main.tex": main_tex,
            "mirror_arXiv/part.tex": part_tex,
            "mirror_arXiv/main.bbl": BBL_BIBITEM,
        },
        2: {
            # Root latex/doc.tex lỗi TeX, hai .bbl cùng stem cùng sha256 -> Rule 1 bbl_fallback
            "latex/doc.tex": r"\documentclass{article}\begin{document}\input{missing}\cite{k}.\end{document}",
            "latex/doc.bbl": BBL_BIBITEM,
            "doc.bbl": BBL_BIBITEM,
        },
    })
    res = runner.run(corpus, tmp_path / "output")
    assert res["statuses"] == {"success": 1, "bbl_fallback": 1}
    notes = _read_notes(Path(res["run_root"]))
    assert [(n["version"], n["status"], n["bbl_path"], n["entries"]) for n in notes] == [
        ("1", "converted", "main.bbl", "1"),
        ("2", "bbl_fallback", "latex/doc.bbl", "1"),
    ]
    assert "rule_1_root_stem_match" in notes[1]["reason"]


def test_s1_rule2_bibliography_request_match(tmp_path):
    corpus = tmp_path / "corpus"
    _write_paper_corpus(corpus, "2508.10011", {
        1: {
            "paper.tex": r"\documentclass{article}\begin{document}See \cite{k}.\bibliography{refs}\end{document}",
            "refs.bbl": BBL_BIBITEM,
            "extra.bbl": BBL_BIBITEM.replace(r"\bibitem{k}", r"\bibitem{other}"),
        },
        2: {
            "paper.tex": r"\documentclass{article}\begin{document}\input{missing}\cite{k}.\bibliography{refs}\end{document}",
            "refs.bbl": BBL_BIBITEM,
            "extra.bbl": BBL_BIBITEM.replace(r"\bibitem{k}", r"\bibitem{other}"),
        },
        3: {
            "paper.tex": r"\documentclass{article}\begin{document}\if\relax\relax x\fi\cite{k}.\input{refs.bbl}\end{document}",
            "refs.bbl": BBL_BIBITEM,
            "mirror/paper.tex": r"\documentclass{article}\begin{document}\if\relax\relax x\fi\cite{k}.\input{refs.bbl}\end{document}",
            "mirror/refs.bbl": BBL_BIBITEM,
        },
    })
    res = runner.run(corpus, tmp_path / "output")
    assert res["statuses"] == {"success": 1, "bbl_fallback": 2}
    notes = _read_notes(Path(res["run_root"]))
    assert [(n["version"], n["status"], n["bbl_path"], n["entries"]) for n in notes] == [
        ("1", "converted", "refs.bbl", "1"),
        ("2", "bbl_fallback", "refs.bbl", "1"),
        ("3", "bbl_fallback", "refs.bbl", "1"),
    ]
    assert "rule_2_bib_request_match" in notes[1]["reason"]
    assert "rule_2_bib_request_match" in notes[2]["reason"]


def test_s1_rule3_multi_root_union_with_collision_alias_and_valid_main(tmp_path):
    corpus = tmp_path / "corpus"
    main_bbl = (
        r"\begin{thebibliography}{2}"
        r"\bibitem{k1}Alice.\newblock Main title.\newblock MainJ, 2020."
        r"\bibitem{shared}Carol.\newblock Shared paper.\newblock SharedJ, 2021."
        r"\end{thebibliography}"
    )
    supp_bbl = (
        r"\begin{thebibliography}{3}"
        r"\bibitem{k1}Bob.\newblock Colliding supplement title.\newblock SuppJ, 2022."
        r"\bibitem{k2}Dave.\newblock Supplement only.\newblock SuppJ, 2023."
        r"\bibitem{shared}Carol.\newblock Shared paper.\newblock SharedJ, 2021."
        r"\end{thebibliography}"
    )
    _write_paper_corpus(corpus, "2508.10012", {
        1: {
            # Hai root độc lập (không excluded_supplements) -> Rule 3 bbl_fallback + union/alias
            "main.tex": r"\documentclass{article}\begin{document}Main \cite{k1,shared}.\end{document}",
            "supp.tex": r"\documentclass{article}\begin{document}Supp \cite{k1,k2}.\end{document}",
            "main.bbl": main_bbl,
            "supp.bbl": supp_bbl,
        },
        2: {
            # Root chính dựng cây thành công, supplement bị loại trừ có .bbl riêng -> giữ elements root chính + union .bbl
            "main.tex": r"\documentclass{article}\begin{document}\section{Main}Clean \cite{k1,shared}.\end{document}",
            "supp.tex": r"\documentclass{article}\title{Supplemental Material}\begin{document}Separate supp \cite{k2}.\end{document}",
            "main.bbl": main_bbl,
            "supp.bbl": supp_bbl,
        },
    })
    res = runner.run(corpus, tmp_path / "output")
    assert res["statuses"] == {"bbl_fallback": 1, "success": 1}
    notes = _read_notes(Path(res["run_root"]))
    assert [(n["version"], n["status"], n["bbl_path"], n["entries"]) for n in notes] == [
        ("1", "bbl_fallback", "main.bbl; supp.bbl", "4"),
        ("2", "converted", "main.bbl; supp.bbl", "4"),
    ]
    assert notes[0]["bbl_sha256"] == f"{_sha256(main_bbl.encode())}; {_sha256(supp_bbl.encode())}"
    assert "rule_3_multi_root_union" in notes[0]["reason"]
    assert notes[1]["reason"] == "rule_3_multi_root_union"

    run_root = Path(res["run_root"])
    bib = pq.read_table(run_root / "data/bibtex/part-00000.parquet").to_pylist()
    keys = [r["citation_key"] for r in bib]
    assert "k1" in keys and "k2" in keys and "shared" in keys
    assert any(k.startswith("k1__") for k in keys)
    assert len(keys) == 4

    # Elements chỉ đến từ root chính (v2), không chứa nội dung supplement
    elems = pq.read_table(run_root / "data/elements/part-00000.parquet").to_pylist()
    joined = " ".join(e["content"] or "" for e in elems)
    assert "Clean" in joined
    assert "Separate supp" not in joined

    # Provenance source_file giữ đúng nguồn từng .bbl
    v1_ev = res["versions_detail"][0]["bibliography_evidence"]
    by_key = {e["key"]: e["source_file"] for e in v1_ev}
    assert by_key["k1"] == "main.bbl"
    assert by_key["k2"] == "supp.bbl"


def test_s1_rule4_truly_ambiguous_and_non_group_a_bib_tex(tmp_path):
    corpus = tmp_path / "corpus"
    _write_paper_corpus(corpus, "2508.10013", {
        1: {
            # Hai .bbl không khớp root hay \bibliography (bibunits) -> Rule 4 not_converted
            "main.tex": r"\documentclass{article}\begin{document}Cite \cite{k}.\end{document}",
            "bu1.bbl": BBL_BIBITEM,
            "bu2.bbl": BBL_BIBITEM.replace(r"\bibitem{k}", r"\bibitem{other}"),
        },
        2: {
            # Hai .bbl cùng stem 'main' nhưng khác sha256 -> Rule 4 not_converted với lý do xung đột
            "main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}",
            "main.bbl": BBL_BIBITEM,
            "sub/main.bbl": BBL_BIBITEM.replace(r"\bibitem{k}", r"\bibitem{other}"),
        },
        3: {
            # \addbibresource{bib.tex} -> không phải Nhóm A, không ghi not_converted giả
            "main.tex": r"\documentclass{article}\begin{document}Hi \cite{b}.\addbibresource{bib.tex}\end{document}",
            "bib.tex": "@article{b, title={Tex-named bib}, author={Alice}, year={2023}}",
            "main.bbl": BBL_BIBITEM,
        },
    })
    res = runner.run(corpus, tmp_path / "output")
    assert res["statuses"] == {"parse_error": 2, "success": 1}
    notes = _read_notes(Path(res["run_root"]))
    assert [(n["version"], n["status"]) for n in notes] == [
        ("1", "not_converted"),
        ("2", "not_converted"),
    ]
    assert "bu1.bbl" in notes[0]["reason"] and "bu2.bbl" in notes[0]["reason"]
    assert "conflicting .bbl checksums" in notes[1]["reason"]


def test_s4_bibunits_union_requires_tex_evidence_and_matching_units(tmp_path):
    corpus = tmp_path / "corpus"
    bu1 = (
        r"\begin{thebibliography}{2}"
        r"\bibitem{k1}Alice.\newblock Unit one title.\newblock J1, 2020."
        r"\bibitem{shared}Carol.\newblock Shared paper.\newblock J0, 2021."
        r"\end{thebibliography}"
    )
    bu2 = (
        r"\begin{thebibliography}{3}"
        r"\bibitem{k1}Bob.\newblock Unit two colliding.\newblock J2, 2022."
        r"\bibitem{k2}Dave.\newblock Unit two only.\newblock J2, 2023."
        r"\bibitem{shared}Carol.\newblock Shared paper.\newblock J0, 2021."
        r"\end{thebibliography}"
    )
    _write_paper_corpus(corpus, "2508.10014", {
        1: {
            "main.tex": (
                r"\documentclass{article}\usepackage{bibunits}\begin{document}"
                r"\begin{bibunit}One \cite{k1,shared}.\putbib\end{bibunit}"
                r"\begin{bibunit}Two \cite{k1,k2}.\putbib\end{bibunit}"
                r"\end{document}"
            ),
            "bu1.bbl": bu1,
            "bu2.bbl": bu2,
        },
        2: {
            # Số \putbib / bibunit (1) không khớp số bu*.bbl (2) -> not_converted
            "main.tex": (
                r"\documentclass{article}\usepackage{bibunits}\begin{document}"
                r"\begin{bibunit}One \cite{k1}.\putbib\end{bibunit}"
                r"\end{document}"
            ),
            "bu1.bbl": bu1,
            "bu2.bbl": bu2,
        },
        3: {
            # Có tệp ngoài mẫu bu<N>.bbl -> not_converted
            "main.tex": (
                r"\documentclass{article}\usepackage{bibunits}\begin{document}"
                r"\begin{bibunit}One.\putbib\end{bibunit}"
                r"\begin{bibunit}Two.\putbib\end{bibunit}"
                r"\end{document}"
            ),
            "bu1.bbl": bu1,
            "other.bbl": bu2,
        },
    })
    res = runner.run(corpus, tmp_path / "output")
    assert res["statuses"] == {"bbl_fallback": 1, "parse_error": 2}
    notes = _read_notes(Path(res["run_root"]))
    assert [(n["version"], n["status"], n["bbl_path"], n["entries"]) for n in notes] == [
        ("1", "bbl_fallback", "bu1.bbl; bu2.bbl", "4"),
        ("2", "not_converted", "bu1.bbl; bu2.bbl", "0"),
        ("3", "not_converted", "bu1.bbl; other.bbl", "0"),
    ]
    assert notes[0]["bbl_sha256"] == f"{_sha256(bu1.encode())}; {_sha256(bu2.encode())}"
    assert "rule_s4_bibunits_union" in notes[0]["reason"]
    v1_ev = res["versions_detail"][0]["bibliography_evidence"]
    by_key = {e["key"]: e["source_file"] for e in v1_ev}
    assert by_key["k1"] == "bu1.bbl"
    assert by_key["k2"] == "bu2.bbl"


def test_s4_multi_root_prefix_bijection_and_non_bijection(tmp_path):
    corpus = tmp_path / "corpus"
    main_bbl = (
        r"\begin{thebibliography}{1}"
        r"\bibitem{m1}Alice.\newblock Main prefix title.\newblock MainJ, 2021."
        r"\end{thebibliography}"
    )
    supp_bbl = (
        r"\begin{thebibliography}{1}"
        r"\bibitem{s1}Bob.\newblock Supp prefix title.\newblock SuppJ, 2022."
        r"\end{thebibliography}"
    )
    _write_paper_corpus(corpus, "2508.10015", {
        1: {
            # Song ánh tiền tố duy nhất: main -> main_arXiv, supplementary -> supplementary_arXiv
            "main_arXiv.tex": r"\documentclass{article}\begin{document}Main \cite{m1}.\end{document}",
            "supplementary_arXiv.tex": r"\documentclass{article}\title{Supplementary Material}\begin{document}Supp \cite{s1}.\end{document}",
            "main.bbl": main_bbl,
            "supplementary.bbl": supp_bbl,
        },
        2: {
            # Tiền tố không duy nhất: 'main' là tiền tố của cả main_v1 và main_v2 -> not_converted
            "main_v1.tex": r"\documentclass{article}\begin{document}One \cite{m1}.\end{document}",
            "main_v2.tex": r"\documentclass{article}\begin{document}Two \cite{s1}.\end{document}",
            "main.bbl": main_bbl,
            "extra.bbl": supp_bbl,
        },
        3: {
            # Số lượng không bằng số root (2 roots vs 3 .bbl) -> not_converted
            "main_arXiv.tex": r"\documentclass{article}\begin{document}Main \cite{m1}.\end{document}",
            "supplementary_arXiv.tex": r"\documentclass{article}\title{Supplementary Material}\begin{document}Supp \cite{s1}.\end{document}",
            "main.bbl": main_bbl,
            "supplementary.bbl": supp_bbl,
            "third.bbl": supp_bbl.replace(r"\bibitem{s1}", r"\bibitem{s2}"),
        },
    })
    res = runner.run(corpus, tmp_path / "output")
    assert res["statuses"] == {"bbl_fallback": 1, "parse_error": 2}
    notes = _read_notes(Path(res["run_root"]))
    assert [(n["version"], n["status"], n["bbl_path"], n["entries"]) for n in notes] == [
        ("1", "bbl_fallback", "main.bbl; supplementary.bbl", "2"),
        ("2", "not_converted", "extra.bbl; main.bbl", "0"),
        ("3", "not_converted", "main.bbl; supplementary.bbl; third.bbl", "0"),
    ]
    assert "rule_3_multi_root_prefix_union" in notes[0]["reason"]
    bib = pq.read_table(Path(res["run_root"]) / "data/bibtex/part-00000.parquet").to_pylist()
    assert {r["citation_key"] for r in bib} == {"m1", "s1"}


def test_s5_bbl_byte_decoding_and_source_provenance(tmp_path):
    corpus = tmp_path / "corpus"
    cp1252_bbl = (
        r"\begin{thebibliography}{1}"
        r"\bibitem{k}André.\newblock Legacy encoded title.\newblock J, 2020."
        r"\end{thebibliography}"
    ).encode("cp1252")
    bad_bbl = b"\\begin{thebibliography}{1}\\bibitem{k}Bad\x00byte.\\end{thebibliography}"
    _write_paper_corpus(corpus, "2508.10016", {
        1: {
            "main.tex": r"\documentclass{article}\begin{document}See \cite{k}.\end{document}",
            "main.bbl": cp1252_bbl,
        },
        2: {
            "main.tex": r"\documentclass{article}\begin{document}\input{missing}\end{document}",
            "other.bbl": cp1252_bbl,
        },
        3: {
            "main.tex": r"\documentclass{article}\begin{document}See \cite{k}.\end{document}",
            "main.bbl": bad_bbl,
        },
    })
    res = runner.run(corpus, tmp_path / "output")
    assert res["statuses"] == {"success": 1, "bbl_fallback": 1, "parse_error": 1}
    notes = _read_notes(Path(res["run_root"]))
    assert [(n["version"], n["status"], n["entries"]) for n in notes] == [
        ("1", "converted", "1"),
        ("2", "bbl_fallback", "1"),
        ("3", "not_converted", "0"),
    ]
    v1_ev = res["versions_detail"][0]["bibliography_evidence"][0]
    # The rendered_newblock author rule is suppressed by the measured precision
    # gate, so the cp1252-decoded name must survive as evidence, not as a value.
    authors_proof = v1_ev["field_evidence"]["authors"]
    assert v1_ev["authors"] is None
    assert authors_proof["rejected_value"] == ["André"]
    assert authors_proof["suppressed"] == "holdout_precision_below_0.95"
    assert v1_ev["source_provenance"] == {"encoding": "cp1252", "sha256": _sha256(cp1252_bbl)}
    assert res["versions_detail"][0]["encodings"]["main.bbl"] == "cp1252"
    v2_ev = res["versions_detail"][1]["bibliography_evidence"][0]
    assert v2_ev["source_provenance"] == {"encoding": "cp1252", "sha256": _sha256(cp1252_bbl)}
    assert "encoding" in notes[2]["reason"].lower()


def test_s5_biblatex_keyalias_resolution_without_fake_entries(tmp_path):
    corpus = tmp_path / "corpus"
    bbl = (
        r"\refsection{0}\datalist[entry]{none}"
        r"\entry{canon_k}{article}{}\field{title}{Canonical work}\field{year}{2024}\endentry"
        r"\enddatalist\keyalias{alias_k}{canon_k}\endrefsection"
    )
    _write_paper_corpus(corpus, "2508.10017", {
        1: {
            "main.tex": (
                r"\documentclass{article}\usepackage{biblatex}\addbibresource{missing.bib}"
                r"\begin{document}\section{Intro}Cite \cite{alias_k}.\printbibliography\end{document}"
            ),
            "main.bbl": bbl,
        },
    })
    res = runner.run(corpus, tmp_path / "output")
    assert res["statuses"] == {"success": 1}
    v1 = res["versions_detail"][0]
    assert v1["citation_aliases"] == {"canon_k": "canon_k"}
    assert any("keyalias" in note for note in v1.get("normalization_notes", []))
    bib = pq.read_table(Path(res["run_root"]) / "data/bibtex/part-00000.parquet").to_pylist()
    assert [(r["citation_key"], r["title"]) for r in bib] == [("canon_k", "Canonical work")]
    elems = pq.read_table(Path(res["run_root"]) / "data/elements/part-00000.parquet").to_pylist()
    assert any(r"\cite{canon_k}" in (e["content"] or "") for e in elems)
    assert all("alias_k" not in (e["content"] or "") for e in elems)

    # Export audit chấp nhận kết quả có keyalias
    manifest = json.loads((corpus / "2508-10017/manifest.json").read_text(encoding="utf-8"))
    rows = [("2508.10017", "24120260", 1, corpus / "2508-10017", manifest["versions"]["v1"])]
    attempt = dict(res, provenance=dict(res["provenance"], git_commit=export.PARSER_COMMIT))
    assert export.audit(attempt, rows, runner)["verified"]


def test_s5_biblatex_non_global_refsection_requires_tex_evidence(tmp_path):
    corpus = tmp_path / "corpus"
    bbl_non_global = (
        r"\refsection{1}\datalist[entry]{none}"
        r"\entry{a}{article}{}\field{title}{First scope}\field{year}{2021}\endentry"
        r"\entry{shared}{article}{}\field{title}{Shared work}\field{year}{2022}\endentry"
        r"\enddatalist\endrefsection"
        r"\refsection{2}\datalist[entry]{none}"
        r"\entry{shared}{article}{}\field{title}{Shared work}\field{year}{2022}\endentry"
        r"\entry{b}{article}{}\field{title}{Second scope}\field{year}{2023}\endentry"
        r"\enddatalist\endrefsection"
    )
    _write_paper_corpus(corpus, "2508.10018", {
        1: {
            # Có \begin{refsection} trong TeX (Tree không hỗ trợ refsection -> bibliography_only / bbl_fallback)
            "main.tex": (
                r"\documentclass{article}\usepackage{biblatex}\addbibresource{missing.bib}"
                r"\begin{document}"
                r"\begin{refsection}One \cite{a,shared}.\printbibliography\end{refsection}"
                r"\begin{refsection}Two \cite{shared,b}.\printbibliography\end{refsection}"
                r"\end{document}"
            ),
            "main.bbl": bbl_non_global,
        },
        2: {
            # Thân TeX lỗi ở Gatherer nhưng vẫn có bằng chứng \begin{refsection}
            "main.tex": (
                r"\documentclass{article}\usepackage{biblatex}\addbibresource{missing.bib}"
                r"\begin{document}\input{missing}"
                r"\begin{refsection}One \cite{a}.\printbibliography\end{refsection}"
                r"\end{document}"
            ),
            "main.bbl": bbl_non_global,
        },
        3: {
            # Không có bằng chứng refsection trong TeX -> từ chối -> not_converted
            "main.tex": (
                r"\documentclass{article}\usepackage{biblatex}\addbibresource{missing.bib}"
                r"\begin{document}Plain \cite{a,b}.\printbibliography\end{document}"
            ),
            "main.bbl": bbl_non_global,
        },
    })
    res = runner.run(corpus, tmp_path / "output")
    assert res["statuses"] == {"bibliography_only": 1, "bbl_fallback": 1, "parse_error": 1}
    notes = _read_notes(Path(res["run_root"]))
    assert [(n["version"], n["status"], n["entries"]) for n in notes] == [
        ("1", "bbl_fallback", "3"),
        ("2", "bbl_fallback", "3"),
        ("3", "not_converted", "0"),
    ]
    assert "refsection" in notes[2]["reason"].lower()
    bib = pq.read_table(Path(res["run_root"]) / "data/bibtex/part-00000.parquet").to_pylist()
    assert {r["citation_key"] for r in bib} == {"a", "shared", "b"}
