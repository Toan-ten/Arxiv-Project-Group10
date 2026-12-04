from __future__ import annotations

"""Bảo toàn mục Harvard không cite và alias theo version đến lúc export."""
import json
from pathlib import Path

import pytest

from scripts.audit_m2_bibliography import outcomes_with_aliases
from src.m2.runner import encoded, digest
from src.m2.bbl_thebibliography import parse_bbl
from src.m2.bbl_fields import title_plain
from src.m2.parser import parse_versions


def test_harvard_keeps_uncited_items_and_version_aliases(tmp_path):
    versions = []
    for number, key in ((1, 'old'), (2, 'renamed')):
        root = tmp_path / f'v{number}'
        root.mkdir()
        (root / 'main.tex').write_text(
            r'\documentclass{article}\begin{document}Text.'
            r'\input{main.bbl}\end{document}')
        (root / 'main.bbl').write_text(
            r'\begin{thebibliography}{1}\harvarditem{Alice}{2020}{' + key + '}'
            r"Alice. ``Known title,'' \emph{Venue}, 2020.\end{thebibliography}")
        versions.append((number, root))
    result = parse_versions('2501.00001', versions)
    assert [v['status'] for v in result['versions']] == ['success', 'success']
    assert [r['citation_key'] for r in result['bibtex']] == ['old']
    assert result['versions'][1]['citation_aliases'] == {'renamed': 'old'}
    assert all(v['bibliography_evidence'] for v in result['versions'])


def test_checkpoint_keeps_verified_version_aliases(tmp_path):
    aliases = {'renamed': 'canonical'}
    record = dict(arxiv_id='2501.00001', version=2, status='success',
                  citation_aliases=aliases, bibliography_evidence=[{'key': 'renamed'}])
    row = dict(arxiv_id=record['arxiv_id'], citation_key='canonical', title='Known title')
    payload = dict(versions=[record], bibtex=[row])
    checkpoint = tmp_path / 'result.json'
    envelope = dict(payload=payload, sha256=digest(encoded(payload)))
    checkpoint.write_bytes(encoded(envelope))
    outcomes = [dict(arxiv_id=record['arxiv_id'], version=2, status='success')]
    result = outcomes_with_aliases(outcomes, [row], [checkpoint])
    assert result[0]['citation_aliases'] == aliases
    assert 'citation_aliases' not in outcomes[0]
    with pytest.raises(ValueError, match='source/table evidence'):
        outcomes_with_aliases(outcomes, [dict(row, title='Different title')], [checkpoint])
    with pytest.raises(ValueError, match='Conflicting checkpoint alias'):
        outcomes_with_aliases([dict(outcomes[0], citation_aliases={'renamed': 'other'})], [row], [checkpoint])
    with pytest.raises(ValueError, match='status mismatch'):
        outcomes_with_aliases([dict(outcomes[0], status='parse_error')], [row], [checkpoint])
    envelope['sha256'] = 'invalid'
    checkpoint.write_bytes(encoded(envelope))
    with pytest.raises(ValueError, match='checksum mismatch'):
        outcomes_with_aliases(outcomes, [row], [checkpoint])


def test_labelled_mode_conditionals_preserve_raw_and_evidence():
    text = r'\begin{thebibliography}{1}\bibitem{k}\bibinfo{title}{A{\ifmmode---\else\textemdash\fi}B and $\stackrel{\ifmmode\hat{}\else\^{}\fi}{W}$}\end{thebibliography}'
    entry = parse_bbl(text, enriched=True)[0]
    assert entry['title'] == r'A—B and $\stackrel{\hat{}}{W}$'
    assert r'\ifmmode' not in entry['title']
    assert r'\ifmmode' in entry['raw'] and r'\ifmmode' in entry['fields']['title']
    assert entry['field_evidence']['title']['method'] == 'labelled_macro'
    assert entry['field_evidence']['title']['complete']
    assert title_plain(r'$\ifmmode x\else y\fi$') == '$x$'
    assert title_plain(r'\ifmmode x\else y\fi') == 'y'
