"""Đánh giá trường trên tập khóa cố định, không thực thi TeX."""
import io
import json
import tarfile

import pytest

from scripts.eval_m2_bbl_fields import decode, evaluate, freeze, normalized, sha, style


def archive(path, files):
    with tarfile.open(path, 'w:gz') as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))


def test_gold_pairing_split_metrics_and_immutability(tmp_path):
    source = tmp_path / 'cohort_0001_corpus.tar.gz'
    files = {}
    for aid in range(1, 11):
        root = f'2501-{aid:05}/v1/'
        files[root + 'refs.bib'] = b'@article{k,title={A title},author={Doe, Jane},year={2024}}'
        files[root + 'refs.bbl'] = (br'\begin{thebibliography}{1}\bibitem{k}J. Doe.'
                                     br'\newblock A title.\newblock Venue (2024).\end{thebibliography}')
    archive(source, files)
    gold = tmp_path / 'gold'
    freeze([source], gold)
    manifest = json.loads((gold / 'manifest.json').read_text())
    assert manifest['papers'] == 10 and manifest['entries'] == 10
    rows = [json.loads(line) for line in (gold / 'entries.jsonl').read_text().splitlines()]
    assert sum(row['split'] == 'dev' for row in rows) == 7
    assert all(row['entries'][0]['bib_sha256'] == sha(files['2501-00001/v1/refs.bib']) for row in rows)
    with pytest.raises(ValueError, match='already frozen'):
        freeze([source], gold)
    result = tmp_path / 'result.json'
    evaluate(gold, result)
    metrics = json.loads(result.read_text())['groups']['holdout']
    assert metrics['title']['precision'] == metrics['title']['recall'] == 1
    assert metrics['entry_type']['predicted'] == 0
    with (gold / 'entries.jsonl').open('a') as stream:
        stream.write('\n')
    with pytest.raises(ValueError, match='checksum'):
        evaluate(gold, result)


def test_pair_corpus_and_artifact_without_extraction(tmp_path):
    corpus = tmp_path / 'cohort_0001_corpus.tar.gz'
    artifact = tmp_path / 'cohort_0001_bbl_artifacts.tar.gz'
    archive(corpus, {'2501-00001/v1/a.bib': b'@book{k,title={Book}}'})
    archive(artifact, {'2501-00001/v1/source_bbl/a.bbl':
                       br'\begin{thebibliography}{1}\bibitem{k}A.\newblock Book.\end{thebibliography}'})
    gold = tmp_path / 'gold'
    freeze([corpus, artifact], gold)
    assert json.loads((gold / 'manifest.json').read_text())['entries'] == 1


def test_normalization_and_styles():
    assert normalized('title', r'{A \emph{Title}.}') == 'a title'
    assert normalized('authors', ['Doe, Jane']) == normalized('authors', ['J. Doe'])
    assert normalized('authors', ['Doe, Jane']) != normalized('authors', ['J. Roe'])
    assert normalized('entry_type', 'misc') is None
    assert style(r'A. \enquote{Title}') == 'enquote'
    assert style(r'\bibinfo{journal}{Venue}') == 'bibinfo/revtex'
    assert decode('André'.encode('cp1252')) == 'André'
    with pytest.raises(ValueError):
        decode(b'bad\x00')


def test_r4_recheck_verifies_bytes_and_keeps_selection_out_of_scope(tmp_path):
    import base64
    import csv
    from scripts.eval_m2_bbl_fields import recheck_failures
    raw = br'\begin{thebibliography}{1}\bibitem{k}A.\end{thebibliography}'
    sources = tmp_path / 'sources.json'
    sources.write_text(json.dumps([dict(mssv='x', arxiv_id='2501.00001', version='1', files=[
        dict(path='a.bbl', sha256=sha(raw), base64=base64.b64encode(raw).decode())])]))
    cases = tmp_path / 'cases.csv'
    original = dict(mssv='x', arxiv_id='2501.00001', version='1', bbl_path='a.bbl',
                    bbl_sha256=sha(raw), reason='Ambiguous .bbl files: a.bbl, b.bbl')
    with cases.open('w') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(original))
        writer.writeheader()
        writer.writerow(original)
    rows = recheck_failures(cases, sources, tmp_path / 'result.csv')
    assert rows[0]['after_status'] == 'out_of_scope' and rows[0]['entries'] == 1
    assert rows[0]['sha256_verified']
    sources.write_text(sources.read_text().replace(sha(raw), '0' * 64))
    with pytest.raises(ValueError, match='checksum'):
        recheck_failures(cases, sources, tmp_path / 'result.csv')


def test_r5_initials_order_truncation_and_math():
    from scripts.eval_m2_bbl_fields import compare
    assert compare('authors', ['Doe, Jane Ann', 'Roe, Bob'], ['J. Doe', 'B. Roe']) == (True, False)
    assert compare('authors', ['Doe, Jane', 'Roe, Bob'], ['B. Roe', 'J. Doe']) == (False, False)
    assert compare('authors', ['Doe, Jane', 'Roe, Bob'], ['J. Doe', 'others']) == (True, True)
    assert compare('authors', ['Doe, Jane', 'Roe, Bob'], ['J. Doe'], truncated=True) == (True, True)
    assert compare('authors', ['Doe, Jane', 'Roe, Bob'], ['J. Doe']) == (False, False)
    assert compare('authors', ['Doe, Jane'], ['B. Doe']) == (False, False)
    assert normalized('title', r'{Caf{\'e} \emph{study} of $\alpha_{i}$}.') == 'café study of $\\alpha_{i}$'
    assert normalized('title', r'$\alpha_{i}$') != normalized('title', r'$\beta_{i}$')
    assert normalized('title', r'$x^{ab}$') != normalized('title', r'$x^{a}b$')


def test_r5_stale_requires_two_independent_source_conflicts():
    from scripts.eval_m2_bbl_fields import stale_evidence
    target = dict(raw=r'\enquote{Old title}, (2020).', gold=dict(title='New title', year=2024))
    assert stale_evidence(target) == ['title', 'year']
    target['raw'] = r'\enquote{New title}, (2020).'
    assert stale_evidence(target) == []
    target['raw'] = 'A wrong unlabelled title, (2020).'
    assert stale_evidence(target) == []


def test_r5_source_gold_preserves_accents_math_and_corporate_names():
    from scripts.eval_m2_bbl_fields import source_gold
    from src.m2.bibliography import parse_bibtex
    entry = parse_bibtex(r'@article{k,title={Caf{\'e} $\alpha_{i}$},author={Doe, Jane and {Research and Development Group}}}')[0]
    gold = source_gold(entry)
    assert gold['title'] == r"Caf{\'e} $\alpha_{i}$"
    assert gold['authors'] == ['Doe, Jane', '{Research and Development Group}']


def test_r5_compound_family_and_embedded_et_al():
    from scripts.eval_m2_bbl_fields import compare
    assert compare('authors', ['Freiherr von Forstner, Johan L.'], ['J. L. Freiherr von Forstner']) == (True, False)
    assert compare('authors', ['Ahdida, C.', 'others'], ['C. Ahdida et al.']) == (True, True)
    assert compare('authors', ['Doe, Jane'], ['J. Doe', 'B. Roe'], truncated=True) == (False, False)


def test_r5_stale_exclusion_is_independent_of_reader_and_reports_unfiltered(tmp_path):
    import base64
    from scripts.eval_m2_bbl_fields import FIELDS
    gold = tmp_path / 'gold'
    gold.mkdir()
    bbl = br'\begin{thebibliography}{1}\bibitem{k}A. Doe, \enquote{Old title} (2020).\end{thebibliography}'
    row = dict(arxiv_id='2501.00001', version=1, split='holdout', bbl_path='a.bbl',
        bbl_sha256=sha(bbl), bbl_base64=base64.b64encode(bbl).decode(), entries=[dict(key='k',
        style='enquote', raw=r'A. Doe, \enquote{Old title} (2020).',
        gold=dict.fromkeys(FIELDS) | dict(title='New title', year=2024))])
    (gold / 'entries.jsonl').write_text(json.dumps(row) + '\n')
    (gold / 'manifest.json').write_text(json.dumps(dict(files={'entries.jsonl': sha((gold / 'entries.jsonl').read_bytes())})))
    result = evaluate(gold, tmp_path / 'eval.json', reader=lambda *a, **kw: [dict(key='k', title='Wrong extraction')], mismatch_csv=tmp_path / 'mismatch.csv')
    assert result['stale_bbl'] == {'holdout': 1}
    assert result['groups']['holdout']['title']['total'] == 0
    assert result['unfiltered']['holdout']['title']['total'] == 1
    assert all(row['classification'] == 'stale_bbl' for row in result['mismatches'])
    assert len((tmp_path / 'mismatch.csv').read_text().splitlines()) == 7


def test_r5_tex_quotes_are_presentation():
    assert normalized('title', "``A study of widgets,''.") == 'a study of widgets'


def test_r5_retains_prior_gold_identities_when_extending(tmp_path):
    first = tmp_path / 'cohort_0001_corpus.tar.gz'
    second = tmp_path / 'cohort_0002_corpus.tar.gz'
    for path, paper in ((first, '2501-00001'), (second, '2501-00002')):
        archive(path, {paper + '/v1/a.bib': b'@book{k,title={A book}}',
                       paper + '/v1/a.bbl': br'\begin{thebibliography}{1}\bibitem{k}A.\newblock A book.\end{thebibliography}'})
    old, new = tmp_path / 'old', tmp_path / 'new'
    freeze([first], old)
    old_manifest = (old / 'manifest.json').read_bytes()
    freeze([second], new, retain=old)
    rows = [json.loads(line) for line in (new / 'entries.jsonl').read_text().splitlines()]
    assert {row['arxiv_id'] for row in rows} == {'2501.00001', '2501.00002'}
    assert (old / 'manifest.json').read_bytes() == old_manifest


def test_r5_parallel_freeze_has_same_identities_and_split(tmp_path):
    sources = []
    for number in range(3):
        source = tmp_path / f'cohort_{number:04}_corpus.tar.gz'
        archive(source, {f'2501-{number:05}/v1/a.bib': b'@book{k,title={A book}}',
                         f'2501-{number:05}/v1/a.bbl': br'\begin{thebibliography}{1}\bibitem{k}A.\newblock A book.\end{thebibliography}'})
        sources.append(source)
    freeze(sources, tmp_path / 'sequential')
    freeze(sources, tmp_path / 'parallel', workers=3, scratch_dir=tmp_path)
    assert (tmp_path / 'parallel/identities.jsonl').read_bytes() == (tmp_path / 'sequential/identities.jsonl').read_bytes()
    assert not list(tmp_path.glob('gold-r5-*'))


def test_r5_math_case_is_semantic():
    assert normalized('title', 'Study $X_i$') != normalized('title', 'study $x_i$')
    assert normalized('title', r'Study $\Delta_i$') == r'study $\Delta_i$'


def test_r5_math_font_commands_and_groups_stay_literal():
    assert normalized('title', r'Study ${\bf R}\sp 4$') == r'study ${\bf R}\sp 4$'
    assert normalized('title', r'Study $\mathrm{R}$') == r'study $\mathrm{R}$'


def test_r5_doi_resolver_is_presentation_not_identity():
    assert normalized('doi', 'https://doi.org/10.1234/example') == '10.1234/example'
    assert normalized('doi', 'http://dx.doi.org/10.1234/example') == '10.1234/example'
    assert normalized('doi', '/10.1234/example') == '10.1234/example'
    assert normalized('doi', '10.1234/other') != normalized('doi', '10.1234/example')
