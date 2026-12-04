"""Safe running-header metadata and caption dispatch for existing providers."""
import pytest
from src.m2.parser import parse_versions
from src.m2.runner import validate_tables
BIB='@article{k,title={Evidence},author={Doe, Jane},year={2025}}'

def parse(tmp_path,body,preamble='',cls='article'):
 (tmp_path/'main.tex').write_text(r'\documentclass{'+cls+'}'+preamble+r'\begin{document}\section{Results}Before.'+body+r' After.\section{Next}Next text.\bibliography{refs}\end{document}',encoding='utf8')
 (tmp_path/'refs.bib').write_text(BIB,encoding='utf8')
 p=parse_versions('2508.00001',[(1,tmp_path)]);validate_tables(p);return p

def success(p):
 assert p['versions'][0]['status']=='success',p['versions']
 return ' '.join(n['content'] or '' for n in p['elements'])

def leaf(p):
 success(p);return next(n['content'] for n in p['elements'] if n['kind']=='figure')

@pytest.mark.parametrize('name',['rhead','lhead','chead','rfoot','lfoot','cfoot'])
def test_verified_fancyhdr_legacy_header_retains_raw_metadata_and_following_body(tmp_path,name):
 p=parse(tmp_path,'\\'+name+r'[Even $x=y$]{\bfseries\thepage} Science \cite{k}.',r'\usepackage{fancyhdr}')
 text=success(p);assert 'Science' in text and r'\cite{k}' in text and 'Next text.' in text
 assert 'Even' not in text and r'\thepage' not in text
 row=next(x for x in p['versions'][0]['layout_metadata'] if x['command']==name)
 assert row['even_page']==r'Even $x=y$' and row['odd_page']==r'\bfseries\thepage'

@pytest.mark.parametrize('preamble,body',[
 ('',r'\rhead{Title}Body'),
 (r'\usepackage{fancyhdr}',r'\rhead[unclosed{Title}'),
])
def test_header_missing_provider_or_unbalanced_argument_is_rejected(tmp_path,preamble,body):
 assert parse(tmp_path,body,preamble)['versions'][0]['status']=='parse_error'

def test_local_header_macro_precedes_provider_handler(tmp_path):
 p=parse(tmp_path,r'\rhead{science} Following.',r'\usepackage{fancyhdr}\newcommand{\rhead}[1]{Visible #1!}')
 assert 'Visible science! Following.' in success(p)

def test_caption_kernel_smallcaps_keeps_content_math_and_citations(tmp_path):
 p=parse(tmp_path,r'\begin{figure}\caption{Best fit from {\sc ppxf}; $x=y$ \cite{k}.}\end{figure}')
 text=leaf(p);assert r'{\sc ppxf}' in text and r'$x=y$ \cite{k}.' in text
 assert p['bibtex'][0]['citation_key']=='k'
 assert all(e['version']==1 for e in p['hierarchy'])

@pytest.mark.parametrize('cls',['aastex631','aa'])
def test_caption_angular_glyph_uses_existing_class_semantics(tmp_path,cls):
 p=parse(tmp_path,r'\begin{figure}\caption{Size 0.5\arcsec, observed $x=y$ \cite{k}.}\end{figure}',cls=cls)
 text=leaf(p);assert '0.5\u2033,' in text and r'$x=y$ \cite{k}' in text

def test_caption_angular_glyph_without_provider_remains_error(tmp_path):
 assert parse(tmp_path,r'\begin{figure}\caption{0.5\arcsec.}\end{figure}')['versions'][0]['status']=='parse_error'

def test_caption_hyperlink_recurses_only_visible_text_and_keeps_anchor(tmp_path):
 p=parse(tmp_path,r'\begin{figure}\caption{See \protect\hyperlink{note3}{\pname\protect\footnotemark[3] \cite{k}}.}\end{figure}',r'\usepackage{hyperref}\newcommand{\pname}{Model}')
 text=leaf(p);assert r'\hyperlink{note3}{Model\protect\footnotemark[3] \cite{k}}' in text
 assert r'\pname' not in text and p['bibtex'][0]['citation_key']=='k'

@pytest.mark.parametrize('preamble,target',[
 ('','literal'),(r'\usepackage{hyperref}',r'\dynamic'),
])
def test_caption_hyperlink_unknown_provider_or_dynamic_anchor_stays_error(tmp_path,preamble,target):
 p=parse(tmp_path,r'\begin{figure}\caption{\hyperlink{'+target+r'}{text}}\end{figure}',preamble)
 assert p['versions'][0]['status']=='parse_error'

@pytest.mark.parametrize('name',['sc','arcsec','hyperlink','hbox','kern','AA'])
def test_caption_known_command_cannot_hide_dynamic_local_definition(tmp_path,name):
 pre=r'\usepackage{hyperref}\newcommand{'+chr(92)+name+r'}{\ifunknown Lost\else Kept\fi}'
 p=parse(tmp_path,r'\begin{figure}\caption{'+chr(92)+name+r' content}\end{figure}',pre)
 assert p['versions'][0]['status']=='parse_error'
def test_caption_hbox_keeps_nested_font_kern_math_and_citation(tmp_path):
 p=parse(tmp_path,r'\begin{figure}\caption{Line \hbox{{\rm [O}\kern 0.1em{\sc iii}{\rm ]}} at $x=y$ \cite{k}.}\end{figure}')
 text=leaf(p);assert r'\hbox{' in text and r'\kern 0.1em{\sc iii}' in text
 assert '[O' in text and 'iii' in text and r'$x=y$ \cite{k}' in text

def test_caption_angstrom_keeps_inverse_unit_and_following_punctuation(tmp_path):
 p=parse(tmp_path,r'\begin{figure}\caption{Flux in \mbox{$10^{-18}$ erg s$^{-1}$ cm$^{-2}$ \AA$^{-1}$}, measured \cite{k}.}\end{figure}')
 text=leaf(p);assert '\u00c5$^{-1}$' in text and r'$10^{-18}$' in text and 'measured' in text

@pytest.mark.parametrize('caption',[r'\hbox to 2cm{Science}',r'\hbox{\unknown}',r'\hbox{\kern\unknown Science}',r'\hbox{\kern2ptScience}'])
def test_caption_box_does_not_hide_unknown_dimension_or_content(tmp_path,caption):
 p=parse(tmp_path,r'\begin{figure}\caption{'+caption+r'}\end{figure}')
 assert p['versions'][0]['status']=='parse_error'