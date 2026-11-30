"""Kiểm tra các đoạn trình bày BBL tĩnh, không thực thi TeX."""
import re

from .latex import ParseError, command


def compact(text):
    return re.sub(r"\s+", "", text)


def presentation(text):
    """Không cho helper mới sinh mục, đọc tệp hay thay đổi cấu trúc danh sách."""
    if re.search(r"\\(?:bibitem|harvarditem|bib|entry|input|include|begin|end|csname|catcode)\b", text):
        raise ParseError("Structural command in .bbl presentation setup")


def mode_branches(text, pos):
    """Đọc đúng một ifmmode không lồng; cả hai nhánh chỉ chứa metadata."""
    start, alternative, cursor = pos, None, pos
    while cursor < len(text):
        if text[cursor] != "\\":
            cursor += 1
            continue
        before = cursor
        name, cursor = command(text, cursor)
        if name == "else" and alternative is None:
            alternative = (before, cursor)
        elif name == "fi":
            if alternative is None:
                raise ParseError("Missing else in .bbl ifmmode metadata")
            left, right = text[start:alternative[0]], text[alternative[1]:before]
            presentation(left + right)
            # Chỉ lệnh ký hiệu/định dạng; không cho định nghĩa hay phép gán.
            if re.search(r"\\(?:def|let|newcommand|renewcommand|expandafter)\b|[=]", left + right):
                raise ParseError("Dynamic .bbl ifmmode metadata")
            return left, right, cursor
        elif name.startswith("if"):
            raise ParseError("Nested/dynamic .bbl metadata conditional")
    raise ParseError("Unclosed .bbl ifmmode metadata")


CFUDOT = r'''\ifmmode\setbox7\hbox{$\accent"5E#1$}\else
\setbox7\hbox{\accent"5E#1}\penalty 10000\relax\fi
\raise 1\ht7 \hbox{\raise.1ex\hbox to 1\wd7{\hss.\hss}}
\penalty 10000 \hskip-1\wd7\penalty 10000\box7'''
