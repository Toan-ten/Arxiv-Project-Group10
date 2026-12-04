"""Bounded source-backed conditional operands and branch projection."""
from __future__ import annotations

import re
from ._latex_errors import ParseError
from ._latex_macros import constant_branch, preamble_rendering_projection
from ._latex_errors import MissingResourceError
from ._latex_scanner import command, group, skip_space, splice_tokens


class ConditionalsMixin:
    """Ordered expansion behavior; mutable state belongs to Gatherer/frame."""

    def _branch(self, *args, **kwargs):
        # ADR-003: tolerant mode lets a selected branch carry TeX definitions.
        return constant_branch(*args, tolerant=getattr(self, "tolerant", False), **kwargs)

    def _expand_newif(self, frame):
        if frame.name in self.macros:
            raise ParseError("Locally redefined newif requires TeX semantics")
        target, frame.end = command(frame.text, skip_space(frame.text, frame.end))
        if frame.scope_depth or self.environment_depth or not re.fullmatch(r"if[A-Za-z]+", target) or target in self.macros or target in self.booleans:
            raise ParseError("Scoped/ambiguous newif declaration: " + target)
        if target in {"ifCLASSOPTIONcompsoc", "ifCLASSOPTIONcaptionsoff", "ifCLASSINFOpdf", "ifpdf", "ifPDFTeX"}:
            raise ParseError("Locally redefined external class/engine condition: " + target)
        self.booleans[target] = False
        frame.out.append(" ")

    def _expand_boolean(self, frame):
        if frame.name in self.macros:
            raise ParseError("Locally redefined newif predicate: " + frame.name)
        selected, after = self._branch(frame.text, frame.pos, frame.name, truth=self.booleans[frame.name], known=self.booleans, declarations=True)
        self.math_aliases_used.add("Source newif selected: " + frame.name + "=" + str(self.booleans[frame.name]).lower())
        frame.text = splice_tokens(frame.text, frame.pos, selected, after)
        return 'continue'

    def _expand_character_condition(self, frame):
        if frame.name in self.macros:
            raise ParseError("Locally redefined character conditional requires TeX semantics")
        start = skip_space(frame.text, frame.end)
        # Only two literal character tokens. Control sequences may
        # expand during TeX's comparison, so never assume if0 is false.
        chars = frame.text[start:start + 2]
        if re.fullmatch(r"[A-Za-z0-9{}][\t\r\n]", chars):
            # End of line (or a tab) after the first character is a TeX space
            # token: the common "\if0<newline>" idiom compares 0 with a space.
            chars = chars[0] + " "
        if not re.fullmatch(r"[A-Za-z0-9{} ]{2}", chars):
            raise ParseError("Unsupported conditional/dynamic compilation command: if")
        selected, after = self._branch(frame.text, frame.pos, frame.name, truth=chars[0] == chars[1], known=self.booleans, operand_end=start + 2)
        self.math_aliases_used.add("Literal TeX character comparison from source: " + repr(chars))
        frame.text = splice_tokens(frame.text, frame.pos, selected, after)
        return 'continue'

    def _expand_ifdefined(self, frame):
        if frame.name in self.macros:
            raise ParseError("Locally redefined conditional requires TeX semantics: " + frame.name)
        target, cursor = command(frame.text, skip_space(frame.text,frame.end))
        if not self.condition_symbols.get(target):
            raise ParseError("Unsupported conditional/dynamic compilation command: ifdefined")
        selected, after = self._branch(frame.text,frame.pos,frame.name,truth=True,known=self.booleans,
                                          declarations=True,operand_end=cursor)
        self.math_aliases_used.add("ifdefined verified by prior top-level source declaration: " + target)
        frame.text = splice_tokens(frame.text,frame.pos,selected,after)
        return 'continue'

    def _expand_ifnum(self, frame):
        if frame.name in self.macros:
            raise ParseError("Locally redefined numeric conditional requires TeX semantics")
        def integer_operand(cursor):
            cursor = skip_space(frame.text,cursor)
            if frame.text[cursor:cursor+1] == "\\":
                target,cursor = command(frame.text,cursor)
                definition = self.macros.get(target)
                if (not self.condition_symbols.get(target) or not definition
                        or definition[:2] != (0,None) or not re.fullmatch(r"[+-]?[0-9]{1,10}",definition[2].strip())
                        or frame.text[cursor:cursor+1].isdigit()):
                    raise ParseError("Unsupported conditional/dynamic compilation command: ifnum")
                value = int(definition[2].strip())
                terminator = "macro_space" if definition[2][-1:].isspace() else "macro"
            else:
                match = re.match(r"[+-]?[0-9]{1,10}(?![0-9])",frame.text[cursor:])
                if not match:
                    raise ParseError("Unsupported conditional/dynamic compilation command: ifnum")
                cursor += match.end();value = int(match[0])
                terminator = "literal"
            if abs(value) > 2147483647:
                raise ParseError("TeX integer operand out of range")
            return value,cursor,terminator
        left,cursor,_ = integer_operand(frame.end);cursor = skip_space(frame.text,cursor)
        relation = frame.text[cursor:cursor+1]
        if relation not in {"<", "=", ">"}:
            raise ParseError("Unsupported conditional/dynamic compilation command: ifnum")
        right,cursor,terminator = integer_operand(cursor+1)
        if terminator == "macro":
            # Spaces delimiting a control word are not TeX space tokens.
            # Another digit/macro can therefore extend the same integer.
            cursor = skip_space(frame.text,cursor)
            if frame.text[cursor:cursor+1].isdigit():
                raise ParseError("Unterminated expandable ifnum operand")
        if terminator != "macro_space" and frame.text[cursor:cursor+1] == "\\":
            token,after = command(frame.text,cursor)
            if token != "relax" or token in self.macros:
                raise ParseError("Unterminated expandable ifnum operand")
            cursor = after  # explicit nonexpandable number terminator
        truth = {"<":left<right,"=":left==right,">":left>right}[relation]
        selected,after = self._branch(frame.text,frame.pos,frame.name,truth=truth,known=self.booleans,operand_end=cursor)
        self.math_aliases_used.add("ifnum verified literal/source integers: " + str(left)+relation+str(right))
        frame.text = splice_tokens(frame.text,frame.pos,selected,after)
        return 'continue'

    def _expand_preamble_ifx(self, frame):
        if frame.name in self.macros:
            raise ParseError("Locally redefined identity conditional requires TeX semantics")
        if self.macros.keys() & {"usepackage", "DeclareGraphicsExtensions"}:
            raise ParseError("Locally redefined preamble rendering command")
        _,cursor = command(frame.text,skip_space(frame.text,frame.end))
        _,cursor = command(frame.text,skip_space(frame.text,cursor))
        selected,after = self._branch(frame.text,frame.pos,frame.name,known=self.booleans,operand_end=cursor,
                                         projection=preamble_rendering_projection)
        self.math_aliases_used.add("Engine-independent equivalent preamble package branches: ifx")
        frame.text = splice_tokens(frame.text,frame.pos,selected,after)
        return 'continue'

    def _expand_engine_condition(self, frame):
        if frame.name in self.macros:
            raise ParseError("Locally redefined engine predicate requires TeX semantics: " + frame.name)
        if not self.document_started and self.macros.keys() & {"usepackage", "DeclareGraphicsExtensions"}:
            raise ParseError("Locally redefined preamble rendering command")
        selected, after = self._branch(frame.text, frame.pos, frame.name, known=self.booleans,
                                          projection=None if self.document_started else preamble_rendering_projection)
        self.math_aliases_used.add("Engine-independent identical/projected preamble branches: " + frame.name)
        frame.text = splice_tokens(frame.text, frame.pos, selected, after)
        return 'continue'

    def _expand_ieee_condition(self, frame):
        if self.document_class != "IEEEtran" or frame.name in self.macros:
            raise ParseError("Unverified IEEE class conditional: " + frame.name)
        if any(re.search(r"[^A-Za-z0-9_=.-]", value) for value in self.class_options):
            raise ParseError("Nonliteral IEEE class options require TeX expansion")
        option = frame.name.removeprefix("ifCLASSOPTION")
        if frame.name == "ifCLASSOPTIONcompsoc" and self.class_options & {"comsoc", "transmag"}:
            raise ParseError("Interacting IEEE society class options require class execution")
        if frame.name == "ifCLASSINFOpdf" and self.macros.keys() & {"usepackage", "DeclareGraphicsExtensions"}:
            raise ParseError("Locally redefined preamble rendering command")
        truth = None if frame.name == "ifCLASSINFOpdf" else option in self.class_options
        selected, after = self._branch(frame.text, frame.pos, frame.name, truth=truth, known={
            "ifCLASSOPTIONcompsoc", "ifCLASSOPTIONcaptionsoff", "ifCLASSINFOpdf"},
            projection=preamble_rendering_projection if frame.name == "ifCLASSINFOpdf" and not self.document_started else None)
        self.math_aliases_used.add("IEEE conditional from literal class options/equal branches: " + frame.name)
        frame.text = splice_tokens(frame.text, frame.pos, selected, after)
        return 'continue'

    def _expand_literal_condition(self, frame):
        if frame.name in self.macros:
            raise ParseError("Locally redefined literal conditional: " + frame.name)
        selected, after = self._branch(frame.text, frame.pos, frame.name, known=self.booleans)
        self.math_aliases_used.add("Literal conditional selected from source: " + frame.name)
        frame.text = splice_tokens(frame.text, frame.pos, selected, after)
        return 'continue'

    # Extensions a TeX distribution never supplies for a paper: absent from the
    # arXiv source means absent at compile time (ADR-003).
    SOURCE_ONLY_EXTENSIONS = {".tex", ".bib", ".bbl", ".png", ".jpg", ".jpeg", ".pdf", ".eps",
                              ".ps", ".svg", ".tikz", ".pgf", ".csv", ".dat", ".txt", ".gif"}

    def _expand_if_file_exists(self, frame):
        """ADR-003: \\IfFileExists{literal}{yes}{no} decided from the version's own files.

        Present in the source → yes. Absent with a paper-only extension → no.
        Anything a TeX distribution could provide (.sty, .cls, no extension, …)
        or a dynamic name still refuses.
        """
        refused = ParseError("Unsupported conditional/dynamic compilation command: IfFileExists")
        name, cursor = group(frame.text, skip_space(frame.text, frame.end))
        yes, cursor = group(frame.text, skip_space(frame.text, cursor))
        no, cursor = group(frame.text, skip_space(frame.text, cursor))
        name = name.strip()
        if not name or re.search(r"[\\#{}$]", name):
            raise refused
        try:
            self.resolve(name, frame.path, "")
            present = True
        except MissingResourceError:
            suffix = ("." + name.rsplit(".", 1)[1].lower()) if "." in name.rsplit("/", 1)[-1] else ""
            package = re.fullmatch(r"([A-Za-z][\w-]*)\.sty", name)
            if (package and not no.strip() and re.fullmatch(
                    r"\s*\\(?:usepackage|RequirePackage)\s*(?:\[[^\]{}\\]*\])?\s*\{\s*"
                    + re.escape(package[1]) + r"\s*\}\s*", yes)):
                # Pandoc idiom \IfFileExists{pkg.sty}{\usepackage{pkg}}{}: the only
                # effect is loading that package; take it as the distribution provides.
                present = True
            elif suffix not in self.SOURCE_ONLY_EXTENSIONS:
                raise refused
            else:
                present = False
        self.math_aliases_used.add(f"IfFileExists decided from version files: {name}={str(present).lower()}")
        frame.text = splice_tokens(frame.text, frame.pos, yes if present else no, cursor)
        return 'continue'
