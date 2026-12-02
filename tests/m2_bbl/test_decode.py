
import hashlib

from .helpers import rendered, biber
import pytest
from src.m2.bbl_thebibliography import parse_bbl
from src.m2.latex import ParseError

@pytest.mark.parametrize('encoding,name', [('utf-8', 'André'), ('cp1252', 'André'), ('latin-1', 'André')])
def test_clean_byte_decoding_keeps_source_provenance(encoding, name):
    raw = rendered(r'\bibitem{k}' + name + r'.\newblock A title.').encode(encoding)
    entry = parse_bbl(raw, enriched=True)[0]
    assert entry['authors'] is None
    assert entry['field_evidence']['authors']['rejected_value'] == [name]
    assert entry['field_evidence']['authors']['suppressed'] == 'holdout_precision_below_0.95'
    assert not entry['field_evidence']['authors']['complete']
    assert entry['source_provenance']['sha256'] == hashlib.sha256(raw).hexdigest()
    assert entry['source_provenance']['encoding'] == ('utf-8' if encoding == 'utf-8' else 'cp1252')


@pytest.mark.parametrize('data', [b'bad\x00', b'bad\x81', b'bad\x1b'])
def test_undecodable_or_control_bytes_rejected(data):
    with pytest.raises(ParseError, match='encoding'):
        parse_bbl(data)
