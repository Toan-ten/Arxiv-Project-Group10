"""Source-backed release identity; deterministic publication bibliography union."""
from copy import deepcopy
from itertools import permutations
import pytest
from src.m2.bibliography import parse_bibtex,unify
from src.m2.parser import parse_versions
from src.m2.runner import validate_tables

OLD='@Manual{flexsurvcure,title={flexsurvcure: Flexible Parametric Cure Models},author={Jordan Amdahl},year={2022},note={R package version 1.3.1}}'
NEW='@Manual{flexsurvcureR,title={flexsurvcure: Flexible Parametric Cure Models},author={Jordan Amdahl},year={2025},note={R package version 1.3.3},url={https://github.com/jrdnmdhl/flexsurvcure}}'

@pytest.mark.parametrize('new',[NEW,NEW.replace('2025','2022')])
def test_explicit_different_software_releases_keep_both_original_entries(new):
 entries={1:parse_bibtex(OLD),6:parse_bibtex(new)};before=deepcopy(entries)
 rows,aliases,conflicts=unify('2508.08975',entries)
 assert len(rows)==2
 bykey={r['citation_key']:r for r in rows}
 assert bykey['flexsurvcure']['year']==2022
 assert bykey['flexsurvcureR']['year']==(2022 if 'year={2022}' in new else 2025)
 assert aliases=={1:{'flexsurvcure':'flexsurvcure'},6:{'flexsurvcureR':'flexsurvcureR'}}
 assert conflicts==[] and entries==before

def test_same_software_release_with_renamed_key_still_unionizes_fields():
 extra=OLD.replace('flexsurvcure,','renamed,').replace('year={2022},','').replace('}}', '},url={https://example.org/package}}')
 rows,aliases,conflicts=unify('2508.08975',{1:parse_bibtex(OLD),2:parse_bibtex(extra)})
 assert len(rows)==1 and rows[0]['year']==2022 and rows[0]['url']=='https://example.org/package'
 assert aliases[2]['renamed']=='flexsurvcure' and conflicts==[]

@pytest.mark.parametrize('note',['Some unrelated note','Software release unspecified'])
def test_unrecognized_note_does_not_invent_release_identity(note):
 new=NEW.replace('R package version 1.3.3',note)
 rows,aliases,conflicts=unify('2508.08975',{1:parse_bibtex(OLD),6:parse_bibtex(new)})
 assert len(rows)==1 and any(c['field']=='year' for c in conflicts)

def test_concept_doi_cannot_erase_explicit_distinct_release_evidence():
 a=parse_bibtex(OLD);b=parse_bibtex(NEW)
 a[0]['doi']=b[0]['doi']='10.1234/concept'
 rows,_,_=unify('2508.08975',{1:a,6:b})
 assert len(rows)==2 and {r['year'] for r in rows}=={2022,2025}

def test_union_is_independent_of_version_selection_order():
 versions={1:parse_bibtex(OLD),2:parse_bibtex(OLD.replace('flexsurvcure,','alias,')),6:parse_bibtex(NEW)}
 expected=unify('2508.08975',versions)
 for order in permutations(versions):assert unify('2508.08975',{v:versions[v] for v in order})==expected

def test_complementary_work_fields_are_unioned_in_version_order():
 a=parse_bibtex('@article{early,title={Same work},author={Doe, Jane},year={2024}}')
 b=parse_bibtex('@article{later,title={Same work},author={Doe, Jane},doi={10.1234/work}}')
 x=unify('2508.00001',{1:a,2:b});y=unify('2508.00001',{2:b,1:a})
 assert x==y and len(x[0])==1 and x[0][0]['year']==2024 and x[0][0]['doi']=='10.1234/work'

def test_unresolved_work_metadata_conflict_is_not_adjudicated_by_input_order():
 a=parse_bibtex('@article{preprint,title={Same work},author={Doe, Jane},year={2024},journal={arXiv}}')
 b=parse_bibtex('@inproceedings{conference,title={Same work},author={Doe, Jane},year={2025},booktitle={ICCV}}')
 x=unify('2508.09655',{2:a,3:b});assert x==unify('2508.09655',{3:b,2:a})
 assert {c['field'] for c in x[2]}>={'year','entry_type'} and b[0]['fields']['booktitle']=='ICCV'

def test_publication_rendering_keeps_each_release_and_own_version_citation(tmp_path):
 sources=[]
 for v,key,bib in [(1,'flexsurvcure',OLD),(6,'flexsurvcureR',NEW)]:
  root=tmp_path/f'v{v}';root.mkdir()
  (root/'main.tex').write_text(r'\documentclass{article}\begin{document}\section{Results}Science $x=y$ \cite{'+key+r'}.\bibliography{refs}\end{document}',encoding='utf8')
  (root/'refs.bib').write_text(bib,encoding='utf8');sources.append((v,root))
 first=parse_versions('2508.08975',sources);second=parse_versions('2508.08975',list(reversed(sources)))
 validate_tables(first);validate_tables(second)
 assert first['bibtex']==second['bibtex'] and first['bibliography_conflicts']==second['bibliography_conflicts']==[]
 for p in [first,second]:
  for v,key,year in [(1,'flexsurvcure',2022),(6,'flexsurvcureR',2025)]:
   rec=next(x for x in p['versions'] if x['version']==v);assert rec['status']=='success'
   assert rec['bibliography_evidence'][0]['year']==year and rec['citation_aliases'][key]==key
   ids={e['element_id'] for e in p['hierarchy'] if e['version']==v}
   assert any(r'\cite{'+key+'}' in x['content'] for x in p['elements'] if x['element_id'] in ids)