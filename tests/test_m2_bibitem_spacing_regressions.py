"""Khoảng trắng điều khiển và newblock có nhóm không làm mất thân tài liệu."""
import pytest
from src.m2.bbl_thebibliography import parse_bibitems
from src.m2.latex import ParseError
from src.m2.parser import parse_versions

@pytest.mark.parametrize('suffix',['\n\n','   ','\r\n'])
def test_control_space_at_end_of_bibitem_is_not_a_dangling_backslash(tmp_path,suffix):
    item=r"\bibitem{k}A. Author, Recorded work, Journal (2003), 463--477."+"\\"+suffix
    entry=parse_bibitems(item)[0]
    assert entry['raw'].endswith("\\ ")
    assert entry['year']==2003
    (tmp_path/'main.tex').write_text(r"\documentclass{article}\begin{document}Body.\begin{thebibliography}{1}"+item+r"\end{thebibliography}\end{document}")
    result=parse_versions('2501.00001',[(1,tmp_path)])
    assert result['versions'][0]['status']=='success'
    assert result['elements'] and result['hierarchy']


def test_genuinely_dangling_backslash_still_fails():
    with pytest.raises(ParseError,match='Trailing backslash'):
        parse_bibitems(r"\bibitem{k}Text"+"\\")

@pytest.mark.parametrize('title',['Some questions in the theory of moments','Second title','Third title'])
def test_isolated_newblock_groups_keep_field_groups_balanced(title):
    entry=parse_bibitems(r"\bibitem{k}A. Author. {\newblock}{"+title+r"}, volume Vol. 2 of {\newblock}{\em Monographs}. {\newblock}Publisher, 1962.")[0]
    assert entry['title']==title
    assert entry['authors']==['A. Author']
    assert entry['year']==1962
