"""Round 2A: bounded provider layout and kernel medium-font wrappers."""
import pytest
from test_m2_cross_team_recovery import parse, document, contents


def test_textmd_preserves_nested_prose_math_citation_and_caption(tmp_path):
    body=(r'\section{Results}Before \textmd{Medium \textit{nested} $x+y$ \cite{k}} after.'
          r'\begin{table}\caption{\textsf{\textmd{Visible}} $y$ \cite{k}}\begin{tabular}{c}Cell\end{tabular}\end{table}'
          r'\section{Next}End.\bibliography{refs}')
    r=parse(tmp_path,{'main.tex':document(body),'refs.bib':'@article{k,title={Evidence},year={2025}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    text=contents(r)
    assert r'Before Medium nested $x+y$ \cite{k} after.' in text
    assert r'\textmd{Visible}' in text and 'Cell' in text and 'End.' in text
    assert {x['citation_key'] for x in r['bibtex']}=={'k'}
    assert {x['version'] for x in r['hierarchy']}=={1}


def test_textmd_local_override_wins_and_version_state_isolated(tmp_path):
    r=parse(tmp_path,{'main.tex':document(r'Before \textmd{Evidence}.',r'\renewcommand{\textmd}[1]{Source #1}')},
        other={'main.tex':document(r'Before \textmd{Evidence}.')})
    assert [x['status'] for x in r['versions']]==['success','success']
    assert 'Before Source Evidence.' in contents(r) and 'Before Evidence.' in contents(r)


@pytest.mark.parametrize('body',[r'\textmd{\unknown{Science}}',r'\textmd{Unclosed',r'\textmd[hidden]{Science}'])
def test_textmd_does_not_drop_unknown_or_malformed_content(tmp_path,body):
    r=parse(tmp_path,{'main.tex':document(body)})
    assert r['versions'][0]['status']=='parse_error'


@pytest.mark.parametrize('settings',['protrusion=false','protrusion=true,expansion=false','activate=false,tracking=true,kerning=false,spacing=true'])
def test_microtype_boolean_layout_keeps_all_science(tmp_path,settings):
    r=parse(tmp_path,{'main.tex':document(r'Before.\microtypesetup{'+settings+r'}After $x$ \cite{k}.\bibliography{refs}',r'\usepackage{microtype}'),
                      'refs.bib':'@article{k,title={Evidence}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    assert 'Before.' in contents(r) and r'After $x$ \cite{k}.' in contents(r)
    assert any(n.get('command')=='microtypesetup' and n.get('options')==settings for n in r['versions'][0]['layout_metadata'])


@pytest.mark.parametrize('settings,pre',[('protrusion=false',''),('unknown=false',r'\usepackage{microtype}'),
    (r'protrusion=\dynamic',r'\usepackage{microtype}'),('protrusion=false,protrusion=true',r'\usepackage{microtype}'),
    (r'protrusion={Hidden science}',r'\usepackage{microtype}'),('',r'\usepackage{microtype}')])
def test_microtype_needs_provider_and_literal_unique_supported_values(tmp_path,settings,pre):
    r=parse(tmp_path,{'main.tex':document(r'\microtypesetup{'+settings+'}After.',pre)})
    assert r['versions'][0]['status']=='parse_error'


def test_microtype_source_override_is_not_discarded(tmp_path):
    r=parse(tmp_path,{'main.tex':document(r'\microtypesetup{Science} after.',r'\usepackage{microtype}\renewcommand{\microtypesetup}[1]{Visible #1}')})
    assert r['versions'][0]['status']=='success'
    assert 'Visible Science after.' in contents(r)


@pytest.mark.parametrize('cls,options',[('revtex4-1','reprint'),('revtex4-2','twocolumn'),('revtex4-2','reprint,aps')])
def test_revtex_widetext_command_is_layout_not_argument_or_content_scope(tmp_path,cls,options):
    raw=(r'\documentclass['+options+']{'+cls+r'}\begin{document}Before.'
         r'\widetext{Grouped $x$ \cite{k}.}\section{Supplement}After.'
         r'\begin{equation}y=z\end{equation}\bibliography{refs}\end{document}')
    r=parse(tmp_path,{'main.tex':raw,'refs.bib':'@article{k,title={Evidence}}'})
    assert r['versions'][0]['status']=='success',r['versions']
    text=contents(r)
    assert all(x in text for x in ['Before.',r'Grouped $x$ \cite{k}.','Supplement','After.','y=z'])
    assert text.index('Before.') < text.index('Grouped') < text.index('Supplement') < text.index('After.') < text.index('y=z')
    assert any(x.get('command')=='widetext' for x in r['versions'][0]['layout_metadata'])
    assert {x['citation_key']for x in r['bibtex']}=={'k'}


@pytest.mark.parametrize('cls,options,pre',[('article','twocolumn',''),('revtex4-2','',''),
    ('revtex4-2','onecolumn',''),('revtex4-2',r'twocolumn,\dynamic',''),('revtex4-2','twocolumn,preprint',''),('revtex4-2','reprint,galley',''),
    ('revtex4-2','twocolumn',r'\renewenvironment{widetext}{Hidden}{Lost}')])
def test_widetext_command_does_not_guess_provider_mode_or_environment_override(tmp_path,cls,options,pre):
    raw=r'\documentclass['+options+']{'+cls+'}'+pre+r'\begin{document}\widetext Science.\end{document}'
    r=parse(tmp_path,{'main.tex':raw})
    assert r['versions'][0]['status']=='parse_error',r['versions']


def test_widetext_local_macro_wins(tmp_path):
    raw=r'\documentclass[twocolumn]{revtex4-2}\renewcommand{\widetext}{Source content.}\begin{document}\widetext After.\end{document}'
    r=parse(tmp_path,{'main.tex':raw})
    assert r['versions'][0]['status']=='success',r['versions']
    assert 'Source content.' in contents(r)

@pytest.mark.parametrize('body',[r'\textmd{Science}.',r'\begin{table}\caption{\textmd{Science}}\end{table}'])
def test_textmd_does_not_hide_a_source_override_of_medium_series(tmp_path,body):
    r=parse(tmp_path,{'main.tex':document(body,r'\renewcommand{\mdseries}{Visible content.}')})
    assert r['versions'][0]['status']=='parse_error',r['versions']


def test_widetext_does_not_hide_a_source_override_of_grid_dependency(tmp_path):
    raw=(r'\documentclass[twocolumn]{revtex4-2}\renewcommand{\onecolumngrid}{Visible content.}'
         r'\begin{document}\widetext Science.\end{document}')
    r=parse(tmp_path,{'main.tex':raw})
    assert r['versions'][0]['status']=='parse_error',r['versions']
