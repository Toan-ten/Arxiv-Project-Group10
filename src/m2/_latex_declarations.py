"""Source macro/environment declarations and literal factories."""
from __future__ import annotations

import re
from ._latex_errors import ParseError
from ._latex_macros import (
    latex_replacement,
    literal_abstract_redefinition,
    literal_proof_redefinition,
)
from ._latex_scanner import command, group, skip_space


class DeclarationsMixin:
    """Ordered expansion behavior; mutable state belongs to Gatherer/frame."""

    def _expand_latex_declaration(self, frame):
        start = frame.end
        if frame.text[start:start + 1] == "*":
            start += 1
        start = skip_space(frame.text, start)
        if frame.text[start:start + 1] == "{":
            macro, start = group(frame.text, start)
            macro = macro.lstrip("\\")
        else:
            macro, start = command(frame.text, start)
        argc, default = 0, None
        start = skip_space(frame.text, start)
        if frame.text[start:start + 1] == "[":
            count, start = group(frame.text, start, "[", "]")
            if not count.isdigit():
                raise ParseError("Invalid macro argument count")
            argc = int(count)
            start = skip_space(frame.text, start)
            if frame.text[start:start + 1] == "[":
                default, start = group(frame.text, start, "[", "]")
        body, frame.end = latex_replacement(frame.text, start)
        if frame.name != "providecommand" or macro not in self.macros:
            self.record_caption_macro(macro, frame.name, (argc, default, body), frame.path, frame.scope_depth)
            self.macros[macro] = (argc, default, body)
            self.condition_symbols[macro] = (not frame.scope_depth and not self.environment_depth
                                             and frame.name != "providecommand")
        frame.out.append(" ")

    def _expand_environment_declaration(self, frame):
        start = frame.end + int(frame.text[frame.end:frame.end + 1] == "*")
        env, start = group(frame.text, start)
        argc, default = 0, None
        start = skip_space(frame.text, start)
        if frame.text[start:start + 1] == "[":
            count, start = group(frame.text, start, "[", "]")
            if not count.isdigit() or int(count) > 9:
                raise ParseError("Invalid environment argument count")
            argc = int(count)
            start = skip_space(frame.text, start)
            if frame.text[start:start + 1] == "[":
                default, start = group(frame.text, start, "[", "]")
        before, start = group(frame.text, start, inline_literals=False)
        after, frame.end = group(frame.text, start, inline_literals=False)
        # An explicit abstract label and whitespace/font changes carry
        # no extra scientific payload. Keep the exact source as audit
        # evidence. Broader/local replacements remain unsupported.
        if (frame.name == "renewenvironment" and env == "abstract" and argc == 0
                and default is None and not self.document_started and not frame.scope_depth
                and re.fullmatch(r"\s*\\small\s*\\noindent\s*\\textbf\{Abstract\.\}"
                                 r"\s*\\normalsize\s*\\ignorespaces\s*", before)
                and re.fullmatch(r"\s*\\par\s*\\noindent\s*\\ignorespacesafterend\s*", after)
                and not {"small", "noindent", "textbf", "normalsize", "ignorespaces", "par", "ignorespacesafterend"} & self.macros.keys()):
            self.layout_environment_overrides[env] = (before, after)
        else:
            self.layout_environment_overrides.pop(env, None)
        literal_proof = (
            frame.name == "renewenvironment" and env == "proof"
            and not self.document_started and not frame.scope_depth and not self.environment_depth
            and frame.name not in self.macros
            and ("amsthm" in self.packages or self.document_class in {"amsart", "amsproc", "amsbook"})
            and literal_proof_redefinition(argc, default, before, after, self.macros))
        if literal_proof:
            self.literal_proof_environments.add(env)
        else:
            self.literal_proof_environments.discard(env)
        literal_abstract = (frame.name == "renewenvironment" and env == "abstract"
                            and not self.document_started and not frame.scope_depth and not self.environment_depth
                            and frame.name not in self.macros and env not in self.layout_environment_overrides
                            and literal_abstract_redefinition(argc, default, before, after, self.macros, self.local_environments))
        if literal_abstract:
            self.literal_abstract_environments.add(env)
        else:
            self.literal_abstract_environments.discard(env)
        if (frame.name == "newenvironment" and env not in self.local_environments) or literal_proof or literal_abstract:
            self.environment_definitions[env] = (argc, default, before, after)
        else:
            self.environment_definitions.pop(env, None)
        self.local_environments.add(env)
        frame.out.append(" ")

    def _expand_theorem_factory(self, frame):
        # Expand only a source-written theorem declaration factory.
        # Every command in the replacement must be a declaration.
        argc, default, replacement = self.macros[frame.name]
        commands = set(re.findall(r"\\([A-Za-z@]+)", replacement))
        if argc is None or default is not None or not commands <= {
            "newtheorem", "newaliascnt", "aliascntresetthe", "crefname", "Crefname"}:
            raise ParseError("Unsupported theorem declaration factory: " + frame.name)
        start = frame.end
        for i in range(1, argc + 1):
            value, start = group(frame.text, start)
            if not re.fullmatch(r"[A-Za-z]+", value):
                raise ParseError("Nonliteral theorem declaration argument: " + frame.name)
            replacement = replacement.replace("#" + str(i), value)
        frame.text = frame.text[:frame.pos] + replacement + frame.text[start:]
        return 'continue'

    def _expand_primitive_declaration(self, frame):
        # Only consecutive undelimited parameters admit static substitution.
        start = skip_space(frame.text, frame.end)
        macro, start = command(frame.text, start)
        brace = frame.text.find("{", start)
        if brace < 0:
            raise ParseError("Malformed TeX macro definition")
        body, frame.end = group(frame.text, brace, inline_literals=False)
        parameters = frame.text[start:brace].strip()
        if not parameters:
            self.macros[macro] = (0, None, body)
        elif (frame.name == "def" and not self.document_started
              and not frame.scope_depth and not self.environment_depth
              and re.fullmatch(r"(?:#[1-9])+", parameters)
              and parameters == "".join("#" + str(i) for i in range(1, len(parameters) // 2 + 1))
              and not re.search(r"##|#(?![1-9])", body)
              and all(int(n) <= len(parameters) // 2 for n in re.findall(r"#([1-9])", body))):
            # Undelimited consecutive TeX parameters have the same balanced
            # argument substitution as the existing LaTeX macro handler.
            # Delimited, expanded, global and scoped declarations stay opaque.
            self.macros[macro] = (len(parameters) // 2, None, body)
        else:
            self.macros[macro] = (None, None, body)
        self.record_caption_macro(macro, frame.name, self.macros[macro], frame.path, frame.scope_depth)
        self.condition_symbols[macro] = (not frame.scope_depth and not self.environment_depth
                                          and frame.name in {"def", "gdef"})
        frame.out.append(" ")
