"""Scientific text normalization and protected sentence boundaries."""
from __future__ import annotations

import re
from ._latex_errors import ParseError
from ._latex_scanner import command, group, options


def strip_math_padding(value):
    """Trim padding without turning control-space into an escaped dollar sign."""
    stripped = value.strip()
    # A whitespace token after an odd backslash run is an explicit TeX
    # control-space. Removing it would escape the closing math delimiter.
    if value != value.rstrip() and (len(stripped) - len(stripped.rstrip("\\"))) % 2:
        stripped += " "
    return stripped


def normalize(text, aliases=None, *, inline=True):
    """Preserve semantic commands/math; remove a small explicit formatting set."""
    text = re.sub(r"\\label\s*\{[^{}]*\}", "", text)
    text = re.sub(r"\\(?:centering|raggedright|raggedleft|midrule|toprule|bottomrule|noindent|small|footnotesize|normalsize|large|Large|bfseries|itshape|rm|em)\b", "", text)
    text = re.sub(r"\\(?:hspace|vspace)\*?\s*\{[^{}]*\}", " ", text)
    # Iteratively unwrap simple formatting groups, retaining their full content.
    for _ in range(20):
        updated = re.sub(r"\\(?:textbf|textit|emph|textrm|textsf|texttt|underline|mbox)\s*\{([^{}]*)\}", r"\1", text)
        if updated == text:
            break
        text = updated
    if inline:
        text = re.sub(r"\\\((.*?)\\\)", lambda m: "$" + strip_math_padding(m[1]) + "$", text, flags=re.S)
    if aliases:
        def cite(m):
            # A nocite wildcard selects the entire bibliography, never an alias.
            keys = [("*" if k.strip() == "*" and m[1] == r"\nocite" else aliases.get(k.strip(), k.strip()))
                    for k in m[2].split(",") if k.strip()]
            return m[1] + "{" + ",".join(dict.fromkeys(keys)) + "}"
        text = re.sub(r"(\\(?:[cC]ite[a-zA-Z]*|[tT]extcite|[pP]arencite|[aA]utocite|onlinecite|nocite)\*?(?:\s*\[[^\]]*\]){0,2})\s*\{([^{}]*)\}", cite, text)
    pieces, cursor = [], 0
    while cursor < len(text):
        if text[cursor] == "\\" and cursor + 1 < len(text):
            if text[cursor + 1].isspace() and not text[cursor + 2:].strip():
                pieces.append(" ")
            else:
                pieces.append(text[cursor:cursor+2])
            cursor += 2
        else:
            pieces.append(text[cursor]); cursor += 1
    text = "".join(pieces).replace("~", " ")
    return re.sub(r"\s+", " ", text).strip()


def sentences(text):
    """Split prose periods outside math/braces; keep abbreviations, URLs and decimals."""
    start = pos = braces = 0
    math = None
    while pos < len(text):
        char = text[pos]
        if char == "\\":
            if text.startswith(r"\verb", pos):
                m = re.match(r"\\verb\*?([^a-zA-Z\s])", text[pos:])
                if m:
                    end = text.find(m[1], pos + len(m[0]))
                    if end < 0:
                        raise ParseError("Unclosed inline verbatim")
                    pos = end + 1
                    continue
            name, pos = command(text, pos)
            if name == "(":
                math = r"\("
            elif name == ")" and math == r"\(":
                math = None
            if re.fullmatch(r"(?:[cC]ite[a-zA-Z]*|[tT]extcite|[pP]arencite|[aA]utocite|onlinecite)", name) or name == "nocite":
                # Punctuation in prenotes/postnotes is inside the citation,
                # not a sentence boundary (e.g. cite[Ch. 5]{key}). Keep the
                # complete invocation on one leaf, including both notes.
                if text[pos:pos + 1] == "*":
                    pos += 1
                pos = options(text, pos)
                pos = options(text, pos)
                _, pos = group(text, pos)
            continue
        if char == "$":
            math = None if math else "$"
        if not math:
            braces += int(char == "{") - int(char == "}")
            if braces < 0:
                raise ParseError("Unbalanced prose braces")
            if char in ".?!" and braces == 0:
                before = text[start:pos + 1]
                after = text[pos + 1:]
                token = before.split()[-1] if before.split() else ""
                abbreviations = r"(?:\b(?:e\.g|i\.e|et al|Fig|Figs|Eq|Eqs|Sec|Secs|Dr|Mr|Prof|vs|etc|cf|No)|\b[A-Z])\.$"
                protected = (char == "." and (re.search(abbreviations, before, re.I)
                             or (pos and text[pos - 1].isdigit() and after[:1].isdigit())
                             or after.startswith(".") or (pos and text[pos - 1] == ".")))
                boundary = pos + 1
                if char in "?!":
                    while boundary < len(text) and text[boundary] in "?!":
                        boundary += 1
                while boundary < len(text) and text[boundary] in "\"')]":
                    boundary += 1
                if not protected and (boundary == len(text) or text[boundary].isspace()):
                    yield text[start:boundary].strip()
                    start = boundary
                    pos = boundary - 1
        pos += 1
    if math or braces:
        raise ParseError(f"Unclosed inline math/prose group near {text[start:start+120]!r}")
    if text[start:].strip():
        yield text[start:].strip()
