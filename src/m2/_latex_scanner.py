"""Balanced lexical readers and protected source views; no execution state."""
from __future__ import annotations

import re
from ._latex_errors import ParseError


def group(text, pos, opening="{", closing="}", *, inline_literals=True):
    while pos < len(text) and text[pos].isspace():
        pos += 1
    if pos >= len(text) or text[pos] != opening:
        raise ParseError(f"Expected {opening!r} near {text[pos:pos + 70]!r}")
    start, depth = pos + 1, 1
    pos += 1
    while pos < len(text):
        if text[pos] == "\\":
            literal = re.match(r"\\verb(?![A-Za-z])", text[pos:]) if inline_literals else None
            if literal:
                cursor = pos + literal.end()
                cursor += int(text[cursor:cursor + 1] == "*")
                delimiter = text[cursor:cursor + 1]
                if not delimiter or delimiter.isspace() or delimiter.isalpha() or not 33 <= ord(delimiter) <= 126:
                    raise ParseError("Malformed inline literal in balanced argument")
                stop = text.find(delimiter, cursor + 1)
                if stop < 0 or "\n" in text[cursor + 1:stop] or "\r" in text[cursor + 1:stop]:
                    raise ParseError("Unclosed inline literal in balanced argument")
                pos = stop + 1
                continue
            pos += 2
            continue
        if text[pos] == opening:
            depth += 1
        elif text[pos] == closing:
            depth -= 1
            if depth == 0:
                return text[start:pos], pos + 1
        pos += 1
    raise ParseError(f"Unclosed balanced argument near {text[max(0, start-25):start+90]!r}")


_COMMAND_RE = re.compile(r"\\([a-zA-Z@]+|.)", re.S)


def command(text, pos):
    m = _COMMAND_RE.match(text, pos)
    if not m:
        raise ParseError("Trailing backslash")
    return m.group(1), m.end()


def options(text, pos):
    while pos < len(text) and text[pos].isspace():
        pos += 1
    if pos < len(text) and text[pos] == "[":
        _, pos = group(text, pos, "[", "]")
    return pos


def skip_space(text, pos):
    while pos < len(text) and text[pos].isspace():
        pos += 1
    return pos


def environment(text, pos, name):
    """Return body/end for a begin tag already consumed; nested tags are balanced."""
    depth, cursor = 1, pos
    pattern = re.compile(r"\\(begin|end)\s*\{" + re.escape(name) + r"\}")
    for m in pattern.finditer(text, pos):
        depth += 1 if m[1] == "begin" else -1
        if depth == 0:
            return text[cursor:m.start()], m.end()
    raise ParseError(f"Unclosed environment: {name}")


def strip_comments(text, *, strict_urls=True):
    text = re.sub(r"\\begin\s*\{(verbatim\*?|lstlisting)\}.*?\\end\{\1\}|\\begin\s*\{comment\}.*?\\end\s*\{comment\}",
                  lambda match: match[0] if match[1] else "", text, flags=re.S)
    out, pos = [], 0
    while pos < len(text):
        if text.startswith(r"\verb", pos):
            m = re.match(r"\\verb\*?([^a-zA-Z\s])", text[pos:])
            if m:
                end = text.find(m[1], pos + len(m[0]))
                if end < 0:
                    raise ParseError("Unclosed inline verbatim")
                out.append(text[pos:end + 1])
                pos = end + 1
                continue
        if text[pos] == "\\":
            literal = re.match(r"\\begin\s*\{(verbatim\*?|lstlisting)\}", text[pos:])
            if literal:
                closing = r"\end{" + literal[1] + "}"
                stop = text.find(closing, pos + literal.end())
                if stop < 0:
                    if not strict_urls:
                        out.append(text[pos:])
                        break
                    raise ParseError("Unclosed literal environment: " + literal[1])
                end = stop + len(closing)
                out.append(text[pos:end])
                pos = end
                continue
            if text.startswith((r"\url", r"\path", r"\href"), pos):
                name, after = command(text, pos)
                if name in {"url", "path", "href"}:
                    # URL readers protect their first balanced argument only.
                    # Root probing is lexical and must not validate unused files.
                    try:
                        start = skip_space(text, options(text, after))
                        if text[start:start + 1] == "{":
                            _, end = group(text, start)
                            out.append(text[pos:end])
                            pos = end
                            continue
                    except ParseError:
                        if strict_urls:
                            raise
            out.append(text[pos:pos + 2])
            pos += 2
        elif text[pos] == "%":
            end = text.find("\n", pos)
            if end < 0:
                break
            # TeX consumes the comment's newline; do not join adjacent words.
            out.append(" ")
            pos = end + 1
        else:
            out.append(text[pos])
            pos += 1
    return "".join(out)


def splice_tokens(text, pos, replacement, end):
    r"""Keep a control-word token boundary when removing an argument scope.

    In TeX, the closing brace in textbf{...\quad}Table prevents the letters
    Table becoming part of the preceding command. String substitution must
    retain that boundary without inventing a visible word space.
    """
    tail = text[end:]
    if re.search(r"(?<!\\)(?:\\\\)*\\[A-Za-z@]+$", replacement) and re.match(r"[A-Za-z@]", tail):
        replacement += "{}"
    return text[:pos] + replacement + tail


def mask_literals(text):
    """Same-length lexical view for structural searches outside literal code."""
    return re.sub(r"\\begin\s*\{(verbatim\*?|lstlisting)\}.*?\\end\{\1\}",
                  lambda match: "".join("\n" if c == "\n" else " " for c in match[0]),
                  text, flags=re.S)


def mask_root_inline_verbatim(probe):
    """Same-length root-only view; never mask an uncertain inline literal."""
    spans, pos = [], 0
    while pos < len(probe):
        if probe[pos] != "\\":
            pos += 1
            continue
        match = re.match(r"\\verb(?![a-zA-Z])", probe[pos:])
        if match:
            cursor = pos + len(match[0])
            if probe[cursor:cursor + 1] == "*":
                cursor += 1  # A starred form cannot backtrack into '*' as its delimiter.
            delimiter = probe[cursor:cursor + 1]
            if (not delimiter or not 33 <= ord(delimiter) <= 126 or
                    "a" <= delimiter <= "z" or "A" <= delimiter <= "Z"):
                return probe
            start = cursor + 1
            stop = probe.find(delimiter, start)
            if stop < 0 or "\n" in probe[start:stop] or "\r" in probe[start:stop]:
                return probe  # No proof of a valid, single-line literal.
            spans.append((pos, stop + 1))
            pos = stop + 1
        else:
            try:
                _, pos = command(probe, pos)  # Skip escaped backslashes/control words.
            except ParseError:
                return probe
    if not spans:
        return probe
    masked = list(probe)
    for start, end in spans:
        masked[start:end] = [" " for _ in probe[start:end]]
    return "".join(masked)


def literal_input_filename(text, pos, *, allow_unbraced=False):
    """Read a literal filename; path confinement still belongs to resolve()."""
    start = skip_space(text, pos)
    if text[start:start + 1] == "{":
        target, end = group(text, start)
    elif allow_unbraced:
        match = re.match(r"[^\s\\{}]+", text[start:])
        if not match:
            raise ParseError("Invalid unbraced input")
        target, end = match[0], start + len(match[0])
        if text[end:end + 1] in {"\\", "{"}:
            raise ParseError("Dynamic unbraced input filename is unsupported")
    else:
        target, end = group(text, start)
    if not target.strip() or re.search(r"[\\#{}$^~]", target):
        raise ParseError("Dynamic input filename is unsupported")
    return target, end


def literal_length_target(text, pos):
    """Kernel setlength's first argument: one literal register token or group."""
    start = skip_space(text,pos)
    if text[start:start+1] == "{":
        return group(text,start)
    if text[start:start+1] == "\\":
        name,end = command(text,start)
        if re.fullmatch(r"[A-Za-z]+",name):
            return "\\"+name,end
    raise ParseError("Expected literal layout register")
