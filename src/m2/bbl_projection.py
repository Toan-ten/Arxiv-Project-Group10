"""Chiếu bibitem qua nhóm định dạng đã chứng minh bảo toàn nội dung."""
from __future__ import annotations

import re
from .latex import ParseError, command, environment, group, skip_space, mask_literals, mask_root_inline_verbatim
from .bbl_static import _top_level_bibitems, _bbl_format, _bbl_comments

def bibliography_groups(raw, gatherer):
    """Expose executed bibitems in literal groups and proved font/color wrappers.

    Other command arguments remain opaque, especially unused macro bodies.
    This projects structure only; source files are never modified.
    """
    # Existing BBL style guards own conditional setup and definitions. Do not
    # change that path or project groups across an unproved conditional.
    # Leave the established reader entirely unchanged when every literal
    # marker is already top-level. In particular, harmless BBL declarations
    # must not become new failures merely because this projection exists.
    try:
        markers = _top_level_bibitems(raw)
    except ParseError:
        markers = None  # Keep the explicit diagnostic from the projection.
    if markers is not None and len(markers) == len(re.findall(r"\\bibitem\b", raw)):
        return raw
    prefix = ""
    if re.search(r"\\(?:if[a-zA-Z]*|expandafter|else|fi)\b", raw):
        markers = _top_level_bibitems(raw)
        if not markers:
            return raw
        prefix, tail = raw[:markers[0][0]], raw[markers[0][0]:]
        if re.search(r"\\(?:if[a-zA-Z]*|expandafter|else|fi)\b", tail):
            return raw
        # Keep the complete setup verbatim for parse_bbl's existing guard.
        # Only unconditional item text following it is projected.
        raw = tail
    fonts = {"small", "footnotesize", "scriptsize", "normalsize", "tiny", "bf", "it", "em", "rm", "sc", "sf", "tt"}
    wrappers = {"textbf", "textit", "emph", "textrm", "textnormal"}
    def walk(text, depth=0):
        if depth > 60:
            raise ParseError("Bibliography grouping depth exceeds 60")
        out, cursor = [], 0
        while cursor < len(text):
            if text[cursor] == "{":
                value, end = group(text, cursor)
                if r"\bibitem" in value:
                    out.append(walk(value, depth+1))
                    gatherer.math_aliases_used.add("Bibliography: literal formatting group projected")
                else:
                    out.append(text[cursor:end])
                cursor = end
                continue
            if text[cursor] != "\\":
                out.append(text[cursor]); cursor += 1; continue
            name, end = command(text, cursor)
            if name in {"def", "gdef", "edef", "xdef", "let", "newcommand", "renewcommand", "providecommand", "DeclareRobustCommand"}:
                # Definitions are not reference invocations; do not interpret
                # their parameter tokens or expose replacement-body bibitems.
                raise ParseError("Local bibliography declaration requires scoped TeX semantics: " + name)
            if name == "bibitem":
                stop = skip_space(text, end)
                if text[stop:stop+1] == "[":
                    _, stop = group(text, stop, "[", "]")
                _, stop = group(text, stop)
                out.append(text[cursor:stop]); cursor = stop; continue
            definition = gatherer.macros.get(name)
            if name in fonts and definition is None:
                out.append(text[cursor:end]); cursor = end; continue
            transparent = name in wrappers and definition is None
            color = name == "textcolor" and definition is None and bool(gatherer.packages & {"color", "xcolor"})
            if definition and definition[:2] == (1, None):
                replacement = definition[2].strip()
                transparent = bool(re.fullmatch(r"\{?\s*\\color\{[A-Za-z]+\}\s*\{?#1\}?\s*\}?", replacement)) and "color" not in gatherer.macros and bool(gatherer.packages & {"color", "xcolor"})
                color = bool(re.fullmatch(r"\\textcolor\{[A-Za-z]+\}\{#1\}", replacement)) and "textcolor" not in gatherer.macros and bool(gatherer.packages & {"color", "xcolor"})
                # A common review wrapper appends literal horizontal spacing.
                # Prove the exact zero-argument alias and literal dimension;
                # unknown trailing macros or content are never discarded.
                spacing = re.fullmatch(r"\\textcolor\{[A-Za-z]+\}\{#1\}\s*\\([A-Za-z]+)\{([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:pt|cm|mm|em|ex|in|bp|pc|sp))\}\s*", replacement)
                if spacing and gatherer.macros.get(spacing[1]) in {
                        (0, None, r"\hspace"), (0, None, r"\hspace*")}:
                    color = ("textcolor" not in gatherer.macros and "hspace" not in gatherer.macros
                             and bool(gatherer.packages & {"color", "xcolor"}))
            start = skip_space(text, end)
            if color and definition is None:
                color_name, start = group(text, start)
                if not re.fullmatch(r"[A-Za-z]+", color_name):
                    raise ParseError("Dynamic bibliography color wrapper")
            start = skip_space(text, start)
            if (transparent or color) and text[start:start+1] == "{":
                value, stop = group(text, start)
                if r"\bibitem" in value:
                    out.append(walk(value, depth+1))
                    gatherer.math_aliases_used.add("Bibliography: proved content-preserving wrapper " + name)
                    cursor = stop; continue
            if name == "color" and definition is None and gatherer.packages & {"color", "xcolor"}:
                _, stop = group(text, end)
                out.append(text[cursor:stop]); cursor = stop; continue
            if definition == (0, None, r"\color{black}") and "color" not in gatherer.macros and gatherer.packages & {"color", "xcolor"}:
                out.append(text[cursor:end]); cursor = end; continue
            # Unknown commands own their immediate balanced arguments. Never
            # expose a bibitem hidden in a macro definition or an unknown call.
            stop = end
            arity = {"href": 2, "url": 1, "path": 1, "doi": 1,
                     "textbf": 1, "textit": 1, "emph": 1, "textrm": 1, "textnormal": 1,
                     "textcolor": 2, "bibinfo": 2, "bibfield": 2}.get(name)
            consumed = 0
            while arity is None or consumed < arity:
                probe = skip_space(text, stop)
                if text[probe:probe+1] not in {"{", "["}:
                    break
                opening = text[probe]
                _, stop = group(text,probe,opening,"}" if opening=="{" else "]")
                consumed += 1
            out.append(text[cursor:stop]); cursor = stop
        return "".join(out)
    return prefix + walk(raw)


def bbl_item_group_projection(text, gatherer):
    """Reuse inline bibitem projection after an unchanged BBL setup prefix.

    Other BBL formats and setup still belong to their existing readers. A
    nested item group is not a missing key merely because its marker has
    nonzero brace depth. Unknown declarations/conditionals stay guarded.
    """
    # Biber's line-verbatim fields are not inline TeX literals. Dispatch
    # before any rendered-BBL lexer; each dedicated reader validates raw data.
    if _bbl_format(text) != "thebibliography":
        return text
    cleaned = _bbl_comments(text)
    starts = list(re.finditer(r"\\begin\s*\{thebibliography\}", cleaned))
    if len(starts) != 1:
        return text
    _, start = group(cleaned, starts[0].end())
    raw, _ = environment(cleaned, start, "thebibliography")
    markers = _top_level_bibitems(raw)
    if not markers:
        return text  # No proven boundary between setup and item declarations.
    boundary = markers[0][0]
    tail = bibliography_groups(raw[boundary:], gatherer)
    if tail == raw[boundary:]:
        return text
    return cleaned[:start + boundary] + tail + cleaned[start + len(raw):]


def bibliography_citation_probe(body, gatherer):
    """Defer source-defined cite-prefixed invocations to the existing Tree.

    Their arguments may be section labels or locator text, not cite keys.
    Mask only a balanced invocation with the exact stored arity/default;
    Tree still expands and validates its actual content before success.
    """
    probe = mask_root_inline_verbatim(mask_literals(body))
    edits, cursor = [], 0
    while cursor < len(probe):
        if probe[cursor] != "\\":
            cursor += 1
            continue
        start = cursor
        name, cursor = command(probe, cursor)
        if not re.fullmatch(r"(?:[cC]ite[a-zA-Z]*|[tT]extcite|[pP]arencite|[aA]utocite|onlinecite|nocite)", name):
            continue
        definition = gatherer.macros.get(name)
        if definition is not None:
            argc, default, _ = definition
            if argc is None:
                raise ParseError("Parameterized citation macro requires TeX semantics: " + name)
            consumed = 0
            if default is not None:
                cursor = skip_space(probe, cursor)
                if probe[cursor:cursor + 1] == "[":
                    _, cursor = group(probe, cursor, "[", "]")
                consumed = 1
            for _ in range(argc - consumed):
                _, cursor = group(probe, cursor)
            edits.append((start, cursor))
        elif name == "citestyle" and gatherer.document_class == "acmart":
            _, cursor = group(probe, cursor)
            edits.append((start, cursor))
    for start, end in reversed(edits):
        probe = probe[:start] + " " * (end - start) + probe[end:]
    return probe
