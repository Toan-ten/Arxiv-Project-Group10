"""Literal declarations, formatting bindings and bounded conditional syntax."""
from __future__ import annotations

import re
from ._latex_errors import ParseError
from ._latex_scanner import command, group, options, skip_space


# Only bindings for commands whose default effect is presentation are scoped here.
# This does not introduce execution semantics for arbitrary TeX definitions.
FORMATTING_BINDINGS = frozenset({
    "textbf", "textit", "emph", "textrm", "textsf", "texttt", "underline", "mbox",
    "textsc", "textnormal", "textup", "textsl", "textmd", "rlap", "fbox", "hbox",
    "bf", "it", "tt", "sf", "rm", "em", "bfseries", "itshape", "rmfamily",
    "mdseries", "upshape", "selectfont", "small", "footnotesize", "normalsize",
    "large", "Large", "LARGE", "huge", "Huge", "tiny", "scriptsize", "sc",
})


def formatting_snapshot(macros):
    return {name: macros[name] for name in FORMATTING_BINDINGS if name in macros}


def restore_formatting(macros, snapshot):
    for name in FORMATTING_BINDINGS:
        macros.pop(name, None)
    macros.update(snapshot)


def formatting_replacement(name, text, pos, macros):
    """Substitute a known literal binding; the caller still parses all resulting tokens."""
    argc, default, replacement = macros[name]
    if argc is None or re.search(r"\\(?:if[A-Za-z]*|else|fi|csname|endcsname|futurelet|edef|xdef|gdef|let)\b", replacement):
        raise ParseError("Dynamic formatting override requires TeX semantics: " + name)
    values = []
    if default is not None:
        start = skip_space(text, pos)
        if text[start:start + 1] == "[":
            value, pos = group(text, start, "[", "]")
        else:
            value = default
        values.append(value)
    for _ in range(argc - len(values)):
        start = skip_space(text, pos)
        if text[start:start + 1] == "{":
            value, pos = group(text, start)
        elif text[start:start + 1] == "\\":
            _, pos = command(text, start)
            value = text[start:pos]
        elif start < len(text):
            value, pos = text[start], start + 1
        else:
            raise ParseError("Missing formatting override argument: " + name)
        values.append(value)
    if argc == 0:
        pos = skip_space(text, pos)  # control-word separator is not a text token
    if re.search(r"#(?![1-9])|#[1-9][0-9]", replacement):
        raise ParseError("Unsupported formatting override parameter: " + name)
    def substitute(match):
        index = int(match[1]) - 1
        if index >= len(values):
            raise ParseError("Unbound formatting override parameter: " + name)
        return values[index]
    return re.sub(r"#([1-9])", substitute, replacement), pos


def formatting_declaration(text, pos, macros):
    """Recognize source-defined presentation bindings, never consume other declarations."""
    kind, cursor = command(text, pos)
    if kind not in {"newcommand", "renewcommand", "providecommand", "DeclareRobustCommand", "def", "gdef", "edef", "xdef"}:
        return None
    cursor = skip_space(text, cursor)
    cursor += int(text[cursor:cursor + 1] == "*")
    cursor = skip_space(text, cursor)
    if text[cursor:cursor + 1] == "{":
        target, cursor = group(text, cursor)
        match = re.fullmatch(r"\s*\\([A-Za-z@]+)\s*", target)
        if not match:
            return None
        name = match[1]
    elif text[cursor:cursor + 1] == "\\":
        name, cursor = command(text, cursor)
    else:
        return None
    if name not in FORMATTING_BINDINGS:
        return None
    if kind == "newcommand":
        # These kernel commands already exist: a valid replacement requires
        # an explicit renewal/definition, rather than ignoring LaTeX's error.
        raise ParseError("newcommand cannot redefine existing formatting command: " + name)
    if kind in {"gdef", "edef", "xdef"}:
        raise ParseError("Dynamic/global formatting definition requires TeX semantics: " + kind)
    argc, default = 0, None
    if kind == "def":
        brace = text.find("{", cursor)
        if brace < 0:
            raise ParseError("Malformed formatting definition")
        parameters = re.sub(r"\s+", "", text[cursor:brace])
        argc = len(parameters) // 2
        if parameters != "".join("#" + str(i) for i in range(1, argc + 1)):
            raise ParseError("Delimited formatting definition requires TeX semantics")
        replacement, cursor = group(text, brace, inline_literals=False)
    else:
        cursor = skip_space(text, cursor)
        if text[cursor:cursor + 1] == "[":
            count, cursor = group(text, cursor, "[", "]")
            if not re.fullmatch(r"[0-9]", count):
                raise ParseError("Invalid formatting argument count")
            argc = int(count)
            cursor = skip_space(text, cursor)
            if text[cursor:cursor + 1] == "[":
                default, cursor = group(text, cursor, "[", "]")
                if not argc:
                    raise ParseError("Formatting optional argument without parameter")
        replacement, cursor = latex_replacement(text, cursor)
    # These names already have a kernel definition; providecommand is a no-op.
    if kind != "providecommand":
        macros[name] = (argc, default, replacement)
    return name, cursor


def latex_replacement(text, pos):
    """Đọc argument declaration dạng group hoặc một token, không thực thi.

    Replacement của primitive def vẫn bắt buộc dùng group(), không đi qua đây.
    """
    pos = skip_space(text, pos)
    if text[pos:pos+1] == "{":
        return group(text, pos, inline_literals=False)
    if text[pos:pos+1] == "\\":
        token, end = command(text, pos)
        if token.isspace():
            raise ParseError("Unsupported whitespace replacement token")
        return text[pos:end], end
    if pos < len(text) and re.fullmatch(r"[A-Za-z0-9.,;:+*/=-]", text[pos]):
        return text[pos], pos + 1
    raise ParseError("Unsupported/missing LaTeX replacement token")


def literal_abstract_alias_projection(text):
    """Spell kernel begin/end aliases as environments, only after validation."""
    aliases = {name: ("begin", name) for name in ("quotation", "quote", "center", "flushleft", "flushright")}
    aliases.update({"end" + name: ("end", name) for name in tuple(aliases)})
    out, pos = [], 0
    while pos < len(text):
        if text[pos] != "\\":
            out.append(text[pos])
            pos += 1
            continue
        name, end = command(text, pos)
        if name in aliases:
            action, env = aliases[name]
            out.append("\\" + action + "{" + env + "}")
        else:
            out.append(text[pos:end])
        pos = end
    return "".join(out)


def literal_abstract_redefinition(argc, default, before, after, macros, local_environments=(), depth=0):
    """Bounded literal replacement; render all visible prefix/suffix in Tree."""
    if argc or default is not None or depth >= 32 or len(before) + len(after) > 20000:
        return False
    stack = []
    for text in (before, after):
        pos = 0
        while pos < len(text):
            if text[pos] == "{":
                value, pos = group(text, pos)
                if not literal_abstract_redefinition(0, None, value, "", macros, local_environments, depth + 1):
                    return False
            elif text[pos] == "\\":
                name, pos = command(text, pos)
                if name in macros:
                    return False
                if name in {"textbf", "textit", "emph", "textrm", "textsf", "textsc"}:
                    value, pos = group(text, pos)
                    if not literal_abstract_redefinition(0, None, value, "", macros, local_environments, depth + 1):
                        return False
                elif name in {"begin", "end", "quotation", "endquotation", "quote", "endquote",
                              "center", "endcenter", "flushleft", "endflushleft", "flushright", "endflushright"}:
                    if name in {"begin", "end"}:
                        env, pos = group(text, pos)
                    else:
                        env = name[3:] if name.startswith("end") else name
                        name = "end" if name.startswith("end") else "begin"
                    if (env not in {"quote", "quotation", "center", "flushleft", "flushright", "minipage"}
                            or env in local_environments or {env, "end" + env} & macros.keys()):
                        return False
                    if name == "end":
                        if not stack or stack.pop() != env:
                            return False
                    else:
                        stack.append(env)
                        if env == "minipage":
                            cursor = skip_space(text, pos)
                            if text[cursor:cursor + 1] == "[":
                                placement, pos = group(text, cursor, "[", "]")
                                if placement.strip() not in {"t", "c", "b"}:
                                    return False
                            value, pos = group(text, pos)
                            references = set(re.findall(r"\\([A-Za-z@]+)", value))
                            if references & macros.keys() or not re.fullmatch(
                                    r"\s*(?:[0-9.]*\\(?:textwidth|linewidth|columnwidth)|[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:pt|em|ex|mm|cm|in|bp|pc|sp))\s*", value):
                                return False
                elif name in {"vspace", "hspace"}:
                    pos += int(text[pos:pos + 1] == "*")
                    value, pos = group(text, pos)
                    if not re.fullmatch(r"\s*[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)\s*", value):
                        return False
                elif name not in {"par", "noindent", "small", "footnotesize", "normalsize",
                                  "large", "bfseries", "itshape", "smallskip", "medskip", "bigskip"}:
                    return False
            elif text[pos] in "#$^&}" or ord(text[pos]) < 32 and not text[pos].isspace():
                return False
            else:
                pos += 1
    return not stack


def literal_proof_redefinition(argc, default, before, after, macros):
    """Recognize source-written prose/font/spacing wrappers, never TeX state."""
    if (argc, default) not in {(0, None), (1, "Proof")}:
        return False
    allowed = {"par", "smallskip", "medskip", "bigskip", "noindent", "textit",
               "emph", "textbf", "bfseries", "bf", "it", "itshape", "hspace",
               "hfill", "nobreak", "quad", "vspace", "goodbreak", " ",
               "square", "blacksquare", "Box", "qed"}
    commands = set(re.findall(r"\\([A-Za-z@]+|.)", before + "\n" + after))
    if not commands <= allowed or commands & macros.keys():
        return False
    # Only the declared heading parameter can be substituted by the existing
    # environment reader. No extra parameter tokens or declarations are guessed.
    residual = (before + after).replace("#1", "") if argc else before + after
    return "#" not in residual


def _skip_active_definition(text, token, end):
    """Return the end of a literal \\def-family, \\let or \\newif declaration (ADR-003)."""
    cursor = skip_space(text, end)
    if token in {"newcommand", "renewcommand", "providecommand", "DeclareRobustCommand"}:
        cursor += int(text[cursor:cursor + 1] == "*")
        cursor = skip_space(text, cursor)
        if text[cursor:cursor + 1] == "{":
            _, cursor = group(text, cursor)
        else:
            _, cursor = command(text, cursor)
        cursor = options(text, options(text, cursor))
        _, cursor = group(text, skip_space(text, cursor))
        return cursor
    if text[cursor:cursor + 1] != "\\":
        raise ParseError("Declarations inside literal conditional require scoped TeX semantics")
    _, cursor = command(text, cursor)
    if token == "newif":
        return cursor
    if token == "let":
        cursor = skip_space(text, cursor)
        cursor += int(text[cursor:cursor + 1] == "=")
        cursor = skip_space(text, cursor)
        if text[cursor:cursor + 1] == "\\":
            _, cursor = command(text, cursor)
            return cursor
        return cursor + 1
    brace = text.find("{", cursor)
    if brace < 0 or re.search(r"[\\{}]", text[cursor:brace]):
        raise ParseError("Declarations inside literal conditional require scoped TeX semantics")
    _, cursor = group(text, brace)
    return cursor


def constant_branch(text, pos, name, *, truth=None, known=(), declarations=False, operand_end=None, projection=None,
                    tolerant=False):
    """Select literal TeX true/false only; unknown predicates stay unsupported.

    No macro expansion or filesystem probing occurs while finding the boundary.
    Active declarations need the explicitly supported declaration subset.
    Inactive definitions are token-scanned without registering or executing them.
    """
    _, start = command(text, pos)
    start = start if operand_end is None else operand_end
    cursor, level, split = start, 1, None
    primitives = {"if", "ifx", "ifnum", "ifdim", "ifdefined", "ifcat", "ifodd",
                  "ifcase", "iftrue", "iffalse", "ifmmode", "ifhmode", "ifvmode",
                  "ifinner", "ifcsname", "ifeof", "ifvoid", "ifhbox", "ifvbox"}
    while cursor < len(text):
        if text[cursor] != "\\":
            cursor += 1
            continue
        token, end = command(text, cursor)
        decision = (name == "iftrue") if name in {"iftrue", "iffalse"} else truth
        inactive = (decision is False and split is None or decision is True and split is not None)
        if token in {"newcommand", "renewcommand", "providecommand", "DeclareRobustCommand"} and declarations and not inactive:
            # Skip a whole definition while locating conditional boundaries.
            # Only the selected branch will be interpreted by expand().
            after = skip_space(text, end)
            after += int(text[after:after + 1] == "*")
            after = skip_space(text, after)
            if text[after:after + 1] == "{":
                _, after = group(text, after)
            else:
                _, after = command(text, after)
            after = options(text, options(text, after))
            _, cursor = group(text, after)
            continue
        if token in {"def", "gdef", "edef", "xdef", "newcommand", "renewcommand",
                     "providecommand", "DeclareRobustCommand", "newif", "let"}:
            # Inactive TeX branches scan tokens but never execute definitions.
            # Do not skip replacement bodies: nested conditional tokens still
            # participate in TeX's skipped-branch balancing.
            if inactive:
                cursor = end
                continue
            if tolerant and decision is not None:
                # ADR-003: a conditional is not a TeX group, so a definition in the
                # SELECTED branch executes normally once spliced back. Skip its body
                # (never expanded by TeX while defining) when balancing \if/\fi.
                cursor = _skip_active_definition(text, token, end)
                continue
            raise ParseError("Declarations inside literal conditional require scoped TeX semantics")
        if token == "verb":
            raise ParseError("Verbatim inside literal conditional is unsupported")
        if token in primitives or token in known:
            level += 1
        elif token.startswith("if") and token not in primitives and token != "iff":
            raise ParseError("Unknown conditional boundary: " + token)
        elif token == "else" and level == 1:
            if split is not None:
                raise ParseError("Duplicate else in literal conditional")
            split = (cursor, end)
        elif token == "or" and level == 1:
            raise ParseError("Unexpected or in literal conditional")
        elif token == "fi":
            level -= 1
            if not level:
                true_branch = text[start:split[0] if split else cursor]
                false_branch = text[split[1]:cursor] if split else ""
                if name in {"iftrue", "iffalse"}:
                    truth = name == "iftrue"
                if truth is None:
                    if true_branch.strip() != false_branch.strip():
                        if projection is None or projection(true_branch) != projection(false_branch):
                            raise ParseError("Compiler-dependent conditional has different branches: " + name)
                        return projection(true_branch), end
                    return true_branch, end
                return (true_branch if truth else false_branch), end
        cursor = end
    raise ParseError("Unclosed literal conditional: " + name)


def preamble_rendering_projection(text):
    """Canonical M2 evidence for rendering-only preamble branches, not truth."""
    packages, pos = [],0
    while (pos := skip_space(text,pos)) < len(text):
        name,pos = command(text,pos)
        if name == "DeclareGraphicsExtensions":
            value,pos = group(text,pos)
            if not re.fullmatch(r"\s*\.[A-Za-z0-9]+(?:\s*,\s*\.[A-Za-z0-9]+)*\s*",value):
                raise ParseError("Unsupported graphics-extension conditional")
        elif name == "usepackage":
            raw_options = "";cursor = skip_space(text,pos)
            if text[cursor:cursor+1] == "[":
                raw_options,pos = group(text,cursor,"[","]")
            value,pos = group(text,pos);names = [v.strip() for v in value.split(',')]
            if not set(names) <= {"graphicx","hyperref","color","xcolor","epstopdf"}:
                raise ParseError("Unsupported conditional preamble package")
            for item in raw_options.split(','):
                item=item.strip()
                if not item:continue
                if not re.fullmatch(r"(?:dvipdfmx|pdftex|dvips|final|hyperindex|colorlinks(?:=(?:true|false))?|backref=page|(?:linkcolor|filecolor|citecolor|urlcolor|allcolors)=[A-Za-z0-9!.-]+)",item):
                    raise ParseError("Unsupported conditional package interpretation option")
            packages.extend(n for n in names if n != "epstopdf")
        elif name == "hypersetup":
            _, pos = group(text, pos)
        else:
            raise ParseError("Unsupported conditional preamble rendering command: " + name)
    return ''.join(r'\usepackage{'+name+'}' for name in packages)
