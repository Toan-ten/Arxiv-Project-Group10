"""Ngữ pháp tĩnh, comment và guard setup dùng chung cho các bộ đọc."""
from __future__ import annotations

import re
from .latex import ParseError, command, group, skip_space, strip_comments


def compact(text):
    return re.sub(r"\s+", "", text)


def presentation(text):
    """Không cho helper mới sinh mục, đọc tệp hay thay đổi cấu trúc danh sách."""
    if re.search(r"\\(?:bibitem|harvarditem|bib|entry|input|include|begin|end|csname|catcode)\b", text):
        raise ParseError("Structural command in .bbl presentation setup")


def mode_branches(text, pos):
    """Đọc đúng một ifmmode không lồng; cả hai nhánh chỉ chứa metadata."""
    start, alternative, cursor = pos, None, pos
    while cursor < len(text):
        if text[cursor] != "\\":
            cursor += 1
            continue
        before = cursor
        name, cursor = command(text, cursor)
        if name == "else" and alternative is None:
            alternative = (before, cursor)
        elif name == "fi":
            if alternative is None:
                raise ParseError("Missing else in .bbl ifmmode metadata")
            left, right = text[start:alternative[0]], text[alternative[1]:before]
            presentation(left + right)
            # Chỉ lệnh ký hiệu/định dạng; không cho định nghĩa hay phép gán.
            if re.search(r"\\(?:def|let|newcommand|renewcommand|expandafter)\b|[=]", left + right):
                raise ParseError("Dynamic .bbl ifmmode metadata")
            return left, right, cursor
        elif name.startswith("if"):
            raise ParseError("Nested/dynamic .bbl metadata conditional")
    raise ParseError("Unclosed .bbl ifmmode metadata")


CFUDOT = r'''\ifmmode\setbox7\hbox{$\accent"5E#1$}\else
\setbox7\hbox{\accent"5E#1}\penalty 10000\relax\fi
\raise 1\ht7 \hbox{\raise.1ex\hbox to 1\wd7{\hss.\hss}}
\penalty 10000 \hskip-1\wd7\penalty 10000\box7'''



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
