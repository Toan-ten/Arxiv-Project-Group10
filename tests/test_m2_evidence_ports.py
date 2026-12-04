"""Evidence-bounded root, input, encoding and citation recovery."""
import pytest

def tex(body):
    return document(body)

TEMPLATE = r"\documentclass{article}\begin{document}Independent manuscript.\end{document}"
from src.m2.latex import Gatherer, ParseError
from src.m2.parser import parse_versions


def document(body, pre=""):
    return r"\documentclass{article}" + pre + r"\begin{document}" + body + r"\end{document}"


def source(tmp_path, text):
    root = tmp_path / "v1"
    root.mkdir()
    (root / "main.tex").write_text(text, encoding="utf8")
    return root


def test_unique_bbl_jobname_selects_root(tmp_path):
    root = source(tmp_path, document("Main scientific result $x=y$."))
    (root / "other.tex").write_text(document("Other independent content."))
    (root / "main.bbl").write_text(r"\begin{thebibliography}{1}\bibitem{k}Evidence.\end{thebibliography}")
    g = Gatherer(root)
    selected, body = g.gather()
    assert selected == "main.tex" and "Main scientific result" in body
    assert g.root_selection["policy"] == "recorded_bbl_jobname"


@pytest.mark.parametrize("names", [[], ["main.bbl", "other.bbl"], ["nested/main.bbl"]])
def test_jobname_ambiguity_stays_error(tmp_path, names):
    root = source(tmp_path, document("Main science."))
    (root / "other.tex").write_text(document("Different science."))
    for name in names:
        p = root / name
        p.parent.mkdir(exist_ok=True)
        p.write_text("Bibliography evidence.")
    with pytest.raises(ParseError, match="documentclass root"):
        Gatherer(root).gather()


@pytest.mark.parametrize("option,codec,word", [("cp1251", "cp1251", "\u0420\u0435\u0437\u0443\u043b\u044c\u0442\u0430\u0442"), ("latin9", "iso8859-15", "co\u00fbt \u20ac"), ("applemac", "mac_roman", "r\u00e9sultat")])
def test_declared_encoding_reaches_include(tmp_path, option, codec, word):
    root = source(tmp_path, document(r"\input{part}", r"\usepackage[" + option + r"]{inputenc}"))
    (root / "part.tex").write_bytes((word + " exact result.").encode(codec))
    assert word in Gatherer(root).gather()[1]


def test_nested_import_keeps_order(tmp_path):
    root = source(tmp_path, document(r"Before.\import{parts/}{first}After.", r"\usepackage{import}"))
    (root / "parts" / "nested").mkdir(parents=True)
    (root / "parts/first.tex").write_text(r"First $x$.\subimport{nested/}{second}Last.")
    (root / "parts/nested/second.tex").write_text("Second result.")
    body = Gatherer(root).gather()[1]
    assert [body.index(s) for s in ["Before.", "First $x$.", "Second result.", "Last.", "After."]] == sorted(body.index(s) for s in ["Before.", "First $x$.", "Second result.", "Last.", "After."])


@pytest.mark.parametrize("body,pre", [(r"\import{../}{outside}", r"\usepackage{import}"), (r"\import{parts/}{absent}", r"\usepackage{import}"), (r"\import{parts/}{part}", ""), (r"\import*{parts/}{part}", r"\usepackage{import}")])
def test_invalid_import_never_skips_source(tmp_path, body, pre):
    root = source(tmp_path, document(body, pre))
    with pytest.raises(ParseError):
        Gatherer(root).gather()


def test_existing_file_conditional_uses_only_proved_branch(tmp_path):
    root = source(tmp_path, document(r"\IfFileExists{part.tex}{Correct $x$.}{\unknown{Wrong}}"))
    (root / "part.tex").write_text("Known resource.")
    assert "Correct $x$." in Gatherer(root).gather()[1]


def test_unknown_file_conditional_stays_explicit(tmp_path):
    root = source(tmp_path, document(r"\IfFileExists{missing.sty}{Yes.}{No.}"))
    with pytest.raises(ParseError):
        Gatherer(root).gather()


def test_bibtex_case_alias_preserves_own_evidence(tmp_path):
    root = source(tmp_path, document(r"Scientific result $x$ \cite{EXACT}.\bibliography{refs}"))
    (root / "refs.bib").write_text('@article{exact,title={Exact scientific evidence},author={Doe, Jane},year={2024}}')
    payload = parse_versions("2508.99991", [(1, root)])
    rec = payload["versions"][0]
    assert rec["status"] == "success", rec.get("error")
    assert rec["source_citation_aliases"]["EXACT"] == payload["bibtex"][0]["citation_key"]


def test_caption_notation_keeps_literal_science(tmp_path):
    root = source(tmp_path, document(r"Science.\begin{figure}\caption{Measured \SI{3}{m} and \checkmark.}\end{figure}"))
    payload = parse_versions("2508.99991", [(1, root)])
    assert payload["versions"][0]["status"] == "success", payload["versions"]
    assert any(r"\SI{3}{m}" in e["content"] for e in payload["elements"])



def test_import_requires_provider_even_when_file_exists(tmp_path):
    root = source(tmp_path, document(r"\import{parts/}{first}"))
    (root / "parts").mkdir()
    (root / "parts/first.tex").write_text("Real science must not use an unverified loader.")
    with pytest.raises(ParseError, match="dynamic compilation"):
        Gatherer(root).gather()


def test_import_cycle_is_not_silently_skipped(tmp_path):
    root = source(tmp_path, document(r"\import{parts/}{first}", r"\usepackage{import}"))
    (root / "parts").mkdir()
    (root / "parts/first.tex").write_text(r"\subimport{./}{first}")
    with pytest.raises(ParseError, match="cycle"):
        Gatherer(root).gather()


def test_import_ambiguous_input_is_rejected(tmp_path):
    root = source(tmp_path, document(r"\import{parts/}{first}", r"\usepackage{import}"))
    (root / "parts").mkdir()
    (root / "parts/first.tex").write_text(r"\input{collision}")
    (root / "parts/collision.tex").write_text("One result.")
    (root / "collision.tex").write_text("Another result.")
    with pytest.raises(ParseError, match="Ambiguous"):
        Gatherer(root).gather()


@pytest.mark.parametrize("pre", ["", r"\usepackage{biblatex}"])
def test_ambiguous_or_biber_case_alias_is_not_fabricated(tmp_path, pre):
    root = source(tmp_path, document(r"\cite{EXACT}.\bibliography{refs}", pre))
    text = '@article{exact,title={One scientific evidence},author={Doe, Jane},year={2024}}'
    if not pre:
        text += '@article{Exact,title={Different scientific evidence},author={Smith, John},year={2023}}'
    (root / "refs.bib").write_text(text)
    assert parse_versions("2508.99991", [(1, root)])["versions"][0]["status"] != "success"


def test_caption_local_override_is_not_replaced_by_notation_handler(tmp_path):
    root = source(tmp_path, document(r"Science.\begin{figure}\caption{\SI{2}{m}}\end{figure}",
        r"\newcommand{\SI}[2]{Local #1 plus #2}"))
    payload = parse_versions("2508.99991", [(1, root)])
    assert payload["versions"][0]["status"] == "success", payload["versions"]
    assert any(r"\SI{2}{m}" in e["content"] for e in payload["elements"])
    assert any("Caption source macro outside literal normalization: SI" in n for n in payload["versions"][0]["normalization_notes"])


def test_jobname_still_verifies_corrupt_external_evidence(m2_external_bbl):
    from src.m2.latex import BblIntegrityError
    case = m2_external_bbl()
    (case["source"] / "other.tex").write_text(document("Other scientific content."))
    case["artifact"].write_bytes(case["artifact"].read_bytes() + b"corrupt")
    with pytest.raises(BblIntegrityError):
        Gatherer(case["source"], arxiv_id=case["aid"], version=1).gather()


def test_quality_regather_reproduces_adr002_root_with_external_bbl(m2_external_bbl, tmp_path):
    """The B2 quality gate re-gathers the version; it must see the same BBL evidence.

    Corpus-real failure (24120232 cohorts 0111, 0119): the native run selected the
    root by the M1 artifact jobname, the quality re-gather had no artifact root and
    refused the two documentclass files.
    """
    import hashlib
    import json
    import shutil
    import pytest
    from scripts import m2_b2_release as b2
    case = m2_external_bbl(names=("main.bbl",))
    # No extracted entry: the gate then inspects the compilation path itself.
    body = tex(r"\section{Results}Real paper finding without citations.")
    (case["source"] / "main.tex").write_text(body, encoding="utf-8")
    (case["source"] / "template.tex").write_text(TEMPLATE, encoding="utf-8")
    manifest = case["manifest"]
    entry = manifest["versions"]["v1"]
    entry["files"].append("template.tex")
    entry["file_checksums"]["main.tex"] = hashlib.sha256(body.encode()).hexdigest()
    entry["file_checksums"]["template.tex"] = hashlib.sha256(TEMPLATE.encode()).hexdigest()
    (case["paper"] / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
    external = tmp_path / "external_bbl"
    shutil.move(str(case["paper"] / "bbl"), str(external))
    payload = parse_versions(case["aid"], [(1, case["source"])], artifact_root=external)
    record = payload["versions"][0]
    assert (record["status"], record["root"]) == ("success", "main.tex"), record.get("error")
    sources = {(case["aid"], 1): case["source"]}
    with pytest.raises(Exception, match="External BBL artifact root is missing"):
        b2.bibliography_policy([payload], source_versions=sources)
    quality = b2.bibliography_policy([payload], source_versions=sources, artifact_root=external)
    assert quality["status"] == "CLEAR", quality["issues"]



def test_conditional_keeps_control_word_boundary(tmp_path):
    root = source(tmp_path, document(r"$\IfFileExists{part.tex}{\alpha}{\beta} x$"))
    (root / "part.tex").write_text("Verified resource.")
    body = Gatherer(root).gather()[1]
    assert r"\alphax" not in body and r"\alpha" in body


def test_undeclared_non_utf8_scientific_bytes_still_fail(tmp_path):
    root = source(tmp_path, document(r"\input{part}"))
    (root / "part.tex").write_bytes(b"Scientific text \xff unverified.")
    with pytest.raises(ParseError, match="encoding"):
        Gatherer(root).gather()



def test_live_worker_quality_receives_external_context(m2_external_bbl, tmp_path, monkeypatch):
    import hashlib, json, shutil
    from scripts import m2_coverage_colab as live
    from src.m2 import runner
    case = m2_external_bbl(names=("main.bbl",))
    body = document("Real scientific finding without citations, with enough words to retain the publication body.")
    (case["source"] / "main.tex").write_text(body, encoding="utf8")
    (case["source"] / "template.tex").write_text(TEMPLATE, encoding="utf8")
    manifest = case["manifest"]
    entry = manifest["versions"]["v1"]
    entry["files"].append("template.tex")
    entry["file_checksums"]["main.tex"] = hashlib.sha256(body.encode()).hexdigest()
    entry["file_checksums"]["template.tex"] = hashlib.sha256(TEMPLATE.encode()).hexdigest()
    (case["paper"] / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
    external = tmp_path / "artifacts"
    shutil.move(str(case["paper"] / "bbl"), str(external))
    class InlineExecutor:
        def __init__(self, seconds): self.spent = {}
        def __call__(self, version, function, args): return function(*args)
    monkeypatch.setattr(live, "VersionExecutor", InlineExecutor)
    result = live.publication_worker(dict(path=str(case["paper"]), artifact_root=str(external), seconds=300, identity="test-owned-identity"))
    assert result["strict"]["payload"]["versions"][0]["status"] == "success"
    assert result["strict"]["quality"]["status"] == "CLEAR"



def test_recovered_case_alias_never_hides_year_conflict(tmp_path):
    from scripts import m2_b2_release as release
    root = source(tmp_path, document(r"Scientific result \cite{bieri81,Bieri76}.\unknown{Retained evidence}\bibliography{refs}"))
    (root / "refs.bib").write_text(
        '@book{Bieri81,title={Homological dimension of discrete groups},author={Bieri, Robert},year={1981},edition={Second}}'
        '@book{Bieri76,title={Homological dimension of discrete groups},author={Bieri, Robert},year={1976}}')
    payload = parse_versions("2508.99991", [(1, root)])
    rec = payload["versions"][0]
    assert rec["status"] == "bibliography_only", rec
    assert {e["year"] for e in rec["bibliography_evidence"]} == {1976, 1981}
    policy = release.bibliography_policy([payload])
    assert policy["status"] == "UNRESOLVED"
    assert any(i.get("field") == "year" for i in policy["issues"])
