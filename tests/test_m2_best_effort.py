"""Recovery is an explicitly unverified, lossless sidecar, never strict output."""
import copy
import gzip
import json
from pathlib import Path
import pytest
from scripts.m2_best_effort import Recovery, recover_body, validate_recovery, load_evidence, sha
from src.m2 import runner

PROSE = ('Scientific observations are measured independently across experimental conditions. '
         'The proposed method preserves evidence and reports uncertainty for every measurement. ') * 12


def body(extra=''):
    return r'\section{Methods}' + PROSE + extra + r'\section{Results}' + PROSE


def test_unknown_command_retains_arguments_not_verified_prose():
    token = r'\mystery[opaque option]{hidden science $a=b$ \cite{k}}'
    result = recover_body(body(token))
    assert result['status'] == 'recovered_body'
    assert result['strict_success'] is False
    assert result['production_export_allowed'] is False
    assert any(n['kind'] == 'opaque' and n['content'] == token for n in result['nodes'])
    assert not any('hidden science' in n['content'] for n in result['nodes'] if n['kind'] == 'prose_fragment')
    assert result['source_body'] == body(token)


def test_unknown_environment_is_one_region_and_later_section_survives():
    token = r'\begin{mystery}Hidden \begin{proof}nested\end{proof}\end{mystery}'
    result = recover_body(body(token))
    assert any(n['content'] == token and n['kind'] == 'opaque' for n in result['nodes'])
    assert [n['content'] for n in result['nodes'] if n['kind'] == 'heading'] == ['Methods', 'Results']


def test_math_figure_and_citation_exact_source():
    tokens = [r'$a_1 + b^2$', r'\[c=d\]', r'\begin{align}a&=b\end{align}',
              r'\begin{figure}\caption{\unknown{Caption}}\includegraphics{x}\end{figure}', r'\cite[see]{own}']
    result = recover_body(body(''.join(tokens)))
    values = {n['content'] for n in result['nodes']}
    assert set(tokens) <= values
    assert result['metrics']['counts']['math'] == 3
    assert result['metrics']['counts']['figure'] == 1
    assert result['bibliography_evidence'] == {}


def test_nested_list_topology():
    result = recover_body(body(r'\begin{itemize}\item First. \begin{enumerate}\item Nested.\end{enumerate}\item Last.\end{itemize}'))
    items = [n for n in result['nodes'] if n['kind'] == 'item']
    assert len(items) == 3
    byid = {n['id']: n for n in result['nodes']}
    assert all(byid[n['parent']]['kind'] == 'list' for n in items)


@pytest.mark.parametrize('raw', [r'\begin{mystery} never closes', '{unbalanced', '$unclosed', r'\begin{proof}x\end{theorem}'])
def test_malformed_tail_preserved_not_repaired(raw):
    result = recover_body(body() + raw)
    assert result['nodes'][-1]['kind'] == 'opaque'
    assert result['nodes'][-1]['content'] == raw
    assert any(w['code'].startswith('unbalanced_region') for w in result['warnings'])


def test_local_wrapper_and_environment_overrides_never_unwrapped():
    token = r'\textbf{not default bold}'
    env = r'\begin{proof}not a default proof\end{proof}'
    result = recover_body(body(token + env), overrides={'textbf'}, environment_overrides={'proof'})
    values = {n['content'] for n in result['nodes'] if n['kind'] == 'opaque'}
    assert token in values and env in values


def test_raw_only_is_not_recovered():
    result = recover_body(r'\unknown{' + PROSE + '}')
    assert result['status'] == 'failed'
    assert result['metrics']['prose_words'] == 0


def test_literals_fake_headings_comments_not_structure():
    result = recover_body(body(r'\begin{verbatim}\section{Fake}\end{verbatim}' + '\n% \\section{Fake2}\n'))
    assert [n['content'] for n in result['nodes'] if n['kind'] == 'heading'] == ['Methods', 'Results']


def test_deterministic_independent_version_ids():
    first = recover_body(body(), version=1)
    assert first == recover_body(body(), version=1)
    second = recover_body(body(), version=2)
    assert not {n['id'] for n in first['nodes']} & {n['id'] for n in second['nodes']}


@pytest.mark.parametrize('fault', ['gap', 'cycle', 'duplicate'])
def test_graph_and_source_ledger_guards(fault):
    raw = body()
    result = recover_body(raw)
    nodes, spans = copy.deepcopy(result['nodes']), copy.deepcopy(result['spans'])
    if fault == 'gap': spans[0]['end'] -= 1
    if fault == 'cycle': nodes[1]['parent'] = nodes[-1]['id']
    if fault == 'duplicate': nodes[-1]['id'] = nodes[0]['id']
    with pytest.raises(ValueError): validate_recovery(raw, nodes, spans)


def test_cached_strict_payload_checksum_and_identity_are_required(tmp_path):
    value = dict(parser_fingerprint='pin', payload={'versions': []}, audit=dict(verified=True, json_sha256=sha(runner.encoded({'versions': []}))))
    path = tmp_path / 'result.gz'
    path.write_bytes(gzip.compress(runner.encoded(value)))
    assert load_evidence(path, 'pin') == value
    with pytest.raises(ValueError, match='fingerprint'): load_evidence(path, 'wrong')
    value['payload']['versions'].append({'fabricated': True})
    path.write_bytes(gzip.compress(runner.encoded(value)))
    with pytest.raises(ValueError, match='checksum'): load_evidence(path, 'pin')


def test_unknown_conditional_branches_are_not_both_reported_as_prose():
    token = r'\ifmystery First branch text.\else Second branch text.\fi'
    result = recover_body(body(token))
    assert any(n['content'] == token and n['kind'] == 'opaque' for n in result['nodes'])
    assert not any('branch text' in n['content'] for n in result['nodes'] if n['kind'] == 'prose_fragment')


def test_unexecuted_primitive_definition_body_is_not_scientific_prose():
    token = r'\def\textbf#1{Injected alternate content #1}'
    result = recover_body(body(token + r'\textbf{Argument}'))
    assert any(n['content'] == token and n['kind'] == 'opaque' for n in result['nodes'])
    assert not any('Injected' in n['content'] for n in result['nodes'] if n['kind'] == 'prose_fragment')
    assert any(n['content'] == r'\textbf{Argument}' and n['kind'] == 'opaque' for n in result['nodes'])


def test_overrides_and_input_are_not_mutated():
    overrides = {'textbf'}
    evidence = {'bibliography_evidence': [{'key': 'k', 'title': 'Own version'}]}
    before = copy.deepcopy(evidence)
    recover_body(body(r'\def\other{science}'), overrides=overrides, evidence=evidence)
    assert overrides == {'textbf'} and evidence == before


def test_other_version_evidence_is_never_created_or_borrowed():
    evidence = {'bibliography_evidence': [{'key': 'own'}], 'citation_aliases': {'original': 'own'}}
    result = recover_body(body(r'\cite{missing}'), evidence=evidence, version=2)
    assert result['bibliography_evidence'] == evidence
    assert not any(e.get('key') == 'missing' for e in result['bibliography_evidence']['bibliography_evidence'])
    assert result['production_export_allowed'] is False


def test_figure_caption_never_silently_drops_unknown_content():
    raw = r'\begin{figure}[ht]\caption{Important \unknown{scientific text} $x=y$.}\end{figure}'
    result = recover_body(body(raw))
    assert any(n['kind'] == 'figure' and n['content'] == raw for n in result['nodes'])
    assert any(w['code'] == 'figure_raw_caption_unverified' for w in result['warnings'])


def test_literal_fake_environment_end_does_not_close_outer_wrapper():
    raw = r'\begin{proof}Before \verb|\end{proof}| after.\end{proof}'
    result = recover_body(body(raw))
    assert any(n['kind'] == 'literal' and n['content'] == r'\verb|\end{proof}|' for n in result['nodes'])
    assert not any(w['code'].startswith('unbalanced_region') for w in result['warnings'])


def test_empty_metadata_and_opaque_only_do_not_become_body_success():
    for raw in ['', r'\title{Title}\author{Someone}', r'\begin{unknown}' + PROSE + r'\end{unknown}']:
        result = recover_body(raw)
        assert result['status'] == 'failed'
        assert not result['strict_success']


def test_recovery_never_uses_native_export_or_relabels_existing_strict(tmp_path, monkeypatch):
    from scripts import m2_best_effort as module
    source = tmp_path / 'publication'; source.mkdir()
    evidence = tmp_path / 'evidence'; evidence.mkdir()
    output = tmp_path / 'output'; output.mkdir()
    for name in ('A-results', 'D-results'): (evidence / name).mkdir()
    payload = dict(elements=[], hierarchy=[], bibtex=[], versions=[dict(version=1, status='success')])
    cached = dict(parser_fingerprint=runner.parser_fingerprint(), source_fingerprint='source',
                  payload=payload, quality={'status':'CLEAR'}, audit={'verified':True,'json_sha256':sha(runner.encoded(payload))})
    for name in ('A-results', 'D-results'):
        (evidence / name / 'key.json.gz').write_bytes(gzip.compress(runner.encoded(cached)))
    def forbidden(*args, **kwargs): raise AssertionError('Native parsing/export must not run')
    monkeypatch.setattr(runner, 'parse_versions', forbidden)
    monkeypatch.setattr(runner, 'run', forbidden)
    monkeypatch.setattr(module, 'Gatherer', forbidden)
    monkeypatch.setattr(runner, 'source_fingerprint', lambda path: ('source', {}))
    plan = dict(source=str(source), key='key', arxiv_id='test', cohort='cohort_0001_corpus')
    rows = module.replay_publication((plan, str(evidence), str(output)))
    assert rows[0]['outcome'] == 'strict_success'
    assert not list(output.rglob('*.parquet'))
    assert cached['payload'] == payload
    with pytest.raises(FileExistsError): module.replay_publication((plan, str(evidence), str(output)))
