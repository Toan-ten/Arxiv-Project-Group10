"""Nguồn BBL nhỏ dùng chung trong các test bộ đọc."""
import hashlib

import pytest

from src.m2.bbl_thebibliography import parse_bbl

from src.m2.latex import ParseError

def rendered(body, setup=''):
    return setup + r'\begin{thebibliography}{1}' + body + r'\end{thebibliography}'

def biber(entries, section='0', tail=''):
    return (r'\refsection{' + section + r'}\datalist[entry]{none}' + entries +
            r'\enddatalist' + tail + r'\endrefsection')
