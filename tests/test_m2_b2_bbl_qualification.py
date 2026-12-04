"""Reviewed integration contracts, alongside unchanged historical tests."""
import ast
from copy import deepcopy
import inspect
import json
from pathlib import Path
from unittest.mock import Mock
import pytest
from scripts import m2_b2_bbl_qualification as qualification, m2_b2_bbl_audit as native
from scripts import m2_b2_audit as frozen, m2_b2_release as release, m2_b2_coverage as coverage
from scripts import m2_colab_export as export, m2_colab_recovery as recovery
from src.m2 import runner
from src.m2.parser import parse_versions
from tests.test_m2_b2_bbl_native_audit import exported
from tests.test_m2_biblatex_dispatch import biber_data
from tests import test_m2_environment_recovery as environments
from tests import test_m2_b2_qualification as selection
from tests import test_m2_bbl_pipeline as legacy_authors
from tests import test_m2_benchmark_serialization as serialization
from tests.test_m2_benchmark_serialization import campaign as serialization_campaign


def rejected_body(payload, expected):
    runner.validate_tables(payload)
    record = payload["versions"][0]
    assert record["status"] == "bibliography_only"
    assert record["error"] and expected in record["error"]
    assert record["body_parse_error"] == dict(status="parse_error", error=record["error"],
                                             error_origin=record.get("error_origin"))
    assert record["element_count"] == record["edge_count"] == 0
    assert payload["elements"] == payload["hierarchy"] == []
    assert record["bibliography_count"] == len(record["bibliography_evidence"]) == len(payload["bibtex"]) == 1
    assert record["bibliography_sources"]
    assert record["citation_aliases"] == {"k": "k"}
    assert payload["bibtex"][0]["citation_key"] == "k"
    assert all(set(row) == set(runner.TABLE_COLUMNS[name]) for name in runner.TABLE_COLUMNS for row in payload[name])
    return record


def test_biber_later_body_error_keeps_exact_metadata_without_body_success(tmp_path):
    (tmp_path/"main.tex").write_text(
        r"\documentclass{article}\usepackage{biblatex}\addbibresource{missing.bib}"
        r"\begin{document}Before \cite{k}."
        r"\begin{enumerate}\addtocounter{enumi}{1}\item Evidence.\end{enumerate}"
        r"\printbibliography\end{document}")
    (tmp_path/"main.bbl").write_text(biber_data())
    result = parse_versions("2508.00001", [(1,tmp_path)])
    rec = rejected_body(result, "Unsupported text before first list item")
    assert r"\addtocounter" in rec["error"]
    assert result["bibtex"][0] == dict(arxiv_id="2508.00001",citation_key="k",entry_type="article",
        title="Recorded evidence",authors=["Jane Doe"],year=2025,doi="10.1234/recorded",
        journal="Recorded journal",url="https://example.org/a%20b")


@pytest.mark.parametrize("env,cls,pre,options",
    environments.test_wrong_provider_options_or_local_environment_remains_rejected.pytestmark[0].args[1])
def test_unverified_environment_rejects_body_and_retains_separate_bibliography(tmp_path,env,cls,pre,options):
    result = environments.parse(tmp_path,env,r"\caption{Science \cite{k}.}",cls=cls,pre=pre,options=options)
    rejected_body(result, "Unsupported")
    assert result["bibtex"][0]["title"] == "Evidence"
    assert result["bibtex"][0]["authors"] == ["Doe, Jane"]
    assert result["bibtex"][0]["year"] == 2025


@pytest.mark.parametrize("mutation",["count","sources","body_error_origin","orphan_body_root"])
def test_converter_fallback_evidence_is_checked_as_strictly_as_exporter(exported,mutation):
    attempt,rows=exported;root=Path(attempt["run_root"])
    path=next((root/"papers").glob("*/result.json"));envelope=native.read(path);payload=envelope["payload"]
    rec=payload["versions"][1]
    if mutation=="count":rec["bibliography_count"]+=1
    elif mutation=="sources":rec["bibliography_sources"]=[]
    elif mutation=="body_error_origin":rec["body_parse_error"]["error_origin"]="invented"
    else:
        node=deepcopy(payload["elements"][0]);node.update(element_id="2508-10001#forged-root",kind="document",content="Version 2 root");payload["elements"].append(node)
        import pyarrow as pa
        import pyarrow.parquet as pq
        table=root/"data/elements/part-00000.parquet";pq.write_table(pa.Table.from_pylist(payload["elements"],schema=native.arrow_schemas()["elements"]),table)
        hashes=native.read(root/"output_checksums.json");hashes["data/elements/part-00000.parquet"]=native.sha(table);(root/"output_checksums.json").write_bytes(runner.encoded(hashes));attempt["tables"]["elements"]+=1
    envelope["sha256"]=runner.digest(runner.encoded(payload));path.write_bytes(runner.encoded(envelope));attempt["versions_detail"]=payload["versions"]
    with pytest.raises(ValueError,match="Bibliography-only version lacks evidence or contains body output"):
        native.audit_attempt(attempt,rows,runner,expected_parser_commit=attempt["provenance"]["git_commit"])


def test_original_selection_assertions_hold_with_integration_auditor(tmp_path,monkeypatch):
    monkeypatch.setattr(selection,"recovery",native)
    selection.test_b2_native_selection_permutation_resumes_same_verified_run(tmp_path,monkeypatch)


def test_original_typed_serialization_diagnostic_holds_in_integration_context(serialization_campaign,monkeypatch):
    monkeypatch.setattr(serialization.bench,"audit_native_attempt",qualification.audit_native_attempt)
    serialization.test_raw_representation_mismatch_has_precise_diagnostic(serialization_campaign)


def test_dou_parrella_yao_source_preserves_three_authors_and_one_work(tmp_path):
    tree=ast.parse(inspect.getsource(legacy_authors.test_inline_author_parenthesized_year_does_not_break_duplicate_key_matching))
    raw=ast.literal_eval(next(n.value for n in tree.body[0].body if isinstance(n,ast.Assign)and n.targets[0].id=="source"))
    (tmp_path/"main.tex").write_text(raw)
    result=parse_versions("2508.00001",[(1,tmp_path)])
    assert result["versions"][0]["status"]=="success"
    assert len(result["bibtex"])==1
    row=result["bibtex"][0]
    assert row["authors"]==["Dou, B.","Parrella, M. L.","Yao, Q."]
    assert row["year"]==2016 and row["citation_key"]=="same"
    assert row["title"]=="Exact research title."
    text=" ".join(n["content"]or""for n in result["elements"])
    assert r"\cite{same}" in text and "Appendix." in text and "Dou," not in text
    assert (tmp_path/"main.tex").read_text()==raw


def test_nocite_provenance_is_checkpoint_metadata_outside_the_three_tables(tmp_path):
    sources=[]
    for v,title in [(1,"First work"),(2,"Different work")]:
        root=tmp_path/f"v{v}";root.mkdir();sources.append((v,root))
        (root/"main.tex").write_text(r"\documentclass{article}\begin{document}Cited \cite{k}.\nocite{k}\bibliography{refs}\end{document}")
        (root/"refs.bib").write_text('@article{k,title={'+title+'},author={Doe, Jane},year={2025}}')
    result=parse_versions("2508.00001",sources)
    runner.validate_tables(result)
    assert len(result["bibtex"])==2
    nodes={n["element_id"]:n for n in result["elements"]}
    for rec in result["versions"]:
        assert rec["status"]=="success" and rec["bibliography_sources"] and rec["bibliography_evidence"]
        key=rec["citation_aliases"]["k"]
        text=" ".join(nodes[e["element_id"]]["content"]or""for e in result["hierarchy"]if e["version"]==rec["version"])
        assert r"\cite{"+key+"}" in text and r"\nocite{"+key+"}" in text
        assert next(r for r in result["bibtex"]if r["citation_key"]==key)["title"]==dict([(1,"First work"),(2,"Different work")])[rec["version"]]
    for name in runner.TABLE_COLUMNS:
        assert all(set(r)==set(runner.TABLE_COLUMNS[name])for r in result[name])


def normalized_audit(func,*,remove_fallback=False):
    tree=ast.parse(inspect.getsource(func)).body[0];tree.name="audit";tree.args=ast.parse("def audit(attempt,rows,runner):pass").body[0].args
    class Normalize(ast.NodeTransformer):
        def visit_Name(self,n):
            if n.id=="expected_parser_commit":n.id="PARSER_COMMIT"
            return n
        def visit_Set(self,n):
            if remove_fallback:n.elts=[v for v in n.elts if not(isinstance(v,ast.Constant)and v.value in {"bibliography_only","bbl_fallback"})]
            n.elts.sort(key=ast.dump);return n
        def visit_If(self,n):
            if remove_fallback and isinstance(n.test,ast.Compare)and isinstance(n.test.comparators[0],ast.Set)and {v.value for v in n.test.comparators[0].elts if isinstance(v,ast.Constant)}=={"bibliography_only","bbl_fallback"}:return None
            return self.generic_visit(n)
    return ast.dump(Normalize().visit(tree),include_attributes=False)


def test_integrated_auditor_contains_converter_checks_and_all_frozen_guards():
    def fallback_guard(func):
        tree=ast.parse(inspect.getsource(func))
        branch=next(n for n in ast.walk(tree) if isinstance(n,ast.If) and isinstance(n.test,ast.Compare)
            and isinstance(n.test.comparators[0],ast.Set) and {v.value for v in n.test.comparators[0].elts
            if isinstance(v,ast.Constant)}=={"bibliography_only","bbl_fallback"})
        return ast.dump(branch.body[-1],include_attributes=False)
    assert fallback_guard(native.audit_attempt)==fallback_guard(export.audit)
    assert normalized_audit(native.audit_attempt,remove_fallback=True)==normalized_audit(frozen.audit_attempt)
    assert normalized_audit(frozen.audit_attempt)==normalized_audit(recovery.audit_attempt)


@pytest.mark.parametrize("field",["source_files","helper_files","integration_parents"])
def test_candidate_profile_rejects_wrong_source_helper_or_git_identity(tmp_path,field):
    path=tmp_path/"candidate.json";value=qualification.freeze_candidate(path)
    assert qualification.verify_candidate(path)==value
    key=next(iter(value[field]));value[field][key]="0"*len(value[field][key]);path.write_bytes(runner.encoded(value))
    with pytest.raises(ValueError,match="profile differs"):qualification.verify_candidate(path)


def test_candidate_profile_never_claims_published_compatibility_or_bypasses_merge_identity(tmp_path,monkeypatch):
    path=tmp_path/"candidate.json";value=qualification.freeze_candidate(path)
    assert value["production_release"] is False
    assert value["integration_parents"]==qualification.PARENTS
    assert value["parser_fingerprint"]==release.fingerprint(release.REPO)
    git=qualification._git
    monkeypatch.setattr(qualification,"_git",lambda *args:"0"*40 if args==("rev-parse","MERGE_HEAD")else git(*args))
    with pytest.raises(ValueError,match="parent identity differs"):qualification.verify_candidate(path)


def test_candidate_native_audit_requires_its_verified_fingerprint(exported,tmp_path):
    attempt,rows=exported;profile=tmp_path/"candidate.json";qualification.freeze_candidate(profile)
    assert qualification.audit_candidate(attempt,rows,profile)["verified"]
    attempt["provenance"]["parser_fingerprint"]="0"*64
    with pytest.raises(ValueError,match="fingerprint differs"):qualification.audit_candidate(attempt,rows,profile)


def notebook_pins(path, marker):
    nb=json.loads(path.read_bytes())
    source=next("".join(c["source"]) for c in nb["cells"] if c["cell_type"]=="code" and marker in "".join(c["source"]))
    return {n.targets[0].id:ast.literal_eval(n.value)for n in ast.parse(source).body
            if isinstance(n,ast.Assign)and isinstance(n.targets[0],ast.Name)and isinstance(n.value,ast.Constant)}


def test_published_export_identity_is_verified_separately_from_integration(tmp_path):
    rel="notebooks/m2/m2_team_colab_export.ipynb"
    assert (release.REPO/rel).read_bytes()==qualification._git_bytes("show",qualification.PARENTS["b2"]+":"+rel)
    pins=notebook_pins(release.REPO/rel,"HELPER_COMMIT =")
    context=qualification.published_snapshot(pins["HELPER_COMMIT"],["scripts/m2_colab_export.py"])
    assert context["matches_current_bytes"] is False and context["candidate_compatibility_claim"] is False
    assert pins["PARSER_COMMIT"]==export.PARSER_COMMIT
    assert qualification._git("diff","--name-only",pins["PARSER_COMMIT"],pins["HELPER_COMMIT"],"--","src/m2")==""
    profile=tmp_path/"integration.json";value=qualification.freeze_candidate(profile)
    assert value["helper_files"]["scripts/m2_colab_export.py"]==native.sha(release.REPO/"scripts/m2_colab_export.py")
    assert qualification.verify_candidate(profile)==value


def test_published_bbl_identity_keeps_its_own_source_and_notebook(tmp_path):
    rel="notebooks/m2/m2_bbl_convert.ipynb"
    assert (release.REPO/rel).read_bytes()==qualification._git_bytes("show",qualification.PARENTS["bbl"]+":"+rel)
    pin=notebook_pins(release.REPO/rel,"BBL_RUNTIME_COMMIT =")["BBL_RUNTIME_COMMIT"]
    assert qualification._git("merge-base",pin,qualification.PARENTS["bbl"])==pin
    context=qualification.published_snapshot(pin,["src/m2/parser.py","src/m2/latex.py","src/m2/bibliography.py"])
    assert context["matches_current_bytes"] is False and context["candidate_compatibility_claim"] is False
    profile=tmp_path/"integration.json";value=qualification.freeze_candidate(profile)
    assert value["source_files"]["src/m2/parser.py"]==native.sha(release.REPO/"src/m2/parser.py")
    assert value["source_files"]["src/m2/parser.py"]!=context["source_sha256"]["src/m2/parser.py"]
    assert qualification.verify_candidate(profile)==value


@pytest.mark.parametrize("parents",["valid","wrong_parent","one_parent"])
def test_post_merge_identity_requires_exact_two_original_parents(monkeypatch,parents):
    import subprocess
    head="a"*40
    lineage=[head,qualification.PARENTS["b2"],qualification.PARENTS["bbl"]]
    if parents=="wrong_parent":lineage[-1]="b"*40
    if parents=="one_parent":lineage.pop()
    def git(*args):
        if args==("rev-parse","HEAD"):return head
        if args==("rev-parse","MERGE_HEAD"):raise subprocess.CalledProcessError(128,["git",*args])
        assert args==("rev-list","--parents","-n","1","HEAD")
        return " ".join(lineage)
    monkeypatch.setattr(qualification,"_git",git)
    if parents=="valid":
        assert qualification._integration_identity()==(head,qualification.PARENTS,"committed_two_parent_merge")
    else:
        with pytest.raises(ValueError,match="parent identity differs"):qualification._integration_identity()
