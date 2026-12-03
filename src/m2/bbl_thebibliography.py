"""Đọc bibitem, natbib, REVTeX, Harvard, AMS và dispatch BBL."""
from __future__ import annotations

import hashlib
import re
from .latex import ParseError, command, environment, group, skip_space
from .bibliography import parse_bibtex
from .bbl_decode import decode_bbl
from .bbl_static import (_top_level_bibitems, _declared_key, _bbl_setup, _bbl_comments,
                         _normalize_mcite_wrapper, _bbl_format, presentation, mode_branches)
from .bbl_fields import FIELDS, plain, title_plain, _entry, _value, _quoted_bibitem_fields, _rendered_year, _explicit_bibinfo, enrich_entry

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
        if not key:
            # An empty \bibitem{} with no text is an author leftover: nothing to keep.
            # With text it would need an invented key, so it stays an error.
            if not raw.strip():
                continue
            raise ParseError("bibitem with text but no citation key")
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
            entry = enrich_entry(entry)
        if enriched:
            # Inline bibitem dùng cùng gate như BBL riêng; giữ identity trước
            # enrichment vì parser thường gọi trực tiếp nhánh này.
            if "field_evidence" not in entry:
                entry.setdefault("_identity_fields", {field: entry.get(field) for field in FIELDS})
            entry = enrich_entry(entry)
        entries.append(entry)
    return entries


def parse_bbl(text: str | bytes, *, enriched: bool = False,
              allow_missing_global: bool = False) -> list[dict]:
    """Đọc BBL; đầu vào bytes giữ encoding và hash trong provenance từng mục."""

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
        from .bbl_biblatex import parse_biblatex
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
def parse_harvard(text: str) -> list[dict]:
    """Read static harvarditem records without evaluating style macros."""

    text = _bbl_comments(text)
    start = re.search(r"\\begin\s*\{thebibliography\}\s*\{[^{}]*\}", text)
    end = re.search(r"\\end\s*\{thebibliography\}", text)
    if not start or not end or text[end.end():].strip():
        raise ParseError("Unsupported Harvard bibliography wrapper")
    _bbl_setup(text[:start.start()])
    body = text[start.end():end.start()]
    markers, cursor = [], 0
    forbidden = {"else", "fi", "input", "include", "def", "gdef", "edef",
                 "xdef", "newcommand", "renewcommand", "providecommand",
                 "DeclareRobustCommand", "let", "csname", "expandafter"}
    while cursor < len(body):
        if body[cursor] == "{":
            _, cursor = group(body, cursor)  # Opaque field text, not item markers.
        elif body[cursor] == "}":
            raise ParseError("Unbalanced Harvard bibliography braces")
        elif body[cursor] == "\\":
            begin = cursor
            name, cursor = command(body, cursor)
            if name == "harvarditem":
                cursor = skip_space(body, cursor)
                if body[cursor:cursor + 1] == "[":
                    _, cursor = group(body, cursor, "[", "]")
                author, cursor = group(body, skip_space(body, cursor))
                year, cursor = group(body, skip_space(body, cursor))
                key, cursor = group(body, skip_space(body, cursor))
                if not re.fullmatch(r"[^\s{}\\,]+", key):
                    raise ParseError("Unsafe Harvard citation key")
                markers.append((begin, cursor, key, author, year))
            elif name in forbidden or name.startswith("if") and name != "iff":
                raise ParseError("Unsupported conditional/dynamic Harvard bibliography")
        else:
            cursor += 1
    if not markers or body[:markers[0][0]].strip():
        raise ParseError("Unsupported Harvard bibliography content")
    entries = []
    for index, (begin, stop, key, author, year) in enumerate(markers):
        raw = body[stop:markers[index + 1][0] if index + 1 < len(markers) else len(body)].strip()
        if not raw:
            raise ParseError("Empty Harvard bibliography entry: " + key)
        author_text = plain(re.sub(r"\\harvardand\b\s*\\?", " and ", author))
        author_parts = [part.strip() for part in re.split(r",\s*|\s+and\s+", author_text or "")
                        if part.strip()]
        title = (re.search(r"``(.*?)''", raw, re.S)
                 or re.search(r"“(.*?)”", raw, re.S))
        fields = {"author": " and ".join(author_parts), "year": year}
        year_suffix = re.fullmatch(r"\s*((?:18|19|20)\d{2})\s*\{\\(?:em|it)\s+[a-z]\}\s*", year)
        if year_suffix:
            fields["year"] = year_suffix[1]
        if title:
            fields["title"] = title[1].strip(" .")
        else:
            blocks = re.split(r"\\newblock\b", raw)
            second = blocks[1].strip() if len(blocks) > 1 else ""
            if second.startswith("{"):
                content, stop = group(second, 0)
                if (not second[stop:].strip(" .\n")
                        and re.match(r"\\(?:em|it)\s+", content)):
                    fields["title"] = content
            cursor = 0
            while "title" not in fields and cursor < len(second):
                if second[cursor] == "{":
                    _, cursor = group(second, cursor)
                elif second[cursor] == "\\":
                    _, cursor = command(second, cursor)
                elif re.match(r"\.\s+In\s+\{\\(?:em|it)\s+", second[cursor:]):
                    fields["title"] = second[:cursor].strip()
                else:
                    cursor += 1
        entry = _entry(key, "misc", fields, body[begin:stop] + raw, "harvard_bbl")
        entry["field_methods"] = {"author": "harvarditem", "year": "harvarditem",
                                  "title": "rendered_quote" if title else "missing"}
        entries.append(entry)
    return entries


def parse_amsrefs(text: str) -> list[dict]:
    """Read amsrefs bib records and preserve repeated author fields."""

    text = _bbl_comments(text)
    if re.match(r"\s*\\bib\s*\{", text):
        text = r"\begin{bibdiv}\begin{biblist}" + text + r"\end{biblist}\end{bibdiv}"
    outer = re.search(r"\\begin\s*\{bibdiv\}", text)
    if not outer:
        raise ParseError("Unsupported AMSRefs setup")
    _bbl_setup(text[:outer.start()])
    inside, outer_end = environment(text, outer.end(), "bibdiv")
    if text[outer_end:].strip() not in {"", r"\endinput"}:
        raise ParseError("Unsupported AMSRefs content after bibdiv")
    inner = re.match(r"\s*\\begin\s*\{biblist\}", inside)
    if not inner:
        raise ParseError("Unsupported AMSRefs biblist wrapper")
    body, inner_end = environment(inside, inner.end(), "biblist")
    if inside[inner_end:].strip():
        raise ParseError("Unsupported AMSRefs content after biblist")
    cursor, entries = 0, []
    while (cursor := skip_space(body, cursor)) < len(body):
        if body[cursor:cursor + 1] == "%":
            cursor = body.find("\n", cursor)
            if cursor < 0:
                break
            continue
        name, cursor = command(body, cursor)
        if name != "bib":
            raise ParseError("Unsupported AMSRefs item command: " + name)
        start = cursor - len(r"\bib")
        key, cursor = group(body, cursor)
        typ, cursor = group(body, cursor)
        raw_fields, cursor = group(body, cursor)
        if not re.fullmatch(r"[^\s{}\\,]+", key) or not re.fullmatch(r"[A-Za-z]+", typ):
            raise ParseError("Unsafe AMSRefs entry identity")
        fields, authors, editors, offset = {}, [], [], 0
        while (offset := skip_space(raw_fields, offset)) < len(raw_fields):
            if raw_fields[offset] == ",":
                offset += 1
                continue
            match = re.match(r"([A-Za-z][\w-]*)\s*=", raw_fields[offset:])
            if not match:
                raise ParseError("Malformed AMSRefs field: " + key)
            field = match[1].lower()
            value, offset = _value(raw_fields, offset + match.end(), {})
            if field == "author":
                authors.append(value)
            elif field == "editor":
                editors.append(value)
            elif field in fields and fields[field] != value:
                raise ParseError("Conflicting AMSRefs field: " + key + "." + field)
            else:
                fields[field] = value
        if authors:
            fields["author"] = " and ".join(authors)
        if editors:
            fields["editor"] = " and ".join(editors)
        date = fields.get("date", "")
        if re.fullmatch(r"\d{4}", date):
            fields["year"] = date
        elif re.fullmatch(r"\d{4}/\d{2}", date):
            fields["year"] = date[:4]
        entry = _entry(key, typ.lower(), fields, body[start:cursor], "amsrefs_bbl")
        if authors:
            entry["authors"] = [plain(author) for author in authors]
        entry["field_methods"] = {field: "amsrefs_label" for field in fields}
        entries.append(entry)
    if not entries:
        raise ParseError("Incomplete AMSRefs bibliography")
    return entries
