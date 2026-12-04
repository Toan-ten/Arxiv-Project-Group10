"""Provider option/declaration grammars; caller owns configuration state."""
from __future__ import annotations

import re
from ._latex_errors import ParseError
from ._latex_scanner import command, group, skip_space


def algorithm_declaration(text, pos, name):
    """Đọc declaration algorithm2e literal; không thực thi macro hoặc hook."""
    target, pos = group(text, pos)
    label, pos = group(text, pos)
    if (not re.fullmatch(r"[A-Za-z]+", target)
            or target in {"begin", "end", "input", "include", "section", "subsection",
                          "If", "Else", "For", "While", "Return", "caption", "label"}):
        raise ParseError("Unsafe algorithm declaration target")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9 _./:-]*", label):
        raise ParseError("Unsupported dynamic algorithm declaration label")
    if name == "SetKwFunction" and not re.fullmatch(r"F[A-Z][A-Za-z]*", target):
        raise ParseError("Unsupported/colliding algorithm function target")
    if name == "SetKwProg" and target not in {"Fn", "Try", "Catch", "Proc", "Procedure", "Function", "Def"}:
        raise ParseError("Unsupported/colliding algorithm program target")
    if name in {"SetKwInput", "SetKwInOut"} and not (
            re.fullmatch(r"Kw[A-Z][A-Za-z]*", target) or target in {"Input", "Output", "Data", "Require", "Ensure"}):
        raise ParseError("Unsupported/colliding algorithm input target")
    result = dict(command=name, target=target, label=label)
    if name == "SetKwProg":
        separator, pos = group(text, pos)
        ending, pos = group(text, pos)
        if separator not in {"", ":"} or not re.fullmatch(r"[A-Za-z ]*", ending):
            raise ParseError("Unsupported algorithm program separator/ending")
        result.update(separator=separator, ending=ending)
    return result, pos


def listing_options(raw, *, ordered=False):
    """Balanced listings key/value syntax; values stay source text."""
    result, pos = ([] if ordered else {}), 0
    while (pos := skip_space(raw, pos)) < len(raw):
        if raw[pos] == ",":
            pos += 1
            continue
        match = re.match(r"[A-Za-z][A-Za-z0-9]*", raw[pos:])
        if not match:
            raise ParseError("Unsupported lstlisting option syntax")
        key = match[0]
        pos = skip_space(raw, pos + len(key))
        value = "true"
        if raw[pos:pos + 1] == "=":
            pos = skip_space(raw, pos + 1)
            start = pos
            while pos < len(raw) and raw[pos] != ",":
                if raw[pos] == "{":
                    _, pos = group(raw, pos)
                elif raw[pos] == "\\":
                    _, pos = command(raw, pos)
                elif raw[pos] == "}":
                    raise ParseError("Unbalanced lstlisting option value")
                else:
                    pos += 1
            value = raw[start:pos].strip()
            if value.startswith("{"):
                inner, stop = group(value, 0)
                if stop == len(value):
                    value = inner
        if ordered:
            result.append((key, value))
        else:
            result[key] = value
        pos = skip_space(raw, pos)
        if pos < len(raw) and raw[pos] != ",":
            raise ParseError("Malformed lstlisting option separator")
    return result


def resolve_listing_options(raw, styles, chain=(), *, _budget=None):
    """Apply named styles in source key order; unsafe keys remain for validation."""
    if len(chain) >= 16:
        raise ParseError("lstlisting style depth limit")
    result = {}
    budget = [0] if _budget is None else _budget
    for key, value in listing_options(raw, ordered=True):
        budget[0] += 1
        if budget[0] > 1024:
            raise ParseError("lstlisting style expansion limit")
        if key == "style":
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", value) or value not in styles:
                raise ParseError("Unknown/dynamic lstlisting style: " + value)
            if value in chain:
                raise ParseError("lstlisting style cycle: " + value)
            result.update(resolve_listing_options(styles[value], styles, (*chain, value), _budget=budget))
        else:
            result[key] = value
    return result


def listing_preamble(preamble):
    """Only explicit unscoped declarations; resolve styles without executing hooks."""
    result, styles, languages, pos, depth = {}, {}, set(), 0, 0
    while pos < len(preamble):
        if preamble[pos] == "\\":
            name, end = command(preamble, pos)
            if name in {"lstset", "lstdefinestyle", "lstdefinelanguage"}:
                if depth:
                    raise ParseError("Unsupported scoped listings configuration")
                raw, end = group(preamble, end)
                if name == "lstset":
                    result.update(resolve_listing_options(raw, styles))
                elif name == "lstdefinestyle":
                    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", raw):
                        raise ParseError("Unsupported dynamic listing style name")
                    body, end = group(preamble, end)
                    styles[raw] = body
                else:
                    languages.add(raw)
                    # Its definition is not interpreted. The listing reader
                    # refuses use of this language rather than miss substitutions.
            pos = end
        else:
            depth += int(preamble[pos] == "{") - int(preamble[pos] == "}")
            pos += 1
    result["@styles"], result["@languages"] = styles, languages
    return result


def box_options(raw):
    """Balanced PGF key/value literals; interpretation stays with the box reader."""
    values, pos = [], 0
    while (pos := skip_space(raw, pos)) < len(raw):
        if raw[pos] == ',':
            pos += 1
            continue
        m = re.match(r'[A-Za-z][A-Za-z0-9_ /.:-]*', raw[pos:])
        if not m:
            raise ParseError('Unsupported tcolorbox option syntax')
        key = m[0].strip();pos = skip_space(raw, pos + m.end());value = None
        if raw[pos:pos + 1] == '=':
            pos = skip_space(raw, pos + 1);start = pos
            while pos < len(raw) and raw[pos] != ',':
                if raw[pos] == '{':
                    _, pos = group(raw, pos)
                elif raw[pos] == '\\':
                    _, pos = command(raw, pos)
                elif raw[pos] == '}':
                    raise ParseError('Unbalanced tcolorbox option value')
                else:
                    pos += 1
            value = raw[start:pos].strip()
            if value.startswith('{'):
                inner, stop = group(value, 0)
                if stop == len(value):value = inner
        if pos < len(raw) and raw[pos] != ',':
            raise ParseError('Malformed tcolorbox key separator')
        values.append((key,value))
    return values


def box_styles(preamble):
    """Read only top-level literal style declarations on the compilation path."""
    styles, pos = {}, 0
    while pos < len(preamble):
        if preamble[pos] == '{':
            _, pos = group(preamble, pos)
        elif preamble[pos] == '\\':
            name, pos = command(preamble, pos)
            if name in {'begingroup', 'endgroup'}:
                raise ParseError('Scoped tcolorbox style declarations require TeX semantics')
            if name == 'tcbset':
                raw, pos = group(preamble, pos)
                for key,value in box_options(raw):
                    if re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*/\.style',key) and value is not None:
                        styles[key[:-7]] = value
                    elif '/' in key:
                        raise ParseError('Unsupported tcolorbox global/dynamic style: '+key)
                    else:
                        # Ordinary global defaults use the SAME bounded option
                        # validator as explicit boxes; never discard hooks.
                        styles.setdefault('@global', []).append((key,value))
        else:pos += 1
    return styles
