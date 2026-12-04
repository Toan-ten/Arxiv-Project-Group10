"""Regression guards for source-verified high-impact commands and providers."""
import pytest
from src.m2.parser import parse_versions
from src.m2.runner import validate_tables


def parse(tmp_path, body, *, document_class='aastex701', preamble='', class_options=''):
    (tmp_path/'main.tex').write_text(r'\documentclass['+class_options+']{'+document_class+'}'+preamble+r'\begin{document}'+body+r'\end{document}',encoding='utf8')
    (tmp_path/'refs.bib').write_text('@article{k,title={Evidence},author={Ada Lovelace},year={2025}}',encoding='utf8')
    result=parse_versions('2508.00001',[(1,tmp_path)])
    validate_tables(result)
    return result


def assert_success(result):
    assert result['versions'][0]['status']=='success',result['versions']
    return ' '.join(n['content'] for n in result['elements'])


@pytest.mark.parametrize('document_class',['aastex7','aastex701'])
def test_uat_preserves_nested_label_keyword_order_math_and_citation(tmp_path,document_class):
    result=parse(tmp_path,r'\begin{abstract}Scientific abstract.\end{abstract}'
                 r'\keywords{\uat{Black \emph{hole} physics}{159} --- \uat{Plasma astrophysics}{1261}}'
                 r'\section{Evidence}After $x=y$ \cite{k}.\bibliography{refs}',document_class=document_class)
    content=assert_success(result)
    assert 'Black hole physics --- Plasma astrophysics' in content
    assert 'Scientific abstract.' in content and 'After $x=y$' in content and r'\cite{k}' in content
    assert result['bibtex'][0]['citation_key']=='k'
    metadata=result['versions'][0]['layout_metadata']
    assert [(m['label'],m['concept_id']) for m in metadata if m.get('command')=='uat']==[
        (r'Black \emph{hole} physics','159'),('Plasma astrophysics','1261')]
    assert all(e['version']==1 for e in result['hierarchy'])


def test_uat_local_definition_takes_precedence(tmp_path):
    result=parse(tmp_path,r'\uat{Visible}{159} After.',preamble=r'\newcommand{\uat}[2]{Local #1 (#2)}')
    assert 'Local Visible (159)' in assert_success(result)
    assert not any(m.get('command')=='uat' for m in result['versions'][0].get('layout_metadata',[]))


@pytest.mark.parametrize('body,document_class',[(r'\uat{Label}{\dynamic}','aastex701'),(r'\uat{Label}{159}','article'),(r'\uat{Label}','aastex701')])
def test_uat_rejects_unsupported_provider_or_identifier(tmp_path,body,document_class):
    result=parse(tmp_path,body,document_class=document_class)
    assert result['versions'][0]['status']=='parse_error'
    assert not result['elements'] and not result['hierarchy']


@pytest.mark.parametrize('document_class',['siamart250211','siamart190516','siamonline220329','siamonline171218','siamart251216'])
def test_siam_keywords_retains_component_and_following_section(tmp_path,document_class):
    result=parse(tmp_path,r'\begin{keywords}Inverse problems, $x=y$, \cite{k}.\end{keywords}'
                 r'\section{Introduction}Scientific content.\bibliography{refs}',document_class=document_class)
    content=assert_success(result)
    assert 'Inverse problems' in content and 'Scientific content.' in content
    nodes={n['element_id']:n for n in result['elements']}
    keyword_ids={key for key,n in nodes.items() if n['content']=='keywords'}
    assert keyword_ids
    assert any(e['parent_id'] in keyword_ids and 'Inverse problems' in nodes[e['element_id']]['content'] for e in result['hierarchy'])
    assert result['bibtex'][0]['citation_key']=='k'


def test_siam_keywords_local_override_is_not_hidden(tmp_path):
    result=parse(tmp_path,r'\begin{keywords}Visible.\end{keywords}',document_class='siamart250211',preamble=r'\renewenvironment{keywords}{Before}{After}')
    # Either preserve the local replacement completely, or reject it clearly.
    record=result['versions'][0]
    if record['status']=='success':
        content=assert_success(result)
        assert 'Before' in content and 'After' in content
    else:assert record['error'] and not result['hierarchy']


def test_unknown_keyword_provider_remains_rejected(tmp_path):
    result=parse(tmp_path,r'\begin{keywords}Visible.\end{keywords}',document_class='unknownclass')
    assert result['versions'][0]['status']=='parse_error'

@pytest.mark.parametrize('opening,closing',[('$','$'),(r'\(',r'\)')])
def test_inline_math_control_space_before_delimiter_is_preserved(tmp_path,opening,closing):
    formula=opening+'E=-p_0'+r'\ '+closing
    result=parse(tmp_path,'Energy '+formula+r'and momentum $L_z=p_\phi$. Next sentence.',document_class='article')
    content=assert_success(result)
    assert r'$E=-p_0\ $and momentum $L_z=p_\phi$.' in content
    assert 'Next sentence.' in content
    assert len([n for n in result['elements'] if n['kind']=='sentence'])==2


def test_normalize_parenthesized_math_keeps_control_space():
    from src.m2.latex import normalize,sentences
    content=normalize(r'Energy \(E\ \). Next sentence.')
    assert content==r'Energy $E\ $. Next sentence.'
    assert list(sentences(content))==[r'Energy $E\ $.','Next sentence.']


def test_unclosed_math_still_rejected(tmp_path):
    result=parse(tmp_path,r'Energy $E\ ',document_class='article')
    assert result['versions'][0]['status']=='parse_error'
    assert not result['elements']

@pytest.mark.parametrize('environment,label',[('AMS','AMS subject classification'),('MSCcodes','AMS subject classification')])
def test_siam_subject_codes_keep_component_and_following_text(tmp_path,environment,label):
    result=parse(tmp_path,r'\begin{'+environment+r'}68Q25, 68R10, 68U05\end{'+environment+r'}\section{Methods}After.',document_class='siamart250211')
    content=assert_success(result)
    assert '68Q25, 68R10, 68U05' in content and 'After.' in content
    assert any(n['kind']=='component' and n['content']==label for n in result['elements'])


def test_iop_funding_and_data_preserve_prose_citation_and_appendix(tmp_path):
    result=parse(tmp_path,r'\section{Results}Scientific result.'
                 r'\funding{Supported by grant 12671658.}\data{Data in \cite{k}.}'
                 r'\appendix\section{Proof}Appendix content.\bibliography{refs}',document_class='iopjournal')
    content=assert_success(result)
    assert 'Supported by grant 12671658.' in content and r'Data in \cite{k}.' in content
    nodes={n['element_id']:n for n in result['elements']}
    components={n['content']:key for key,n in nodes.items() if n['kind']=='component'}
    assert {'funding','data availability'} <= components.keys()
    for label in ('funding','data availability'):
        assert any(e['element_id']==components[label] and nodes[e['parent_id']]['kind']=='document' for e in result['hierarchy'])
    assert 'Appendix content.' in content and result['bibtex'][0]['citation_key']=='k'


def test_iop_data_local_override_takes_precedence(tmp_path):
    result=parse(tmp_path,r'\data{Original.}',document_class='iopjournal',preamble=r'\newcommand{\data}[1]{Local #1}')
    assert 'Local Original.' in assert_success(result)


def test_subject_codes_unknown_provider_still_rejected(tmp_path):
    result=parse(tmp_path,r'\begin{MSCcodes}68Q25\end{MSCcodes}',document_class='article')
    assert result['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('document_class',['revtex4-1','revtex4-2'])
def test_revtex_amsmath_class_option_provides_text(tmp_path,document_class):
    result=parse(tmp_path,r'Before \text{Visible \emph{scientific} text} after $E=mc^2$.',document_class=document_class,class_options='reprint,amsmath,amssymb')
    assert 'Before Visible scientific text after $E=mc^2$.' in assert_success(result)


def test_revtex_without_amsmath_option_does_not_invent_provider(tmp_path):
    result=parse(tmp_path,r'\text{Visible}',document_class='revtex4-2',class_options='reprint')
    assert result['versions'][0]['status']=='parse_error'


def test_revtex_text_local_override_keeps_content(tmp_path):
    result=parse(tmp_path,r'\text{Evidence}',document_class='revtex4-2',class_options='amsmath',preamble=r'\newcommand{\text}[1]{Local #1}')
    assert 'Local Evidence' in assert_success(result)

def test_uat_empty_identifier_keeps_label_and_reports_unverified_target(tmp_path):
    result=parse(tmp_path,r'\keywords{\uat{galaxies: dwarf}{}}\section{Methods}Scientific content.')
    content=assert_success(result)
    assert 'galaxies: dwarf' in content and 'Scientific content.' in content
    record=result['versions'][0]
    assert next(m for m in record['layout_metadata'] if m.get('command')=='uat')['concept_id'] is None
    assert any('UAT' in note and 'identifier' in note for note in record.get('normalization_notes',[]))


def test_aas_submitjournal_preserves_venue_and_following_body(tmp_path):
    result=parse(tmp_path,r'\submitjournal{ApJL}\begin{abstract}Scientific abstract.\end{abstract}\section{Methods}Content.')
    content=assert_success(result)
    assert 'ApJL' in content and 'Scientific abstract.' in content and 'Content.' in content
    assert any(n['kind']=='component' and n['content']=='submission journal' for n in result['elements'])


def test_aas_dataset_doi_prefix_keeps_identifier_and_visible_doi(tmp_path):
    result=parse(tmp_path,r'Data \dataset[doi: 10.17909/cgfc-jx37]{\doi{10.17909/cgfc-jx37}}. Next.')
    content=assert_success(result)
    assert '10.17909/cgfc-jx37' in content and 'Next.' in content
    metadata=result['versions'][0]['layout_metadata']
    dataset=next(m for m in metadata if m.get('command')=='dataset')
    assert dataset['identifier']=='doi: 10.17909/cgfc-jx37'
    assert dataset['target']=='https://doi.org/10.17909/cgfc-jx37'


@pytest.mark.parametrize('value',[r'\dynamic','doi: invalid','10.17909/with space'])
def test_aas_doi_dynamic_or_invalid_identifier_is_rejected(tmp_path,value):
    result=parse(tmp_path,r'\doi{'+value+'}')
    assert result['versions'][0]['status']=='parse_error'


def test_ogonek_reuses_text_accent_reader_and_preserves_name(tmp_path):
    result=parse(tmp_path,r'Joanna Dr{\k{a}}{\.z}kowska. Next.',preamble=r'\usepackage[T1]{fontenc}')
    assert 'Joanna Drążkowska. Next.' in assert_success(result)


def test_ogonek_local_override_is_retained(tmp_path):
    result=parse(tmp_path,r'\k{a}',preamble=r'\newcommand{\k}[1]{Local #1}')
    assert 'Local a' in assert_success(result)

@pytest.mark.parametrize('environment',['keywords','MSCcodes'])
def test_unverified_siam_release_does_not_invent_environment_provider(tmp_path,environment):
    result=parse(tmp_path,r'\begin{'+environment+r'}Visible content.\end{'+environment+'}',document_class='siamart999999')
    assert result['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('value,expected',[(r'E\\  ',r'E\\'),(' E  ','E'),('E\\ ','E\\ ')])
def test_math_padding_only_keeps_explicit_control_space(value,expected):
    from src.m2.latex import strip_math_padding
    assert strip_math_padding(value)==expected

def test_newly_parseable_version_does_not_corrupt_existing_version_citations(tmp_path):
    first=tmp_path/'v1';second=tmp_path/'v2';first.mkdir();second.mkdir()
    (first/'main.tex').write_text(r'\documentclass[amsmath]{revtex4-2}\begin{document}\text{Earlier result} \cite{k}.\bibliography{refs}\end{document}',encoding='utf8')
    (second/'main.tex').write_text(r'\documentclass{article}\begin{document}Later scientific result $x=y$ \cite{k}.\bibliography{refs}\end{document}',encoding='utf8')
    (first/'refs.bib').write_text('@article{k,title={Earlier evidence},author={Ada Lovelace},year={2024}}',encoding='utf8')
    (second/'refs.bib').write_text('@article{k,title={Later evidence},author={Grace Hopper},year={2025}}',encoding='utf8')
    single=parse_versions('2508.00001',[(2,second)])
    both=parse_versions('2508.00001',[(1,first),(2,second)])
    validate_tables(both)
    assert all(r['status']=='success' for r in both['versions'])
    records={r['version']:r for r in both['versions']}
    key=records[2]['citation_aliases']['k']
    assert key!=single['versions'][0]['citation_aliases']['k']
    assert records[2]['bibliography_evidence']==single['versions'][0]['bibliography_evidence']
    row=next(b for b in both['bibtex'] if b['citation_key']==key)
    assert row['title']=='Later evidence' and row['authors']==['Grace Hopper'] and row['year']==2025
    own={e['element_id'] for e in both['hierarchy'] if e['version']==2}
    content=' '.join(n['content'] for n in both['elements'] if n['element_id'] in own)
    assert 'Later scientific result $x=y$ '+r'\cite{'+key+'}.' in content
    assert 'Earlier result' not in content

@pytest.mark.parametrize('environment',['AMS','MSCcodes'])
def test_siam_primitive_environment_override_is_not_discarded(tmp_path,environment):
    preamble='\\def\\'+environment+r'{Extra heading.}\def\end'+environment+r'{Extra tail.}'
    result=parse(tmp_path,r'\begin{'+environment+r'}68Q25\end{'+environment+'}',document_class='siamart250211',preamble=preamble)
    record=result['versions'][0]
    if record['status']=='success':
        content=assert_success(result)
        assert 'Extra heading.' in content and 'Extra tail.' in content
    else:assert record['error'] and not result['elements']
