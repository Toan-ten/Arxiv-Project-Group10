"""Provider registration and source acronym/glossary declarations."""
from __future__ import annotations

import re
from ._latex_errors import ParseError
from ._latex_scanner import group, options, skip_space


class AcronymSourcesMixin:
    """Ordered expansion behavior; mutable state belongs to Gatherer/frame."""

    def _expand_package(self, frame):
        after_options = options(frame.text, frame.end)
        value, after = group(frame.text, after_options)
        if not re.search(r"[\\#{}]", value):
            names = {v.strip() for v in value.split(",")}
            if after_options != skip_space(frame.text, frame.end) and names & {"standalone", "subfiles"}:
                raise ParseError("Unsupported included-document package options")
            self.packages.update(names)
            raw_options = frame.text[skip_space(frame.text, frame.end):after_options].strip()
            self.acronyms.provider(names, raw_options[1:-1] if raw_options else "")
        frame.out.append(frame.text[frame.pos:after])
        frame.end = after

    def _expand_glossary_input(self, frame):
        if self.document_started or frame.scope_depth or self.environment_depth:
            raise ParseError("Scoped/body glossary file loading requires execution semantics")
        if frame.text[skip_space(frame.text, frame.end):skip_space(frame.text, frame.end)+1] == "[":
            raise ParseError("Custom default glossary type in loadglsentries is unsupported")
        target, frame.end = group(frame.text, frame.end)
        resource = self.resolve(target, frame.path, ".tex")
        frame.out.append(self.expand(resource, (*frame.stack, frame.path), frame.scope_depth))

    def _expand_acronym_configuration(self, frame):
        if frame.scope_depth or self.environment_depth:
            raise ParseError("Scoped acronym configuration requires execution semantics")
        if self.document_started:
            after = frame.end if frame.name in {"glsdisablehyper", "glsenablehyper"} else group(frame.text, options(frame.text, frame.end) if frame.name == "setabbreviationstyle" else frame.end)[1]
            frame.out.append(frame.text[frame.pos:after]);frame.end = after
        else:
            frame.end = self.acronyms.configure(frame.name, frame.text, frame.end);frame.out.append(" ")

    def _expand_preamble_acronym_state(self, frame):
        from .acronyms import Usage
        usage = Usage(self);value = usage.replace(frame.name, frame.text, frame.end)
        if value is None:
            raise ParseError("Unresolved preamble acronym state command: " + frame.name)
        _, frame.end = value;self.acronyms.initial_used = usage.used;frame.out.append(" ")

    def _expand_acronym_declaration(self, frame):
        if frame.scope_depth or self.environment_depth:
            raise ParseError("Scoped acronym declaration requires TeX semantics")
        if self.document_started:
            from .acronyms import declaration_end
            after = declaration_end(frame.name, frame.text, frame.end)
            frame.out.append(frame.text[frame.pos:after]);frame.end = after
        else:
            frame.end = self.acronyms.declaration(frame.name, frame.text, frame.end);frame.out.append(" ")
