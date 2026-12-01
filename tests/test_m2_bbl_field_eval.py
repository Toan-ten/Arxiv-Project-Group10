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
