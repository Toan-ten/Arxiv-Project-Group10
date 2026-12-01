"""Read BibTeX/bibitem and unify citation keys within one publication only."""
from __future__ import annotations

import hashlib
import re
import unicodedata

from .latex import ParseError, command, environment, group, normalize, skip_space, strip_comments
from .bbl_static import CFUDOT, compact, mode_branches, presentation


FIELDS = ("title", "authors", "year", "doi", "journal", "url")


def plain(value):
    return normalize(value).replace("{", "").replace("}", "").strip() or None


def _bbl_character(name: str, text: str, pos: int) -> tuple[str, int] | None:
    """Đọc ký tự/dấu TeX đã biết; không diễn giải macro tên người."""
    symbols = {"i": "ı", "j": "ȷ", "l": "ł", "L": "Ł", "o": "ø", "O": "Ø",
               "ae": "æ", "AE": "Æ", "aa": "å", "AA": "Å", "ss": "ß",
               "&": "&", "%": "%", "_": "_", "#": "#"}
    if name in symbols:
        return symbols[name], skip_space(text, pos) if name.isalpha() else pos
    accents = {"'": "\u0301", '"': "\u0308", "`": "\u0300", "^": "\u0302",
               "~": "\u0303", "=": "\u0304", ".": "\u0307", "u": "\u0306",
               "v": "\u030c", "H": "\u030b", "c": "\u0327", "k": "\u0328",
               "r": "\u030a", "d": "\u0323", "b": "\u0331"}
    if name not in accents:
        return None
    start = skip_space(text, pos)
    if text[start:start + 1] == "{":
        value, end = group(text, start)
        value = value.strip()
    elif text[start:start + 1] == "\\":
        token, end = command(text, start)
        value = {"i": "i", "j": "j"}.get(token, "")
    else:
        value, end = text[start:start + 1], start + 1
    value = {r"\i": "i", r"\j": "j", "ı": "i", "ȷ": "j"}.get(value, value)
    if len(value) != 1 or not value.isalpha():
        return None
    return unicodedata.normalize("NFC", value + accents[name]), end


def title_plain(value: str) -> str | None:
    """Bỏ định dạng title BBL, giữ nhóm và lệnh mang nội dung trong math."""
    wrappers = {"emph", "textit", "textbf", "textrm", "textsf", "texttt",
                "textsc", "underline", "mbox", "mathrm", "path", "pathdoi",
                "textnormal", "enquote", "hbox", "text"}
    math_fonts = {"mathbf", "mathit", "mathsf", "mathtt", "mathnormal", "mathcal", "mathbb"}
    declarations = {"it", "em", "rm", "bf", "sf", "tt", "sc", "normalfont",
                    "itshape", "bfseries", "small", "footnotesize", "protect",
                    "tiny", "scriptsize", "normalsize", "allowbreak", "relax"}

    def clean(text: str, math: bool = False) -> str:
        out, pos = [], 0
        while pos < len(text):
            if text[pos] == "$" and not math:
                delimiter = "$$" if text.startswith("$$", pos) else "$"
                start = pos + len(delimiter)
                end = start
                while end < len(text) and not text.startswith(delimiter, end):
                    end += 2 if text[end] == "\\" else 1
                if end >= len(text):
                    raise ParseError("Unclosed bibliography title math")
                out.append("$" + clean(text[start:end], True).strip() + "$")
                pos = end + len(delimiter)
            elif text[pos] == "{":
                inner, pos = group(text, pos)
                content = clean(inner, math)
                out.append("{" + content + "}" if math else content)
            elif text[pos] == "\\":
                start = pos
                name, pos = command(text, pos)
                arg = skip_space(text, pos)
                character = _bbl_character(name, text, pos) if not math else None
                if character is not None:
                    value, pos = character
                    out.append(value)
                elif name == "ifmmode":
                    left, right, pos = mode_branches(text, pos)
                    out.append(clean(left if math else right, math))
                elif not math and name in {"textdegree", "textless", "textgreater", "textperiodcentered", "textquoteright", "textquotesingle", "textquotedblleft", "textquotedblright", "textregistered", "texttimes", "textbar", "textrightarrow", "textasteriskcentered", "textasciitilde", "textasciicircum"}:
                    out.append({"textdegree": "°", "textless": "<", "textgreater": ">", "textperiodcentered": "·", "textquoteright": "’", "textquotesingle": "'", "textquotedblleft": "“", "textquotedblright": "”", "textregistered": "®", "texttimes": "×", "textbar": "|", "textrightarrow": "→", "textasteriskcentered": "∗", "textasciitilde": "~", "textasciicircum": "^"}[name])
                    pos = arg
                elif name in {"@", "thinspace"}:
                    out.append(" " if name == "thinspace" else "")
                    pos = arg
                elif name == "url" and text[arg:arg + 1] == "{":
                    value, pos = group(text, arg)
                    out.append(value)
                elif name == "burlalt" and text[arg:arg + 1] == "{":
                    display, cursor = group(text, arg)
                    _, pos = group(text, skip_space(text, cursor))
                    out.append(clean(display, math))
                elif name == "hspace" and text[arg:arg + 1] == "{":
                    dimension, cursor = group(text, arg)
                    literal = re.fullmatch(r"([+-]?\d+(?:\.\d+)?)(?:ex|em|pt|mm|cm)", dimension.strip())
                    if literal:
                        out.append(" " if float(literal[1]) else "")
                    else:
                        out.append(text[start:cursor])
                    pos = cursor
                elif name == "raisebox" and text[arg:arg + 1] == "{":
                    dimension, cursor = group(text, arg)
                    if re.fullmatch(r"[+-]?\d+(?:\.\d+)?(?:ex|em|pt|mm|cm)", dimension.strip()):
                        cursor = skip_space(text, cursor)
                        if text[cursor:cursor + 1] == "{":
                            display, pos = group(text, cursor)
                            out.append(clean(display, math))
                        elif text[cursor:cursor + 1] == "~":
                            out.append(" ")
                            pos = cursor + 1
                        elif text[cursor:cursor + 1] == "\\":
                            token, stop = command(text, cursor)
                            if token in {"textasciitilde", "textdegree", "textless", "textgreater"}:
                                out.append(clean(text[cursor:stop], math))
                                pos = skip_space(text, stop)
                            else:
                                # Đối số box là một control sequence: bỏ vị trí
                                # literal nhưng giữ nguyên token chưa biết.
                                out.append(text[cursor:stop])
                                pos = stop
                        else:
                            out.append(text[start:cursor])
                            pos = cursor
                    else:
                        out.append(text[start:cursor])
                        pos = cursor
                elif name in {"href", "BIBforeignlanguage"} and text[arg:arg + 1] == "{":
                    metadata, cursor = group(text, arg)
                    display, pos = group(text, skip_space(text, cursor))
                    out.append(clean(display, math))
                elif name == "color" and text[arg:arg + 1] == "{":
                    color, cursor = group(text, arg)
                    if re.fullmatch(r"[A-Za-z][A-Za-z0-9!.-]*", color.strip()):
                        pos = cursor
                    else:
                        out.append(text[start:cursor])
                        pos = cursor
                elif name in {"textsubscript", "textsuperscript", "ce", "si"} and text[arg:arg + 1] == "{":
                    inner, pos = group(text, arg)
                    content = clean(inner, True)
                    content = ("_" if name == "textsubscript" else "^") + "{" + content + "}" if name in {"textsubscript", "textsuperscript"} else "\\" + name + "{" + content + "}"
                    out.append(content if math else "$" + content + "$")
                elif name == "uppercase" and (roman := re.match(r"\\expandafter\s*\{\s*\\romannumeral\s+(\d{1,4})\s*\}", text[arg:])):
                    number = int(roman[1])
                    if 0 < number < 4000:
                        for unit, letters in ((1000,"M"),(900,"CM"),(500,"D"),(400,"CD"),(100,"C"),(90,"XC"),(50,"L"),(40,"XL"),(10,"X"),(9,"IX"),(5,"V"),(4,"IV"),(1,"I")):
                            count, number = divmod(number, unit)
                            out.append(letters * count)
                        pos = arg + roman.end()
                    else:
                        out.append(text[start:pos])
                elif name == "uppercase" and text[arg:arg + 1] == "{":
                    inner, pos = group(text, arg)
                    rendered = clean(inner, math)
                    out.append("".join(part if part.startswith("\\") else part.upper()
                                       for part in re.split(r"(\\(?:[A-Za-z@]+|.))", rendered)))
                elif name in {"textemdash", "textendash"}:
                    out.append("—" if name == "textemdash" else "–")
                    pos = arg
                elif name == "(":
                    end, depth = pos, 1
                    while end < len(text):
                        if text[end] == "\\":
                            token, after = command(text, end)
                            depth += int(token == "(") - int(token == ")")
                            if depth == 0:
                                break
                            end = after
                        else:
                            end += 1
                    if end >= len(text):
                        raise ParseError("Unclosed bibliography title math")
                    out.append(("" if math else "$") + clean(text[pos:end], True).strip() + ("" if math else "$"))
                    pos = end + 2
                elif name in wrappers | math_fonts | {"ensuremath"} and text[arg:arg + 1] == "{":
                    inner, pos = group(text, arg)
                    content = clean(inner, math or name == "ensuremath")
                    if name in math_fonts or name == "text" and math:
                        token = "\\" + name + "{" + content + "}"
                        out.append(token if math else "$" + token + "$")
                    elif name == "ensuremath" and not math:
                        out.append("$" + content.strip() + "$")
                    else:
                        out.append("{" + content + "}" if math else content)
                elif name in declarations:
                    # Khoảng trắng sau control word chỉ phân cách tên lệnh.
                    pos = arg
                elif not math and name.isspace():
                    out.append(" ")
                else:
                    # Lệnh chưa biết vẫn giữ đối số nguyên vẹn, không dính tên
                    # lệnh với chữ do bỏ ngoặc như bộ plain dùng cho BibTeX.
                    pieces = [text[start:pos]]
                    while text[arg:arg + 1] == "{":
                        inner, pos = group(text, arg)
                        # Ngoài math, đối số lệnh chưa biết phải giữ nguyên nhóm.
                        content = clean(inner, math) if math or r"\ifmmode" in inner else inner
                        pieces.append("{" + content + "}")
                        arg = skip_space(text, pos)
                    out.append("".join(pieces))
            else:
                out.append(" " if text[pos] == "~" and not math else text[pos])
                pos += 1
        return "".join(out)

    rendered = re.sub(r"\s+", " ", clean(value)).strip()
    original_commands = set(re.findall(r"\\[A-Za-z@]+", value))
    for token in re.findall(r"\\[A-Za-z@]+", rendered):
        if token not in original_commands and any(token.startswith(old) for old in original_commands):
            # Bỏ wrapper cạnh macro chưa biết có thể ghép thành một control word mới.
            return None
    return rendered or None


def authors(value):
    if not value:
        return None
    parts, start, depth = [], 0, 0
    for m in re.finditer(r"\{|\}|\s+and\s+", value, re.I):
        if m[0] == "{":
            depth += 1
        elif m[0] == "}":
            depth -= 1
        elif depth == 0:
            parts.append(plain(value[start:m.start()]))
            start = m.end()
    parts.append(plain(value[start:]))
    return [p for p in parts if p] or None


def _value(text, pos, strings):
    chunks = []
    while True:
        pos = skip_space(text, pos)
        if pos >= len(text):
            raise ParseError("Missing BibTeX field value")
        if text[pos] == "{":
            chunk, pos = group(text, pos)
        elif text[pos] == '"':
            start, pos, depth = pos + 1, pos + 1, 0
            while pos < len(text):
                if text[pos] == "\\":
                    pos += 2
                    continue
                depth += int(text[pos] == "{") - int(text[pos] == "}")
                if text[pos] == '"' and depth == 0:
                    break
                pos += 1
            if pos >= len(text):
                raise ParseError("Unclosed BibTeX quoted value")
            chunk, pos = text[start:pos], pos + 1
        else:
            m = re.match(r"[^,#\s]+", text[pos:])
            if not m:
                raise ParseError("Invalid BibTeX value")
            chunk, pos = strings.get(m[0].lower(), m[0]), pos + len(m[0])
        chunks.append(chunk)
        pos = skip_space(text, pos)
        if text[pos:pos + 1] != "#":
            return "".join(chunks), pos
        pos += 1


def parse_bibtex(text, strings=None):
    entries, pos = [], 0
    strings = {} if strings is None else strings
    while True:
        m = re.search(r"@([A-Za-z]+)\s*([{(])", text[pos:])
        if not m:
            break
        absolute_start = pos + m.start()
        line_start = text.rfind("\n", 0, absolute_start) + 1
        if "%" in text[line_start:absolute_start]:
            newline = text.find("\n", absolute_start)
            if newline < 0:
                break
            pos = newline + 1
            continue
        typ = m[1].lower()
        opening = pos + m.end() - 1
        body, pos = group(text, opening, m[2], "}" if m[2] == "{" else ")")
        if typ in {"comment", "preamble"}:
            continue
        if typ == "string":
            match = re.match(r"\s*([\w:.-]+)\s*=", body)
            if not match:
                raise ParseError("Invalid BibTeX @string")
            strings[match[1].lower()], _ = _value(body, match.end(), strings)
            continue
        if "," not in body:
            raise ParseError("BibTeX entry has no citation key separator")
        key, body = body.split(",", 1)
        key = key.strip()
        if not key or re.search(r"[\s{}\\]", key):
            raise ParseError("Unsafe/empty BibTeX citation key")
        fields, cursor = {}, 0
        while cursor < len(body):
            cursor = skip_space(body, cursor)
            if body[cursor:cursor + 1] == "%":
                newline = body.find("\n", cursor)
                cursor = len(body) if newline < 0 else newline + 1
                continue
            if body[cursor:cursor + 1] == ",":
                cursor += 1
                continue
            if cursor >= len(body):
                break
            match = re.match(r"([A-Za-z_][\w-]*)\s*=", body[cursor:])
            if not match:
                raise ParseError(f"Malformed BibTeX fields for {key}: {body[cursor:cursor+40]!r}")
            field = match[1].lower()
            value, cursor = _value(body, cursor + match.end(), strings)
            if field in fields and fields[field] != value:
                raise ParseError(f"Conflicting duplicate BibTeX field {key}.{field}")
            fields[field] = value
        entries.append(_entry(key, typ, fields, body, "bibtex"))
    # Resolve inherited metadata without dropping raw crossref evidence.
    by_key = {e["key"]: e for e in entries}
    for e in entries:
        parent = by_key.get(e["fields"].get("crossref"))
        if parent:
            for f, val in parent["fields"].items():
                if f != "crossref":
                    e["fields"].setdefault(f, val)
            e.update(_entry(e["key"], e["entry_type"], e["fields"], e["raw"], "bibtex"))
    return entries


def _entry(key, typ, fields, raw, provider):
    year = plain(fields.get("year", ""))
    title_reader = native_title_plain if provider == "bibtex" else title_plain
    return dict(key=key, entry_type=typ, title=title_reader(fields.get("title", "")),
                authors=authors(fields.get("author")), year=int(year) if year and re.fullmatch(r"\d{4}", year) else None,
                doi=plain(fields.get("doi", "")), journal=plain(fields.get("journal", "")),
                url=plain(fields.get("url", "")), fields=dict(fields), raw=raw, provider=provider)


def native_title_plain(value: str) -> str | None:
    """Chỉ sửa title .bib có định dạng còn sót hoặc control word mất ngoặc.

    Chuẩn hóa từ giá trị nguồn, tuyệt đối không tách một control word dính chữ
    để đoán đối số. Title không thuộc ngoại lệ giữ nguyên chuẩn hóa legacy.
    """
    legacy = plain(value)
    prose = re.sub(r"(?<!\\)\$[^$]*(?<!\\)\$", "", legacy or "")
    formatting = {
        "emph", "textit", "textbf", "textrm", "textsf", "texttt", "textsc",
        "underline", "mbox", "mathrm", "path", "pathdoi", "textnormal",
        "enquote", "hbox", "BIBforeignlanguage", "uppercase", "color", "it",
        "em", "rm", "bf", "sf", "tt", "sc", "normalfont", "itshape",
        "bfseries", "small", "footnotesize", "protect", "tiny", "scriptsize",
        "normalsize", "raisebox", "hspace", "ttfamily", "rmfamily",
        "sffamily", "slshape", "scshape", "upshape", "mdseries",
    }
    needs_cleanup = any(name in formatting for name in re.findall(r"\\([A-Za-z@]+)", prose))
    glued = re.search(r"\\(?:mathrm|mathbf|mathit|mathsf|mathtt|mathnormal|mathcal|mathbb)[A-Za-z]+", legacy or "")
    return title_plain(value) if needs_cleanup or glued else legacy


def _top_level_bibitems(body):
    matches, cursor, depth = [], 0, 0
    while cursor < len(body):
        if body[cursor] == "\\":
            start = cursor
            name, cursor = command(body, cursor)
            if name == "bibitem" and depth == 0:
                cursor = skip_space(body, cursor)
                if body[cursor:cursor + 1] == "[":
                    label, cursor = group(body, cursor, "[", "]")
                    # An unbraced nested square label is not portable.
                    if re.search(r"(?<!\{)\[[^{}]*", label):
                        raise ParseError("malformed .bbl bibitem optional label")
                key, cursor = group(body, skip_space(body, cursor))
                matches.append((start, cursor, key.strip()))
        else:
            depth += int(body[cursor] == "{") - int(body[cursor] == "}")
            if depth < 0:
                raise ParseError("Unbalanced .bbl item braces")
            cursor += 1
    if depth:
        raise ParseError("Unbalanced .bbl item braces")
    return matches


def _quoted_bibitem_fields(raw: str) -> dict:
    """Nhận title có dấu nháy và venue tách biệt; không suy từ citation key."""
    from .bbl_formats import _comma_parts

    cursor = 0
    while cursor < len(raw):
        if raw[cursor] == "{":
            _, cursor = group(raw, cursor)
        elif raw[cursor] == "\\":
            name, cursor = command(raw, cursor)
            if name in {"newblock", "bibinfo", "bibfield", "href"}:
                return {}
        elif raw.startswith("``", cursor) or raw[cursor] == "“":
            opening = "``" if raw.startswith("``", cursor) else "“"
            closing = "''" if opening == "``" else "”"
            stop = raw.find(closing, cursor + len(opening))
            if stop < 0:
                return {}
            prefix = raw[:cursor].strip(" ,\n")
            suffix = raw[stop + len(closing):]
            if (not prefix or not re.match(
                    r"\s*,?\s*(?:in\b|\\(?:emph|textit)\b|\{\\em\b)", suffix, re.I)):
                return {}
            title = raw[cursor + len(opening):stop].strip().rstrip(",")
            if not title:
                return {}
            people = [re.sub(r"^and\s+", "", part).strip()
                      for part in _comma_parts(prefix)]
            return {"author": " and ".join(filter(None, people)), "title": title}
        else:
            cursor += 1
    return {}


def _rendered_year(raw: str, title: str = "") -> str | None:
    """Chọn một năm có ngữ cảnh xuất bản, bỏ định danh và số trang."""
    spans = []

    def cover(start: int, end: int) -> None:
        if not any(start < right and left < end for left, right in spans):
            spans.append((start, end))

    if title and (start := raw.find(title)) >= 0:
        cover(start, start + len(title))
    # Đọc trên chuỗi gốc: dải trang phải được che trước tiền tố trang đơn.
    # Giữ vị trí để số bị che không trở thành ứng viên sau khi nối văn bản.
    patterns = (
        r"\b(?:accessed|retrieved|visited|access\s+date)\b[^\n]*",
        r"\b(?:pp?\.|pages?)\s*\d+\s*(?:--|–|-)\s*\d+",
        r"\b(?:pp?\.|pages?)\s*\d+",
        r"\b\d+\s*(?:--|–|-)\s*\d+\b",
        r"https?://[^\s{}]+",
        r"10\.\d{4,9}/[^\s{}]+",
        r"(?:arXiv\s*:\s*)?\b\d{4}\.\d{4,5}(?:v\d+)?",
        r"\b(?:arXiv\s*:\s*)?[a-z][a-z.-]+/\d{7}(?:v\d+)?",
        r"\b(?:ISBN(?:-1[03])?|ISSN)\s*:?\s*[\dX][\dX\s-]*[\dX]",
        r"\b(?:vol(?:ume)?\.?|no\.|number|issue)\s*\d+",
        r"\\penalty\s*-?\d+",
        r"\\(?:aj|apj|apjl|apjs|aap|mnras)\b\s*,\s*\d+(?:\s*,\s*\d+)?",
        r"\b(?:18|19|20)\d{2}\s*/\s*(?:18|19|20)\d{2}\b",
    )
    for pattern in patterns:
        for match in re.finditer(pattern, raw, re.I):
            cover(*match.span())
    context = list(raw)
    for start, end in spans:
        context[start:end] = " " * (end - start)
    context = "".join(context)
    candidates = list(re.finditer(
        r"(?<![\w.])((?:18|19|20)\d{2})(?!\d|[./:]\d|-)", context))

    def unique(matches) -> str | None:
        values = {m[1] for m in matches}
        return next(iter(values)) if len(values) == 1 else None

    if len({m[1] for m in candidates}) <= 1:
        return unique(candidates)
    parenthesized = [m for m in candidates
                     if re.search(r"\(\s*$", context[:m.start()])
                     and re.match(r"\s*\)", context[m.end():])]
    if parenthesized:
        return unique(parenthesized)
    terminal = [m for m in candidates if re.fullmatch(
        r"\s*(?:[a-z]|\{?\\natexlab\{[A-Za-z]?\}\}?)?[.,\s]*"
        r"(?:\\(?:newblock|BibitemShut|endbibitem)\b[\s\S]*)?", context[m.end():])]
    return unique(terminal)


def _bibitem_text(value: str) -> str:
    """Giữ một dấu cách sau control-space ở cuối mục, không tạo backslash cụt."""
    trimmed = value.strip()
    trailing_slashes = len(trimmed) - len(trimmed.rstrip("\\"))
    if value.rstrip() != value and trailing_slashes % 2:
        return trimmed + " "
    return trimmed


def parse_bibitems(body: str, *, enriched: bool = False) -> list[dict]:
    """Read top-level bibitems from an already selected bibliography body."""
    matches = _top_level_bibitems(body)
    entries = []
    for idx, (_, end, key) in enumerate(matches):
        raw = _bibitem_text(body[end:matches[idx + 1][0] if idx + 1 < len(matches) else len(body)])
        # newblock và cặp nháy có venue là hai ranh giới trường độc lập.
        display = raw[:-2] + " " if raw.endswith("\\ ") else raw
        display = re.sub(r"\{\s*\\newblock\s*\}", lambda _: r"\newblock", display)
        blocks = re.split(r"\\newblock\b", display)
        fields = {}
        terminal_disambiguation = None
        if len(blocks) >= 2:
            first, second = blocks[0].strip(), blocks[1].strip()
            year_in_first = re.search(r"(?<!\d)(?:18|19|20)\d{2}(?!\d)", first)
            terminal_disambiguation = re.fullmatch(
                r"(.+?)\s+\((?:18|19|20)\d{2}\{?\\natexlab\{[A-Za-z]\}\}?\)\.?", first, re.S)
            if terminal_disambiguation:
                fields["author"] = terminal_disambiguation[1].strip(" .\n")
            if first and (not year_in_first or re.search(r"(?:18|19|20)\d{2}[a-z]?\)?(?:\s*(?:\\natexlab\{[A-Za-z]?\}|\{\\natexlab\{[A-Za-z]?\}\}))?\.?\s*$", first)):
                fields["author"] = first.strip(" .\n")
            if second.startswith(r"\href"):
                # A linked title has explicit display text; a DOI/URL-only
                # newblock still supplies no evidence of an article title.
                token, cursor = command(second, 0)
                if token == "href":
                    target, cursor = group(second, cursor)
                    label, cursor = group(second, cursor)
                    tail = second[cursor:].strip(" .\n")
                    display = title_plain(label) or ""
                    if (not tail and display and display != target.strip()
                            and not re.match(r"(?i)(?:doi\s*:|https?://|www\.|10\.\d{4,9}/)", display)):
                        fields["title"] = label.strip(" .\n")
            if second and not re.match(r"\\(?:url|href|path|doi)\b|In\s+\\?emph\b", second):
                fields["title"] = re.sub(
                    r",\s*(?:(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+)?"
                    r"(?:18|19|20)\d{2}(?:[a-z]|\{?\\natexlab\{[A-Za-z]\}\}?)?\.?\s*$", "", second).strip(" .\n")
        if fields.get("title", "").startswith("{"):
            grouped, stop = group(fields["title"], 0)
            if re.match(r",\s*volume\b", fields["title"][stop:], re.I):
                fields["title"] = grouped
        # Kiểu author (year) title dùng newblock đầu tiên cho venue.
        # Ranh giới năm có ngoặc chứng minh vị trí title, không suy từ S2.
        dated_title = re.fullmatch(
            r"(.+?)\s+\(((?:18|19|20)\d{2})(?:[a-z]|\{?\\natexlab\{[A-Za-z]\}\}?)?\)\s+(.+)",
            blocks[0].strip(), re.S)
        if dated_title:
            person = r"[A-ZÀ-ÖØ-Þ][\w'’.-]*(?:[ -][A-ZÀ-ÖØ-Þ][\w'’.-]*)*,\s*(?:[A-Z](?:\.-[A-Z])?\.\s*){1,4}"
            people = person + r"(?:(?:,\s*(?:and\s+)?|\s+(?:and|&)\s+)" + person + r")*"
            try:
                rendered_people = title_plain(dated_title[1]) or ""
            except ParseError:
                rendered_people = ""  # Một đoạn venue có năm không phải vùng tên người.
            repeated_author = bool(re.fullmatch(r"-{2,3}", rendered_people))
            if not repeated_author and not re.fullmatch(people, rendered_people):
                dated_title = None
        if dated_title:
            if not repeated_author:
                fields["author"] = dated_title[1].strip(" .\n")
            else:
                fields.pop("author", None)  # Không suy tác giả từ entry liền trước.
            fields["title"] = dated_title[3].strip(" .\n")
        elif len(blocks) >= 2 and "author" not in fields:
            fields.pop("title", None)
        if "title" in fields:
            rendered_title = title_plain(fields["title"]) or ""
            metadata_only = (re.match(r"(?i)^(?:arxiv\s*:|arxiv\s+preprint\b|doi\s*:|https?://|www\.|URL\s*:|available\s+(?:at|online)\b)", rendered_title)
                             or re.match(r"\\(?:doarXiv|doi|urlprefix|url|pathdoi)\b", rendered_title)
                             or re.fullmatch(r"[\d\W]+", rendered_title))
            if metadata_only:
                fields.pop("title", None)
        # Trường đã có nhãn nhưng thiếu title không biến container/volume thành title.
        if re.search(r"\\bibinfo\s*\{", raw) and not re.search(r"\\bibinfo\s*\{title\}", raw):
            fields.pop("title", None)
        # Chỉ đọc vùng tên trước năm có ngoặc; phần title/venue chưa có ranh giới vẫn trống.
        if "author" not in fields:
            prefix_year = re.match(r"^(.+?)\s+\((?:18|19|20)\d{2}(?:[a-z]|\{?\\natexlab\{[A-Za-z]\}\}?)?\)", blocks[0].strip(), re.S)
            if prefix_year:
                try:
                    candidate_people = title_plain(prefix_year[1]) or ""
                except ParseError:
                    candidate_people = ""
                truncated = bool(re.search(r",?\s*et\s*al\.?\s*$", candidate_people, re.I))
                candidate_people = re.sub(r",?\s*et\s*al\.?\s*$", "", candidate_people, flags=re.I)
                people = [v.strip() for v in re.split(r",\s*(?:and\s+)?|\s+(?:and|&)\s+", candidate_people)]
                surname_initials = r"[A-ZÀ-ÖØ-Þ][\w'’.-]+(?:[ -][A-ZÀ-ÖØ-Þ][\w'’.-]+)*\s+(?:[A-Z]{1,4}|(?:[A-Z]\.\s*){1,4})"
                if (people and all(re.fullmatch(surname_initials, v) for v in people)
                        ):
                    fields["author"] = " and ".join(people)
        # Liên kết quanh chính title không đổi ranh giới author/title/venue.
        first_block = blocks[0]
        projected, cursor = [], 0
        # newblock có thể nằm trong đối số link. Phép thử title phải đọc trên
        # raw cân bằng và không biến link với đối số động thành lỗi nguồn.
        try:
            while cursor < len(raw):
                match = re.search(r"\\href(?![A-Za-z@])", raw[cursor:])
                if not match:
                    projected.append(raw[cursor:])
                    break
                start = cursor + match.start()
                _, stop = group(raw, cursor + match.end())
                label, stop = group(raw, stop)
                display = label if label.lstrip().startswith(("``", "“")) else raw[start:stop]
                projected.extend((raw[cursor:start], display))
                cursor = stop
        except ParseError:
            projected = [raw]  # Không có bằng chứng cho phép bóc wrapper title.
        quoted = _quoted_bibitem_fields("".join(projected))
        fields.update(quoted)
        if not quoted and len(blocks) >= 2:
            # Springer: Surname, I.: Title. newblock Venue. Colon nằm ngay
            # sau vùng tên đã kiểm tra, không phải DOI/URL hoặc lời dẫn.
            colon = re.fullmatch(r"(.+?\.):\s+(.+)", first_block.strip(), re.S)
            if colon:
                candidate = title_plain(colon[1]) or ""
                person = r"[^\d,:;\\]+,\s*(?:[A-ZÀ-ÖØ-Þ]\s*\.\s*){1,5}"
                if re.fullmatch(person + r"(?:,\s*" + person + r")*", candidate):
                    fields["author"] = colon[1]
                    fields["title"] = colon[2].strip(" .\n")
            # Một title có nhóm em đứng trước liên kết số trang; newblock sau
            # đó là publisher. Không suy từ tên publisher hay citation key.
            emphasized = re.fullmatch(r"(.+?),\s*\{\\em\s+(.+)\},\s*\\href\s*\{[^{}]*\}\s*\{pp?\.\s*[^{}]+\}\.\s*", first_block.strip(), re.S)
            if emphasized:
                fields.update(author=emphasized[1], title=emphasized[2])
        doi = re.search(r"(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)", raw)
        url = re.search(r"\\(?:url|href)\{([^}]+)\}", raw)
        year = _rendered_year(raw, fields.get("title", ""))
        if doi:
            fields["doi"] = doi[1].rstrip(".,")
        if url:
            fields["url"] = url[1]
        if year:
            fields["year"] = year
        if r"\APAC" in raw:
            fields.pop("title", None)
            fields.pop("author", None)
        entry = _entry(key, "misc", fields, raw, "bibitem_conservative")
        if terminal_disambiguation:
            entry["field_methods"] = {"authors": "rendered_author_year_suffix"}
        if dated_title:
            entry["field_methods"] = {"title": "rendered_author_year_title"}
            if not repeated_author:
                entry["field_methods"]["authors"] = "rendered_author_year_title"
        if quoted:
            entry["field_methods"] = {"title": "rendered_quote", "authors": "rendered_quote_prefix"}
        if year:
            entry.setdefault("field_methods", {})["year"] = "rendered_publication_year"
        if r"\bibinfo" in raw:
            # Inline thebibliography can contain the exact same labelled BBL
            # records as a separate file. Reuse its field reader, not a guess.
            _explicit_bibinfo(entry)
            from .bbl_formats import enrich_entry
            entry = enrich_entry(entry)
        if enriched:
            # Inline bibitem dùng cùng gate như BBL riêng; giữ identity trước
            # enrichment vì parser thường gọi trực tiếp nhánh này.
            if "field_evidence" not in entry:
                entry.setdefault("_identity_fields", {field: entry.get(field) for field in FIELDS})
            from .bbl_formats import enrich_entry
            entry = enrich_entry(entry)
        entries.append(entry)
    return entries


def _declared_key(text, pos):
    marker = re.match(r"\s*\\bibitem\b", text[pos:])
    if not marker:
        return None
    pos = skip_space(text, pos + marker.end())
    if text[pos:pos + 1] == "[":
        _, pos = group(text, pos, "[", "]")
    key, _ = group(text, skip_space(text, pos))
    return key


def _bbl_setup(text, *, entry_text=None):
    """Accept bounded style setup without executing it or dropping prose."""
    pos = 0
    noops = set()
    while (pos := skip_space(text, pos)) < len(text):
        if text[pos] != "\\":
            raise ParseError("Unsupported .bbl text outside bibliography items")
        name, pos = command(text, pos)
        if name in {"normalsize", "small", "footnotesize"}:
            continue
        if name == "parskip":
            value = re.match(r"\s*(?:=\s*)?0(?:pt|em|ex)\b", text[pos:])
            if not value:
                raise ParseError("Unsupported .bbl paragraph spacing")
            pos += value.end()
            continue
        if name == "hyphenation":
            value, pos = group(text, pos)
            if not re.fullmatch(r"[A-Za-z\s-]*", value):
                raise ParseError("Unsupported .bbl hyphenation")
            continue
        if name == "definecolor":
            color, pos = group(text, pos)
            model, pos = group(text, pos)
            values, pos = group(text, pos)
            limit = 255 if model == "RGB" else 1
            if (not re.fullmatch(r"[A-Za-z]+", color) or model not in {"rgb", "RGB"}
                    or not re.fullmatch(r"\s*\d+(?:\.\d+)?\s*(?:,\s*\d+(?:\.\d+)?\s*){2}", values)
                    or any(not 0 <= float(v) <= limit for v in values.split(","))):
                raise ParseError("Unsupported .bbl literal color")
            continue
        if name == "newif":
            target, pos = command(text, skip_space(text, pos))
            setting, pos = command(text, skip_space(text, pos))
            if not target.startswith("if") or setting not in {target[2:] + "true", target[2:] + "false"}:
                raise ParseError("Unsupported .bbl boolean declaration")
            continue
        if name == "bibitemdeclare":
            typ, pos = group(text, pos)
            key, pos = group(text, pos)
            if not re.fullmatch(r"[A-Za-z]*", typ) or key != _declared_key(text, pos):
                raise ParseError("Unsupported .bbl item declaration")
            continue
        if name == "@ifundefined":
            target, pos = group(text, pos)
            fallback, pos = group(text, pos)
            existing, pos = group(text, pos)
            expected = re.fullmatch(r"\s*\\newcommand\s*\{\\" + re.escape(target) + r"\}\s*\{(.*)\}\s*", fallback, re.S)
            if (not re.fullmatch(r"[A-Za-z]+", target) or existing.strip() or not expected
                    or not re.fullmatch(r"\\(?:text|mathrm|mathcal|mathfrak|mathbb)\{[A-Za-z]+\}", expected[1])):
                raise ParseError("Unsupported .bbl presentation fallback")
            continue
        if name in {"makeatletter", "makeatother", "relax", "bibcommenthead"}:
            continue
        if name in noops:
            cursor = skip_space(text, pos)
            if text[cursor:cursor + 2] == "{}":
                pos = cursor + 2
            continue
        if name == "itemsep":
            match = re.match(r"\s*=\s*-?\d+(?:\.\d+)?(?:pt|em|ex|mm|cm)\b", text[pos:])
            if not match:
                raise ParseError("Unsupported .bbl itemsep value")
            pos += match.end()
            continue
        if name == "urlstyle":
            style, pos = group(text, skip_space(text, pos))
            if style not in {"rm", "sf", "tt", "same"}:
                raise ParseError("Unsupported .bbl URL style")
            continue
        if name in {"mciteSetBstSublistMode", "mciteSetBstMaxWidthForm",
                    "mciteSetBstSublistLabelBeginEnd", "mciteSetBstMidEndSepPunct"}:
            arity = {"mciteSetBstSublistMode": 1,
                     "mciteSetBstMaxWidthForm": 2,
                     "mciteSetBstSublistLabelBeginEnd": 3,
                     "mciteSetBstMidEndSepPunct": 3}[name]
            arguments = []
            for _ in range(arity):
                argument, pos = group(text, skip_space(text, pos))
                arguments.append(argument)
            allowed = {
                "mciteSetBstSublistMode": {("f",)},
                "mciteSetBstMaxWidthForm": {
                    ("subitem", r"(\alph{mcitesubitemcount})"),
                    ("subitem", r"(\emph{\alph{mcitesubitemcount}})"),
                },
                "mciteSetBstSublistLabelBeginEnd": {
                    (r"\mcitemaxwidthsubitemform\space", r"\relax", r"\relax")
                },
                "mciteSetBstMidEndSepPunct": {
                    (r"\mcitedefaultmidpunct", r"\mcitedefaultendpunct",
                     r"\mcitedefaultseppunct")
                },
            }
            if tuple(arguments) not in allowed[name]:
                raise ParseError("Unsupported .bbl citation-list presentation setup: " + name)
            continue
        if name == "setlength":
            pos = skip_space(text, pos)
            if text[pos:pos + 1] == "{":
                length, pos = group(text, pos)
            else:
                length_name, pos = command(text, pos)
                length = "\\" + length_name
            value, pos = group(text, skip_space(text, pos))
            if (length not in {r"\itemsep", r"\parsep", r"\parskip"}
                    or not re.fullmatch(r"\s*-?\d+(?:\.\d+)?(?:pt|em|ex|mm|cm)(?:\s+(?:plus|minus)\s+\d+(?:\.\d+)?(?:pt|em|ex|mm|cm))*\s*", value)):
                raise ParseError("Unsupported .bbl setlength value")
            continue
        if name == "csname":
            hook = re.match(r"\s*PreBibitemsHook\s*\\endcsname\b", text[pos:])
            if hook:
                pos += hook.end()
                continue
            match = re.match(
                r"\s*(?:url@samestyle|url@rmstyle)\s*\\endcsname\b", text[pos:])
            if not match:
                raise ParseError("Unsupported .bbl setup csname")
            pos += match.end()
            continue
        if name == "def":
            target, pos = command(text, skip_space(text, pos))
            if target in {"lfhook", "soft", "dbar", "No", "removefirstdot"} and entry_text is not None:
                parameters = re.match(r"\s*(?:#[1-9]\s*)*", text[pos:])
                replacement, cursor = group(text, pos + parameters.end())
                presentation(replacement)
                used = re.search(r"\\" + re.escape(target) + r"(?![A-Za-z@])",
                                 text[cursor:] + entry_text)
                if not used and not re.search(r"\\(?:def|gdef|edef|xdef|let|newcommand|renewcommand)\b", replacement):
                    pos = cursor
                    continue
            if target == "endbibitem":
                replacement, pos = group(text, skip_space(text, pos))
                if replacement.strip():
                    raise ParseError("Unsupported .bbl endbibitem definition")
                continue
            if target == "removefirstdot":
                parameters = re.match(r"\s*#1\s*", text[pos:])
                if not parameters:
                    raise ParseError("Unsupported .bbl dot helper parameters")
                replacement, pos = group(text, pos + parameters.end())
                if compact(replacement) != r"\if.#1{}\else#1\fi":
                    raise ParseError("Unsupported .bbl dot helper definition")
                continue
            if target == "No":
                replacement, pos = group(text, pos)
                if compact(replacement) != r"\kern-.25em\lower.2ex\hbox{\char'27}":
                    raise ParseError("Unsupported .bbl number glyph")
                continue
            if target == "safeHref":
                parameters = re.match(r"\s*#1\s*#2\s*#3\s*", text[pos:])
                if not parameters:
                    raise ParseError("Unsupported .bbl safe link parameters")
                replacement, pos = group(text, pos + parameters.end())
                if compact(replacement) != r"\in@{http}{#2}\ifin@\href{#2}{#3}\else\href{#1#2}{#3}\fi":
                    raise ParseError("Unsupported .bbl safe link display")
                continue
            if target == "cprime":
                replacement, pos = group(text, pos)
                if compact(replacement) not in {"$'$", r"\mbox{'}"}:
                    raise ParseError("Unsupported .bbl cprime definition")
                # Static prime glyph only. Keep source occurrences in entry
                # raw/fields; no item boundaries or author/title are discarded.
                continue
            if target == "polhk":
                parameters = re.match(r"\s*#1\s*", text[pos:])
                if not parameters:
                    raise ParseError("Unsupported .bbl accent parameters")
                replacement, pos = group(text, pos + parameters.end())
                if compact(replacement) != r"\setbox0=\hbox{#1}{\ooalign{\hidewidth\lower1.5ex\hbox{`}\hidewidth\crcr\unhbox0}}":
                    raise ParseError("Unsupported .bbl accent definition")
                continue
            if target == "cfudot":
                parameters = re.match(r"\s*#1\s*", text[pos:])
                if not parameters:
                    raise ParseError("Unsupported .bbl accent parameters")
                replacement, pos = group(text, pos + parameters.end())
                if compact(replacement) != compact(CFUDOT):
                    raise ParseError("Unsupported .bbl accent definition")
                continue
            if target.startswith("mn@") or target in {"mndoi", "mndoi@"}:
                brace = text.find("{", pos)
                if brace < 0 or len(text[pos:brace]) > 120:
                    raise ParseError("Malformed .bbl presentation definition")
                replacement, pos = group(text, brace)
                if re.search(r"\\(?:bibitem|harvarditem|entry|input|include)\b|\\(?:begin|end)\s*\{thebibliography\}", replacement):
                    raise ParseError("Structural command in .bbl presentation definition")
                continue
            if target == "gobbledotblock":
                match = re.match(r"\s*,\s*\{\s*\}", text[pos:])
                if not match:
                    raise ParseError("Unsupported .bbl punctuation helper definition")
                pos += match.end()
                continue
            parameters = re.match(r"\s*#1\s*", text[pos:])
            if target not in {"au", "ed", "yr", "at", "jt", "bt", "bvol",
                              "vol", "pg", "publ", "arxiv", "org", "st",
                              "@biblabel"} or not parameters:
                raise ParseError("Unsupported .bbl setup definition: " + target)
            brace = pos + parameters.end()
            replacement, pos = group(text, brace)
            normalized = re.sub(r"\s+", "", replacement)
            if normalized not in {
                    "#1", r"\textit{#1}", r"\textbf{#1}",
                    r"\textsc{#1}", r"\emph{#1}", "#1."}:
                raise ParseError("Unsupported .bbl presentation definition: " + target)
            continue
        if name in {"newcommand", "renewcommand", "providecommand", "DeclareRobustCommand"}:
            pos += int(text[pos:pos + 1] == "*")
            pos = skip_space(text, pos)
            if text[pos:pos + 1] == "{":
                target, pos = group(text, pos)
            else:
                target, pos = command(text, pos)
            if target.lstrip("\\") in {"bibitem", "begin", "end"}:
                raise ParseError("Unsupported .bbl structural command redefinition")
            arguments = []
            for _ in range(2):
                pos = skip_space(text, pos)
                if text[pos:pos + 1] == "[":
                    value, pos = group(text, pos, "[", "]")
                    arguments.append(value)
            replacement, pos = group(text, pos)
            mcite_arities = {
                "mciteSetBstSublistMode": "1",
                "mciteSetBstMaxWidthForm": "2",
                "mciteSetBstSublistLabelBeginEnd": "3",
                "mciteSetBstMidEndSepPunct": "3",
            }
            target_name = target.lstrip("\\")
            if target_name == "nbbststyle":
                if arguments or compact(replacement) != r"\raggedright\small\parskip0pt":
                    raise ParseError("Unsupported .bbl layout style definition")
                noops.add(target_name)
            elif target_name == "bibitemdeclare":
                if arguments != ["2"] or replacement.strip():
                    raise ParseError("Unsupported .bbl item declaration definition")
            elif (not arguments or arguments == ["0"]) and replacement.strip() in ("", r"\relax"):
                noops.add(target_name)
            elif target_name in mcite_arities:
                if arguments != [mcite_arities[target_name]] or replacement.strip():
                    raise ParseError("Unsupported .bbl mcite setup definition: " + target_name)
            elif target_name in {"mciteBstWouldAddEndPuncttrue",
                                 "mciteBstWouldAddEndPunctfalse"}:
                expected = {
                    "mciteBstWouldAddEndPuncttrue": r"\def\EndOfBibitem{\unskip.}",
                    "mciteBstWouldAddEndPunctfalse": r"\let\EndOfBibitem\relax",
                }
                if arguments or re.sub(r"\s+", "", replacement) != expected[target_name]:
                    raise ParseError("Unsupported .bbl mcite punctuation definition")
                noops.add(target_name)
            elif target_name == "natexlab":
                if arguments != ["1"] or replacement.strip() != "#1":
                    raise ParseError("Unsupported .bbl natbib label definition")
                noops.add("natexlab")
        elif name == "let":
            target, pos = command(text, skip_space(text, pos))
            if target in {"bibitem", "begin", "end"}:
                raise ParseError("Unsupported .bbl structural command alias")
            pos = skip_space(text, pos)
            if text[pos:pos + 1] == "=":
                pos = skip_space(text, pos + 1)
            _, pos = command(text, pos)
        elif name == "ifx":
            # Hai nhánh chỉ khai báo display của liên kết, không mang entry.
            link = re.match(
                r"\s*\\(?P<target>href|arxivref|doiref)\s*\\[A-Za-z@]+\s*"
                r"\\newcommand\s*\{\\(?P=target)\}\s*\[2\]\s*", text[pos:])
            if link:
                replacement, cursor = group(text, pos + link.end())
                ending, cursor = command(text, skip_space(text, cursor))
                expected = {"href": "#2",
                            "arxivref": r"\href{http://arxiv.org/abs/#1}{#2}",
                            "doiref": r"\href{http://dx.doi.org/#1}{#2}"}
                if ending != "fi" or compact(replacement) != expected[link["target"]]:
                    raise ParseError("Unsupported .bbl link fallback")
                pos = cursor
                continue
            bysame = re.match(r"\s*\\undefined\s*\\(?P<same>bysame|BySame)\s*\\newcommand\s*\{\\(?P=same)\}\s*", text[pos:])
            if bysame:
                replacement, cursor = group(text, pos + bysame.end())
                ending, cursor = command(text, skip_space(text, cursor))
                if compact(replacement) not in {
                        r"\leavevmode\hboxto\leftmargin{\hrulefill\,\,}",
                        r"\hskip.3em\leavevmode\rule[.5ex]{3em}{.3pt}\hskip0.5em",
                        "\\leavevmode\\rule[.5ex]{3em}{.5pt}\\",
                        r"\leavevmode\hboxto3em{\hrulefill}",
                        r"\leavevmode\hboxto3em{\hrulefill}\,",
                } or ending != "fi":
                    raise ParseError("Unsupported .bbl bysame fallback")
                pos = cursor
                continue
            typography = re.match(
                r"\s*\\undefined\s*\\textsc\s*"
                r"\\newcommand\s*\{\\textsc\}\s*\[1\]\s*\{\{\\sc\s+#1\}\}\s*"
                r"\\newcommand\s*\{\\emph\}\s*\[1\]\s*\{\{\\em\s+#1\\/\}\}\s*"
                r"\\let\\tmpsmall\\small\s*"
                r"\\renewcommand\s*\{\\small\}\s*\{\\tmpsmall\\sc\}\s*\\fi\b", text[pos:])
            if typography:
                pos += typography.end()
                continue
            # ACM/BMC style defaults: only a known presentation helper may be
            # defined if undefined. Neither branch adds/removes bibliography
            # items. We keep item metadata raw instead of executing the helper
            # or assuming whether an external style already defined it.
            target, cursor = command(text, skip_space(text, pos))
            comparator, cursor = command(text, skip_space(text, cursor))
            definition, cursor = command(text, skip_space(text, cursor))
            defined, cursor = command(text, skip_space(text, cursor))
            if (target == "xfnm" and comparator in {"relax", "undefined"}
                    and definition == "def" and defined == "xfnm"):
                match = re.match(r"\s*\[#1\]\s*\{\\unskip,\\space#1\}\s*\\fi\b", text[cursor:])
                if not match:
                    raise ParseError("Unsupported .bbl xfnm definition")
                pos = cursor + match.end()
                continue
            link = re.match(
                r"\s*\\(?P<target>burl|href|doiurl)\s*\\undefined\s*"
                r"\\def\s*\\(?P=target)\s*(?P<args>#1(?:#2)?)\s*", text[pos:])
            if link:
                replacement, stop = group(text, pos + link.end())
                ending, stop = command(text, skip_space(text, stop))
                expected = {"burl": ("#1", r"\href{#1}{\textsf{URL}}"),
                            "href": ("#1#2", "#2"),
                            "doiurl": ("#1", r"\href{#1}{DOI}")}
                if ending == "fi" and (link["args"], compact(replacement)) == expected[link["target"]]:
                    pos = stop
                    continue
            allowed = {"showCODEN", "showDOI", "showISBNx", "showISBNxiii", "showISSN", "showLCCN", "shownote", "showarticletitle", "showURL", "bisbn", "binits", "bauthor", "batitle", "bjtitle", "bvolume", "byear", "bissue", "bfpage", "blpage", "burl", "doiurl", "betal", "binstitute", "binstitutionaled", "bctitle", "beditor", "bpublisher", "bbtitle", "bedition", "bseriesno", "blocation", "bsertitle", "bsnm", "bsuffix", "bparticle", "barticle", "bconfdate", "botherref", "url", "bchapter", "bbook", "bcomment", "oauthor", "citeauthoryear", "endbibitem", "bconflocation", "arxivurl", "adsurl"}
            if comparator != "undefined" or definition != "def" or target != defined or target not in allowed:
                raise ParseError("Unsupported .bbl setup ifx target/definition: " + target)
            brace = text.find("{", cursor)
            if brace < 0 or text[cursor:brace].strip() not in {"", "#1"}:
                raise ParseError("Unsupported .bbl setup ifx parameters: " + target)
            replacement, cursor = group(text, brace)
            safe_link = re.fullmatch(r"\\safeHref\{https?://[^{}\s]+/\}\{#1\}\{(?:ADS|arXiv)\}", compact(replacement))
            if target in {"adsurl", "arxivurl"} and safe_link:
                ending, cursor = command(text, skip_space(text, cursor))
                if ending != "fi":
                    raise ParseError("Unsupported .bbl safe link branch")
                pos = cursor
                continue
            commands = set(re.findall(r"\\([A-Za-z@]+)", replacement))
            if not commands <= {"relax", "unskip", "textbf", "textit", "textsf", "url", "burl"} or re.search(r"#(?!1)|[{}]", re.sub(r"\{[^{}]*\}", "", replacement)):
                raise ParseError("Unsupported .bbl setup ifx replacement: " + target)
            terminator, cursor = command(text, skip_space(text, cursor))
            if terminator != "fi":
                raise ParseError("Unsupported .bbl setup ifx branch: " + target)
            pos = cursor
        elif name == "@ifxundefined":
            target, cursor = command(text, skip_space(text, pos))
            if target == "pdfoutput":
                selector1, cursor = group(text, cursor)
                selector2, cursor = group(text, cursor)
                if compact(selector1) != r"\@firstoftwo" or compact(selector2) != r"\@ifnum{\z@=\pdfoutput}{\@firstoftwo}{\@secondoftwo}":
                    raise ParseError("Unsupported .bbl PDF selector")
            elif target != "urlstyle":
                raise ParseError("Unsupported .bbl undefined selector")
            for _ in range(2):
                branch, cursor = group(text, cursor)
                definitions = re.findall(r"\\providecommand\s*\\([A-Za-z@]+)", branch)
                allowed = {"@@startlink", "@@endlink"} if target == "pdfoutput" else {"doi"}
                if not definitions or not set(definitions) <= allowed:
                    raise ParseError("Unsupported .bbl link fallback")
                presentation(branch)
                _bbl_setup(branch)
            pos = cursor
        elif name == "expandafter":
            fallback = re.match(r"\s*\\ifx\s*\\csname\s+(?P<target>urlpdf|arxiv|doi|href|burlalt)\s*\\endcsname\s*\\relax\s*\\def\s*\\(?P=target)", text[pos:])
            if fallback:
                cursor = pos + fallback.end()
                parameters = re.match(r"\s*((?:#\d\s*)*)", text[cursor:])
                replacement, cursor = group(text, cursor + parameters.end())
                ending, cursor = command(text, skip_space(text, cursor))
                expected = {
                    "urlpdf": ("#1", r"\url{#1}"),
                    "arxiv": ("#1", r"\burlalt{arXiv:#1}{http://arxiv.org/abs/#1}"),
                    "doi": ("#1", r"\burlalt{doi:#1}{http://dx.doi.org/#1}"),
                    "href": ("#1#2", "#2"),
                    "burlalt": ("#1#2", r"\href{#2}{#1}"),
                }
                actual = (compact(parameters[1]), compact(replacement))
                alternatives = {expected[fallback['target']]}
                if fallback['target'] == "doi":
                    alternatives.add(("#1", r"\burlalt{#1}{http://dx.doi.org/#1}"))
                if ending == "fi" and actual in alternatives:
                    pos = cursor
                    continue
            # Standard natbib URL-style guard. Both branches only define DOI
            # presentation; neither changes which references/items exist.
            identity = re.match(r"\s*\\ifx\s*\\csname\s+(?P<identity>natexlab|bibnamefont|bibfnamefont|citenamefont)\\endcsname\s*\\relax\s*\\def\s*\\(?P=identity)\s*#1\s*\{#1\}\s*\\fi\b", text[pos:])
            if identity:
                pos += identity.end()
                continue
            style_guard = re.match(
                r"\s*\\ifx\s*\\csname\s+urlstyle\\endcsname\s*\\relax"
                r"(.*?)\\else(.*?)\\fi\b", text[pos:], re.S)
            if style_guard and all(re.fullmatch(
                    r"\s*(?:\\urlstyle\{(?:rm|sf|tt|same)\}\s*)?",
                    branch) for branch in style_guard.groups()):
                pos += style_guard.end()
                continue
            href_guard = re.match(
                r"\s*\\ifx\s*\\csname\s+href\\endcsname\s*\\relax"
                r"(.*?)\\else(.*?)\\fi\b", text[pos:], re.S)
            if href_guard:
                branches = tuple(re.sub(r"\s+", "", branch)
                                 for branch in href_guard.groups())
                expected = (
                    r"\DeclareUrlCommand\doi{\urlstyle{rm}}\def\eprint#1#2{#2}",
                    r"\def\doi#1{\href{https://doi.org/#1}{\nolinkurl{#1}}}\let\eprint\href",
                )
                if branches == expected:
                    pos += href_guard.end()
                    continue
            guard = re.match(r"\s*\\ifx\s*\\csname\s+urlstyle\\endcsname\s*\\relax(.*?)\\else(.*?)\\fi\b",
                             text[pos:], re.S)
            if not guard:
                # IOP-generated URL fallbacks only affect presentation. Exact
                # patterns exclude structural changes or conditional items.
                literal = re.match(
                    r"\s*\\ifx\s*\\csname\s+url\\endcsname\s*\\relax\s*"
                        r"\\def\s*\\url\s*#1\s*\{(?:\{\\tt\s+#1\}|\\texttt\s*\{#1\}|\\burl\s*\{#1\})\}\s*\\fi\b", text[pos:])
                prefix = re.match(
                    r"\s*\\ifx\s*\\csname\s+urlprefix\\endcsname\s*\\relax\s*"
                        r"\\def\s*\\urlprefix\s*\{(?:URL: |URL |Available at |)\}\s*\\fi\b", text[pos:])
                doi_prefix = re.match(
                    r"\s*\\ifx\s*\\csname\s+doiprefix\\endcsname\s*\\relax\s*"
                    r"\\def\s*\\doiprefix\s*\{(?:DOI: |DOI | )\}\s*\\fi\b", text[pos:])
                href = re.match(
                    r"\s*\\ifx\s*\\csname\s+href\\endcsname\s*\\relax\s*"
                    r"\\def\s*\\href\s*#1\s*#2\s*\{#2\}\s*"
                    r"\\def\s*\\path\s*#1\s*\{#1\}\s*\\fi\b", text[pos:])
                if literal or prefix or doi_prefix or href:
                    pos += (literal or prefix or doi_prefix or href).end()
                    continue
                raise ParseError("Unsupported .bbl setup conditional")
            for branch in guard.group(1, 2):
                if not re.match(r"\s*\\providecommand\s*\{\\doi\}", branch):
                    raise ParseError("Unsupported .bbl URL setup branch")
                _bbl_setup(branch)
            pos += guard.end()
        else:
            raise ParseError(f"Unsupported .bbl setup command: \\{name}")


def _explicit_bibinfo(entry):
    """Only labelled REVTeX fields; unknown name macros remain raw, not guessed."""
    values = {}
    for match in re.finditer(r"\\bibinfo\b", entry["raw"]):
        field, pos = group(entry["raw"], match.end())
        value, _ = group(entry["raw"], pos)
        values.setdefault(field.strip(), []).append(value)
    for field in ("title", "journal", "year"):
        if field in values:
            reader = title_plain if field == "title" else plain
            distinct = list(dict.fromkeys(reader(v) for v in values[field]))
            if len(distinct) != 1:
                raise ParseError(f"Conflicting labelled .bbl field: {entry['key']}.{field}")
            value = distinct[0]
            if value and re.search(r"\\(?:if[a-zA-Z]*|else|fi)\b", value):
                value = None  # Keep unresolved conditional metadata only in raw.
            entry[field] = (int(value) if value and re.fullmatch(r"\d{4}", value) else None) if field == "year" else value
            entry["fields"][field] = values[field][0]
    if "author" in values:
        names = []
        for value in values["author"]:
            # Chỉ nhận cặp accent toán/text biểu diễn cùng một chữ. Không
            # chọn tùy tiện một tên giữa hai nhánh có nội dung khác nhau.
            cursor = 0
            while (mode := re.search(r"\\ifmmode\b", value[cursor:])):
                start = cursor + mode.start()
                left, right, stop = mode_branches(value, cursor + mode.end())
                math_glyph = re.fullmatch(r"\s*~?\s*\\check\s*\{([A-Za-z])\}\s*", left)
                text_glyph = re.fullmatch(r"\s*\\v\s*\{([A-Za-z])\}\s*", right)
                if not math_glyph or not text_glyph or math_glyph[1] != text_glyph[1]:
                    break
                value = value[:start] + right.strip() + value[stop:]
                cursor = start + len(right.strip())
            if re.search(r"\\(?:if[A-Za-z]*|else|fi)\b", value):
                names.append(None)
                continue
            if (len(re.findall(r"\\surnamestart\b", value)) == 1
                    and len(re.findall(r"\\surnameend\b", value)) == 1
                    and value.find(r"\surnamestart") < value.find(r"\surnameend")):
                value = re.sub(r"\\(?:surnamestart|surnameend)\b", "", value)
            value = re.sub(r"\\(?:bibfnamefont|bibnamefont|citenamefont)\b", "", value)
            value = re.sub(r"\\\s", " ", value)
            rendered = title_plain(value)
            prose = re.sub(r"\$[^$]*\$", "", rendered or "")
            names.append(rendered if rendered and "\\" not in prose else None)
        entry["authors"] = [name for name in names if name] or None
        if not all(names):
            entry["empty_author_labels"] = sum(name is None for name in names)
        entry["fields"]["author"] = " and ".join(values["author"])


def _bbl_comments(text, *, biber_verbatim=False):
    """Protect data literals before TeX comment handling.

    Format probes also protect Biber's line-verbatim grammar. The default
    remains the rendered-BBL reader; no caller's original source is changed.
    """
    if "\x00" in text:
        raise ParseError("NUL in .bbl source")
    protected, out, pos = [], [], 0
    while pos < len(text):
        if text[pos] == "%":
            end = text.find("\n", pos)
            end = len(text) if end < 0 else end + 1
            out.append(text[pos:end])
            pos = end
        elif text[pos] == "\\":
            if biber_verbatim:
                literal = re.match(
                    r"\\verb\{[A-Za-z][A-Za-z0-9_-]*\}[\s\S]*?\\endverb\b",
                    text[pos:],
                )
                if literal:
                    out.append(f"\x00{len(protected)}\x00")
                    protected.append(literal[0])
                    pos += literal.end()
                    continue
            name, end = command(text, pos)
            start = skip_space(text, end)
            if name in {"url", "href", "path", "doi"} and text[start:start + 1] == "{":
                _, end = group(text, start)
                out.append(f"\x00{len(protected)}\x00")
                protected.append(text[pos:end])
            else:
                out.append(text[pos:end])
            pos = end
        else:
            out.append(text[pos])
            pos += 1
    result = strip_comments("".join(out))
    for number, original in enumerate(protected):
        result = result.replace(f"\x00{number}\x00", original)
    return result


def _normalize_mcite_wrapper(text: str) -> str:
    """Normalize the exact static mcite alias used for thebibliography."""
    text = _bbl_comments(text)
    start_alias = re.compile(
        r"\\providecommand\s*\*?\s*(?:\{\s*\\mcitethebibliography\s*\}|\\mcitethebibliography)\s*\{\s*\\thebibliography\s*\}"
    )
    end_alias = re.compile(
        r"\\csname\s*@ifundefined\s*\\endcsname\s*"
        r"\{\s*endmcitethebibliography\s*\}\s*"
        r"\{\s*\\let\s*\\endmcitethebibliography\s*\\endthebibliography\s*\}\s*\{\s*\}"
    )
    starts, ends = list(start_alias.finditer(text)), list(end_alias.finditer(text))
    begin_envs = list(re.finditer(r"\\begin\s*\{mcitethebibliography\}", text))
    end_envs = list(re.finditer(r"\\end\s*\{mcitethebibliography\}", text))
    if not (len(starts) == len(ends) == len(begin_envs) == len(end_envs) == 1):
        raise ParseError("Unsupported .bbl mcite bibliography wrapper")
    if not (starts[0].start() < ends[0].start() < begin_envs[0].start() < end_envs[0].start()):
        raise ParseError("Unsupported .bbl mcite bibliography wrapper order")
    text = start_alias.sub("", text, count=1)
    text = end_alias.sub("", text, count=1)
    text = re.sub(r"\\begin\s*\{mcitethebibliography\}", r"\\begin{thebibliography}", text, count=1)
    text = re.sub(r"\\end\s*\{mcitethebibliography\}", r"\\end{thebibliography}", text, count=1)
    return text


def _bbl_format(text: str) -> str | None:
    """Select the existing reader without lexing another producer's grammar.

    This is only dispatch evidence; the selected reader must still validate
    the complete input. Keep the same precedence for specialized formats.
    Probe comments only after shielding Biber data from the inline lexer;
    commented producer markers are not evidence of another format.
    """
    text = _bbl_comments(text, biber_verbatim=True)
    if re.match(r"\s*@[A-Za-z]+\s*[{(]", text):
        return "bibtex_data"
    if re.match(r"\s*\\bib\s*\{", text):
        return "amsrefs"
    if re.search(r"\\begin\s*\{bibdiv\}", text):
        return "amsrefs"
    if re.search(r"\\harvarditem\b", text):
        return "harvard"
    if "mcitethebibliography" in text or "endmcitethebibliography" in text:
        return "mcite"
    if (re.search(r"\\(?:refsection|datalist)\b", text)
            and re.search(r"\\entry\b", text)):
        return "biblatex"
    if re.search(r"\\begin\s*\{thebibliography\}", text):
        return "thebibliography"
    return None


def parse_bbl(text: str | bytes, *, enriched: bool = False,
              allow_missing_global: bool = False) -> list[dict]:
    """Đọc BBL; đầu vào bytes giữ encoding và hash trong provenance từng mục."""
    from .bbl_static import decode_bbl

    if isinstance(text, bytes):
        source, encoding = decode_bbl(text)
        entries = _parse_bbl_text(source, enriched=enriched, allow_missing_global=allow_missing_global)
        for entry in entries:
            entry["source_provenance"] = {
                "encoding": encoding, "sha256": hashlib.sha256(text).hexdigest()}
        return _resolve_bysame(entries, enriched=enriched)
    return _resolve_bysame(_parse_bbl_text(text, enriched=enriched, allow_missing_global=allow_missing_global), enriched=enriched)


def _resolve_bysame(entries, *, enriched):
    """Chỉ tái dùng tác giả hoàn chỉnh của mục liền trước trong cùng danh sách."""
    from .bbl_formats import enrich_entry

    previous = None
    for entry in entries:
        repeated = re.match(r"\s*\\(?:bysame|BySame)\b", entry["raw"])
        if repeated and entry["provider"] == "bibitem_conservative":
            entry.setdefault("_identity_fields", {field: entry.get(field) for field in FIELDS})
            entry["authors"] = None
            proof = (enrich_entry(dict(previous, fields=dict(previous["fields"])))
                     if previous is not None else None)
            names = proof.get("authors") if proof else None
            if (names and proof["field_evidence"]["authors"]["complete"]
                    and all(not re.search(r"\\|\d|\bet\s*al\b", name, re.I) for name in names)):
                entry["authors"] = list(names)
                entry.setdefault("field_methods", {})["authors"] = "bysame_previous_entry"
                if enriched:
                    entry["field_evidence"]["authors"] = dict(
                        value=list(names), method="bysame_previous_entry", complete=True,
                        source={"previous_key": previous["key"], "raw": previous["raw"]})
            elif enriched:
                entry["field_evidence"]["authors"] = dict(
                    value=None, method="missing", complete=False, source="bysame without complete predecessor")
        previous = entry
    return entries


def _parse_bbl_text(text: str, *, enriched: bool = False,
                    allow_missing_global: bool = False) -> list[dict]:
    """Read one static thebibliography list; never execute .bbl control code."""
    from .bbl_formats import enrich_entry, parse_amsrefs, parse_harvard

    format_name = _bbl_format(text)
    if format_name == "bibtex_data":
        # BBL có phần mở rộng khác nhưng toàn nội dung là dữ liệu BibTeX.
        cursor = 0
        while (cursor := skip_space(text, cursor)) < len(text):
            if text[cursor] == "%":
                stop = text.find("\n", cursor)
                cursor = len(text) if stop < 0 else stop + 1
                continue
            header = re.match(r"@[A-Za-z]+\s*([{(])", text[cursor:])
            if not header:
                raise ParseError("Unsupported content after BibTeX BBL data")
            opening = cursor + header.end() - 1
            value, cursor = group(text, opening, header[1], "}" if header[1] == "{" else ")")
            if re.match(r"@preamble\b", text[opening - header.end() + 1:], re.I):
                presentation(value)
        entries = parse_bibtex(text)
        return [enrich_entry(entry) for entry in entries] if enriched else entries
    if format_name == "amsrefs":
        entries = parse_amsrefs(text)
        return [enrich_entry(entry) for entry in entries] if enriched else entries
    if format_name == "harvard":
        entries = parse_harvard(text)
        return [enrich_entry(entry) for entry in entries] if enriched else entries
    if format_name == "mcite":
        text = _normalize_mcite_wrapper(text)
        format_name = _bbl_format(text)
    if format_name == "biblatex":
        from .biblatex import parse_biblatex
        entries = parse_biblatex(text, allow_missing_global=allow_missing_global)
        return [enrich_entry(entry) for entry in entries] if enriched else entries
    if format_name != "thebibliography":
        raise ParseError("Unsupported .bbl format: expected one thebibliography; BibLaTeX entry format is not supported")
    text = _bbl_comments(text)
    starts = list(re.finditer(r"\\begin\s*\{thebibliography\}", text))
    if len(starts) != 1:
        raise ParseError("Unsupported .bbl format: expected one thebibliography; BibLaTeX entry format is not supported")
    match = starts[0]
    _, pos = group(text, match.end())
    raw, end = environment(text, pos, "thebibliography")
    prefix, suffix = text[:match.start()], text[end:]
    # JHEP's static wrapper scopes raggedright around the whole bibliography.
    # Match BOTH boundaries and this exact layout payload; do not erase an
    # arbitrary group or allow setup definitions to leak outside their scope.
    wrapper = re.search(r"\\begingroup\s*(?:\\raggedright|\\makeatletter\s*\\NAT@force@numbers\s*\\makeatother)\s*$", prefix)
    if wrapper:
        if not re.fullmatch(r"\s*\\endgroup\s*(?:\\endinput\s*)?", suffix):
            raise ParseError("Unbalanced/unsupported .bbl bibliography layout group")
        prefix, suffix = prefix[:wrapper.start()], ""
    _bbl_setup(prefix, entry_text=raw)
    if suffix.strip() not in ("", r"\endinput"):
        raise ParseError("Unsupported .bbl content after thebibliography")
    for declaration in re.finditer(r"\\bibitemdeclare\s*\{([A-Za-z]*)\}\s*\{([^{}]+)\}", raw):
        if _declared_key(raw, declaration.end()) != declaration[2]:
            raise ParseError("Mismatched .bbl item declaration")
    markers = _top_level_bibitems(raw)
    setup = raw[:markers[0][0]] if markers else raw
    setup = re.sub(r"\\bibitemdeclare\s*\{[A-Za-z]*\}\s*\{[^{}]+\}\s*$", "", setup)
    _bbl_setup(setup, entry_text=raw[len(setup):])
    entries = parse_bibitems(raw)
    if len(markers) != len(entries):
        raise ParseError("Unsupported or malformed .bbl bibitem label/key")
    if markers:
        # A conditional inside an author/accent argument remains opaque metadata.
        # A top-level conditional could hide/add whole items and is rejected.
        depth, cursor = 0, markers[0][0]
        forbidden = {"if", "ifx", "ifnum", "ifdefined", "iffalse", "iftrue", "ifmmode",
                     "ifdim", "ifcat", "ifodd", "ifcase", "ifhmode", "ifvmode", "ifcsname",
                     "else", "fi", "input", "include", "def", "gdef", "newcommand", "renewcommand"}
        while cursor < len(raw):
            if raw[cursor] == "\\":
                name, cursor = command(raw, cursor)
                if name == "bibitem" and depth == 0:
                    cursor = skip_space(raw, cursor)
                    if raw[cursor:cursor + 1] == "[":
                        _, cursor = group(raw, cursor, "[", "]")
                    _, cursor = group(raw, cursor)
                elif name == "ifmmode" and depth == 0:
                    _, _, cursor = mode_branches(raw, cursor)
                elif (name in forbidden or name.startswith("if")) and depth == 0:
                    raise ParseError("Unsupported conditional/dynamic .bbl bibliography items")
            else:
                depth += int(raw[cursor] == "{") - int(raw[cursor] == "}")
                if depth < 0:
                    raise ParseError("Unbalanced .bbl item braces")
                cursor += 1
        if depth:
            raise ParseError("Unbalanced .bbl item braces")
    for entry in entries:
        if not entry["key"] or re.search(r"[\s{}\\]", entry["key"]):
            raise ParseError("Unsafe/empty .bbl citation key")
        if r"\bibinfo" in entry["raw"]:
            _explicit_bibinfo(entry)
    pdi_macros = bool(re.search(r"\\def\s*\\au\s*#1", text)
                      and re.search(r"\\def\s*\\at\s*#1", text))
    return [enrich_entry(entry, pdi_macros=pdi_macros) for entry in entries] if enriched else entries


def _norm(value):
    return re.sub(r"\W+", "", unicodedata.normalize("NFKC", value or "").casefold())


def _same(left, right):
    left_fields = left.get("_identity_fields", left)
    right_fields = right.get("_identity_fields", right)
    ld, rd = _norm(left_fields["doi"]), _norm(right_fields["doi"])
    if ld and rd:
        return ld == rd
    if (left_fields["title"] and right_fields["title"]
            and left_fields["authors"] and right_fields["authors"]):
        return (_norm(left_fields["title"]) == _norm(right_fields["title"])
                and _norm(" ".join(left_fields["authors"])) == _norm(" ".join(right_fields["authors"])))
    return left["provider"] == right["provider"] and normalize(left["raw"]) == normalize(right["raw"])


def unify(arxiv_id, per_version):
    """Stable first key, field union, explicit conflicts and per-version aliases."""
    canonical, aliases, conflicts = [], {}, []
    for version, entries in per_version.items():
        amap = aliases[version] = {}
        for e in entries:
            found = next((c for c in canonical if _same(c, e)), None)
            if found is None:
                found = dict(e)
                used = {c["key"] for c in canonical}
                if found["key"] in used:
                    found["key"] += "__" + hashlib.sha256(e["raw"].encode()).hexdigest()[:10]
                canonical.append(found)
            else:
                # Trường bổ sung không được đổi identity/alias của bản success.
                # Vẫn union bằng chứng cũ để các lần ghép tiếp theo giữ hành vi nền.
                if "_identity_fields" in found or "_identity_fields" in e:
                    identity = dict(found.get("_identity_fields", {
                        field: found[field] for field in FIELDS}))
                    observed = e.get("_identity_fields", e)
                    for field in FIELDS:
                        if identity[field] is None:
                            identity[field] = observed[field]
                    found["_identity_fields"] = identity
                for field in FIELDS:
                    if found[field] is None:
                        found[field] = e[field]
                    elif e[field] is not None and found[field] != e[field]:
                        conflicts.append(dict(citation_key=found["key"], field=field,
                                              kept=found[field], observed=e[field], version=version))
            if e["key"] in amap and amap[e["key"]] != found["key"]:
                raise ParseError(f"Ambiguous citation key within {version}: {e['key']}")
            amap[e["key"]] = found["key"]
    rows = [dict(arxiv_id=arxiv_id, citation_key=e["key"], entry_type=e["entry_type"],
                 **{f: e[f] for f in FIELDS}) for e in canonical]
    return rows, aliases, conflicts
