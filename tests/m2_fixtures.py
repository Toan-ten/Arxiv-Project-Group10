"""Shared M2 test fixtures: a minimal M1 cohort archive (two versions per paper)."""
import io
import tarfile

from scripts import m2_b2_audit as audit
from src.m2 import runner


def fixture_archive(root, number, *, conflict=False, unsafe=None):
    """Write ``cohort_<number>_corpus.tar.gz`` under ``root/archives``.

    ``conflict``: v2 carries a reference list typed in the body (still quarantined).
    ``unsafe``: add a member with that path, to test extraction guards.
    """
    aid=f"2508.{7872+(number-1)*100:05d}";paper=root/f"fixture-{number}"/aid.replace(".","-")
    paper.mkdir(parents=True)
    versions={}
    for v in (1,2):
        source=paper/f"v{v}";source.mkdir()
        # conflict=True: v2 also carries a hand-written reference list in the body,
        # which still needs review (ADR-006 settles field conflicts by rule instead).
        body=(r"Preserved $x=y$.\section*{References}Doe, J. 2025. Evidence." if conflict and v==2
              else r"Preserved $x=y$ \cite{k}.\bibliography{refs}")
        (source/"main.tex").write_text(r"\documentclass{article}\begin{document}\section{Evidence}"
            +body+r"\end{document}",encoding="utf8")
        (source/"refs.bib").write_text("@article{k,title={Evidence},author={Doe, Jane},year={2024}}",encoding="utf8")
        versions[f"v{v}"]=dict(status="success",files=["main.tex","refs.bib"],
            file_checksums={n:audit.sha(source/n) for n in ["main.tex","refs.bib"]})
    versions.update(v3=dict(status="no_tex_source"),v4=dict(status="timeout"))
    for n in ["metadata.json","manifest.json"]:
        (paper/n).write_bytes(runner.encoded(dict(contract_version=2,arxiv_id=aid,mssv="24120010",versions=versions)))
    archives=root/"archives";archives.mkdir(exist_ok=True)
    path=archives/f"cohort_{number:04d}_corpus.tar.gz"
    with tarfile.open(path,"w:gz") as t:
        t.add(paper,arcname=paper.name)
        if unsafe:
            m=tarfile.TarInfo(unsafe);m.size=1;t.addfile(m,io.BytesIO(b"x"))
    return aid,path
