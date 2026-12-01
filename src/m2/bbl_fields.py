"""Chuẩn hóa trường, bằng chứng trích xuất và cổng precision."""
from __future__ import annotations

import re
import unicodedata
from .latex import ParseError, command, group, normalize, skip_space
from .bbl_static import mode_branches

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


def _quoted_bibitem_fields(raw: str) -> dict:
    """Nhận title có dấu nháy và venue tách biệt; không suy từ citation key."""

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
# Danh sách cổng precision chốt từ eval R5/R6 (gold_r5); không tự học từ dữ liệu vận hành.
# Ngưỡng cổng: tắt method nền nếu holdout precision < 0.95; chỉ bật method mới khi
# dev & holdout precision >= 0.97 và support holdout >= 30.
PRECISION_GATE_TABLE: dict[tuple[str, str], dict[str, object]] = {
    # --- Đã bật (R6_ENABLED_METHODS) ---
    ("authors", "authors_astro_year"): {
        "status": "enabled", "reason": "dev 0.9925 & holdout >= 0.97 (n >= 30)",
        "holdout_precision": 1.0000, "holdout_support": "341/341",
    },
    ("authors", "authors_lncs_colon"): {
        "status": "enabled", "reason": "dev 0.9912 & holdout >= 0.97 (n >= 30)",
        "holdout_precision": 1.0000, "holdout_support": "72/72",
    },
    ("authors", "authors_scoped_bibinfo"): {
        "status": "enabled", "reason": "dev 0.9988 & holdout >= 0.97 (n >= 30)",
        "holdout_precision": 0.9932, "holdout_support": "870/876",
    },
    ("authors", "authors_verified_newblock"): {
        "status": "enabled", "reason": "dev 0.9945 & holdout >= 0.97 (n >= 30)",
        "holdout_precision": 0.9940, "holdout_support": "3639/3661",
    },
    ("authors", "authors_verified_quote"): {
        "status": "enabled", "reason": "dev 0.9939 & holdout >= 0.97 (n >= 30)",
        "holdout_precision": 0.9967, "holdout_support": "1203/1207",
    },
    # --- Đã tắt xuất (R6_SUPPRESSED_METHODS; giữ ở field_evidence) ---
    ("authors", "apa_author_environment"): {
        "status": "suppressed", "reason": "holdout_precision_below_0.95",
        "holdout_precision": 0.8932, "holdout_support": "92/103",
    },
    ("authors", "rendered_list"): {
        "status": "suppressed", "reason": "holdout_precision_below_0.95",
        "holdout_precision": 0.9179, "holdout_support": "2931/3193",
    },
    ("authors", "rendered_newblock"): {
        "status": "suppressed", "reason": "holdout_precision_below_0.95",
        "holdout_precision": 0.5126, "holdout_support": "875/1707",
    },
    ("authors", "rendered_quote_prefix"): {
        "status": "suppressed", "reason": "holdout_precision_below_0.95",
        "holdout_precision": 0.9092, "holdout_support": "1321/1453",
    },
    ("authors", "rendered_truncated_list"): {
        "status": "suppressed", "reason": "holdout_precision_below_0.95",
        "holdout_precision": 0.9323, "holdout_support": "496/532",
    },
    # --- Ứng viên tắt mặc định (chỉ kích hoạt khi kiểm chứng; không ghi đè) ---
    ("authors", "authors_elsarticle_comma"): {
        "status": "disabled", "reason": "dev 0.6462 & holdout 0.9615 < 0.97",
        "holdout_precision": 0.9615, "holdout_support": "175/182",
    },
    ("authors", "authors_enquote_prefix"): {
        "status": "disabled", "reason": "holdout support 0 < 30",
        "holdout_precision": None, "holdout_support": "0/0",
    },
    ("entry_type", "type_booktitle_publisher"): {
        "status": "disabled", "reason": "holdout 0.9583 < 0.97 & support 24 < 30",
        "holdout_precision": 0.9583, "holdout_support": "23/24",
    },
    ("entry_type", "type_eprint_only"): {
        "status": "disabled", "reason": "dev/holdout precision 0.0 < 0.97",
        "holdout_precision": 0.0000, "holdout_support": "0/31",
    },
    ("entry_type", "type_school_thesis"): {
        "status": "disabled", "reason": "holdout support 14 < 30",
        "holdout_precision": 1.0000, "holdout_support": "14/14",
    },
    ("title", "title_acm_book"): {
        "status": "disabled", "reason": "dev 0.7419 < 0.97 & support 18 < 30",
        "holdout_precision": 1.0000, "holdout_support": "18/18",
    },
    ("title", "title_astro_year"): {
        "status": "disabled", "reason": "dev/holdout precision 0.0 < 0.97",
        "holdout_precision": 0.0000, "holdout_support": "0/13",
    },
    ("title", "title_elsarticle_comma"): {
        "status": "disabled", "reason": "dev 0.6615 & holdout 0.9396 < 0.97",
        "holdout_precision": 0.9396, "holdout_support": "171/182",
    },
    ("title", "title_enquote"): {
        "status": "disabled", "reason": "holdout support 0 < 30",
        "holdout_precision": None, "holdout_support": "0/0",
    },
    ("title", "title_lncs_colon"): {
        "status": "disabled", "reason": "dev 0.9676 & holdout 0.9583 < 0.97",
        "holdout_precision": 0.9583, "holdout_support": "69/72",
    },
    ("title", "title_verified_newblock"): {
        "status": "disabled", "reason": "redundant with retained rendered_newblock (0.9862)",
        "holdout_precision": 0.9979, "holdout_support": "3351/3358",
    },
}
R6_ENABLED_METHODS: frozenset[tuple[str, str]] = frozenset(
    key for key, meta in PRECISION_GATE_TABLE.items() if meta["status"] == "enabled"
)
R6_SUPPRESSED_METHODS: frozenset[tuple[str, str]] = frozenset(
    key for key, meta in PRECISION_GATE_TABLE.items() if meta["status"] == "suppressed"
)



def _command_values(text: str, name: str) -> list[str]:
    values = []
    for match in re.finditer(r"\\" + re.escape(name) + r"\b", text):
        position = skip_space(text, match.end())
        if text[position:position + 1] == "{":
            value, _ = group(text, position)
            values.append(value)
    return values


def _comma_parts(text: str) -> list[str]:
    """Split rendered citation commas outside balanced TeX groups."""
    parts, start, depth, cursor = [], 0, 0, 0
    while cursor < len(text):
        if text[cursor] == "\\":
            cursor += 2
            continue
        if text[cursor] == "{":
            depth += 1
        elif text[cursor] == "}":
            depth -= 1
        elif text[cursor] == "," and depth == 0:
            parts.append(text[start:cursor].strip())
            start = cursor + 1
        cursor += 1
    parts.append(text[start:].strip())
    return parts


def _initial_author(value: str) -> bool:

    value = plain(value) or ""
    return bool(re.fullmatch(
        r"(?:[A-Z](?:\.-[A-Z])?\.\s*){1,4}(?:[a-z]{2,4}\s+)?[A-Z][\w\\'\"-]+(?:\s+[A-Z][\w\\'\"-]+){0,2}",
        value))


def _style_title_fields(raw: str) -> dict:
    """Chỉ nhận ranh giới title đã đạt ngưỡng trên tập vàng cố định."""

    def people(prefix):
        text = title_plain(prefix) or ""
        text = text.replace(r"\&", "&").strip(" ,;")
        initial = r"(?:[A-ZÀ-ÖØ-Þ](?:\.-[A-ZÀ-ÖØ-Þ])?\.\s*){1,6}"
        surname = (r"(?:[a-zà-öø-ÿ]+\s+){0,3}[A-ZÀ-ÖØ-Þ][^\W\d_]*"
                   r"(?:[’'\-][^\W\d_]+)*(?:\s+[A-ZÀ-ÖØ-Þ][^\W\d_]+){0,2}")
        pattern = initial + surname
        matches = list(re.finditer(pattern, text))
        residue = re.sub(pattern, "", text)
        if matches and re.fullmatch(r"(?:\s|,|;|\.|\band\b|&)*", residue):
            return [match[0].strip() for match in matches]
        return None

    if r"\bibinfo" in raw:
        return {}
    emphasis = re.search(r"\\emph\s*\{", raw)
    if emphasis:
        try:
            names = people(raw[:emphasis.start()])
            title, stop = group(raw, emphasis.end() - 1)
            display = title_plain(title) or ""
        except ParseError:
            return {}  # Wrapper chưa hoàn chỉnh không phải ranh giới trường.
        if (names and re.match(r"\s*,", raw[stop:])
                and not re.search(r"(?i)et\s*al", display)):
            return {"title": (display.strip(" .,"), "title_ams_emph", title),
                    "authors": (names, "authors_ams_prefix", raw[:emphasis.start()])}
    return {}


def _rendered_people(prefix: str) -> tuple[list[str] | None, bool]:
    """Đọc toàn vùng tên, không chấp nhận phần dư là title/năm/venue."""
    text = title_plain(prefix) or ''
    if '\\' in text or re.search(r'\d', text):
        return None, False
    cut = bool(re.search(r'(?i)\bet\s+al\.?|\bothers\b', text))
    text = re.sub(r'(?i)[,;]?\s*(?:et\s+al\.?|others)\s*$', '', text).strip(' ,;')
    initial = r'(?:[A-ZÀ-ÖØ-Þ]\.(?:\s*[-]?\s*)?){1,6}'
    word = r"[^\W\d_]+(?:[’'\-][^\W\d_]+)*"
    surname = word + r'(?:\s+' + word + r'){0,4}'
    inverted = surname + r',\s*' + initial
    matches = list(re.finditer(inverted, text))
    if matches and re.fullmatch(r'[\s,;.]*|(?:\s|,|;|\band\b|&)*', re.sub(inverted, '', text)):
        return [re.sub(r'^and\s+', '', m[0].strip()) for m in matches], cut
    parts = [part.rstrip('.') for part in re.split(r'\s*(?:[,;]\s*(?:and\s+)?|\band\b|&)\s*', text)]
    natural = r'(?:' + initial + r'|' + word + r'\s+)' + surname
    if parts and all(re.fullmatch(natural, part) for part in parts):
        return parts, cut
    return None, cut


def _r6_candidate_fields(raw: str) -> dict:
    """Ứng viên chưa tự động bật; mỗi cặp field/method cần qua gate dev/holdout."""
    result = {}

    def put(field, value, method, source):
        if value:
            result[field] = (value, method, source)

    quote = re.search(r'\\enquote\s*\{', raw)
    if quote and r'\bibinfo' not in raw:
        title, stop = group(raw, quote.end() - 1)
        prefix = re.sub(r'\\newblock\b\s*$', '', raw[:quote.start()])
        names, cut = _rendered_people(prefix)
        suffix = raw[stop:]
        linked = re.match(r'\s*[,\.]?\s*\\href\s*\{', suffix)
        if linked:
            _, cursor = group(suffix, linked.end() - 1)
            display, cursor = group(suffix, skip_space(suffix, cursor))
            suffix = display + suffix[cursor:]
        if names and re.match(r'\s*[,\.]?\s*(?:\\newblock\b\s*)?(?:\\(?:emph|textit)|\{\\(?:em|it)\b|in\b)', suffix, re.I):
            put('title', title_plain(title), 'title_enquote', title)
            put('authors', names, 'authors_enquote_prefix', raw[:quote.start()])
    colon = re.match(r'\s*(.+?\.):\s+(.+)', raw, re.S)
    if colon and r'\bibinfo' not in raw:
        names, cut = _rendered_people(colon[1])
        remainder = re.split(r'\\newblock\b', colon[2], maxsplit=1)
        boundary = re.search(r'\.\s+(?=[A-Z{\\])', remainder[0]) if len(remainder) == 1 else None
        title = remainder[0][:boundary.start()] if boundary else remainder[0] if len(remainder) > 1 else None
        if names and title:
            put('title', title_plain(title.strip(' .')), 'title_lncs_colon', title)
            put('authors', names, 'authors_lncs_colon', colon[1])
    astro = re.match(r'\s*(.+?)\s+((?:18|19|20)\d{2})[a-z]?,\s+(.+)', raw, re.S)
    if astro and r'\bibinfo' not in raw:
        names, cut = _rendered_people(astro[1])
        parts = _comma_parts(astro[3])
        if names:
            put('authors', names, 'authors_astro_year', astro[1])
            if len(parts) >= 3 and len(parts[0].split()) >= 4 and not re.search(r'\d', parts[0]):
                put('title', title_plain(parts[0]), 'title_astro_year', parts[0])
    parts = _comma_parts(re.split(r'\\newblock\b', raw, maxsplit=1)[0])
    count = 0
    while count < len(parts) and _initial_author(parts[count]):
        count += 1
    if count >= 2 and count < len(parts) - 1:
        venue = parts[-1]
        if re.search(r'\b\d+\s*\((?:18|19|20)\d{2}\)', venue):
            title = ', '.join(parts[count:-1])
            if title and not re.search(r'(?i)\bet\s*~?al\b|\\newblock', title):
                put('title', title_plain(title.strip(' .')), 'title_elsarticle_comma', title)
                put('authors', [title_plain(v) for v in parts[:count]], 'authors_elsarticle_comma', parts[:count])
    labelled = {}
    for match in re.finditer(r'\\bibinfo\s*\{(booktitle|publisher|title|journal|school|type|eprint)\}', raw):
        value, _ = group(raw, skip_space(raw, match.end()))
        labelled.setdefault(match[1], []).append(value)
    if labelled.get('booktitle') and labelled.get('publisher') and not labelled.get('title'):
        if not re.search(r'(?i)\b(?:in|proc|proceedings)\b', raw):
            put('title', title_plain(labelled['booktitle'][0]), 'title_acm_book', labelled['booktitle'][0])
            put('entry_type', 'book', 'type_booktitle_publisher', labelled['booktitle'])
    if labelled.get('title') and labelled.get('booktitle') and labelled.get('publisher'):
        if re.search(r'(?i)\b(?:proc|proceedings|conference)\b', ' '.join(labelled['booktitle'])):
            put('entry_type', 'inproceedings', 'type_booktitle_publisher', labelled['booktitle'])
    if labelled.get('school') and re.search(r'(?i)ph\.?\s*d\.?\s*(?:thesis|dissertation)', raw):
        put('entry_type', 'phdthesis', 'type_school_thesis', labelled['school'])
    thesis = re.search(r'(?:^|\\newblock)\s*(Ph\.?\s*D\.?\s*(?:thesis|dissertation)|Master[’\']?s?\s+thesis)\s*[,.;]', raw, re.I)
    if thesis:
        typ = 'phdthesis' if re.match(r'ph', thesis[1], re.I) else 'mastersthesis'
        put('entry_type', typ, 'type_school_thesis', thesis[0])
    if not labelled.get('eprint'):
        for match in re.finditer(r'\\[eE]print\s*\{', raw):
            value, _ = group(raw, match.end() - 1)
            labelled.setdefault('eprint', []).append(value)
    if labelled.get('eprint') and not any(labelled.get(k) for k in ('journal', 'booktitle', 'publisher', 'school')):
        put('entry_type', 'unpublished', 'type_eprint_only', labelled['eprint'])
    return result


def _r6_repaired_fields(entry: dict) -> dict:
    """Ranh giới chặt hơn cho các method nền, vẫn phải đo trước khi bật."""
    raw, result = entry['raw'], _r6_candidate_fields(entry['raw'])
    blocks = re.split(r'\\newblock\b', raw)
    if len(blocks) >= 2 and r'\bibinfo' not in raw and r'\APAC' not in raw:
        prefix = re.sub(r'\s+\(?(?:18|19|20)\d{2}(?:[a-z]|\{?\\natexlab\{[A-Za-z]?\}\}?)?\)?[.,]?\s*$', '', blocks[0].strip())
        names, cut = _rendered_people(prefix)
        if names:
            result['authors'] = (names, 'authors_verified_newblock', blocks[0])
            title = entry.get('title')
            second = title_plain(blocks[1]) or ''
            if (len(blocks) >= 3 and title and len(title.split()) >= 4
                    and not re.match(r'(?i)^(?:in\b|https?://|doi\b|arxiv\b)', second)
                    and not re.search(r'(?i)\b(?:pp|pages|vol|volume)\.?\s*\d|\d+\s*\(\d{4}\)', second)):
                result['title'] = (title, 'title_verified_newblock', blocks[1])
    if entry.get('field_methods', {}).get('authors') == 'rendered_quote_prefix':
        names, cut = _rendered_people(entry['fields'].get('author', ''))
        if names:
            result['authors'] = (names, 'authors_verified_quote', entry['fields']['author'])
    # person có thể xuất hiện trong cả bibfield author và editor. Không lấy editor.
    author_regions = []
    for match in re.finditer(r'\\bibfield\s*\{author\}', raw):
        value, _ = group(raw, skip_space(raw, match.end()))
        author_regions.append(value)
    if author_regions:
        names = []
        for region in author_regions:
            for match in re.finditer(r'\\bibinfo\s*\{person\}', region):
                value, _ = group(region, skip_space(region, match.end()))
                name = title_plain(value)
                if name:
                    names.append(name)
        if names:
            result['authors'] = (names, 'authors_scoped_bibinfo', author_regions)
    return result


def _apply_r6_gate(entry: dict) -> dict:
    """Giữ danh tính cũ và bằng chứng kể cả khi trường bị ngừng xuất."""
    if not R6_ENABLED_METHODS and not R6_SUPPRESSED_METHODS:
        return entry
    try:
        candidates = _r6_repaired_fields(entry) if entry['provider'] == 'bibitem_conservative' else {}
    except ParseError:
        candidates = {}  # Ứng viên không đủ bằng chứng không làm hỏng mục đã đọc.
    for field, (value, method, source) in candidates.items():
        if (field, method) not in R6_ENABLED_METHODS:
            continue
        entry.setdefault('_identity_fields', {name: entry.get(name) for name in
                         ('title', 'authors', 'year', 'doi', 'journal', 'url')})
        entry[field] = value
        entry['field_methods'][field] = method
        entry['field_evidence'][field] = dict(value=value, method=method, source=source,
            complete=field != 'authors' or (not entry.get('authors_truncated', False)
                and not entry.get('empty_author_labels', 0)))
    for field, evidence in entry['field_evidence'].items():
        if (field, evidence['method']) not in R6_SUPPRESSED_METHODS or entry.get(field) is None:
            continue
        entry.setdefault('_identity_fields', {name: entry.get(name) for name in
                         ('title', 'authors', 'year', 'doi', 'journal', 'url')})
        evidence.update(rejected_value=entry[field], value=None, complete=False,
                        suppressed='holdout_precision_below_0.95')
        entry[field] = 'misc' if field == 'entry_type' else None
    return entry


def enrich_entry(entry: dict, *, pdi_macros: bool = False) -> dict:
    """Extract explicitly labelled fields while retaining original raw evidence."""

    raw = entry["raw"]
    methods = dict(entry.get("field_methods", {}))
    source_values = {}
    if entry["provider"] == "bibitem_conservative":
        defaults = {"title": "rendered_newblock", "authors": "rendered_newblock",
                    "year": "rendered_year_regex", "doi": "doi_regex", "url": "url_macro"}
    elif entry["provider"] == "biblatex_bbl":
        defaults = {field: "biblatex_label" for field in
                    ("title", "authors", "year", "doi", "journal", "url")}
    else:
        defaults = {}
    for field, method in defaults.items():
        if entry.get(field) is not None:
            methods.setdefault(field, method)
    for field in ("title", "year", "journal", "doi", "url"):
        if entry.get(field) is not None and re.search(r"\\bibinfo\s*\{" + field + r"\}", raw):
            methods[field] = "labelled_macro"
    if entry.get("authors") is not None and re.search(r"\\bibinfo\s*\{author\}", raw):
        methods["authors"] = "labelled_macro"

    if r"\APAC" in raw:
        # APA-generated BBLs place display commands between newblocks. Those
        # blocks are not author/title fields in the ordinary BibTeX style.
        entry["title"] = None
        entry["authors"] = None
        titles = _command_values(raw, "APACrefatitle") or _command_values(raw, "APACrefbtitle")
        if titles:
            entry["title"] = title_plain(titles[0])
            methods["title"] = "labelled_macro"
            source_values["title"] = titles[0]
        author_blocks = list(re.finditer(r"\\begin\s*\{APACrefauthors\}([\s\S]*?)\\end\s*\{APACrefauthors\}", raw))
        if len(author_blocks) == 1:
            display = author_blocks[0][1]
            truncated = bool(re.search(r"\\BDBL\b", display))
            display = re.sub(r"\\BPBI\b\s*(?:\{\})?", ".", display)
            display = re.sub(r"\\BHBI\b\s*(?:\{\})?", ".-", display)
            display = re.sub(r"\\(?:BCBL|BCBT|BBA|BDBL)\b\s*(?:\{\})?", ", ", display)
            corporate = display.strip()
            corporate_name = None
            if corporate.startswith("{"):
                content, stop = group(corporate, 0)
                if not corporate[stop:].strip(" ."):
                    rendered = title_plain(content)
                    if rendered and "\\" not in rendered:
                        corporate_name = rendered
            display = title_plain(display) or ""
            # Dấu phẩy trong cặp surname/initials là một phần của tên. Chỉ
            # tách khi toàn vùng khớp danh sách, không nhận macro chưa biết.
            person = r"[^,\\\d]+?,\s*(?:[A-ZÀ-ÖØ-Þ](?:\.-[A-ZÀ-ÖØ-Þ])?\.\s*){1,6}"
            names = [m[0].strip() for m in re.finditer(person, display)]
            residue = re.sub(person, "", display)
            if corporate_name:
                names, residue = [corporate_name], ""
            if names and not residue.strip(" ,"):
                entry["authors"] = names
                methods["authors"] = "apa_author_environment"
                source_values["authors"] = author_blocks[0][1]
                entry["apa_authors_truncated"] = truncated
        years = _command_values(raw, "APACrefYearMonthDay") or _command_values(raw, "APACrefYear")
        if years:
            suffixed = re.fullmatch(r"\s*(\d{4})\s*\{\s*\\protect\s*\\BCnt\s*\{\d+\}\s*\}\s*", years[0])
            if suffixed:
                years[0] = suffixed[1]
        if years and re.fullmatch(r"\d{4}", years[0].strip()):
            entry["year"] = int(years[0].strip())
            methods["year"] = "labelled_macro"
            source_values["year"] = years[0]
        journals = _command_values(raw, "APACjournalVolNumPages")
        if journals:
            entry["journal"] = plain(journals[0])
            methods["journal"] = "labelled_macro"
            source_values["journal"] = journals[0]

    def assign(field: str, value: str | None, method: str) -> None:
        if not value:
            return
        original = value
        value = title_plain(value) if field == "title" else plain(value)
        if field == "year":
            value = int(value) if value and re.fullmatch(r"\d{4}", value) else None
        if value is None:
            return
        if entry.get(field) is None or method in {"labelled_macro", "publisher_macro"}:
            entry[field] = value
            methods[field] = method
            source_values[field] = original

    title = _command_values(raw, "showarticletitle") or _command_values(raw, "batitle") or _command_values(raw, "bctitle") or _command_values(raw, "btitle")
    if title:
        assign("title", title[0], "publisher_macro" if r"\batitle" in raw else "labelled_macro")
    for source, target in (("bjtitle", "journal"), ("byear", "year"),
                           ("doiurl", "doi"), ("burl", "url")):
        values = _command_values(raw, source)
        if values:
            assign(target, values[0], "publisher_macro")
    if pdi_macros:
        for source, target in (("at", "title"), ("bt", "title"),
                               ("jt", "journal"), ("yr", "year")):
            values = _command_values(raw, source)
            if values:
                assign(target, values[0], "publisher_macro")
        people = _command_values(raw, "au")
        if people and all(plain(person) for person in people):
            entry["authors"] = [plain(person) for person in people]
            methods["authors"] = "publisher_macro"
            source_values["authors"] = people
    people = _command_values(raw, "bauthor")
    if people:
        names = []
        for person in people:
            surname = _command_values(person, "bsnm")
            initials = _command_values(person, "binits")
            if not surname:
                break
            names.append(" ".join(filter(None, [plain(initials[0]) if initials else None,
                                                 plain(surname[0])])))
        if len(names) == len(people):
            entry["authors"] = names
            methods["authors"] = "publisher_macro"
            source_values["authors"] = people
    # bibinfo has two arguments; collect only the explicitly tagged persons.
    if re.search(r"\\bibinfo\s*\{person\}", raw):
        names, person_values = [], []
        for match in re.finditer(r"\\bibinfo\s*\{person\}", raw):
            name, _ = group(raw, skip_space(raw, match.end()))
            person_values.append(name)
            names.append(plain(name))
        known_names = [name for name in names if name is not None]
        if known_names:
            entry["authors"] = known_names
            methods["authors"] = "labelled_macro"
            source_values["authors"] = person_values
        if len(known_names) != len(names):
            entry["empty_author_labels"] = len(names) - len(known_names)
    if entry["provider"] == "bibitem_conservative" and methods.get("authors") in {None, "rendered_newblock"}:
        block = re.split(r"\\newblock\b", raw, maxsplit=1)[0]
        # Literal natbib year suffixes are citation disambiguation, not names.
        # Preserve raw evidence; remove only this bounded terminal form for
        # the existing semicolon/comma author-list reader.
        block = re.sub(
            r"\s+(?:18|19|20)\d{2}(?:\\natexlab\{[A-Za-z]?\}|\{\\natexlab\{[A-Za-z]?\}\})\.?\s*$",
            "", block)

        truncated_list = bool(re.search(r",\s*et~?al\.?\s*$", block, re.I))
        if (";" in block or ", and " in block or truncated_list) and not re.search(r"\\[A-Za-z]+", block):
            block = re.sub(r"\s+(?:18|19|20)\d{2}\.?\s*$", "", block).strip()
            if ";" in block:
                parts = re.split(r"\s*;\s*|\s+and\s+", block)
            else:
                parts = [part.rstrip(".") for part in re.split(r",\s*|\s+and\s+", block)]
            if truncated_list:
                parts = parts[:-1]
            names = [plain(re.sub(r"^and\s+", "", part.strip()))
                     for part in parts]
            if len(names) >= 2 and all(names):
                entry["authors"] = names
                methods["authors"] = "rendered_truncated_list" if truncated_list else "rendered_list"
                source_values["authors"] = block
        if methods.get("authors") in {None, "rendered_newblock"}:
            dated = re.fullmatch(r"(.+?)\s*\(((?:18|19|20)\d{2})\)\.?,?\s*", plain(block) or "")
            if dated and re.fullmatch(r"[A-Z][\w'-]+,\s*(?:[A-Z]\.\s*){1,3}", dated[1]):
                entry["authors"] = [dated[1].strip()]
                methods["authors"] = "rendered_author_year"
                source_values["authors"] = block
    if (entry["provider"] == "bibitem_conservative"
            and entry.get("authors") is None and entry.get("title") is None):
        first = re.split(r"\\newblock\b", raw, maxsplit=1)[0]
        parts = _comma_parts(first)
        author_parts = []
        for part in parts:
            if not _initial_author(part):
                break
            author_parts.append(part)
        if 1 < len(author_parts) < len(parts) - 1:
            title_raw = ", ".join(parts[len(author_parts):-1])
            venue_raw = parts[-1]
            venue = re.match(r"(.+?)\s+\d+(?:\s*\([^)]*\))?.*?(?:18|19|20)\d{2}",
                             plain(venue_raw) or "")
            if (title_raw and venue and not re.match(r"(?i)(?:and\b|et\s*al\b)", plain(title_raw) or "")
                    and not re.search(r"\\|``|''|[“”]", title_raw + venue_raw)):
                entry["authors"] = [plain(part) for part in author_parts]
                entry["title"] = title_plain(title_raw.rstrip(" ."))
                journal = plain(venue[1])
                if journal and not re.match(r"(?i)^in(?:\s|:|$)", journal):
                    entry["journal"] = journal
                    methods["journal"] = "rendered_comma_pattern"
                    source_values["journal"] = venue_raw
                for field in ("authors", "title"):
                    methods[field] = "rendered_comma_pattern"
                source_values.update(authors=author_parts, title=title_raw)
    if entry["provider"] == "bibitem_conservative":
        for field, (value, method, source) in _style_title_fields(raw).items():
            if value and entry.get(field) is None:
                entry.setdefault("_identity_fields", {
                    name: entry.get(name) for name in
                    ("title", "authors", "year", "doi", "journal", "url")})
                entry[field] = value
                methods[field] = method
                source_values[field] = source
        if (entry["entry_type"] == "misc"
                and re.search(r"\\bibinfo\s*\{journal\}\s*\{", raw)):
            entry["entry_type"] = "article"
            methods["entry_type"] = "type_bibinfo_journal"
            source_values["entry_type"] = "bibinfo{journal}"
    if entry["entry_type"] != "misc":
        methods.setdefault("entry_type", "producer_entry_type")
    entry["field_methods"] = methods
    entry["authors_truncated"] = bool(entry.get("apa_authors_truncated")) or entry["provider"] == "bibitem_conservative" and bool(re.search(
        r"\\(?:emph|textit)\s*\{et\s*~?\s*al\.?\}|\bet\s*~?\s*al\.?,?",
        raw[:raw.find(r"\newblock") if r"\newblock" in raw else len(raw)], re.I))
    entry["field_evidence"] = {
        field: {"value": entry.get(field), "method": methods.get(field, "missing"),
                "source": source_values.get(field, entry["fields"].get(
                    "author" if field == "authors" else
                    "journaltitle" if field == "journal" and entry["provider"] == "biblatex_bbl" else field)),
                "complete": (entry.get(field) is not None
                             and (field != "entry_type" or entry[field] != "misc")
                             and (field != "authors" or not entry["authors_truncated"]
                                  and not entry.get("empty_author_labels", 0)))}
        for field in ("entry_type", "title", "authors", "year", "doi", "journal", "url")
    }
    return _apply_r6_gate(entry)
