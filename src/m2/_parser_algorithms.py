"""Listing configuration and structured algorithm statements."""
from __future__ import annotations

from ._parser_layout import literal_layout_glue
from ._parser_specs import LEVELS
from .latex import ParseError
from .latex import algorithm_declaration
from .latex import command
from .latex import group
from .latex import options
from .latex import resolve_listing_options
from .latex import skip_space
from .latex import splice_tokens
import re


class AlgorithmContent:
    """Behavior only: instance state remains owned and initialized by Tree."""

    def listing_config(self, raw_options):
        """Dùng chung validation listings; không thực thi escape hoặc style động."""
        config = dict(self.listing_options)
        styles = config.pop("@styles", {})
        languages = config.pop("@languages", set())
        config.update(resolve_listing_options(raw_options or "", styles))
        language = config.get("language", "")
        # listings names are case insensitive; [dialect] is not part
        # of the base language identity. Neither form bypasses the
        # refusal to interpret a source-defined language.
        base_language = re.sub(r"^\[[^\]\\{}]*\]\s*", "", language).strip().casefold()
        if base_language in {value.strip().casefold() for value in languages}:
            raise ParseError("Source-defined listing language requires interpretation: " + language)
        # Formatting is preserved as evidence. TeX escape modes,
        # substitutions and selective line ranges require separate
        # semantics and cannot be passed off as literal code.
        unsafe = {"mathescape", "texcl", "escapechar", "escapeinside", "literate", "firstline", "lastline", "linerange", "firstnumber", "deletekeywords", "alsoletter", "alsodigit", "morecomment", "morestring", "moredelim"}
        for key in unsafe & config.keys():
            if key in {"mathescape", "texcl"} and config[key].strip().lower() == "false":
                continue
            raise ParseError("Unsupported lstlisting interpretation option: " + key)
        allowed = {"language", "frame", "aboveskip", "belowskip", "showstringspaces", "columns", "basicstyle", "numbers", "numberstyle", "keywordstyle", "commentstyle", "stringstyle", "breaklines", "breakatwhitespace", "tabsize", "xleftmargin", "breakindent", "caption", "title", "label", "mathescape", "texcl", "backgroundcolor", "rulecolor", "framerule", "captionpos", "keepspaces", "upquote", "lineskip", "xrightmargin", "numbersep", "showspaces", "showtabs", "stepnumber"}
        unknown = config.keys() - allowed
        if unknown:
            raise ParseError("Unsupported lstlisting option: " + sorted(unknown)[0])
        for key in {"basicstyle", "numberstyle", "keywordstyle", "commentstyle", "stringstyle"} & config.keys():
            style, cursor = config[key], 0
            while (cursor := skip_space(style, cursor)) < len(style):
                if style[cursor] != "\\":
                    raise ParseError("Unsupported visible text in lstlisting style: " + key)
                token, cursor = command(style, cursor)
                if token in self.gatherer.macros:
                    raise ParseError("Locally redefined lstlisting style command: " + token)
                if token == "color":
                    color, cursor = group(style, cursor)
                    if not re.fullmatch(r"[A-Za-z0-9!._:-]+", color):
                        raise ParseError("Unsupported dynamic lstlisting style color: " + key)
                elif token not in {"small", "footnotesize", "tiny", "scriptsize", "ttfamily", "bfseries", "itshape", "normalfont", "normalsize"}:
                    raise ParseError("Unsupported executable lstlisting style: " + key)
        for flag in {"showspaces", "showtabs"} & config.keys():
            if config[flag] not in {"true", "false"}:
                raise ParseError("Unsupported listing display flag: " + flag)
        if "stepnumber" in config and not re.fullmatch(r"[1-9][0-9]*", config["stepnumber"]):
            raise ParseError("Unsupported listing number step")
        if "upquote" in config and config["upquote"] not in {"true","false"}:
            raise ParseError("Unsupported lstlisting upquote flag")
        for padding in {"lineskip","xrightmargin","numbersep"} & config.keys():
            if not literal_layout_glue(config[padding]):
                raise ParseError("Unsupported dynamic listing padding: " + padding)
        if "keepspaces" in config and config["keepspaces"] not in {"true", "false"}:
            raise ParseError("Unsupported lstlisting keepspaces flag")
        if "captionpos" in config and config["captionpos"] not in {"t", "b"}:
            raise ParseError("Unsupported lstlisting caption position")
        if "framerule" in config and not re.fullmatch(r"[0-9.]+(?:pt|em|ex|mm|cm)", config["framerule"]):
            raise ParseError("Unsupported lstlisting frame dimension")
        for key in {"backgroundcolor", "rulecolor"} & config.keys():
            if not re.fullmatch(r"\\color\s*\{[A-Za-z0-9!._:-]+\}", config[key]) or "color" in self.gatherer.macros:
                raise ParseError("Unsupported executable listing color: " + key)
        return config

    def parse_algorithm_argument(self, text, parent, depth):
        """Gi? binding algorithm2e c?c b? trong t?ng argument/block."""
        saved = (self.algorithm_keywords.copy(), self.algorithm_functions.copy(), self.algorithm_programs.copy())
        try:
            self.parse(text, parent, depth)
        finally:
            self.algorithm_keywords, self.algorithm_functions, self.algorithm_programs = saved

    def algorithmic_closing_spacing(self, text):
        """Only literal layout after a closing statement; never consume prose."""
        pos = 0
        while (pos := skip_space(text, pos)) < len(text):
            if text[pos] != "\\":
                return False
            name, pos = command(text, pos)
            if name in self.gatherer.macros:
                return False
            if name in {"vspace", "hspace"}:
                pos += int(text[pos:pos + 1] == "*")
                value, pos = group(text, pos)
                if not re.fullmatch(r"\s*[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)\s*", value):
                    return False
            elif name not in {"smallskip", "medskip", "bigskip"}:
                return False
        return True

    def algorithmic(self, text, parent, depth):
        """Read algorithmic/algpseudocode statements without executing branches."""
        canonical = {"STATE": "STATE", "State": "STATE", "Statex": "STATEX",
                     "REQUIRE": "REQUIRE", "Require": "REQUIRE",
                     "ENSURE": "ENSURE", "Ensure": "ENSURE",
                     "FOR": "FOR", "For": "FOR", "ForAll": "FORALL", "FORALL": "FORALL",
                     "WHILE": "WHILE", "While": "WHILE", "IF": "IF", "If": "IF",
                     "ELSE": "ELSE", "Else": "ELSE", "ELSIF": "ELSIF", "ElsIf": "ELSIF",
                     "ENDFOR": "ENDFOR", "EndFor": "ENDFOR", "ENDIF": "ENDIF", "EndIf": "ENDIF",
                     "ENDWHILE": "ENDWHILE", "EndWhile": "ENDWHILE",
                     "Function": "FUNCTION", "EndFunction": "ENDFUNCTION",
                     "Procedure": "PROCEDURE", "EndProcedure": "ENDPROCEDURE",
                     "RETURN": "RETURN", "Return": "RETURN",
                     "Repeat": "REPEAT", "REPEAT": "REPEAT", "Until": "UNTIL", "UNTIL": "UNTIL"}
        positions, pos, braces, math = [], 0, 0, None
        while pos < len(text):
            if text[pos] == "\\":
                name, end = command(text, pos)
                if name == "verb":
                    start = end + int(text[end:end + 1] == "*")
                    delimiter = text[start:start + 1]
                    stop = text.find(delimiter, start + 1) if delimiter else -1
                    if stop < 0:
                        raise ParseError("Unclosed algorithmic verbatim")
                    end = stop + 1
                elif name == "(" and not math:
                    math = ")"
                elif name == math:
                    math = None
                elif name in {"Repeat", "REPEAT", "Until", "UNTIL"} and braces == 0 and not math and name in self.gatherer.macros:
                    raise ParseError("Locally redefined algorithmic control: " + name)
                elif name in canonical and braces == 0 and not math and not (name in {"Return", "RETURN"} and name in self.gatherer.macros):
                    positions.append((pos, end, canonical[name]))
                pos = end
            else:
                if text[pos] == "$":
                    math = None if math == "$" else "$"
                if not math:
                    braces += int(text[pos] == "{") - int(text[pos] == "}")
                pos += 1
        prefix = text[:positions[0][0]] if positions else text
        harmless = r"\s*(?:(?:\\label\s*\{[^{}]*\}|\\(?:small|footnotesize|scriptsize|normalsize|medskip|smallskip|bigskip)\b)\s*)*"
        if not positions or not re.fullmatch(harmless,prefix):
            raise ParseError("Unsupported text before first algorithmic statement")
        if prefix.strip():
            self.parse(prefix,parent,depth+1)
        stack, current = [], parent
        self.pseudocode_depth += 1
        try:
            for index, (_, start, name) in enumerate(positions):
                stop = positions[index + 1][0] if index + 1 < len(positions) else len(text)
                fragment = text[start:stop]
                if name == "RETURN":
                    if not fragment.strip():
                        self.add("sentence", "return", current)
                    else:
                        self.parse(r"\Return " + fragment,current,depth+1)
                elif name == "REPEAT":
                    if fragment.strip():
                        raise ParseError("Unsupported text after algorithmic Repeat")
                    block = self.add("component", "repeat", current)
                    stack.append(dict(kind="REPEAT", parent=current, block=block, has_else=False))
                    if len(stack) > 60:
                        raise ParseError("Algorithmic nesting exceeds 60")
                    current = block
                elif name == "UNTIL":
                    if not stack or stack[-1]["kind"] != "REPEAT":
                        raise ParseError("Unbalanced algorithmic UNTIL")
                    condition, after = group(fragment, 0)
                    if fragment[after:].strip():
                        raise ParseError("Unsupported text after algorithmic Until")
                    until = self.add("component", "until", current)
                    self.parse(condition, until, depth + 1)
                    current = stack.pop()["parent"]
                elif name in {"STATE", "STATEX", "REQUIRE", "ENSURE"}:
                    if not fragment.strip() and name != "STATEX":
                        if name == "STATE" and index + 1 < len(positions) and positions[index + 1][2] == "RETURN":
                            continue  # State Return is one statement, not an empty State.
                        if name == "STATE" and any(
                                other in {"STATE", "RETURN"} and text[after:(positions[j + 1][0] if j + 1 < len(positions) else len(text))].strip()
                                for j, (_, after, other) in enumerate(positions)):
                            # A blank item within a substantive algorithm is a
                            # numbered spacer. An entirely empty algorithm remains
                            # invalid, preserving the earlier rejection policy.
                            self.layout_metadata.append(dict(environment="algorithmic", command=name, blank_line=True))
                            continue
                        raise ParseError("Empty algorithmic " + name)
                    target = self.add("component", name.lower(), current) if name in {"REQUIRE", "ENSURE"} else current
                    self.parse(fragment, target, depth + 1)
                elif name in {"FOR", "FORALL", "IF", "WHILE", "FUNCTION", "PROCEDURE", "ELSIF"}:
                    condition, end = group(fragment, 0)
                    signature = None
                    if name in {"FUNCTION", "PROCEDURE"}:
                        signature, end = group(fragment, end)
                    tail = re.sub(r"\\label\s*\{[^{}]*\}", "", fragment[end:])
                    allowed_tail = re.sub(r"\\hfill\b|:\s*", "", tail)
                    allowed_tail = re.sub(r"\\\\(?:\s*\[[^\]]*\])?", "", allowed_tail)
                    comment = re.match(r"\s*\\(?:Comment|COMMENT)\b", allowed_tail)
                    displayed = re.match(r"\s*\\begin\s*\{(?:equation\*?|align\*?|gather\*?)\}",allowed_tail)
                    if allowed_tail.strip() and not comment and not displayed:
                        raise ParseError("Unsupported text after algorithmic condition")
                    if name == "ELSIF":
                        if not stack or stack[-1]["kind"] != "IF" or stack[-1]["has_else"]:
                            raise ParseError("Unbalanced algorithmic ELSIF")
                        current = self.add("component", "elsif", stack[-1]["block"])
                    else:
                        block = self.add("component", name.lower(), current)
                        stack.append(dict(kind="FOR" if name == "FORALL" else name, parent=current,
                                          block=block, has_else=False))
                        if len(stack) > 60:
                            raise ParseError("Algorithmic nesting exceeds 60")
                        current = block
                    self.parse(condition, current, depth + 1)
                    if signature is not None:
                        self.parse(signature, current, depth + 1)
                    if tail.strip():
                        self.parse(tail, current, depth + 1)
                elif name == "ELSE":
                    if fragment.strip() or not stack or stack[-1]["kind"] != "IF" or stack[-1]["has_else"]:
                        raise ParseError("Unbalanced algorithmic ELSE")
                    stack[-1]["has_else"] = True
                    current = self.add("component", "else", stack[-1]["block"])
                else:
                    tail = re.sub(r"\\label\s*\{[^{}]*\}", "", fragment)
                    spacing_only = bool(re.fullmatch(r"\s*(?:\\setstretch\s*\{(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\}\s*)+", tail))
                    linebreak_only = bool(re.fullmatch(r"\s*(?:\\\\(?:\s*\[[^\]]*\])?\s*)*",tail))
                    literal_spacing = self.algorithmic_closing_spacing(tail)
                    if (tail.strip() and not spacing_only and not linebreak_only and not literal_spacing) or not stack or stack[-1]["kind"] != name[3:]:
                        raise ParseError("Unbalanced algorithmic " + name)
                    current = stack.pop()["parent"]
                    if spacing_only or (linebreak_only or literal_spacing) and tail.strip():
                        self.parse(tail, current, depth + 1)
            if stack:
                raise ParseError("Unclosed algorithmic control block")
        finally:
            self.pseudocode_depth -= 1

    def _command_algorithm_declaration(self, frame):
        declaration, frame.end = algorithm_declaration(frame.text, frame.end, frame.name)
        target = declaration["target"]
        if target in self.gatherer.macros:
            raise ParseError("Local macro conflicts with algorithm declaration")
        if frame.name == "SetKwFunction":
            self.algorithm_functions[target] = declaration["label"]
        else:
            self.algorithm_programs[target] = declaration
        self.layout_metadata.append(declaration)

    def _command_algorithm_function(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        frame.text = splice_tokens(frame.text, frame.pos, self.algorithm_functions[frame.name] + "(" + raw + ")", frame.end)
        return True

    def _command_algorithm_program(self, frame):
        declaration = self.algorithm_programs[frame.name]
        header, start = group(frame.text, frame.end)
        body, frame.end = group(frame.text, start)
        frame.flush()
        program = self.add("component", declaration["label"], frame.current())
        self.parse_algorithm_argument(header + declaration["separator"], program, frame.depth + 1)
        self.parse_algorithm_argument(body, program, frame.depth + 1)
        if declaration["ending"]:
            self.add("sentence", declaration["ending"], program)

    def _command_algorithm_io(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        frame.flush()
        container = self.add("component", {"KwIn":"input", "KwOut":"output", "KwResult":"result", "KwRet":"return", "KwData":"data"}[frame.name], frame.current())
        self.parse_algorithm_argument(raw, container, frame.depth + 1)

    def _command_algorithm_comment(self, frame):
        start = skip_space(frame.text, frame.end)
        star = frame.text[start:start + 1] == "*"
        start += int(star)
        start = skip_space(frame.text, start)
        alignment = None
        if frame.text[start:start + 1] == "[":
            if not star:
                raise ParseError("Algorithm comment alignment requires starred form")
            alignment, start = group(frame.text, start, "[", "]")
            if alignment not in {"h", "f", "r", "l"}:
                raise ParseError("Unsupported algorithm comment alignment")
        raw, frame.end = group(frame.text, start)
        frame.flush()
        container = self.add("component", "comment", frame.current())
        self.parse_algorithm_argument(raw, container, frame.depth + 1)
        self.layout_metadata.append(dict(command=frame.name, starred=star, alignment=alignment))

    def _command_algorithm_either(self, frame):
        condition,start=group(frame.text,frame.end)
        yes,start=group(frame.text,start)
        no,frame.end=group(frame.text,start)
        frame.flush()
        block=self.add("component","if",frame.current())
        self.parse_algorithm_argument(condition,block,frame.depth+1)
        then=self.add("component","then",block)
        self.parse_algorithm_argument(yes,then,frame.depth+1)
        otherwise=self.add("component","else",block)
        self.parse_algorithm_argument(no,otherwise,frame.depth+1)

    def _command_algorithm_repeat(self, frame):
        condition, start = group(frame.text, frame.end)
        body, frame.end = group(frame.text, start)
        frame.flush()
        container = self.add("component", "repeat", frame.current())
        self.parse_algorithm_argument(body, container, frame.depth + 1)
        until = self.add("component", "until", container)
        self.parse_algorithm_argument(condition, until, frame.depth + 1)

    def _command_algorithm_block(self, frame):
        condition = None
        start = skip_space(frame.text, frame.end)
        attached = None
        if frame.text[start:start + 1] == "(":
            opening = start
            cursor = skip_space(frame.text, start + 1)
            comment, cursor = command(frame.text, cursor)
            if comment not in {"tcp", "tcc"} or comment in self.gatherer.macros:
                raise ParseError("Unsupported algorithm side comment")
            cursor += int(frame.text[cursor:cursor + 1] == "*")
            cursor = options(frame.text, cursor)
            _, cursor = group(frame.text, cursor)
            closing = skip_space(frame.text, cursor)
            if frame.text[closing:closing + 1] != ")":
                raise ParseError("Unsupported algorithm side comment boundary")
            attached, start = frame.text[opening + 1:closing], closing + 1
        if frame.name != "Else":
            condition, start = group(frame.text, start)
        raw, frame.end = group(frame.text, start)
        frame.flush()
        container = self.add("component", frame.name.lower(), frame.current())
        if attached is not None:
            self.parse_algorithm_argument(attached, container, frame.depth + 1)
        if condition is not None:
            self.parse_algorithm_argument(condition, container, frame.depth + 1)
        self.parse_algorithm_argument(raw, container, frame.depth + 1)

    def _command_algorithm_keyword(self, frame):
        # algorithmic declares these zero-argument connectives locally
        # inside its environment. A source-defined keyword still wins.
        keyword = "algorithmic" + frame.name.lower()
        if keyword in self.gatherer.macros:
            frame.text = splice_tokens(frame.text, frame.pos, "\\" + keyword + "{} ", frame.end)
            return True
        frame.buffer.append(frame.name.lower() + " ")

    def _command_algorithm_line_comment(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        frame.flush()
        container = self.add("component", "comment", frame.current())
        self.parse(raw, container, frame.depth + 1)

    def _command_algorithm_call(self, frame):
        target, start = group(frame.text, frame.end)
        arguments, frame.end = group(frame.text, start)
        frame.text = frame.text[:frame.pos] + target + "(" + arguments + ")" + frame.text[frame.end:]
        return True

    def _command_algorithm_input(self, frame):
        target, start = group(frame.text, frame.end)
        label, frame.end = group(frame.text, start)
        if not re.fullmatch(r"[A-Za-z]+", target) or target in self.gatherer.macros or target in LEVELS:
            raise ParseError("Unsafe algorithm keyword declaration: " + target)
        if frame.name == "SetKwInput" and not (
                re.fullmatch(r"Kw[A-Z][A-Za-z]*", target) or target in {"Input", "Output", "Data", "Require", "Ensure"}):
            raise ParseError("Unsupported/colliding algorithm input target")
        self.algorithm_keywords[target] = label

    def _command_algorithm_custom_input(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        frame.flush()
        label = self.algorithm_keywords[frame.name]
        canonical = {"KwIn":"input", "KwOut":"output", "KwData":"data", "KwRet":"return", "KwResult":"result"}.get(frame.name)
        if canonical is not None and label.casefold() == canonical:
            label = canonical
        container = self.add("component", label, frame.current())
        self.parse_algorithm_argument(raw, container, frame.depth + 1)
