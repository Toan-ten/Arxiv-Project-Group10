"""Title lấy từ nguồn có ranh giới, venue/định danh không phải title."""
import pytest
from src.m2.bibliography import parse_bbl, parse_bibitems
from src.m2.parser import parse_versions

@pytest.mark.parametrize('raw,title,year', [
    (r"Desgagn\'e, A. and Gagnon, P. (2019) Bayesian robustness to outliers in linear regression and ratio estimation.\newblock \textit{Braz. J. Probab. Stat.}, \textbf{33}, 205--221.\newblock ArXiv:1612.05307.", 'Bayesian robustness to outliers in linear regression and ratio estimation', 2019),
    (r"Gagnon, P., B{\'e}dard, M. and Desgagn{\'e}, A. (2021) An automatic robust {B}ayesian approach to principal component regression.\newblock \textit{J. Appl. Stat.}, \textbf{48}, 84--104.", 'An automatic robust Bayesian approach to principal component regression', 2021),
    (r'Hamura, Y. and Onizuka, T. (2025{\natexlab{b}}) Robust {B}ayesian inference for censored survival models.\newblock \textit{arXiv:2504.11147}.', 'Robust Bayesian inference for censored survival models', 2025),
    (r'Haotian Liu and Chunyuan Li.\newblock Improved baselines with visual instruction tuning, 2023{\natexlab{a}}.', 'Improved baselines with visual instruction tuning', 2023),
])
def test_author_year_title_before_venue(raw,title,year):
    entry=parse_bbl(r'\begin{thebibliography}{1}\bibitem{k}'+raw+r'\end{thebibliography}',enriched=True)[0]
    assert entry['title']==title
    assert entry['authors']
    assert entry['year']==year

@pytest.mark.parametrize('tail',[r'\doarXiv{1302.4485}',r'URL: \url{https://arxiv.org/abs/2303.08774}',r'arXiv:2504.11147',r'2020'])
def test_metadata_only_newblock_is_not_title(tail):
    entry=parse_bibitems(r'\bibitem{k}Author.\newblock '+tail+'.', enriched=True)[0]
    assert entry['title'] is None


def test_inline_publisher_labels_reach_table(tmp_path):
    (tmp_path/'main.tex').write_text(r'\documentclass{article}\begin{document}Body.\begin{thebibliography}{1}\bibitem{k}\begin{barticle}\bauthor{\bsnm{Garai}, \binits{A.}}\batitle{Dewarping of document images}\byear{2021}\end{barticle}\endbibitem\end{thebibliography}\end{document}')
    result=parse_versions('2501.03145',[(3,tmp_path)])
    assert result['bibtex'][0]['title']=='Dewarping of document images'
    assert result['bibtex'][0]['authors']==['A. Garai']
    assert result['bibtex'][0]['year']==2021
