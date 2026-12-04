"""Compilation expansion dispatcher and per-invocation cursor state."""
from __future__ import annotations

import re
from pathlib import Path
from dataclasses import dataclass, field
from ._latex_errors import ParseError
from ._latex_macros import (
    FORMATTING_BINDINGS,
    formatting_declaration,
    formatting_snapshot,
    restore_formatting,
)
from ._latex_scanner import command, environment, group, mask_literals, skip_space


@dataclass
class ExpansionFrame:
    """Cursor/output for ONE recursive expand call, never publication state."""
    path: Path
    stack: tuple
    scope_depth: int
    body_mode: str | None
    text: str = ""
    out: list = field(default_factory=list)
    pos: int = 0
    name: str = ""
    end: int = 0
    rel: str = ""

# ADR-005: number of arguments of preamble patch commands (target included).
PATCH_COMMAND_ARITY = {"patchcmd": 5, "xpatchcmd": 5, "apptocmd": 4, "pretocmd": 4,
                       "xapptocmd": 4, "xpretocmd": 4}


class ExpansionMixin:
    """Ordered expansion behavior; mutable state belongs to Gatherer/frame."""

    def expand(self, path, stack=(), scope_depth=0, *, body_mode=None):
        frame = ExpansionFrame(path, stack, scope_depth, body_mode)
        if frame.path in frame.stack or len(frame.stack) >= 40:
            raise ParseError(f"Include cycle/depth limit: {frame.path.name}")
        frame.text = self.read(frame.path)
        if re.search(r"\\(?:let|futurelet)\s*\\enddocument\b", mask_literals(frame.text)):
            # Refuse uncertain alias semantics; do not execute or alter aliases.
            self.document_terminator_redefined = True
        self.expanded_bytes += len(frame.text)
        if self.expanded_bytes > 16 * 1024 * 1024:
            raise ParseError("Expanded source exceeds 16 MiB")
        frame.rel = self.source_label(frame.path)
        if frame.rel not in self.visited:
            self.visited.append(frame.rel)
        if frame.body_mode:
            frame.text = self.included_document_body(frame.path, frame.text, frame.stack, frame.body_mode)
        # Protect definitions: a literal \input in a macro is not an invocation.
        frame.out, frame.pos = [], 0
        while frame.pos < len(frame.text):
            if frame.text[frame.pos] != "\\":
                if frame.text[frame.pos] == "{":
                    self.formatting_scopes.append(formatting_snapshot(self.macros))
                elif frame.text[frame.pos] == "}" and self.formatting_scopes:
                    restore_formatting(self.macros, self.formatting_scopes.pop())
                frame.scope_depth += int(frame.text[frame.pos] == "{") - int(frame.text[frame.pos] == "}")
                frame.out.append(frame.text[frame.pos])
                frame.pos += 1
                continue
            frame.name, frame.end = command(frame.text, frame.pos)
            declaration = None
            if frame.name in {"newcommand", "renewcommand", "providecommand", "DeclareRobustCommand", "def", "gdef", "edef", "xdef"}:
                declaration_state = dict(self.macros)
                declaration = formatting_declaration(frame.text, frame.pos, declaration_state)
            if declaration is not None:
                _, after = declaration
                if self.document_started:
                    frame.out.append(frame.text[frame.pos:after])
                else:
                    self.record_caption_macro(declaration[0], frame.name,
                        declaration_state.get(declaration[0]), frame.path, frame.scope_depth)
                    restore_formatting(self.macros, formatting_snapshot(declaration_state))
                    frame.out.append(" ")
                frame.pos = after
                continue
            if frame.name in {"glssetcategoryattribute", "glslocalreset", "glslocalresetall"}:
                self.acronyms.unsafe.append(frame.name)
            if (not self.document_started and frame.name in {"ac", "Ac", "acp", "Acp", "gls", "Gls", "glspl", "Glspl"}):
                self.acronyms.unsafe.append("preamble use/state " + frame.name)
            self.caption_command_ordinal += 1
            self.caption_first_uses.setdefault(frame.name, self.caption_command_ordinal)
            action = None
            if frame.name == "verb":
                start = frame.end + int(frame.text[frame.end:frame.end + 1] == "*")
                delimiter = frame.text[start:start + 1]
                stop = frame.text.find(delimiter, start + 1) if delimiter else -1
                if stop < 0:
                    raise ParseError("Unclosed inline verbatim")
                frame.end = stop + 1
                frame.out.append(frame.text[frame.pos:frame.end])
            elif frame.name in {"newcommand", "renewcommand", "providecommand", "DeclareRobustCommand"}:
                action = self._expand_latex_declaration(frame)
            elif frame.name in {"usepackage", "RequirePackage"} and not self.document_started and frame.name not in self.macros:
                action = self._expand_package(frame)
            elif frame.name == "newcites" and "multibib" in self.packages and frame.name not in self.macros:
                action = self._expand_multibib_declaration(frame)
            elif (frame.name.startswith("bibliographystyle")
                  and frame.name[len("bibliographystyle"):] in self.multibib_suffixes
                  and frame.name not in self.macros):
                _, frame.end = group(frame.text, frame.end)
                frame.out.append(" ")
            elif (frame.name == "loadglsentries" and frame.name not in self.macros
                  and self.packages & {"glossaries", "glossaries-extra"}):
                action = self._expand_glossary_input(frame)
            elif (frame.name in {"acsetup", "setacronymstyle", "setabbreviationstyle", "glsdisablehyper", "glsenablehyper", "glssetnoexpandfield"}
                  and frame.name not in self.macros and self.packages & {"acro", "glossaries", "glossaries-extra"}):
                action = self._expand_acronym_configuration(frame)
            elif (frame.name in {"acused", "acreset", "acresetall", "glsreset", "glsresetall", "glsunset", "glsunsetall", "glsadd", "glsaddall"}
                  and not self.document_started and frame.name not in self.macros):
                action = self._expand_preamble_acronym_state(frame)
            elif (frame.name in {"newacro", "acrodef", "newacroplural", "acrodefplural", "newacroindefinite", "acrodefindefinite", "newacronym", "newabbreviation", "newglossaryentry", "DeclareAcronym"}
                  and frame.name not in self.macros and self.packages & {"acronym", "acro", "glossaries", "glossaries-extra"}):
                action = self._expand_acronym_declaration(frame)
            elif frame.name == "begin":
                action = self._expand_environment_begin(frame)
            elif frame.name in {"DeclareFieldFormat", "DeclareFieldAlias"} and frame.name not in self.macros:
                action = self._expand_biblatex_field_format(frame)
            elif frame.name in {"newbibmacro", "renewbibmacro", "providebibmacro"} and frame.name not in self.macros:
                action = self._expand_biblatex_rendering_macro(frame)
            elif frame.name in {"newenvironment", "renewenvironment", "provideenvironment"}:
                action = self._expand_environment_declaration(frame)
            elif (frame.name in self.macros and "\\newtheorem" in self.macros[frame.name][2]
                  and not any(re.search(r"\\" + re.escape(t) + r"\b", self.macros[frame.name][2])
                              for t in ("input", "include", "if", "ifx", "ifnum", "def", "let"))):
                action = self._expand_theorem_factory(frame)
            elif frame.name in {"def", "gdef", "edef", "xdef"}:
                action = self._expand_primitive_declaration(frame)
            elif (frame.name in self.macros and self.macros[frame.name][:2] == (0, None)
                  and not frame.scope_depth and self.condition_symbols.get(frame.name) is True
                  and re.fullmatch(r"\\(?:begin|end)\s*\{(?:subequations|enumerate|proof)\}(?:\\medskip)?",
                                   self.macros[frame.name][2].strip())):
                # Project an already-defined, unscoped, zero-argument boundary
                # at its actual invocation. Never scan ahead using a later
                # definition, expand arbitrary payload, or drop a spacing tail.
                replacement = self.macros[frame.name][2].strip()
                boundary = re.match(r"\\(begin|end)", replacement)[1]
                self.environment_depth += 1 if boundary == "begin" else -1
                frame.out.append(replacement)
                self.math_aliases_used.add("Literal environment boundary alias: " + frame.name + " -> " + replacement)
            elif (frame.name in self.macros and self.macros[frame.name][:2] == (0, None)
                  and re.fullmatch(r"\\(?:begin|end)\s*\{(?:equation\*?|eqnarray\*?|align\*?|alignat\*?|gather\*?|multline\*?|displaymath)\}", self.macros[frame.name][2].strip())):
                # Resolve only explicit zero-argument aliases of math delimiters
                # before Tree searches for the matching environment end. No
                # macro bodies, parameters, includes or conditionals execute.
                replacement = self.macros[frame.name][2].strip()
                frame.out.append(replacement)
                self.math_aliases_used.add("Math environment alias from source: " + frame.name + " -> " + replacement)
            elif frame.name == "newif":
                action = self._expand_newif(frame)
            elif frame.name in {flag[2:] + state for flag in self.booleans for state in ("true", "false")}:
                flag = "if" + frame.name[:-(4 if frame.name.endswith("true") else 5)]
                if frame.scope_depth or self.environment_depth or frame.name in self.macros:
                    raise ParseError("Scoped/ambiguous newif assignment: " + frame.name)
                self.booleans[flag] = frame.name.endswith("true")
                frame.out.append(" ")
            elif frame.name in self.booleans:
                action = self._expand_boolean(frame)
            elif frame.name == "if":
                action = self._expand_character_condition(frame)
            elif frame.name == "ifdefined":
                action = self._expand_ifdefined(frame)
            elif frame.name == "ifnum":
                action = self._expand_ifnum(frame)
            elif frame.name == "ifx" and not self.document_started:
                action = self._expand_preamble_ifx(frame)
            elif frame.name in {"ifpdf", "ifPDFTeX"}:
                action = self._expand_engine_condition(frame)
            elif frame.name in {"begingroup", "endgroup"}:
                if frame.name == "begingroup":
                    self.formatting_scopes.append(formatting_snapshot(self.macros))
                elif self.formatting_scopes:
                    restore_formatting(self.macros, self.formatting_scopes.pop())
                frame.scope_depth += 1 if frame.name == "begingroup" else -1
                frame.out.append(frame.text[frame.pos:frame.end])
            elif frame.name == "let":
                target, _ = command(frame.text, skip_space(frame.text, frame.end))
                if target in FORMATTING_BINDINGS:
                    raise ParseError("Aliased formatting override requires TeX semantics: " + target)
                self.record_caption_macro(target, frame.name, None, frame.path, frame.scope_depth)
                self.condition_symbols[target] = False
                if target in self.booleans or target in {flag[2:] + state for flag in self.booleans for state in ("true", "false")}:
                    raise ParseError("Aliased newif state requires TeX semantics: " + target)
                if target in {"ifCLASSOPTIONcompsoc", "ifCLASSOPTIONcaptionsoff", "ifCLASSINFOpdf"}:
                    raise ParseError("Locally redefined IEEE class condition: " + target)
                frame.out.append(frame.text[frame.pos:frame.end])
            elif frame.name == "PassOptionsToClass" and self.document_class == "IEEEtran":
                raise ParseError("External IEEE class option forwarding is unsupported")
            elif frame.name in {"CLASSOPTIONcompsoctrue", "CLASSOPTIONcompsocfalse",
                          "CLASSOPTIONcaptionsofftrue", "CLASSOPTIONcaptionsofffalse"}:
                raise ParseError("Locally changed IEEE class condition requires scoped TeX semantics: " + frame.name)
            elif frame.name in {"ifCLASSOPTIONcompsoc", "ifCLASSOPTIONcaptionsoff", "ifCLASSINFOpdf"}:
                action = self._expand_ieee_condition(frame)
            elif (frame.name == "IfFileExists" and getattr(self, "tolerant", False)
                  and frame.name not in self.macros):
                action = self._expand_if_file_exists(frame)
            elif (frame.name in PATCH_COMMAND_ARITY and getattr(self, "tolerant", False)
                  and not self.document_started and frame.name not in self.macros):
                # ADR-005: etoolbox/xpatch patches of package internals in the
                # preamble change typesetting, never paper text. Their arguments
                # hold unbalanced \else/\fi tokens that must not be scanned.
                cursor = skip_space(frame.text, frame.end)
                if frame.text[cursor:cursor + 1] == "{":
                    target, cursor = group(frame.text, cursor)
                else:
                    target, cursor = command(frame.text, cursor)
                for _ in range(PATCH_COMMAND_ARITY[frame.name] - 1):
                    _, cursor = group(frame.text, skip_space(frame.text, cursor))
                frame.end = cursor
                self.math_aliases_used.add("ADR-005 preamble patch skipped: \\" + frame.name + " " + target.strip())
                frame.out.append(" ")
            elif frame.name in {"iftrue", "iffalse"}:
                action = self._expand_literal_condition(frame)
            elif frame.name in {"input", "include", "subfile"}:
                action = self._expand_source_input(frame)
            elif (frame.name in {"import", "subimport"} and "import" in self.packages
                  and frame.name not in self.macros):
                action = self._expand_import(frame)
            elif frame.name == "includeonly":
                targets, frame.end = group(frame.text, frame.end)
                self.include_only = {s.strip() for s in targets.split(",")}
            elif frame.name in {"if", "ifx", "ifnum", "ifdim", "ifdefined", "ifcat", "ifodd", "ifcase",
                          "iftrue", "iffalse", "ifmmode", "ifhmode", "ifvmode", "ifinner", "ifcsname",
                          "ifpdf", "ifluatex", "ifxetex", "IfFileExists", "InputIfFileExists",
                          "else", "fi", "import", "subimport"}:
                raise ParseError(f"Unsupported conditional/dynamic compilation command: {frame.name}")
            elif (frame.name in {"bibliography", "addbibresource"}
                  or frame.name.startswith("bibliography")
                  and frame.name[len("bibliography"):] in self.multibib_suffixes
                  and frame.name not in self.macros):
                action = self._expand_bibliography_request(frame)
            elif frame.name == "enddocument":
                if (frame.name in self.macros or self.document_terminator_redefined or
                        not self.document_started or self.environment_depth or frame.scope_depth):
                    raise ParseError("Ambiguous or redefined document terminator: enddocument")
                frame.out.append(r"\end{document}")
                self.document_ended = True
                self.math_aliases_used.add("Explicit enddocument terminator: " + frame.rel)
                break
            elif frame.name == "end":
                env, after = group(frame.text, frame.end)
                frame.out.append(frame.text[frame.pos:after])
                frame.end = after
                if env == "document":
                    self.document_ended = True
                    if frame.stack:
                        self.math_aliases_used.add("Explicit document termination in included source: " + frame.rel)
                    break
                self.environment_depth -= 1
                if self.formatting_scopes:
                    restore_formatting(self.macros, self.formatting_scopes.pop())
            else:
                frame.out.append(frame.text[frame.pos:frame.end])
            if action == 'continue':
                continue
            if action == 'break':
                break
            frame.pos = frame.end
        return "".join(frame.out)

    def _expand_environment_begin(self, frame):
        env, start = group(frame.text, frame.end)
        if env == "acronym" and "acronym" in self.packages:
            if frame.scope_depth or self.environment_depth or env in self.local_environments:
                raise ParseError("Scoped/local acronym declarations require TeX semantics")
            frame.end, entries = self.acronyms.acronym_list(frame.text, start, lambda body: self.acronym_list_inputs(body, frame.path, frame.stack))
            settings = self.acronyms.providers['acronym']['options']
            if self.document_started and settings.get('nolist') != 'true':
                if any(settings.get(k) == 'true' for k in ('printonlyused', 'printonlyreused', 'withpage')):
                    raise ParseError("Filtered/page-number acronym list requires auxiliary usage evidence")
                if 'aclabelfont' in self.macros:
                    raise ParseError("Local acronym list label format requires execution semantics")
                frame.out.append(r"\begin{description}" + "".join(r"\item[{" + label + "}]" + description
                           for label, description in entries) + r"\end{description}")
            else:
                frame.out.append(" ")
            frame.pos = frame.end
            return 'continue'
        if env == "document":
            self.document_started = True
        if env in {"verbatim", "verbatim*", "lstlisting"}:
            closing = r"\end{" + env + "}"
            stop = frame.text.find(closing, start)
            if stop < 0:
                raise ParseError("Unclosed literal environment: " + env)
            frame.end = stop + len(closing)
            frame.out.append(frame.text[frame.pos:frame.end])
        elif env == "thebibliography":
            # Bibliography style guards belong to the bibliography
            # reader, not the compilation-path interpreter. No inputs
            # or conditional bibitems may be hidden by this shortcut.
            _, start = group(frame.text, start)
            raw, frame.end = environment(frame.text, start, env)
            if re.search(r"\\(?:input|include|bibliography|addbibresource)\b", raw):
                raise ParseError("Dynamic resource inside inline bibliography is unsupported")
            frame.out.append(frame.text[frame.pos:frame.end])
        else:
            if env != "document":
                self.environment_depth += 1
                self.formatting_scopes.append(formatting_snapshot(self.macros))
            frame.out.append(frame.text[frame.pos:frame.end])
