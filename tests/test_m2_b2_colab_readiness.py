"""B2 release gates distinguish native success from accepted bibliography."""
import copy
from pathlib import Path
from scripts import m2_b2_release as b2, m2_b2_audit as audit, m2_final_export as flow
from src.m2 import runner
from tests.test_m2_b2_release import environment


def manual_payload(root):
    from src.m2.parser import parse_versions
    root.mkdir()
    (root/"main.tex").write_text(r"\documentclass{article}\begin{document}Science $x=y$."
        r"\begin{center}{\bf References}\end{center}"
        r"\begin{description}\item[] [1] Doe, J. 2025. Evidence.\end{description}\end{document}",encoding="utf8")
    return parse_versions("2508.00001",[(1,root)])


def test_manual_references_cannot_be_certified_from_native_success(tmp_path):
    payload=manual_payload(tmp_path/"v1");before=copy.deepcopy(payload)
    assert payload["versions"][0]["status"]=="success" and payload["bibtex"]==[]
    quality=b2.bibliography_policy([payload])
    assert quality["status"]=="UNRESOLVED" and quality["uncertified_success_versions"]==1
    issue=next(i for i in quality["issues"] if i.get("reason_code")=="MANUAL_BIBLIOGRAPHY_IN_CONTENT")
    assert issue["evidence"][0]["version"]==1 and issue["evidence"][0]["root_tex"]=="main.tex"
    assert payload==before


def test_reference_word_in_prose_is_not_a_manual_bibliography(tmp_path):
    from src.m2.parser import parse_versions
    (tmp_path/"main.tex").write_text(r"\documentclass{article}\begin{document}References are compared in this experiment."
        r"\begin{itemize}\item A scientific observation.\end{itemize}\end{document}",encoding="utf8")
    assert b2.bibliography_policy([parse_versions("2508.00001",[(1,tmp_path)])])["status"]=="CLEAR"


def test_manual_heading_and_scope_are_quarantined_deterministically(tmp_path):
    from src.m2.parser import parse_versions
    versions=[]
    for v,body in [(1,r"Science.\section*{References}Doe, J. 2025. Evidence."),(2,r"Science only.")]:
        root=tmp_path/f"v{v}";root.mkdir();(root/"main.tex").write_text(r"\documentclass{article}\begin{document}"+body+r"\end{document}",encoding="utf8");versions.append((v,root))
    payload=parse_versions("2508.00001",versions)
    sources={("2508.00001",v):p for v,p in versions}
    q=b2.bibliography_policy([payload],source_versions=sources);reverse=copy.deepcopy(payload);reverse["versions"].reverse()
    assert q==b2.bibliography_policy([reverse],source_versions=sources)
    assert q["uncertified_success_versions"]==2 and q["unresolved_publications"]==["2508.00001"]
    assert {e["version"] for i in q["issues"] for e in i["evidence"]}=={1}


def test_native_manual_reference_output_kept_but_ready_withheld(environment):
    corpus,out,manifest=environment
    paper=corpus/"2508-00001"
    manual=manual_payload(out.parent/"template")
    for v in (1,2):
        (paper/f"v{v}"/"main.tex").write_bytes((out.parent/"template/main.tex").read_bytes())
    for name in ("manifest.json","metadata.json"):
        data=audit.read(paper/name)
        for v in (1,2):data["versions"][f"v{v}"]["file_checksums"]["main.tex"]=audit.sha(paper/f"v{v}/main.tex")
        (paper/name).write_bytes(runner.encoded(data))
    result=flow.execute(corpus,out,manifest)
    root=Path(result["campaign"])
    assert result["native_verified"] and result["statuses"]["success"]==2
    assert not result["release_ready"] and not (root/"READY.json").exists()
    assert (root/"processed.json").exists() and list(root.rglob("data/bibtex/*.parquet"))



def test_source_gate_ignores_commented_and_inline_literal_reference_headings(tmp_path):
    from src.m2.parser import parse_versions
    (tmp_path/"main.tex").write_text("\\documentclass{article}\\begin{document}Science.\n"
        "% \\section*{References}Inactive list.\n"
        r"\verb|\section*{References}| is literal.\end{document}",encoding="utf8")
    payload=parse_versions("2508.00001",[(1,tmp_path)])
    assert payload["versions"][0]["status"]=="success"
    assert b2.bibliography_policy([payload],source_versions={("2508.00001",1):tmp_path})["status"]=="CLEAR"


def test_standard_rendered_bibliography_still_clears_source_gate(tmp_path):
    from src.m2.parser import parse_versions
    (tmp_path/"main.tex").write_text(r"\documentclass{article}\begin{document}Science \cite{k}."
        r"\section*{References}\begin{thebibliography}{1}\bibitem{k}Doe. Evidence. 2025.\end{thebibliography}\end{document}",encoding="utf8")
    payload=parse_versions("2508.00001",[(1,tmp_path)])
    assert payload["versions"][0]["status"]=="success" and len(payload["bibtex"])==1
    assert b2.bibliography_policy([payload],source_versions={("2508.00001",1):tmp_path})["status"]=="CLEAR"
