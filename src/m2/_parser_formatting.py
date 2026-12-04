"""Formatting overrides and caption normalization on the owning Tree."""
from __future__ import annotations

from ._parser_layout import color_frame_projection
from ._parser_layout import literal_case_projection
from ._parser_layout import roman_numeral
from ._parser_state import ParseFrame
from ._parser_specs import CAPTION_NOTATION_ARITY, CAPTION_SOURCE_TOKENS
from ._parser_specs import FONT_SIZE_ENVS
from ._parser_specs import FORMATTING
from ._parser_specs import KEEP_COMMANDS
from ._parser_specs import _CITATION_RE
from .latex import FORMATTING_BINDINGS
from .latex import ParseError
from .latex import command
from .latex import environment
from .latex import formatting_declaration
from .latex import formatting_replacement
from .latex import formatting_snapshot
from .latex import group
from .latex import mask_literals
from .latex import mask_root_inline_verbatim
from .latex import normalize
from .latex import options
from .latex import restore_formatting
from .latex import skip_space
from .latex import splice_tokens
import re


class FormattedLeaves:
    """Behavior only: instance state remains owned and initialized by Tree."""

    def literal_font_override(self, name):
        """Reuse the existing proven font-size rule before generic binding expansion."""
        binding = self.gatherer.macros.get(name)
        return (name in FONT_SIZE_ENVS | {"small", "footnotesize", "scriptsize", "normalsize"}
                and binding is not None and binding[:2] == (0, None)
                and re.fullmatch(r"\\@setfontsize\s*\\" + re.escape(name)
                                 + r"\s*\{\s*\d+(?:\.\d+)?pt\s*\}\s*\{\s*\d+(?:\.\d+)?pt\s*\}",
                                 binding[2].strip()) is not None)

    def formatting_projection(self, text, depth=0):
        """Resolve presentation overrides before normalization of opaque leaves."""
        if (not FORMATTING_BINDINGS.intersection(self.gatherer.macros)
                and not re.search(r"\\(?:renewcommand|newcommand|providecommand|DeclareRobustCommand|def)\b", text)):
            return text
        bindings = formatting_snapshot(self.gatherer.macros)
        try:
            return self._formatting_projection(text, depth)
        finally:
            restore_formatting(self.gatherer.macros, bindings)

    def _formatting_projection(self, text, depth):
        if depth > 40:
            raise ParseError("Formatting override expansion depth/cycle")
        out, pos = [], 0
        while pos < len(text):
            if text[pos] == "{":
                value, end = group(text, pos)
                out.append("{" + self.formatting_projection(value, depth + 1) + "}")
                pos = end
                continue
            if text[pos] != "\\":
                out.append(text[pos]); pos += 1
                continue
            declaration = formatting_declaration(text, pos, self.gatherer.macros)
            if declaration is not None:
                pos = declaration[1]
                continue
            name, end = command(text, pos)
            if name == "verb":
                start = end + int(text[end:end + 1] == "*")
                delimiter = text[start:start + 1]
                stop = text.find(delimiter, start + 1) if delimiter else -1
                if stop < 0:
                    raise ParseError("Unclosed inline verbatim")
                end = stop + 1
            elif name in {"url", "path", "label", "ref", "eqref"} or _CITATION_RE.fullmatch(name) or name == "nocite":
                end += int(text[end:end + 1] == "*")
                end = options(text, options(text, end))
                _, end = group(text, end)
            elif name in FORMATTING_BINDINGS and name in self.gatherer.macros:
                if self.literal_font_override(name):
                    pos = end
                    continue
                replacement, end = formatting_replacement(name, text, end, self.gatherer.macros)
                out.append(self.formatting_projection(replacement, depth + 1))
                pos = end
                continue
            out.append(text[pos:end]); pos = end
        return "".join(out)

    def normalize_caption_leaf(self, text):
        """Expand proven literal names in captions, not cells, math or resource IDs."""
        declarations = self.gatherer.caption_macro_declarations
        # Quote/keyword wrappers can add visible punctuation or labels; they are
        # not literal font changes even though the prose parser supports them.
        literal_wrappers = FORMATTING - {"enquote", "textquote", "keywords", "rlap"}
        literal_characters = 0

        def literal(name, chain=(), use_ordinal=None):
            self.expansions += 1
            if self.expansions > 10000:
                raise ParseError("Caption literal expansion limit")
            if name in chain or len(chain) >= 16:
                raise ParseError("Caption literal macro cycle/depth: " + name)
            evidence = declarations.get(name, [])
            definition = self.gatherer.macros.get(name)
            use_ordinal = (self.gatherer.caption_first_uses.get(name, -1)
                           if use_ordinal is None else use_ordinal)
            if (len(evidence) != 1 or not evidence[0]["unscoped"]
                    or evidence[0]["ordinal"] >= use_ordinal
                    or evidence[0]["kind"] not in {"newcommand", "def"}
                    or evidence[0]["definition"] != definition
                    or definition is None or definition[:2] != (0, None)):
                raise ParseError("Unverified/scoped/redefined caption macro: " + name)

            def flatten(body):
                pieces, cursor, space = [], 0, False

                def append(value):
                    nonlocal literal_characters
                    literal_characters += len(value)
                    if literal_characters > 16 * 1024 * 1024:
                        raise ParseError("Caption literal expansion limit")
                    pieces.append(value)

                while cursor < len(body):
                    char = body[cursor]
                    if char == "{":
                        raw, cursor = group(body, cursor)
                        value, nested_space = flatten(raw)
                        if nested_space:
                            raise ParseError("Nonterminal caption xspace: " + name)
                        append(value)
                    elif char == "\\":
                        token, end = command(body, cursor)
                        if token == "xspace":
                            if (token in self.gatherer.macros or token in declarations
                                    or body[end:].strip()):
                                raise ParseError("Unverified/nonterminal caption xspace: " + name)
                            space, cursor = True, len(body)
                        elif token in self.gatherer.macros or token in declarations:
                            value, nested_space = literal(token, (*chain, name), use_ordinal)
                            if nested_space and body[end:].strip():
                                raise ParseError("Nonterminal caption xspace: " + name)
                            append(value)
                            space, cursor = nested_space, skip_space(body, end)
                        elif token in literal_wrappers:
                            raw, cursor = group(body, skip_space(body, end))
                            value, nested_space = flatten(raw)
                            if nested_space:
                                raise ParseError("Nonterminal caption xspace: " + name)
                            append(value)
                        else:
                            raise ParseError("Nonliteral caption macro replacement: " + name)
                    elif char in "#$&_^}":
                        raise ParseError("Nonliteral caption macro replacement: " + name)
                    else:
                        append(char)
                        cursor += 1
                return "".join(pieces), space
            value, space = flatten(definition[2])
            return value, space

        def text_candidate(name, chain=()):
            if name in chain or len(chain) >= 16:
                raise ParseError("Caption literal macro cycle/depth: " + name)
            definition = self.gatherer.macros.get(name)
            if definition is None:
                return True
            argc, default, body = definition
            tokens = set(re.findall(r"\\([A-Za-z@]+|.)", body))
            forbidden = {"input", "include", "def", "gdef", "edef", "xdef", "let",
                         "futurelet", "csname", "newcommand", "renewcommand",
                         "bibliography", "addbibresource"}
            if (tokens & forbidden or any(t.startswith("if") for t in tokens)
                    or any(_CITATION_RE.fullmatch(t) or t == "nocite" for t in tokens)):
                raise ParseError("Dynamic/citation-generating caption macro: " + name)
            literal_body = not re.search(r"[#$&_^]", body)
            for token in sorted(tokens & self.gatherer.macros.keys()):
                if token != "xspace" and not text_candidate(token, (*chain, name)):
                    literal_body = False
            return (argc == 0 and default is None and literal_body
                    and tokens <= literal_wrappers | self.gatherer.macros.keys() | {"xspace"})

        def opaque_arguments(raw, end, argc=None):
            end += int(raw[end:end + 1] == "*")
            end = options(raw, options(raw, end))
            if argc is None:
                while raw[skip_space(raw, end):skip_space(raw, end) + 1] == "{":
                    _, end = group(raw, skip_space(raw, end))
            else:
                for _ in range(argc):
                    _, end = group(raw, skip_space(raw, end))
            return end

        def prose(raw, depth=0):
            if depth > 40:
                raise ParseError("Caption normalization depth limit")
            out, pos = [], 0
            while pos < len(raw):
                if raw[pos] == "{":
                    value, end = group(raw, pos)
                    out.append("{" + prose(value, depth + 1) + "}")
                elif raw[pos] == "$" or raw.startswith((r"\(", r"\["), pos):
                    token = "$" if raw[pos] == "$" else raw[pos:pos + 2]
                    closing = {"$": "$", r"\(": r"\)", r"\[": r"\]"}[token]
                    cursor, braces = pos + len(token), 0
                    while cursor < len(raw):
                        if not braces and raw.startswith(closing, cursor):
                            break
                        if raw[cursor] == "\\":
                            _, cursor = command(raw, cursor)
                        else:
                            braces += int(raw[cursor] == "{") - int(raw[cursor] == "}")
                            cursor += 1
                    if cursor >= len(raw):
                        raise ParseError("Unclosed caption math")
                    end = cursor + len(closing)
                    out.append(raw[pos:end])
                elif raw[pos] == "\\":
                    name, end = command(raw, pos)
                    if name == "verb":
                        start = end + int(raw[end:end + 1] == "*")
                        delimiter = raw[start:start + 1]
                        stop = raw.find(delimiter, start + 1) if delimiter else -1
                        if not delimiter or delimiter.isspace() or stop < 0:
                            raise ParseError("Unclosed caption inline verbatim")
                        end = stop + 1
                        out.append(raw[pos:end])
                    elif name in self.gatherer.macros or name in declarations:
                        if not text_candidate(name):
                            argc, default, body = self.gatherer.macros[name]
                            if name in FORMATTING | {"bf", "it", "tt", "sf", "rm", "em",
                                                       "bfseries", "itshape"}:
                                # normalize() removes built-in formatting wrappers.
                                # A local replacement may add scientific text; only
                                # a proven one-argument identity wrapper is safe.
                                tokens = set(re.findall(r"\\([A-Za-z@]+)", body))
                                fonts = {"bf", "it", "tt", "sf", "bfseries", "itshape", "rm", "em"}
                                projected = re.sub(r"\\(?:bf|it|tt|sf|bfseries|itshape|rm|em)\b", "", body)
                                identity = (argc == 1 and default is None
                                            and not tokens & self.gatherer.macros.keys()
                                            and tokens <= FORMATTING | fonts
                                            and re.sub(r"[{}\s]", "", normalize(projected)) == "#1")
                                if not identity:
                                    raise ParseError("Local caption formatting override changes content: " + name)
                            # Do not infer text for existing source forms outside
                            # the literal-name subset.
                            end = opaque_arguments(raw, end, None if argc is None else
                                                   argc - int(default is not None))
                            out.append(raw[pos:end])
                            self.gatherer.math_aliases_used.add(
                                "Caption source macro outside literal normalization: " + name)
                        else:
                            value, space = literal(name)
                            after = skip_space(raw, end)
                            following = raw[after:after + 1]
                            if space and following and following not in ".,:;!?)]}'~" and not following.isalnum():
                                end = opaque_arguments(raw, end, 0)
                                out.append(raw[pos:end])
                                self.gatherer.math_aliases_used.add(
                                    "Caption source macro with unresolved xspace boundary: " + name)
                            else:
                                end = after
                                if space and following and following.isalnum():
                                    value += " "
                                out.append(value)
                                self.gatherer.math_aliases_used.add("Caption literal macro from source: " + name)
                    elif name == "endnote" and "endnotes" in self.gatherer.packages:
                        start = skip_space(raw, end)
                        marker = ""
                        if raw[start:start + 1] == "[":
                            number, start = group(raw, start, "[", "]")
                            if not re.fullmatch(r"[0-9]+", number.strip()):
                                raise ParseError("Nonliteral caption endnote marker")
                            marker = "[" + number + "]"
                        visible, end = group(raw, start)
                        if re.search(r"\\(?:endnote|endnotemark|endnotetext)\b", visible):
                            raise ParseError("Nested/split caption endnote requires note-state semantics")
                        out.append(r"\footnote" + marker + "{" + prose(visible, depth + 1) + "}")
                        self.warnings.append("Caption endnote normalized at call site; complete content retained")
                    elif name == "looseness":
                        number = re.match(r"\s*=?\s*([+-]?[0-9]+)(?![A-Za-z0-9.])", raw[end:])
                        if not number:
                            raise ParseError("Unsupported nonliteral caption looseness")
                        end += number.end()
                        out.append(raw[pos:end])
                        self.gatherer.math_aliases_used.add("Caption paragraph layout retained: looseness")
                    elif name in {"unskip", "hfill", "vfill", "hfil", "vfil", "relax",
                                  "normalfont", "nobreak", "leavevmode", "raggedbottom",
                                  "flushbottom", "selectfont", "upshape", "rmfamily",
                                  "sffamily", "ttfamily", "mdseries", "slshape", "scshape"}:
                        # These kernel declarations consume no argument. A
                        # following group remains visible scientific content.
                        out.append(" ")
                        self.gatherer.math_aliases_used.add("Caption presentation declaration normalized: " + name)
                    elif (name in {"scalebox", "rotatebox", "resizebox"}
                          and self.gatherer.packages & {"graphicx", "graphics"}):
                        # Reuse prose signature validation, then normalize only
                        # the displayed argument. Do not lex dimensions as prose.
                        frame = ParseFrame(self, raw, self.root, depth)
                        frame.pos, frame.end, frame.name = pos, end, name
                        handler = {"scalebox": self._command_scale_box,
                                   "rotatebox": self._command_rotate_box,
                                   "resizebox": self._command_resize_box}[name]
                        handler(frame)
                        end = frame.end
                        stop = frame.text.index(frame.scope_end, pos)
                        out.append("{" + prose(frame.text[pos:stop], depth + 1) + "}")
                        self.gatherer.math_aliases_used.add("Caption graphics presentation normalized: " + name)
                    elif (name in {"hyperlink", "hypertarget"}
                          and "hyperref" in self.gatherer.packages):
                        target, start = group(raw, end)
                        if not target or re.search(r"[\\{}\s]", target):
                            raise ParseError("Unsupported dynamic hyperlink anchor")
                        start = skip_space(raw, start)
                        visible, end = group(raw, start)
                        # The anchor is an opaque identifier; visible text still
                        # needs caption macro/citation validation recursively.
                        out.append(raw[pos:start] + "{" + prose(visible, depth + 1) + "}")
                    elif (name in {"degr", "arcdeg", "arcmin", "arcsec"}
                          and ((self.gatherer.document_class or "").startswith("aastex")
                               or name == "arcsec" and self.gatherer.document_class == "aa")):
                        # Use the same provider and glyphs as the prose handler;
                        # math segments above remain untouched.
                        out.append({"degr": "\u00b0", "arcdeg": "\u00b0", "arcmin": "\u2032", "arcsec": "\u2033"}[name])
                        end = skip_space(raw, end)
                    elif name == "hbox":
                        # Only the same braced, width-free form supported in
                        # prose. The box syntax and nested scientific content
                        # remain in the raw figure/table leaf.
                        start = skip_space(raw, end)
                        visible, end = group(raw, start)
                        out.append(raw[pos:start] + "{" + prose(visible, depth + 1) + "}")
                    elif name == "kern":
                        dimension = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)"
                        match = re.match(r"\s*(" + dimension + r")(?![A-Za-z0-9.])", raw[end:])
                        if not match:
                            raise ParseError("Unsupported nonliteral caption kern dimension")
                        end += match.end()
                        out.append(raw[pos:end])
                    elif name == "AA":
                        # Kernel ringed-A/angstrom glyph, as in Tree.parse.
                        out.append("\u00c5")
                        end = skip_space(raw, end)
                    elif name == "sc":
                        # Kernel small-caps declaration has no argument. Retain
                        # its source syntax and let the enclosing group bound it.
                        out.append(raw[pos:end])
                    elif name in FORMATTING or name == "textmd":
                        # Kernel medium-series wrapper: preserve its source syntax
                        # and recursively validate visible caption text. Local
                        # definitions have already taken the macro branch above.
                        if name == "textmd" and "mdseries" in self.gatherer.macros:
                            raise ParseError("Local medium-series override requires caption interpretation")
                        start = skip_space(raw, end)
                        value, end = group(raw, start)
                        out.append(raw[pos:start] + "{" + prose(value, depth + 1) + "}")
                    elif name == "textcolor" and self.gatherer.packages & {"xcolor", "color"}:
                        # Preserve the existing color wrapper and color identifier;
                        # only its visible text participates in literal expansion.
                        start = options(raw, end)
                        _, start = group(raw, start)
                        start = skip_space(raw, start)
                        value, end = group(raw, start)
                        out.append(raw[pos:start] + "{" + prose(value, depth + 1) + "}")
                    elif (_CITATION_RE.fullmatch(name) or name == "nocite"
                          or name in KEEP_COMMANDS or name in {"label", "hyperref", "crefrange", "Crefrange"}):
                        # Keys, URLs and reference/resource identifiers are opaque.
                        end += int(raw[end:end + 1] == "*")
                        end = options(raw, options(raw, end))
                        while raw[skip_space(raw, end):skip_space(raw, end) + 1] == "{":
                            _, end = group(raw, skip_space(raw, end))
                        out.append(raw[pos:end])
                    elif name == "begin":
                        env, start = group(raw, skip_space(raw, end))
                        _, end = environment(raw, start, env)
                        out.append(raw[pos:end])
                        self.gatherer.math_aliases_used.add(
                            "Caption source environment outside literal normalization: " + env)
                    elif name in FONT_SIZE_ENVS | {"scriptsize", "small", "footnotesize", "normalsize"}:
                        # Reuse the existing font-size family; no new prose semantics.
                        out.append(raw[pos:end])
                    elif name in {"textdownarrow", "textuparrow"}:
                        # Keep the source glyph and direction in existing raw captions.
                        # Do not strip it or infer a replacement character.
                        out.append(raw[pos:end])
                    elif name in {"colorbox", "fcolorbox", "fbox", "textcolor", "raisebox",
                                  "color", "hspace", "vspace",
                                  "textcircled", "texorpdfstring", "subref", "ang", "etal",
                                  "ie", "eg", "strut", "protect", "tiny", "huge", "Huge",
                                  "@", "-", "xspace", "space", "sethlcolor", "hl",
                                  "textbar", "footnotemark", "hphantom", "ding",
                                  "justifying", "newline", "S", "P", "textquotedblleft",
                                  "textquotedblright", "textquoteleft", "textquoteright",
                                  "'", '"', chr(96), "^", "~", "=", ".", "c", "v", "u", "H", "r", "d", "k"}:
                        # These forms already have handlers in Tree.parse.
                        # Preserve their syntax; do not add a generic skip rule.
                        end = opaque_arguments(raw, end)
                        out.append(raw[pos:end])
                    elif name in {"%", "&", "_", "#", "$", "{", "}", "\\", " ", ",", ";", "!",
                                  "centering", "small", "footnotesize", "normalsize",
                                  "bfseries", "itshape", "rm", "em", "bf", "it", "tt", "sf", "LaTeX", "TeX",
                                  "ldots", "dots", "textendash", "textemdash", "textpercent"} | CAPTION_SOURCE_TOKENS:
                        out.append(raw[pos:end])
                    elif name in CAPTION_NOTATION_ARITY:
                        end = opaque_arguments(raw, end, CAPTION_NOTATION_ARITY[name])
                        out.append(raw[pos:end])
                    elif name == "text":
                        start = skip_space(raw, end)
                        value, end = group(raw, start)
                        out.append(raw[pos:start] + "{" + prose(value, depth + 1) + "}")
                    else:
                        raise ParseError("Unverified caption command: " + name)
                else:
                    end = pos + 1
                    out.append(raw[pos:end])
                pos = end
            return "".join(out)

        probe = mask_root_inline_verbatim(mask_literals(text))
        edits, pos = [], 0
        while pos < len(probe):
            if probe[pos] != "\\":
                pos += 1
                continue
            name, end = command(probe, pos)
            if name == "caption":
                if name in self.gatherer.macros or name in declarations:
                    raise ParseError("Locally redefined caption needs scoped semantics")
                start = end + int(text[end:end + 1] == "*")
                start = options(text, start)
                start = skip_space(text, start)
                value, end = group(text, start)
                edits.append((start + 1, end - 1, prose(value)))
            pos = end
        for start, end, value in reversed(edits):
            text = text[:start] + value + text[end:]
        return text

    def _command_color_frame(self, frame):
        raw, frame.end, styles = color_frame_projection(frame.text, frame.end, self.gatherer)
        self.layout_metadata.append(dict(command=frame.name, styles=styles, effect="color frame normalized"))
        self.warnings.append("Presentation normalized: color frame; complete body argument retained")
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
        return True

    def _command_change_case(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        value = literal_case_projection(raw, self.gatherer, upper=frame.name == "MakeUppercase")
        frame.text = splice_tokens(frame.text, frame.pos, value, frame.end)
        return True

    def _command_relative_font(self, frame):
        start = skip_space(frame.text, frame.end)
        steps = None
        if frame.text[start:start + 1] == "[":
            steps, start = group(frame.text, start, "[", "]")
            if not re.fullmatch(r"[1-9]", steps):
                raise ParseError("Unsupported dynamic relative font size")
        raw, frame.end = group(frame.text, start)
        self.layout_metadata.append(dict(command=frame.name, steps=steps))
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
        return True

    def _command_hyperlink_target(self, frame):
        target, start = group(frame.text, frame.end)
        visible, frame.end = group(frame.text, start)
        if not target or re.search(r"[\\{}\s]", target):
            raise ParseError("Unsupported dynamic hyperlink anchor")
        self.layout_metadata.append(dict(command=frame.name, anchor=target))
        frame.text = splice_tokens(frame.text, frame.pos, visible, frame.end)
        return True

    def _command_rotate_box(self, frame):
        start = skip_space(frame.text, frame.end)
        settings = None
        if frame.text[start:start + 1] == "[":
            settings, start = group(frame.text, start, "[", "]")
            if not re.fullmatch(r"\s*origin\s*=\s*[clrtbB]{1,2}\s*", settings):
                raise ParseError("Unsupported rotatebox origin/options")
        angle, start = group(frame.text, start)
        if not re.fullmatch(r"[+-]?(?:[0-9]{1,4}(?:\.[0-9]+)?|\.[0-9]+)",angle.strip()) or abs(float(angle)) > 3600:
            raise ParseError("Unsupported nonliteral rotatebox angle")
        raw, frame.end = group(frame.text, start)
        self.layout_metadata.append(dict(command=frame.name, angle=angle, options=settings))
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
        return True

    def _command_hyperref(self, frame):
        start = skip_space(frame.text, frame.end)
        if frame.text[start:start + 1] == "[":
            target, start = group(frame.text, start, "[", "]")
            if not target.strip() or re.search(r"[{}\\]", target):
                raise ParseError("Unsupported nonliteral hyperref label: " + target)
            targets = [target]
            form = "label"
        else:
            targets = []
            for _ in range(3):
                value, start = group(frame.text, start)
                targets.append(value)
            form = "url_category_name"
        visible, frame.end = group(frame.text, start)
        self.layout_metadata.append(dict(command=frame.name, form=form, targets=targets, visible=visible))
        # Reparse the complete displayed text, including nested math,
        # local macros and citations. The destination is not prose.
        frame.text = splice_tokens(frame.text, frame.pos, visible, frame.end)
        return True

    def _command_uppercase(self, frame):
        start = skip_space(frame.text, frame.end)
        expanded = False
        if frame.text[start:start + 1] == "\\":
            token, after = command(frame.text, start)
            if token != "expandafter":
                raise ParseError("Unsupported uppercase token expansion: " + token)
            start, expanded = after, True
        value, frame.end = group(frame.text, start)
        if expanded:
            literal = re.fullmatch(r"\s*\\romannumeral\s*([+-]?[0-9]+)\s*(?:\\relax\s*)?", value)
            if not literal or not -3999 <= int(literal[1]) <= 3999:
                raise ParseError("Unsupported uppercase Roman expression: literal integer required")
            frame.buffer.append(roman_numeral(int(literal[1])))
        elif value.isascii() and not re.search(r"[\\$]", value):
            frame.text = splice_tokens(frame.text, frame.pos, value.upper(), frame.end)
            return True
        else:
            # Case-changing arbitrary TeX tokens can alter citation
            # keys, labels or mathematics. Require separate semantics.
            raise ParseError("Unsupported uppercase content: commands/math or non-ASCII tokens")

    def _command_resize_box(self, frame):
        start = skip_space(frame.text, frame.end)
        star = frame.text[start:start + 1] == "*"
        start += int(star)
        width, start = group(frame.text, start)
        height, start = group(frame.text, start)
        for dimension in (width, height):
            if dimension.strip() == "!":
                continue
            refs = re.findall(r"\\([A-Za-z@]+)", dimension)
            valid = re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)", dimension.strip())
            valid = valid or re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)?\\(?:textwidth|linewidth|columnwidth|textheight)",dimension.strip())
            if not valid or self.gatherer.macros.keys() & set(refs):
                raise ParseError("Unsupported dynamic resizebox dimension")
        if width.strip() == height.strip() == "!":
            raise ParseError("Resizebox needs a literal dimension")
        raw, frame.end = group(frame.text, start)
        self.layout_metadata.append(dict(command=frame.name, starred=star, width=width, height=height))
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
        return True

    def _command_underline_soul(self, frame):
        # SOUL underline changes appearance, not the argument's tokens.
        # Reparse rather than normalize raw text: nested citations,
        # math and local macros must retain their existing semantics.
        raw, frame.end = group(frame.text, frame.end)
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
        return True

    def _command_underline_ulem(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
        return True

    def _command_nobreak_dash(self, frame):
        # amsmath only suppresses line breaks around the following
        # dash(es). Keep those characters, including word attachment.
        dash = re.match(r"-{1,3}(?!-)", frame.text[frame.end:])
        if not dash:
            raise ParseError("Unsupported nobreakdash without a literal dash")
        frame.buffer.append(dash[0])
        frame.end += len(dash[0])
        zero_space = re.match(r"\\hspace\s*\{\s*0pt\s*\}", frame.text[frame.end:])
        if zero_space:
            frame.end += len(zero_space[0])

    def _command_phantom(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        # Literal characters size an invisible box. Unknown commands
        # could have side effects (including citations), so refuse them.
        if re.search(r"[\\#${}]", raw):
            raise ParseError("Unsupported nonliteral phantom body")
        self.layout_metadata.append(dict(command=frame.name, hidden_body=raw))

    def _command_circled_text(self, frame):
        value, frame.end = group(frame.text, frame.end)
        # Preserve the circle, not just the letter/digit it encloses.
        # Only literal glyphs or their literal raisebox form are proven.
        if not (re.fullmatch(r"[A-Za-z0-9]", value.strip()) or re.fullmatch(
                r"\\raisebox\s*\{[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:pt|em|ex)\}\s*\{[A-Za-z0-9]\}", value.strip())
                and "raisebox" not in self.gatherer.macros):
            raise ParseError("Unsupported nonliteral circled text")
        frame.buffer.append(self.formatting_projection(frame.text[frame.pos:frame.end]))

    def _command_text_wrapper(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
        return True

    def _command_raise_box(self, frame):
        lift, start = group(frame.text, frame.end)
        start = options(frame.text, start)
        start = options(frame.text, start)
        raw, frame.end = group(frame.text, start)
        self.layout_metadata.append(dict(command=frame.name, lift=lift))
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
        return True

    def _command_frame_box(self, frame):
        start = options(frame.text, frame.end)
        start = options(frame.text, start)
        raw, frame.end = group(frame.text, start)
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
        return True

    def _command_spoken_quote(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        if re.search(r"\\say\b",raw):
            raise ParseError("Nested dirtytalk quotes need quote-depth semantics")
        frame.text = splice_tokens(frame.text,frame.pos,"\u201c"+raw+"\u201d",frame.end)
        return True

    def _command_scale_box(self, frame):
        horizontal, start = group(frame.text, frame.end)
        vertical = None
        start = skip_space(frame.text, start)
        if frame.text[start:start + 1] == "[":
            vertical, start = group(frame.text, start, "[", "]")
        for scale in (horizontal, vertical):
            if scale is not None and (not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", scale.strip())
                                      or float(scale) <= 0):
                raise ParseError("Unsupported nonpositive/nonliteral scalebox factor: " + scale)
        raw, frame.end = group(frame.text, start)
        self.layout_metadata.append(dict(command=frame.name, horizontal=horizontal, vertical=vertical))
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
        return True

    def _command_alignment_line(self, frame):
        value, frame.end = group(frame.text, frame.end)
        # Alignment changes only placement. Reparse every character of
        # its argument, including graphics and unknown nested commands.
        frame.text = frame.text[:frame.pos] + "\n" + value + "\n" + frame.text[frame.end:]
        return True

    def _command_make_box(self, frame):
        sized = frame.text[skip_space(frame.text, frame.end):skip_space(frame.text, frame.end) + 1] == "["
        start = options(frame.text, frame.end)
        start = options(frame.text, start)
        value, frame.end = group(frame.text, start)
        if sized:
            value = " " + value + " "
        frame.text = splice_tokens(frame.text, frame.pos, value, frame.end)
        return True

    def _command_changed_text(self, frame):
        start = options(frame.text, frame.end)
        new, start = group(frame.text, start)
        old, frame.end = group(frame.text, start)
        if new or old:
            raise ParseError("Nonempty changes markup needs an explicit draft/final interpretation")
        self.layout_metadata.append(dict(command=frame.name, new=new, old=old))

    def _command_pdf_string(self, frame):
        visible, start = group(frame.text, frame.end)
        bookmark, frame.end = group(frame.text, start)
        self.layout_metadata.append(dict(command=frame.name, bookmark=bookmark))
        frame.text = splice_tokens(frame.text, frame.pos, visible, frame.end)
        return True

    def _command_math_text(self, frame):
        # REVTeX's explicit amsmath class option loads the provider;
        # do not infer it for unrelated classes or absent options.
        raw, frame.end = group(frame.text, frame.end)
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
        return True

    def _command_smash(self, frame):
        start = skip_space(frame.text, frame.end)
        if frame.text[start:start + 1] == "[":
            _, start = group(frame.text, start, "[", "]")
        value, frame.end = group(frame.text, start)
        frame.text = splice_tokens(frame.text, frame.pos, value, frame.end)
        return True

    def _command_medium_text(self, frame):
        # The kernel wrapper changes font series only. Re-parse every
        # token of its balanced argument, including math and citations;
        # do not add it to FORMATTING, which precedes local macro lookup.
        if "mdseries" in self.gatherer.macros:
            raise ParseError("Local medium-series override requires interpretation")
        value, frame.end = group(frame.text, frame.end)
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(value), frame.end)
        return True

    def _command_formatting_wrapper(self, frame):
        start = skip_space(frame.text, frame.end)
        if frame.text[start:start + 1] != "{" and frame.name in FORMATTING and frame.text[start:start + 1].isalnum():
            value, frame.end = frame.text[start], start + 1
        else:
            value, frame.end = group(frame.text, frame.end)
        # The default wrapper establishes a group; keep only its
        # formatting bindings local while parsing every scientific token.
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(value), frame.end)
        return True

    def _command_text_color(self, frame):
        start = skip_space(frame.text, frame.end)
        model = None
        if frame.text[start:start + 1] == "[":
            model, start = group(frame.text, start, "[", "]")
        color, start = group(frame.text, start)
        value, frame.end = group(frame.text, start)
        self.layout_metadata.append(dict(command=frame.name, color_model=model, color=color))
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(value), frame.end)
        return True
