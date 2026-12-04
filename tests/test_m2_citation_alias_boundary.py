"""Canonical keys and source keys are different namespaces, not alias chains."""
from itertools import permutations
import pytest
from src.m2.parser import parse_versions
from src.m2.runner import validate_tables

@pytest.mark.parametrize('command', ['cite', 'citep', 'nocite'])
@pytest.mark.parametrize('context', ['prose', 'heading', 'figure', 'math'])
def test_overlapping_source_and_canonical_keys_are_mapped_exactly_once(tmp_path, command, context):
    sources=[]
    for version, bib, key in [
        (1, '@article{alpha,title={First work},author={Name},year={2025}}', 'alpha'),
        (2, '@article{Beta,title={First work},author={Name},year={2025}}\n'
            '@article{alpha,title={Second work},author={Other},year={2020}}', 'Beta,alpha')]:
        cite='\\'+command+'{'+key+'}'
        body={'prose':'First evidence '+cite+'.', 'heading':r'\section{Evidence '+cite+'}',
              'figure':r'\begin{figure}\caption{Evidence '+cite+r'}\end{figure}',
              'math':r'\[ x=1\quad '+cite+r' \]'}[context]
        root=tmp_path/f'v{version}';root.mkdir()
        (root/'main.tex').write_text(r'\documentclass{article}\begin{document}'+body+r'\bibliography{refs}\end{document}',encoding='utf8')
        (root/'refs.bib').write_text(bib,encoding='utf8');sources.append((version,root))
    first=parse_versions('2501.06848',sources)
    validate_tables(first)
    assert all(v['status']=='success' for v in first['versions'])
    mapping=first['versions'][1]['citation_aliases']
    assert mapping['Beta']=='alpha' and mapping['alpha'].startswith('alpha__')
    ids={e['element_id'] for e in first['hierarchy'] if e['version']==2}
    content=' '.join(e['content'] for e in first['elements'] if e['element_id'] in ids)
    assert '\\'+command+'{alpha,'+mapping['alpha']+'}' in content
    assert len(first['bibtex'])==2
    assert {r['citation_key']:r['title'] for r in first['bibtex']}=={'alpha':'First work',mapping['alpha']:'Second work'}
    assert first==parse_versions('2501.06848',list(reversed(sources)))


def test_nocite_wildcard_remains_wildcard_with_overlapping_aliases(tmp_path):
    from src.m2.latex import Gatherer
    from src.m2.parser import Tree
    root=tmp_path/'main.tex';root.write_text(r'\documentclass{article}\begin{document}Text.\end{document}')
    g=Gatherer(tmp_path);g.gather();tree=Tree('2501.00001',1,g,{'Beta':'alpha','alpha':'alpha__second','*':'wrong'})
    tree.parse(r'\nocite{*,Beta,alpha} Normal \citep[see][p. 2]{Beta,alpha}.')
    text=' '.join(n['content'] for n in tree.nodes)
    assert r'\nocite{*,alpha,alpha__second}' in text
    assert r'\citep[see][p. 2]{alpha,alpha__second}' in text


def test_real_radford_key_overlap_merges_same_work_under_adr004(tmp_path):
    sources=[]
    bib1='@misc{radford2019language,title={Language models are unsupervised multitask learners},author={Alec Radford},year={2019},url={https://api.semanticscholar.org/CorpusID:160025533}}'
    bib3=bib1.replace('@misc{radford2019language,','@inproceedings{Radford2019LanguageMA,')+'\n'+('@article{radford2019language,title={Language Models are Unsupervised Multitask Learners},author={Radford, Alec},year={2019}}')
    for version,bib,key in [(1,bib1,'radford2019language'),(3,bib3,'Radford2019LanguageMA,radford2019language')]:
        root=tmp_path/f'v{version}';root.mkdir()
        (root/'main.tex').write_text(r'\documentclass{article}\begin{document}Text diffusion models \citep{'+key+r'}.\bibliography{refs}\end{document}')
        (root/'refs.bib').write_text(bib);sources.append((version,root))
    p=parse_versions('2501.06848',sources);record=p['versions'][1]
    assert record['status']=='success'
    # ADR-004: 'Alec Radford' and 'Radford, Alec' with the same title and year are
    # one work, so v3's second key joins the first instead of a __hash key.
    aliases=record['citation_aliases']
    assert aliases=={'Radford2019LanguageMA':'radford2019language','radford2019language':'radford2019language'}
    assert p['bibliography_merges']==[dict(citation_key='radford2019language',merged_key='radford2019language',version=3,rule='adr-004-v1')]
    assert [r['citation_key'] for r in p['bibtex']]==['radford2019language']
    assert p['bibtex'][0]['authors']==['Alec Radford']
    assert not any('__' in n['content'] for n in p['elements'])
    assert record['bibliography_evidence'][0]['key']=='Radford2019LanguageMA'
