"""Public parser/worker contracts and exact pre-refactor scientific payloads."""
import hashlib
import inspect
import json
import pickle

import pytest

from src.m2 import parser, runner
from test_m2_cross_team_recovery import document, parse


CASES = [
    dict(body=r'\section{Results}Before? {\renewcommand{\textbf}[1]{Local #1}\textbf{model}!} After $x=y$ \cite{k}.\begin{itemize}\item First.\item Second!\begin{enumerate}\item Nested?\end{enumerate}\end{itemize}\begin{figure}\caption{Measured $z=1$ \cite{k}}\end{figure}\bibliography{refs}', pre=''),
    dict(body=r'\begin{tcolorbox}[title={Evidence \cite{k}}]First.\begin{equation}a=b\end{equation}\end{tcolorbox}\section{Method}\begin{algorithmic}\State Compute $x$.\If{$x>0$}\Return $x$\EndIf\end{algorithmic}\bibliography{refs}', pre=r'\usepackage{tcolorbox,algorithmic}'),
    dict(body=r'\section{Boundary}Valid before.\futurelet\bad\next Remaining science.', pre=''),
]
BASELINE_DIGESTS = ['394c82c4045a8d59829f71ed1248ef3d2e2ff86cebbdb50aa2b4786722fcc69b', 'cd1b472fa95418c80788510faa29cbb7494863cbaa4d404c1f22b4dc6d8ae0c8', 'd2de4aeee0041d7111edeb5c1eee438d9d488590c6f1517dabac65f00d6b920b']  # Filled only from the preserved pre-refactor source.


@pytest.mark.parametrize('index', range(len(CASES)))
def test_exact_pre_refactor_payload(tmp_path, index):
    case = CASES[index]
    result = parse(tmp_path, {'main.tex': document(case['body'], case['pre']),
        'refs.bib': '@article{k,title={Measured science},author={Scientist, A},year={2025}}'})
    digest = hashlib.sha256(runner.encoded(result)).hexdigest()
    assert digest == BASELINE_DIGESTS[index]


def test_public_api_and_pickled_worker_entry_points():
    assert str(inspect.signature(parser.Tree)) == '(aid, version, gatherer, aliases)'
    assert str(inspect.signature(parser.parse_versions)) == '(aid, sources, *, version_executor=None, bbl_fallback=False, artifact_root=None, tolerant=False, no_tex_bbl_sources=())'
    for function in (parser.parse_versions, parser._render_version, parser._prepare_version):
        assert function.__module__ == 'src.m2.parser'
        assert pickle.loads(pickle.dumps(function)) is function


def test_repeated_public_calls_keep_scope_and_ids_independent(tmp_path):
    files = {'main.tex': document(r'\section{Result}{\renewcommand{\textbf}[1]{Local #1}\textbf{X}?} \textbf{Y}!')}
    a = tmp_path / 'a'; b = tmp_path / 'b'; a.mkdir(); b.mkdir()
    first, second = parse(a, files), parse(b, files)
    assert first == second
    sentences = [n['content'] for n in first['elements'] if n['kind'] == 'sentence']
    assert sentences == ['Local X?', 'Y!']
