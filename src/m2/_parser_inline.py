"""Math, citation tokens and local macro expansion on the owning Tree."""
from __future__ import annotations

from ._parser_specs import SI_UNIT_COMMANDS
from ._parser_specs import _CITATION_RE
from .latex import ParseError
from .latex import citation_keys
from .latex import command
from .latex import group
from .latex import options
from .latex import skip_space
from .latex import splice_tokens
from .latex import strip_math_padding
import re
import unicodedata


class InlineContent:
    """Behavior only; state is supplied by Tree and its current ParseFrame."""

    def _command_short_citation(self, frame):
        # A source macro may emit this token after bibliography's lexical
        # projection. Route through the normal citation handler, never
        # substitute canonical keys twice or drop evidence validation.
        frame.text = splice_tokens(frame.text, frame.pos, r"\citeyear", frame.end)
        self.warnings.append("Short citation normalized to citeyear; source keys retained until canonical mapping")
        return True

    def _command_citation_alias(self, frame):
        key, start = group(frame.text, frame.end)
        label, frame.end = group(frame.text, start)
        keys = citation_keys(r"\cite{" + key + "}")
        if len(keys) != 1 or keys[0] != key.strip():
            raise ParseError("Citation alias requires one literal source key")
        key = keys[0]
        if key in self.citation_labels and self.citation_labels[key] != label:
            raise ParseError("Conflicting citation alias definition: " + key)
        self.citation_labels[key] = label
        # It is a declaration, not a citation. The existing citetalias /
        # citepalias path retains canonical evidence in elements; keep
        # the exact source display label here rather than invent prose.
        self.layout_metadata.append(dict(command=frame.name, source_key=key, label=label))

    def _command_number(self, frame):
        start = options(frame.text, frame.end)
        value, frame.end = group(frame.text, start)
        if not re.fullmatch(r"[+\-0-9.eE]+", value.strip()):
            raise ParseError("Unsupported nonliteral siunitx number")
        frame.buffer.append(self.formatting_projection(frame.text[frame.pos:frame.end]))  # Preserve formatting rather than guess a locale.

    def _command_quantity(self, frame):
        # As with num, retain the source quantity rather than guess
        # locale, unit spelling or package rendering options. Consume
        # its balanced syntax as one token so unit macros are not
        # mistaken for independent prose commands.
        start = options(frame.text, frame.end)
        if frame.name == "qty" and frame.text[skip_space(frame.text, frame.end):start].strip() not in {"", "[mode=text]", "[mode=math]"}:
            raise ParseError("Unsupported siunitx qty options")
        value, start = group(frame.text, start)
        if frame.name == "SI":
            start = options(frame.text, start)  # optional pre-unit (siunitx v2)
        unit, frame.end = group(frame.text, start)
        if not re.fullmatch(r"[+\-0-9.eE()]+", value.strip()) or not re.search(r"[0-9]", value):
            raise ParseError("Unsupported nonliteral siunitx quantity")

        if any(token not in SI_UNIT_COMMANDS for token in re.findall(r"\\([A-Za-z@]+|.)", unit)):
            raise ParseError("Unsupported siunitx unit; preserve source for interpretation: " + unit)
        if frame.name == "qty" and self.gatherer.macros.keys() & set(re.findall(r"\\([A-Za-z@]+)", unit)):
            raise ParseError("Locally redefined siunitx quantity unit")
        frame.buffer.append(self.formatting_projection(frame.text[frame.pos:frame.end]))
        self.layout_metadata.append(dict(command=frame.name, number=value, unit=unit, normalization="source_quantity_retained"))

    def _command_unit(self, frame):
        start = options(frame.text, frame.end)
        unit, frame.end = group(frame.text, start)
        if any(token not in SI_UNIT_COMMANDS for token in re.findall(r"\\([A-Za-z@]+|.)", unit)):
            raise ParseError("Unsupported siunitx unit; preserve source for interpretation: " + unit)
        frame.buffer.append(self.formatting_projection(frame.text[frame.pos:frame.end]))
        self.layout_metadata.append(dict(command=frame.name, unit=unit, normalization="source_unit_retained"))

    def _command_inline_verbatim(self, frame):
        start = frame.end + int(frame.text[frame.end:frame.end + 1] == "*")
        delimiter = frame.text[start:start + 1]
        stop = frame.text.find(delimiter, start + 1) if delimiter else -1
        if stop < 0:
            raise ParseError("Unclosed inline verbatim")
        frame.end = stop + 1
        frame.buffer.append(self.formatting_projection(frame.text[frame.pos:frame.end]))

    def _command_reference_range(self, frame):
        _, start = group(frame.text, frame.end)
        _, frame.end = group(frame.text, start)
        frame.buffer.append(self.formatting_projection(frame.text[frame.pos:frame.end]))

    def _command_bibliography_control(self, frame):
        keys,frame.end = group(frame.text,frame.end)
        requested = citation_keys(r"\cite{"+keys+"}")
        if set(requested) - getattr(self.gatherer,"bst_control_keys",set()):
            raise ParseError("IEEE bibliography control entries unavailable: " + keys)
        self.layout_metadata.append(dict(command=frame.name, control_keys=requested))

    def _command_sized_delimiter(self, frame):
        start = skip_space(frame.text, frame.end)
        if frame.text[start:start + 1] in {"(", ")", "[", "]", "|", "."}:
            frame.end = start + 1
        elif frame.text[start:start + 1] == "\\":
            delimiter, frame.end = command(frame.text, start)
            if delimiter not in {"{", "}", "langle", "rangle", "lvert", "rvert", "lVert", "rVert", "vert", "Vert"}:
                raise ParseError("Unsupported sized delimiter: " + delimiter)
        else:
            raise ParseError("Missing literal sized delimiter")
        frame.buffer.append(self.formatting_projection(frame.text[frame.pos:frame.end]))

    def _command_restatement(self, frame):
        theorem, heading, statement = self.restatements[frame.name]
        frame.end += int(frame.text[frame.end:frame.end + 1] == "*")
        self.expansions += 1
        if self.expansions > 10000:
            raise ParseError("Restatable replay expansion limit/cycle")
        frame.flush()
        container = self.add("component", theorem, frame.current())
        self.layout_metadata.append(dict(command=frame.name, restatable_replay=True))
        if heading:
            self.parse(heading, container, frame.depth + 1)
        self.parse(statement, container, frame.depth + 1)

    def _command_local_macro(self, frame):
        argc, default, replacement = self.gatherer.macros[frame.name]
        # This command path is prose: inline/display math is consumed
        # as a whole before macro expansion. For the whole, nonnested
        # ifmmode-name idiom, TeX therefore selects the text branch.
        # Preserve even differing branches exactly as defined; do not
        # infer that one branch was an author's typo.
        mode = re.fullmatch(r"\\ifmmode\s*(.*?)\\else\s*\$(.*?)\$\s*\\fi\s*",
                            replacement, re.S)
        if (mode and not re.search(r"\\(?:if[a-zA-Z]*|else|fi)\b|\$", mode[1] + mode[2])):
            replacement = r"\ensuremath{" + mode[2].strip() + "}"
            self.warnings.append("Math-mode name macro uses its source-defined text branch in prose: " + frame.name)
        if re.search(r"\\ifmmode\b", replacement):
            raise ParseError("Unsupported math-mode conditional in macro \\" + frame.name +
                             ": only a whole nonnested math-name form is supported in prose")
        if argc is None:
            raise ParseError(f"Parameterized TeX primitive macro unsupported: {frame.name}")
        start = frame.end
        values = []
        if default is not None:
            start = skip_space(frame.text, start)
            if frame.text[start:start + 1] == "[":
                val, start = group(frame.text, start, "[", "]")
            else:
                val = default
            values.append(val)
        for _ in range(argc - len(values)):
            val, start = group(frame.text, start)
            values.append(val)
        for idx, val in reversed(list(enumerate(values, 1))):
            replacement = replacement.replace("#" + str(idx), val)
        self.expansions += 1
        if self.expansions > 10000 or len(frame.text) + len(replacement) > 16 * 1024 * 1024:
            raise ParseError("Macro expansion limit/cycle")
        frame.text = splice_tokens(frame.text, frame.pos, replacement, start)
        return True

    def _command_accent(self, frame):
        start = skip_space(frame.text, frame.end)
        if frame.text[start:start + 1] == "{":
            value, frame.end = group(frame.text, start)
        elif frame.text[start:start + 1] == "\\":
            base, frame.end = command(frame.text, start)
            if base not in {"i", "j"} or base in self.gatherer.macros:
                raise ParseError("Unsupported control-word text accent")
            value = "\\" + base
        else:
            value, frame.end = frame.text[start:start + 1], start + 1
        if value.strip() in {r"\i", r"\j"}:
            if value.strip()[1:] in self.gatherer.macros:
                raise ParseError("Locally redefined dotless accent base")
            value = {r"\i": "i", r"\j": "j"}[value.strip()]
        if value == "" and frame.name == "^":
            frame.buffer.append(r"\textasciicircum{}")
            frame.pos = frame.end
            return True
        if len(value) != 1:
            raise ParseError("Unsupported compound text accent")
        mark = {"'": "\u0301", '"': "\u0308", chr(96): "\u0300", "^": "\u0302",
                "~": "\u0303", "=": "\u0304", ".": "\u0307", "c": "\u0327",
                "v": "\u030c", "u": "\u0306", "H": "\u030b", "r": "\u030a", "d": "\u0323", "k": "\u0328"}[frame.name]
        frame.buffer.append(unicodedata.normalize("NFC", value + mark))

    def _command_reference_tokens(self, frame):
        is_citation = bool(_CITATION_RE.fullmatch(frame.name))
        if (is_citation or frame.name == "ref" and "hyperref" in self.gatherer.packages) and frame.text[frame.end:frame.end + 1] == "*":
            frame.end += 1
        start = options(frame.text, frame.end)
        if is_citation:
            start = options(frame.text, start)
        count = 2 if frame.name == "href" else 1
        for _ in range(count):
            _, start = group(frame.text, start)
        frame.buffer.append(self.acronym_usage.raw(frame.text[frame.pos:start]))
        frame.end = start

    def _scan_display_math(self, frame):
        frame.front_matter = False
        frame.flush()
        token = "$$" if frame.text.startswith("$$", frame.pos) else r"\["
        closing = "$$" if token == "$$" else r"\]"
        frame.end = frame.text.find(closing, frame.pos + len(token))
        if frame.end < 0:
            raise ParseError("Unclosed display math")
        if not frame.reference_section:
            self.add("block_formula", r"\begin{equation}" + frame.text[frame.pos + len(token):frame.end].strip() + r"\end{equation}", frame.current())
        frame.pos = frame.end + len(closing)
        return True

    def _scan_inline_math(self, frame):
        frame.front_matter = False
        opening = "$" if frame.text[frame.pos] == "$" else r"\("
        closing = "$" if opening == "$" else r"\)"
        frame.end, braces = frame.pos + len(opening), 0
        while frame.end < len(frame.text):
            if not braces and frame.text.startswith(closing, frame.end):
                break
            if frame.text[frame.end] == "\\":
                _, frame.end = command(frame.text, frame.end)
                continue
            braces += int(frame.text[frame.end] == "{") - int(frame.text[frame.end] == "}")
            if braces < 0:
                raise ParseError("Unbalanced inline math braces")
            frame.end += 1
        else:
            raise ParseError("Unclosed inline math")
        from .acronyms import active_forms
        if (self.gatherer.acronyms.entries or self.gatherer.acronyms.providers) and active_forms(frame.text[frame.pos + len(opening):frame.end]):
            raise ParseError("Acronym in math requires explicit provider semantics")
        frame.buffer.append(self.formatting_projection("$" + strip_math_padding(frame.text[frame.pos + len(opening):frame.end]) + "$"))
        frame.pos = frame.end + len(closing)
        return True
