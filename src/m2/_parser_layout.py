"""Literal layout/signature readers shared by prose, lists and code."""
from __future__ import annotations

from .latex import ParseError
from .latex import command
from .latex import group
from .latex import literal_length_target
from .latex import skip_space
import re


def color_frame_projection(text, start, gatherer):
    """Read color/xcolor frame signatures; only the final argument is scientific content."""
    cursor, styles = start, []
    for index in range(2):
        cursor = skip_space(text, cursor)
        model = None
        if text[cursor:cursor + 1] == "[":
            if index and "xcolor" not in gatherer.packages:
                raise ParseError("Separate frame/background models require xcolor")
            model, cursor = group(text, cursor, "[", "]")
        color, cursor = group(text, cursor)
        if (model is not None and not re.fullmatch(r"[A-Za-z, ]+", model)
                or not re.fullmatch(r"[A-Za-z0-9!.,;:+*#% /-]+", color.strip())):
            raise ParseError("Nonliteral color-frame specification requires interpretation")
        styles.append(dict(model=model, color=color))
    raw, cursor = group(text, cursor)
    return raw, cursor, styles

def literal_layout_glue(value):
    """A finite dimension plus optional finite stretch/shrink; no TeX execution."""
    dim = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)"
    return bool(re.fullmatch(dim + r"(?:\s+plus\s+" + dim + r")?(?:\s+minus\s+" + dim + r")?", value.strip()))

def literal_case_projection(raw, gatherer, *, upper, depth=0):
    """Case only proven literal prose, fonts and bounded Roman integers.

    Math, citation arguments, executable macros and locale-dependent letters
    need their own casing semantics; never uppercase their source blindly.
    """
    if depth > 32:
        raise ParseError("Literal case wrapper depth limit")
    change = str.upper if upper else str.lower
    out, pos = [], 0
    fonts = {"rm", "it", "bf", "sf", "tt", "em", "sc", "rmfamily",
             "bfseries", "itshape", "sffamily", "ttfamily", "scshape", "normalfont"}
    wrappers = {"textbf", "textit", "emph", "textrm", "textsf", "texttt",
                "textsc", "textnormal", "textup", "textsl", "underline"}
    while pos < len(raw):
        if raw[pos] == "{":
            value, pos = group(raw, pos)
            out.append("{" + literal_case_projection(value, gatherer, upper=upper, depth=depth+1) + "}")
        elif raw[pos] == "\\":
            name, end = command(raw, pos)
            if name in gatherer.macros:
                raise ParseError("Local macro in case wrapper requires expansion semantics: " + name)
            if name in wrappers:
                value, pos = group(raw, end)
                out.append("\\" + name + "{" + literal_case_projection(value, gatherer, upper=upper, depth=depth+1) + "}")
            elif name in fonts:
                out.append(raw[pos:end] + " ")
                pos = skip_space(raw, end)
            elif name == "romannumeral":
                integer = re.match(r"\s*([+-]?[0-9]+)", raw[end:])
                if (not integer or len(integer[1].lstrip("+-")) > 4
                        or not -3999 <= int(integer[1]) <= 3999):
                    raise ParseError("Case wrapper requires a bounded literal Roman integer")
                pos = end + integer.end()
                if raw[pos:pos+1] == "\\":
                    token, after = command(raw, pos)
                    if token != "relax" or token in gatherer.macros:
                        raise ParseError("Expandable Roman terminator in case wrapper")
                    pos = after
                elif raw[pos:pos+1].isspace():
                    pos += 1
                out.append(change(roman_numeral(int(integer[1]))))
            else:
                raise ParseError("Unsupported protected/dynamic case wrapper command: " + name)
        elif raw[pos] in "$#" or not raw[pos].isascii():
            raise ParseError("Math, parameter or locale-dependent case wrapper requires explicit semantics")
        else:
            out.append(change(raw[pos])); pos += 1
    return "".join(out)

def literal_list_layout(text, gatherer):
    """Only list-local spacing assignments; no counters, hooks or labels."""
    dimensions = {"leftmargin", "rightmargin", "listparindent", "itemindent",
                  "labelsep", "labelwidth", "topsep", "itemsep", "parsep", "partopsep"}
    pos, assignments = 0, []
    while (pos := skip_space(text, pos)) < len(text):
        name, pos = command(text, pos)
        if name in gatherer.macros:
            raise ParseError("Local override in list setup: " + name)
        if name in {"raggedright", "raggedleft", "centering", "normalfont", "ttfamily", "sffamily", "rmfamily",
                    "bfseries", "itshape", "small", "footnotesize", "scriptsize", "normalsize"}:
            assignments.append(dict(command=name))
            continue
        if name != "setlength":
            raise ParseError("Unsupported list setup command: " + name)
        target, pos = literal_length_target(text, pos)
        value, pos = group(text, pos)
        if target.strip().lstrip("\\") not in dimensions:
            raise ParseError("Unsupported list setup dimension: " + target)
        names = set(re.findall(r"\\([A-Za-z@]+)", target + value))
        reference = bool(re.fullmatch(r"\\(?:" + "|".join(sorted(dimensions)) + r")", value.strip()))
        if names & gatherer.macros.keys() or not (reference or literal_layout_glue(value)):
            raise ParseError("Dynamic/overridden list setup value")
        assignments.append(dict(target=target, value=value))
    return assignments

def literal_ieee_label_width(text, gatherer, depth=0):
    """Measured text/math only: no citation, state, IO or unknown macro execution."""
    if depth >= 24 or len(text) > 10000:
        return False
    fonts = {"underline", "overline", "mathbf", "mathrm", "mathit", "mathsf", "mathtt", "mathcal", "mathbb", "mathfrak"}
    symbols = {"alpha", "beta", "gamma", "delta", "epsilon", "theta", "lambda", "mu", "nu", "xi", "pi", "rho", "sigma", "tau", "phi", "psi", "omega", "Gamma", "Delta", "Theta", "Lambda", "Xi", "Pi", "Sigma", "Phi", "Psi", "Omega"}
    pos = 0
    while pos < len(text):
        if text[pos] == "{":
            value, pos = group(text, pos)
            if not literal_ieee_label_width(value, gatherer, depth + 1):
                return False
        elif text[pos] == "\\":
            name, pos = command(text, pos)
            if name in gatherer.macros:
                return False
            if name in fonts:
                value, pos = group(text, pos)
                if not literal_ieee_label_width(value, gatherer, depth + 1):
                    return False
            elif name not in symbols:
                return False
        elif text[pos] not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789 .,$_^()+*/=-":
            return False
        else:
            pos += 1
    return text.count("$") % 2 == 0

def ieee_list_layout(text, gatherer):
    pos = 0
    while (pos := skip_space(text, pos)) < len(text):
        name, pos = command(text, pos)
        if name in gatherer.macros:
            raise ParseError("Local override in IEEE list setup: " + name)
        if name == "IEEEsetlabelwidth":
            value, pos = group(text, pos)
            if not literal_ieee_label_width(value, gatherer):
                raise ParseError("Nonliteral IEEE list label-width argument")
        elif name not in {"IEEEusemathlabelsep", "IEEEiedlabeljustifyc", "IEEEiedlabeljustifyl", "IEEEiedlabeljustifyr"}:
            raise ParseError("Unsupported IEEE list setup command: " + name)

def roman_numeral(number):
    """Render the bounded literal Roman form used by the uppercase idiom."""
    number, rendered = max(0, number), ""
    for unit, letters in ((1000,"M"),(900,"CM"),(500,"D"),(400,"CD"),(100,"C"),(90,"XC"),(50,"L"),(40,"XL"),(10,"X"),(9,"IX"),(5,"V"),(4,"IV"),(1,"I")):
        count, number = divmod(number, unit)
        rendered += letters * count
    return rendered

def layout_column_spec(spec, argc, gatherer):
    """Validate a purely visual subset of array columns; never execute it."""
    pos, columns = 0, 0
    number = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
    while (pos := skip_space(spec, pos)) < len(spec):
        char = spec[pos]
        if char in "lcr":
            columns += 1
            pos += 1
        elif char == "X" and "tabularx" in gatherer.packages:
            columns += 1
            pos += 1
        elif char in "pmb":
            width, pos = group(spec, pos + 1)
            valid = (re.fullmatch(number + r"\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)", width.strip())
                     or re.fullmatch(number + r"\s*\\(?:textwidth|linewidth|columnwidth)", width.strip()))
            references = re.findall(r"\\([A-Za-z]+)", width)
            if any(name in gatherer.macros for name in references):
                raise ParseError("Locally redefined custom column width register")
            parameter = re.fullmatch(r"#([1-9])", width.strip())
            if not valid and not (parameter and int(parameter[1]) <= argc):
                raise ParseError("Unsupported custom column width: " + width)
            columns += 1
        elif char in "><":
            decoration, pos = group(spec, pos + 1)
            cursor = 0
            while (cursor := skip_space(decoration, cursor)) < len(decoration):
                token, after = command(decoration, cursor)
                if token in gatherer.macros:
                    raise ParseError("Locally redefined custom column decoration: " + token)
                if token in {"centering", "raggedleft", "raggedright", "arraybackslash"}:
                    cursor = after
                elif token in {"RaggedLeft", "RaggedRight", "Centering"} and "ragged2e" in gatherer.packages:
                    cursor = after
                elif token == "columncolor" and "colortbl" in gatherer.packages:
                    color, cursor = group(decoration, after)
                    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9!._-]*", color.strip()):
                        raise ParseError("Unsupported custom column color")
                elif token == "hsize":
                    match = re.match(r"\s*=\s*" + number + r"\s*\\hsize(?![A-Za-z@])", decoration[after:])
                    if not match:
                        raise ParseError("Unsupported custom column hsize expression")
                    cursor = after + match.end()
                else:
                    raise ParseError("Custom column decoration can insert content or needs TeX semantics: " + token)
        elif char == "|":
            pos += 1
        else:
            raise ParseError("Unsupported custom column type syntax near " + spec[pos:pos+60])
    if not columns:
        raise ParseError("Custom column type has no alignment column")
