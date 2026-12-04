"""Parser identity, durable evidence writes and the bibliography quality policy.

Used by ``scripts/m2_final_export.py``. Native success is not metadata
adjudication: publications with an unresolved bibliography stay quarantined in
``quality.json``; original evidence and working Parquet stay intact.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
import subprocess
import uuid

from scripts import m2_b2_audit as audit
from src.m2 import runner

POLICY = "b2-bibliography-semantic-quarantine-v3"
HELPERS = ("scripts/m2_b2_release.py", "scripts/m2_b2_audit.py")
REPO = Path(__file__).resolve().parents[1]


def fingerprint(repo):
    return runner.digest(b"".join(p.read_bytes() for p in sorted((Path(repo)/"src/m2").glob("*.py"))))


def git_head(repo):
    return subprocess.check_output(["git", "-c", "safe.directory="+Path(repo).as_posix(),
                                   "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()


def inventory(repo, paths):
    return {p: audit.sha(Path(repo)/p) for p in paths}


def freeze(repo, manifest_path):
    """Explicit freeze, never automatic repinning during execute/Resume."""
    repo=Path(repo).resolve()
    source=sorted(p.relative_to(repo).as_posix() for p in (repo/"src/m2").glob("*.py"))
    manifest=dict(format_version=1, candidate="parser-b2", status="experimental_local_candidate",
        base_commit=git_head(repo), production_release_commit=None, allow_a_checkpoint_reuse=False,
        parser_fingerprint=fingerprint(repo), source_files=inventory(repo,source),
        helper_files=inventory(repo,HELPERS), bibliography_policy=POLICY,
        requirements_sha256=audit.sha(repo/"requirements-m2.txt"), minimum_python=[3,11])
    publish(Path(manifest_path),runner.encoded(manifest))
    return manifest


def verify(manifest_path):
    if os.environ.get("COLAB_GPU")=="1" or os.environ.get("COLAB_TPU_ADDR"):
        raise ValueError("B2 qualification requires CPU-only runtime")
    import sys
    m=audit.read(manifest_path)
    if (m.get("format_version")!=1 or m.get("candidate")!="parser-b2"
            or m.get("status")!="experimental_local_candidate"
            or m.get("production_release_commit") is not None
            or m.get("allow_a_checkpoint_reuse") is not False
            or m.get("bibliography_policy")!=POLICY or m.get("minimum_python")!=[3,11]):
        raise ValueError("Unsupported B2 manifest; A/legacy migration is forbidden")
    if sys.version_info < (3,11):
        raise ValueError("B2 requires Python >= 3.11; validate actual runtime before release")
    source=sorted(p.relative_to(REPO).as_posix() for p in (REPO/"src/m2").glob("*.py"))
    if (Path(runner.__file__).resolve()!=REPO/"src/m2/runner.py" or git_head(REPO)!=m["base_commit"]
            or inventory(REPO,source)!=m["source_files"] or fingerprint(REPO)!=m["parser_fingerprint"]
            or inventory(REPO,HELPERS)!=m["helper_files"]
            or audit.sha(REPO/"requirements-m2.txt")!=m["requirements_sha256"]):
        raise ValueError("B2 source/helper/base bytes differ; explicit requalification required")
    return m


def manual_bibliography_evidence(payload, record, source_versions=None, artifact_root=None):
    """Flag proved reference-list shapes still present in the content tree.

    ``artifact_root`` must be the verified external BBL root the native run used:
    ADR-002 root selection reads the recorded .bbl jobname, so re-gathering
    without it cannot reproduce a multi-root version's compilation path.

    This is a quarantine gate, not a bibliography reader or a completeness proof.
    Do not infer citation keys or fields from the prose fragments.
    """
    nodes={n["element_id"]:n for n in payload["elements"]}
    edges=[e for e in payload["hierarchy"] if e["version"]==record["version"]]
    parents={e["element_id"]:e["parent_id"] for e in edges}
    evidence=[]
    def below(child, parent):
        seen=set()
        while child in parents and child not in seen:
            seen.add(child);child=parents[child]
            if child==parent:return True
        return False
    for index,edge in enumerate(edges):
        node=nodes[edge["element_id"]]
        if (node["kind"] not in {"heading","sentence"}
                or (node.get("content") or "").strip().casefold() not in {"references","bibliography"}):
            continue
        if node["kind"]=="heading":
            body=[nodes[e["element_id"]] for e in edges if below(e["element_id"],node["element_id"])]
        elif index+1<len(edges) and nodes[edges[index+1]["element_id"]]["kind"] in {"description","itemize","enumerate"}:
            target=edges[index+1]["element_id"]
            body=[nodes[e["element_id"]] for e in edges if below(e["element_id"],target)]
        else:
            continue
        visible=[n for n in body if (n.get("content") or "").strip() and n["kind"] not in {"component","heading"}]
        if visible:
            evidence.append(dict(version=record["version"],root_tex=record.get("root"),
                heading_element_id=node["element_id"],body_element_ids=[n["element_id"] for n in body],
                visible_samples=[n["content"][:300] for n in visible[:3]],
                bibliography_files=record.get("bibliography_files",[])))
    # A reference heading can already have been removed by the parser. Inspect
    # the same version's active compilation path when it yielded no entries.
    # This never reconstructs metadata and never borrows another version's data.
    if not evidence and not record.get("bibliography_evidence") and source_versions is not None:
        from src.m2.latex import Gatherer, command, group, skip_space, normalize, mask_literals, mask_root_inline_verbatim
        source=source_versions[(record["arxiv_id"],record["version"])]
        gatherer=Gatherer(source,arxiv_id=record["arxiv_id"],version=record["version"],artifact_root=artifact_root)
        root,body=gatherer.gather()
        if root!=record["root"]:raise ValueError("Quality source root differs from native record")
        probe=mask_root_inline_verbatim(mask_literals(body));pos=0
        while pos<len(probe):
            if probe[pos]!="\\":pos+=1;continue
            name,pos=command(probe,pos)
            if name not in {"part","chapter","section","subsection","subsubsection","paragraph","subparagraph"}:continue
            pos=skip_space(probe,pos);pos+=int(probe[pos:pos+1]=="*");pos=skip_space(probe,pos)
            if probe[pos:pos+1]=="[":_,pos=group(probe,pos,"[","]")
            title,pos=group(probe,pos)
            if not re.fullmatch(r"references|bibliography|references and notes",normalize(title),re.I):continue
            tail=probe[pos:].strip()
            if tail:
                evidence.append(dict(version=record["version"],root_tex=root,
                    source_pattern="literal_reference_heading_without_extracted_entries",
                    included_files=gatherer.visited,body_sha256=runner.digest(body.encode("utf8")),
                    visible_samples=[tail[:300]],bibliography_files=record.get("bibliography_files",[])))
                break
    return evidence


def bibliography_policy(payloads, *, source_versions=None, artifact_root=None):
    """Report bibliography evidence; quarantine only what a fixed rule cannot settle.

    ADR-006: competing field values of one canonical entry are settled by the
    union rule the native merge already applies (the value of the earliest
    version, in version order, is kept; parsing.md asks for one unified entry).
    They are listed in ``resolved_field_conflicts`` with every observed value and
    do not quarantine the publication. Reference lists left in the body and
    conflicting bibliography scopes still need review and stay ``UNRESOLVED``.
    Official schemas remain unchanged: quality/provenance is a working sidecar.
    """
    issues=[];resolved=[];unresolved=set();success=0;success_by_publication=Counter()
    for payload in payloads:
        exported_rows={(r["arxiv_id"],r["citation_key"]):r for r in payload["bibtex"]}
        groups=defaultdict(list)
        aids={r["arxiv_id"] for table in runner.TABLE_COLUMNS for r in payload[table]}
        aids.update(r["arxiv_id"] for r in payload["versions"] if "arxiv_id" in r)
        if len(aids)!=1:
            raise ValueError("Bibliography policy requires exactly one publication payload")
        aid=next(iter(aids))
        records=sorted((dict(r,arxiv_id=r.get("arxiv_id",aid)) for r in payload["versions"]),
                       key=lambda r:(r["arxiv_id"],r["version"]))
        for rec in records:
            no_tex_bibliography=rec["status"]=="empty_no_tex" and bool(rec.get("bibliography_evidence"))
            if rec["status"] not in {"success", "bibliography_only", "bbl_fallback"} and not no_tex_bibliography:continue
            if rec["status"] == "success":
                success+=1
                success_by_publication[rec["arxiv_id"]]+=1
            if rec.get("supplement_bibliography_unresolved"):
                unresolved.add(aid)
                issues.append(dict(arxiv_id=aid,canonical_key="",field="bibliography_scope",status="UNRESOLVED",
                    reason_code="SUPPLEMENT_BIBLIOGRAPHY_IDENTITY_CONFLICT",
                    reason="Independent bibliography scopes cannot select a metadata winner",
                    evidence=rec["supplement_bibliography_unresolved"]))
            manual=manual_bibliography_evidence(payload,rec,source_versions,artifact_root) if rec["status"] == "success" else None
            if manual:
                unresolved.add(aid)
                issues.append(dict(arxiv_id=aid,canonical_key="",field="manual_bibliography",status="UNRESOLVED",
                    reason_code="MANUAL_BIBLIOGRAPHY_IN_CONTENT",
                    reason="Reference-list content remains in elements; extraction/completeness requires review",
                    evidence=manual))
            for entry in rec.get("bibliography_scope_evidence", rec.get("bibliography_evidence",[])):
                canonical=rec.get("citation_aliases",{}).get(entry.get("projected_key",entry["key"]))
                if not canonical:raise ValueError("Missing own-version canonical bibliography mapping")
                groups[(rec["arxiv_id"],canonical)].append((rec,entry))
        for (aid,key),entries in sorted(groups.items()):
            # booktitle is working evidence even though it is not an official column.
            for field in ("entry_type","title","authors","year","doi","journal","url","booktitle"):
                evidence=[]
                for rec,entry in entries:
                    exported=entry.get(field) if field!="booktitle" else entry.get("fields",{}).get(field)
                    # Statistical field suppression is abstention, not conflict adjudication.
                    # Preserve pre-enrichment source values and rejected-value provenance.
                    value=entry.get("_identity_fields",{}).get(field,exported)
                    if value is None:
                        value=entry.get("field_evidence",{}).get(field,{}).get("rejected_value",exported)
                    if value is None or value=="":continue
                    evidence.append(dict(version=rec["version"],original_key=entry["key"],value=value,
                        provider=entry.get("provider"),
                        source=dict(recorded_entry_file=entry.get("source_file"),
                                    bibliography_files=rec.get("bibliography_files",[]),root_tex=rec.get("root")),
                        raw_sha256=runner.digest(entry["raw"].encode("utf8")),fields=entry.get("fields",{}),
                        exported_value=exported, evidence_basis="source_identity_before_field_gate" if value!=exported else "exported_source_value"))
                values={runner.encoded(e["value"]) for e in evidence}
                if len(values)>1:
                    row=exported_rows.get((aid,key),{})
                    resolved.append(dict(arxiv_id=aid,canonical_key=key,field=field,status="RESOLVED_BY_RULE",
                                         rule="adr-006-earliest-version-value",kept=row.get(field),
                                         reason="Competing source values; earliest version value kept",evidence=evidence))
        for rec in records:
            for conflict in rec.get("bibliography_source_conflicts", []):
                resolved.append(dict(arxiv_id=aid,canonical_key=rec.get("citation_aliases",{}).get(conflict["citation_key"],conflict["citation_key"]),
                    field=conflict["field"],status="RESOLVED_BY_RULE",rule="adr-006-earliest-version-value",
                    reason="Source-scoped BBL union conflict; first value kept",native_conflict=conflict))
        # Never silently drop a conflict already reported by the native union.
        for c in payload.get("bibliography_conflicts",[]):
            aid=records[0]["arxiv_id"]
            if not any(i["arxiv_id"]==aid and i["canonical_key"]==c["citation_key"] and i["field"]==c["field"] for i in resolved):
                resolved.append(dict(arxiv_id=aid,canonical_key=c["citation_key"],field=c["field"],status="RESOLVED_BY_RULE",
                                     rule="adr-006-earliest-version-value",kept=c.get("kept"),
                                     reason="Native union conflict; earliest version value kept",native_conflict=c))
    issues.sort(key=lambda i:(i["arxiv_id"],i["canonical_key"],i["field"]))
    resolved.sort(key=lambda i:(i["arxiv_id"],i["canonical_key"],i["field"]))
    return dict(policy=POLICY,status="UNRESOLVED" if issues else "CLEAR",issues=issues,
        resolved_field_conflicts=resolved,
        unresolved_publications=sorted(unresolved),native_success_versions=success,
        uncertified_success_versions=sum(success_by_publication[aid] for aid in unresolved),
        note="Working Parquet is not certified release data when quality is UNRESOLVED")


def publish(path,data):
    """Immutable evidence, under the campaign single-writer lock."""
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        if path.read_bytes()!=data:raise ValueError(f"Existing B2 evidence differs: {path}")
        return
    tmp=path.with_name("."+path.name+"."+uuid.uuid4().hex+".tmp")
    with tmp.open("xb") as stream:
        stream.write(data);stream.flush();os.fsync(stream.fileno())
    os.replace(tmp,path)
    if path.read_bytes()!=data:raise ValueError(f"B2 write verification failed: {path}")


@contextmanager
def writer(root):
    lock=root/".b2-writer.lock"
    try:
        with lock.open("x",encoding="utf8") as stream:stream.write(str(os.getpid()))
    except FileExistsError as exc:
        raise ValueError(f"B2 writer lock exists; preserve and review: {lock}") from exc
    try:yield
    finally:lock.unlink()


def audit_native(attempt,rows,manifest_path):
    m=verify(manifest_path)
    attempt=json.loads(runner.encoded(attempt))
    definition=audit.read(Path(attempt["run_root"])/"definition.json")
    if (definition["parser_fingerprint"]!=m["parser_fingerprint"]
            or attempt["provenance"]["parser_fingerprint"]!=m["parser_fingerprint"]):
        raise ValueError("Foreign parser; B2 cannot reuse A checkpoints")
    if definition["selection"]!=[[a,owner,v] for a,owner,v,_,_ in rows]:
        raise ValueError("B2 selection differs")
    result=audit.audit_attempt(attempt,rows,runner,expected_parser_commit=m["base_commit"])
    if verify(manifest_path)!=m:raise ValueError("B2 changed during audit")
    return result


def protected_path(path,root):
    path=Path(path)
    if any(p.is_symlink() for p in [path,*path.parents]) or not path.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"B2 evidence path leaves campaign or uses symlink: {path}")
    return path.resolve()
