"""Opt-in partial contract; never changes the native success or bibliography gate."""
import copy
import gzip
import json
import subprocess
import sys
from pathlib import Path
import pytest
from scripts.m2_best_effort import recover_body, sha
from scripts.m2_coverage_first import adapt_version, adapt_publication, map_citations, balanced_groups, verify_export, KINDS
from src.m2 import runner

PROSE=('We measured scientific observations across independent experimental conditions. '
       'Our proposed method preserves mathematical content and reports uncertain regions explicitly. ') * 10


def recovery(text=None, version=1):
    return recover_body(text or (r'\section{Methods}'+PROSE+r'\section{Results}'+PROSE),aid='2501.12345',version=version)


def record(version=1):
    return dict(arxiv_id='2501.12345',mssv='24120010',version=version,status='bibliography_only',
                bibliography_evidence=[{'key':'old'}],citation_aliases={'old':'canonical'})


def test_partial_uses_only_native_kinds_and_official_schema():
    value=adapt_version(recovery(),record(),{'canonical'})
    assert value['status']=='partial_success'
    assert {n['kind'] for n in value['elements']} <= KINDS
    assert all(set(e)==set(runner.TABLE_COLUMNS['elements']) for e in value['elements'])
    assert all(set(e)==set(runner.TABLE_COLUMNS['hierarchy']) for e in value['hierarchy'])
    runner.validate_tables(dict(elements=value['elements'],hierarchy=value['hierarchy'],bibtex=[]))


def test_unknown_science_is_retained_in_raw_sidecar_not_new_element_kind():
    raw=r'\section{Methods}'+PROSE+r'\unknown{Important $x=y$ \cite{missing}}'+PROSE
    r=recovery(raw);value=adapt_version(r,record(),{'canonical'})
    assert value['status']=='partial_success'
    assert 'Important $x=y$' in r['source_body']
    assert any(e['reason']=='opaque_sidecar' for e in value['excluded'])
    assert not any('Important' in n['content'] for n in value['elements'])


def test_known_wrapper_and_inline_math_are_reassembled_in_sentence():
    raw=r'\section{Methods}We test \textbf{important} effects with $a+b=c$ and \cite{old}.'+PROSE
    value=adapt_version(recovery(raw),record(),{'canonical'})
    contents=[n['content'] for n in value['elements'] if n['kind']=='sentence']
    assert any('important' in c and '$a+b=c$' in c and r'\cite{canonical}' in c for c in contents)
    assert not any(n['kind']=='block_formula' and n['content']=='$a+b=c$' for n in value['elements'])


def test_missing_or_other_version_citation_is_reported_not_fabricated():
    content=r'\cite{old,foreign} and \nocite{*}'
    mapped,notes=map_citations(content,record(),{'canonical','foreign'})
    assert mapped==r'\cite{canonical,foreign} and \nocite{*}'
    assert [n['status'] for n in notes]==['VERIFIED_OWN_VERSION','UNVERIFIED_OWN_VERSION','WILDCARD_RETAINED_NOT_EXPANDED']
    assert notes[1]['canonical_key'] is None


def test_literal_citations_are_not_rewritten():
    raw=r'\verb|\cite{old}|'
    assert map_citations(raw,record(),{'canonical'})==(raw,[])


@pytest.mark.parametrize('raw',[r'\unknown{'+PROSE+'}',r'\section{References}'+PROSE,r'\title{Paper}\author{Someone}',''])
def test_metadata_reference_or_raw_only_is_diagnostic(raw):
    value=adapt_version(recover_body(raw,aid='2501.12345'),record(),{'canonical'})
    assert value['status']=='diagnostic_only'
    assert not value['elements'] and not value['hierarchy']


def test_unbalanced_tail_does_not_enter_exported_regions():
    raw=r'\section{Methods}'+PROSE+'{Unbalanced unknown source'
    r=recovery(raw);value=adapt_version(r,record(),{'canonical'})
    assert value['status']=='partial_success'
    assert any(e['reason']=='opaque_sidecar' for e in value['excluded'])
    assert all(balanced_groups(n['content']) for n in value['elements'])
    assert raw==r['source_body']


def test_version_scoped_roots_and_deterministic_partial_dedup():
    a=adapt_version(recovery(version=1),record(1),{'canonical'})
    b=adapt_version(recovery(version=2),record(2),{'canonical'})
    assert a==adapt_version(recovery(version=1),record(1),{'canonical'})
    assert a['elements'][0]['element_id']!=b['elements'][0]['element_id']
    assert {n['element_id'] for n in a['elements'][1:]}=={n['element_id'] for n in b['elements'][1:]}


def fixture_envelope():
    root=dict(element_id='strict-root',arxiv_id='2501.12345',kind='document',content='Version 2 root')
    sentence=dict(element_id='strict-sentence',arxiv_id='2501.12345',kind='sentence',content='Verified body.')
    edge=dict(arxiv_id='2501.12345',version=2,element_id='strict-sentence',parent_id='strict-root')
    bib=dict(arxiv_id='2501.12345',citation_key='canonical',entry_type='article',title='Own evidence',authors=['Author'],year=2026,doi=None,journal=None,url=None)
    records=[record(1),dict(record(2),status='success')]
    payload=dict(elements=[root,sentence],hierarchy=[edge],bibtex=[bib],versions=records)
    strict=dict(payload=payload,parser_fingerprint=runner.parser_fingerprint(),source_fingerprint='source',quality={'status':'CLEAR'},audit=dict(verified=True,json_sha256=sha(runner.encoded(payload))))
    r=recovery();r['provenance']=dict(source_fingerprint='source',strict_payload_sha256=strict['audit']['json_sha256'],strict_parser_fingerprint=runner.parser_fingerprint())
    envelope=dict(key='key',source_fingerprint='source',records=[{'version':1},{'version':2}],recoveries={'1':r},helper_sha256=sha(Path('scripts/m2_best_effort.py').read_bytes()))
    return strict,envelope


def test_strict_rows_bibtex_and_original_records_are_unchanged():
    strict,envelope=fixture_envelope();before=copy.deepcopy(strict)
    tables,versions,details=adapt_publication(strict,envelope)
    assert strict==before
    for name in runner.TABLE_COLUMNS: assert tables[name][:len(strict['payload'][name])]==strict['payload'][name]
    assert tables['bibtex']==strict['payload']['bibtex']
    assert [r['status'] for r in versions]==['partial_success','strict_success']
    assert details['1']['status']=='partial_success'


@pytest.mark.parametrize('key',['source_fingerprint','strict_payload_sha256','strict_parser_fingerprint'])
def test_wrong_provenance_is_rejected(key):
    strict,envelope=fixture_envelope();envelope['recoveries']['1']['provenance'][key]='wrong'
    with pytest.raises(ValueError,match='provenance'):adapt_publication(strict,envelope)


def test_tampered_body_and_broken_graph_are_rejected():
    r=recovery();r['source_body']+='tamper'
    with pytest.raises(ValueError):adapt_version(r,record(),{'canonical'})
    r=recovery();r['nodes'][1]['parent']='missing'
    with pytest.raises(ValueError):adapt_version(r,record(),{'canonical'})


def test_cli_three_tables_verify_checksums_and_refuse_overwrite(tmp_path,monkeypatch):
    from scripts import m2_coverage_first as module
    strict,envelope=fixture_envelope()
    source=tmp_path/'source';source.mkdir()
    evidence=tmp_path/'evidence';evidence.mkdir()
    recoveries=tmp_path/'recoveries';recoveries.mkdir()
    for name in ('A-results','D-results'):
        (evidence/name).mkdir();(evidence/name/'key.json.gz').write_bytes(gzip.compress(runner.encoded(strict)))
    (recoveries/'key.json.gz').write_bytes(gzip.compress(runner.encoded(envelope)))
    (evidence/'plan.json').write_bytes(runner.encoded([dict(key='key',arxiv_id='2501.12345',source=str(source))]))
    output=tmp_path/'output'
    monkeypatch.setattr(runner,'source_fingerprint',lambda p:('source',0))
    def forbidden(*args,**kwargs):raise AssertionError('No reparse')
    monkeypatch.setattr(runner,'run',forbidden);monkeypatch.setattr(runner,'parse_versions',forbidden)
    argv=['m2_coverage_first','--evidence',str(evidence),'--recovery',str(recoveries),'--output',str(output)]
    monkeypatch.setattr(sys,'argv',argv);module.main()
    assert all((output/(name+'.parquet')).exists() for name in runner.TABLE_COLUMNS)
    assert verify_export(output)['statuses']=={'partial_success':1,'strict_success':1}
    with pytest.raises(FileExistsError):module.main()
    file=output/'elements.parquet';file.write_bytes(file.read_bytes()+b'bad')
    with pytest.raises(ValueError,match='checksum'):verify_export(output)


def test_incomplete_output_is_not_accepted(tmp_path):
    (tmp_path/'manifest.json').write_text(json.dumps(dict(mode='coverage_first',profile='coverage-first-partial-v1',dataset_ready=False)))
    with pytest.raises(FileNotFoundError):verify_export(tmp_path)


def test_changed_recovery_leaf_cannot_be_exported_as_source_science():
    r=recovery();next(n for n in r['nodes'] if n['kind']=='prose_fragment')['content']='Invented scientific result.'
    with pytest.raises(ValueError,match='literal'):adapt_version(r,record(),{'canonical'})


def test_wrong_version_recovery_cannot_borrow_publication_body():
    with pytest.raises(ValueError,match='ownership'):adapt_version(recovery(version=1),record(2),{'canonical'})
