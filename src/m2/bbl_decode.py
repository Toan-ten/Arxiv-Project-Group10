"""Giải mã bytes BBL và giữ tên encoding của nguồn."""
from __future__ import annotations

from .latex import ParseError

def decode_bbl(data: bytes) -> tuple[str, str]:
    """Giải mã toàn văn sạch; không thay byte lỗi bằng ký tự thay thế."""
    import unicodedata

    for encoding in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = data.decode(encoding)
        except UnicodeDecodeError:
            continue
        if any(unicodedata.category(char) == "Cc" and char not in "\t\r\n"
               for char in text):
            continue
        return text, "utf-8" if encoding == "utf-8-sig" else encoding
    raise ParseError("No clean .bbl source encoding")
