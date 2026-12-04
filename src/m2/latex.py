"""Public LaTeX compatibility API and compilation-state owner.

Lexical, macro, normalization and root/resource behavior lives in flat internal
modules so parser source fingerprints include every implementation file.
"""
from __future__ import annotations

import re
from pathlib import Path
from ._latex_errors import (ParseError, MissingResourceError, BblIntegrityError)
from ._latex_scanner import (
    group,
    command,
    options,
    skip_space,
    environment,
    strip_comments,
    splice_tokens,
    mask_literals,
    mask_root_inline_verbatim,
    literal_input_filename,
    literal_length_target,
)
from ._latex_macros import (
    FORMATTING_BINDINGS,
    formatting_snapshot,
    restore_formatting,
    formatting_replacement,
    formatting_declaration,
    latex_replacement,
    literal_abstract_alias_projection,
    literal_abstract_redefinition,
    literal_proof_redefinition,
)
from ._latex_options import (
    algorithm_declaration,
    listing_options,
    resolve_listing_options,
    listing_preamble,
    box_options,
    box_styles,
)
from ._latex_citations import (grouped_natbib_keys, citation_keys)
from ._latex_normalization import (strip_math_padding, normalize, sentences)
from ._latex_roots import (
    supplement_evidence,
    root_selection_probe,
    root_document_inputs,
)
from ._latex_roots import RootDiscoveryMixin
from ._latex_includes import (safe_path)
from ._latex_includes import SourceIncludesMixin
from ._latex_bibliography import BibliographySourcesMixin
from ._latex_declarations import DeclarationsMixin
from ._latex_acronyms import AcronymSourcesMixin
from ._latex_conditionals import ConditionalsMixin
from ._latex_expansion import ExpansionMixin


class Gatherer(ExpansionMixin, DeclarationsMixin, AcronymSourcesMixin, ConditionalsMixin,
               SourceIncludesMixin, RootDiscoveryMixin, BibliographySourcesMixin):
    """Resolve one documentclass root and only its explicit compilation path."""

    def __init__(self, root, *, arxiv_id=None, version=None, artifact_root=None, tolerant=False):
        from .acronyms import Definitions
        self.tolerant = tolerant  # ADR-003 opt-in
        self.acronyms = Definitions()
        self.root = Path(root).resolve()
        self.arxiv_id = arxiv_id
        self.version = version
        self.artifact_root = Path(artifact_root).resolve() if artifact_root is not None else None
        self._recorded_bbl = None
        self._artifact_hashes = {}
        self.visited = []
        self.bib_files = []
        self.bbl_files = []
        self.bbl_evidence = []
        self.bbl_fallback_reason = None
        self.bbl_key_aliases = {}
        self.bibliography_requests = []
        self.missing_bib_resources = []
        self.root_selection = None
        self.candidate_roots = []
        self.root_roles = {}
        self.root_probes = {}
        self.document_root = None
        self.document_class = None
        self.listing_options = {}
        self.box_styles = {}
        self.local_environments = set()
        self.layout_environment_overrides = {}
        self.environment_definitions = {}
        self.literal_proof_environments = set()
        self.literal_abstract_environments = set()
        self.encoding = {}
        self.macros = {}
        self.formatting_scopes = []
        self.caption_macro_declarations = {}
        self.caption_command_ordinal = 0
        self.caption_first_uses = {}
        self.booleans = {}
        self.condition_symbols = {}
        self.document_started = False
        self.document_ended = False
        self.document_terminator_redefined = False
        self.environment_depth = 0
        self.biblatex_rendering = []
        self.theorems = set()
        # Counters declared by the source. \the<counter> prints a value the parser
        # does not compute, but a declared name is proof the command is intentional.
        self.counters = set()
        self.expanded_bytes = 0
        self.include_only = None
        # Ngăn xếp thư mục của gói import: \subimport tính từ đỉnh ngăn xếp.
        self.import_dirs = []
        self.packages = set()
        self.multibib_suffixes = set()
        self.multibib_titles = {}
        self.bibliography_scopes = {None: set()}
        self.multibib_resources_used = False
        self.math_aliases_used = set()

    def record_caption_macro(self, name, kind, definition, path, scope_depth):
        # Evidence only: do not change the existing prose macro interpreter.
        if name in {"glspluralsuffix", "glsacrpluralsuffix", "acrpluralsuffix"}:
            self.acronyms.unsafe.append("local plural suffix " + name)
        if name in {"acronymfont", "acsfont", "acffont", "acfsfont", "glsnamefont", "glsentryfmt", "glsfirst", "glsfirstplural", "glstextformat"}:
            self.acronyms.style_override(name, definition)
        self.caption_macro_declarations.setdefault(name, []).append(dict(
            kind=kind, definition=definition, source=self.source_label(path),
            global_preamble=not self.document_started and not scope_depth
                            and not self.environment_depth,
            unscoped=not scope_depth and not self.environment_depth,
            ordinal=self.caption_command_ordinal))

    def gather(self):
        roots, roles, probes, copies = self._discover_roots()
        if len(roots) > 1:
            mains = [path for path in roots if not roles[path]]
            if len(mains) == 1:
                chosen = mains[0]
                self.root_selection = dict(
                    policy="unique_main_with_explicit_supplements",
                    selected=chosen.relative_to(self.root).as_posix(),
                    excluded_supplements=[dict(
                        file=path.relative_to(self.root).as_posix(), evidence=roles[path])
                        for path in roots if path != chosen])
                if any(e["kind"] == "independent_auxiliary_role" for path in roots if path != chosen for e in roles[path]):
                    self.root_selection["policy"] = "unique_main_with_explicit_auxiliary_documents"
                    self.root_selection["excluded_documents"] = self.root_selection.pop("excluded_supplements")
                if any(e["kind"] in {"included_document_fragment", "included_document_body"} for path in roots
                       if path != chosen for e in roles[path]):
                    self.root_selection["policy"] = "unique_main_with_explicit_included_fragments"
                    if "excluded_supplements" in self.root_selection:
                        self.root_selection["excluded_documents"] = self.root_selection.pop("excluded_supplements")
                roots = [chosen]
            elif len(mains) > 1:
                selection = self._root_from_recorded_jobname(mains, roots)
                if selection is not None:
                    self.root_selection = selection
                    roots = [self.root / selection["selected"]]
        if len(roots) != 1:
            raise ParseError(
                f"Expected exactly one documentclass root, found {len(roots)}: "
                + ", ".join(path.relative_to(self.root).as_posix() for path in sorted(roots)[:6]))
        if copies:
            if self.root_selection is None:
                self.root_selection = dict(policy="equivalent_document_copies",
                                           selected=roots[0].relative_to(self.root).as_posix())
            self.root_selection["equivalent_root_copies"] = copies
        self.document_root = roots[0]
        # Establish only literal root class/options before resolving source
        # conditionals. No compiler mode or external package is guessed.
        header = mask_literals(strip_comments(roots[0].read_bytes().decode("latin-1"), strict_urls=False))
        declared = re.search(r"\\documentclass(?:\s*\[([^\]]*)\])?\s*\{([^{}]+)\}", header)
        self.document_class = declared[2].strip() if declared else None
        self.class_options = {v.strip() for v in (declared[1] or "").split(",")} if declared else set()
        root_document_inputs(header, packages=self.packages, preamble_only=True)
        text = self.expand(roots[0])
        lexical = mask_literals(text)
        cited = bool(re.search(r"\\(?:[cC]ite[a-zA-Z]*|nocite)\s*[\[{]", lexical))
        inline_bibliography = bool(re.search(r"\\begin\s*\{thebibliography\}", lexical))
        # A rendered .bbl is only evidence when nothing else already supplies the
        # bibliography: a parsed .bib or inline bibitems win, as they always did.
        if not self.bbl_files and not self.bib_files and not inline_bibliography and (
                self.bibliography_requests or cited):
            try:
                self.fallback_bbl(cited=cited)
            except BblIntegrityError:
                raise  # Invalid evidence must not degrade into optional missing data.
            except ParseError as exc:
                # A sibling .bbl is optional evidence, not a requirement. Keep the
                # version's own failure instead of inventing one from an ambiguity.
                self.bbl_fallback_reason = str(exc)
        class_match = re.search(r"\\documentclass(?:\s*\[[^\]]*\])?\s*\{([^{}]+)\}", lexical)
        self.document_class = class_match[1].strip() if class_match else None
        self.packages = {name.strip() for packages in re.findall(
            r"\\(?:usepackage|RequirePackage)(?:\s*\[[^\]]*\])?\s*\{([^{}]+)\}", lexical)
            for name in packages.split(",")}
        self.theorems = set(re.findall(r"\\newtheorem\*?\s*\{([^}]+)\}", lexical))
        self.counters = {name.strip() for name in re.findall(r"\\newcounter\s*\{([^}]+)\}", lexical)}
        # thm-restate may name a theorem declared through thmtools rather
        # than newtheorem. Only literal preamble declarations with formatting/
        # counter options are evidence; hooks can print content and are refused.
        document_start = re.search(r"\\begin\s*\{document\}", lexical)
        preamble = lexical[:document_start.start()] if document_start else lexical
        if self.packages & {"thmtools", "thm-restate"} and "declaretheorem" not in self.macros:
            scan = 0
            while scan < len(preamble):
                if preamble[scan] == "{":
                    _, scan = group(preamble, scan)
                    continue
                if preamble[scan] == "[":
                    _, scan = group(preamble, scan, "[", "]")
                    continue
                if preamble[scan] != "\\":
                    scan += 1
                    continue
                token, scan = command(preamble, scan)
                if token != "declaretheorem":
                    continue
                cursor = skip_space(preamble, scan)
                settings = None
                if preamble[cursor:cursor + 1] == "[":
                    settings, cursor = group(preamble, cursor, "[", "]")
                theorem, cursor = group(preamble, cursor)
                if not re.fullmatch(r"[A-Za-z]+", theorem):
                    raise ParseError("Unsupported dynamic declaretheorem name")

                for key, value in listing_options(settings or "", ordered=True):
                    if key in {"refname", "Refname"}:
                        if value is None or not re.fullmatch(r"\s*[A-Za-z][A-Za-z -]*\s*,\s*[A-Za-z][A-Za-z -]*\s*", value):
                            raise ParseError("Unsupported declaretheorem option/hook: " + key)
                    elif (key not in {"name", "style", "numberwithin", "sibling", "numbered", "sharenumber", "parent", "numberlike"}
                          or value is None or not re.fullmatch(r"[A-Za-z][A-Za-z0-9 -]*", value)):
                        raise ParseError("Unsupported declaretheorem option/hook: " + key)
                self.theorems.add(theorem)
                scan = cursor
        self.local_environments |= set(re.findall(
            r"\\(?:newenvironment|renewenvironment|provideenvironment)\*?\s*\{([^{}]+)\}", lexical))
        starts = list(re.finditer(r"\\begin\s*\{document\}", lexical))
        ends = list(re.finditer(r"\\end\s*\{document\}", lexical))
        if len(starts) != 1 or len(ends) != 1 or starts[0].end() > ends[0].start():
            raise ParseError("Ambiguous/missing document environment")
        if "listings" in self.packages and re.search(r"\\begin\s*\{lstlisting\}", text):
            self.listing_options = listing_preamble(lexical[:starts[0].start()])
        self.algorithm_initial = []
        self.algorithm_unresolved = []
        self.algorithm2e_alias = False
        if "algorithm2e" in self.packages:
            self.algorithm2e_alias = bool(re.search(
                r"\\(?:usepackage|RequirePackage)\s*\[[^\]]*\balgo2e\b[^\]]*\]\s*\{algorithm2e\}", preamble))
            # Chỉ lấy declaration ở top-level đã qua gathering. Không đưa các
            # định nghĩa trong argument/hook hoặc scope chưa hiểu thành global.
            scoped = bool(re.search(r"\\(?:begingroup|endgroup|bgroup|egroup)\b", preamble))
            cursor = 0
            while not scoped and (cursor := skip_space(preamble, cursor)) < len(preamble):
                if preamble[cursor] == "{":
                    _, cursor = group(preamble, cursor)
                    continue
                if preamble[cursor] != "\\":
                    cursor += 1
                    continue
                token, cursor = command(preamble, cursor)
                if token not in {"SetKwInput", "SetKwInOut", "SetKwFunction", "SetKwProg"} or token in self.macros:
                    continue
                try:
                    declaration, cursor = algorithm_declaration(preamble, cursor, token)
                except ParseError as exc:
                    self.algorithm_unresolved.append(str(exc))
                    self.algorithm_initial.clear()
                    break  # Không sử dụng binding cũ sau declaration chưa hiểu.
                self.algorithm_initial.append(declaration)
        # Defaults-only mdframed is transparent to scientific content.
        # Any setup/style/hook needs a separate option interpreter.
        self.mdframed_default_setup = not (
            re.search(r"\\(?:mdfsetup|mdfdefinestyle|newmdenv)\b", preamble)
            or re.search(r"\\(?:usepackage|RequirePackage)\s*\[[^\]]*\]\s*\{[^}]*\bmdframed\b", preamble))
        self.enumitem_inline = bool(re.search(
            r"\\(?:usepackage|RequirePackage)\s*\[([^\]]*\binline\b[^\]]*)\]\s*\{[^}]*\benumitem\b", preamble)) and not re.search(
                r"\\(?:setlist|newlist|setlistdepth|SetEnumitemKey)\b", preamble)
        if "tcolorbox" in self.packages:
            if "tcbset" in self.macros:
                raise ParseError("Locally redefined tcbset requires TeX semantics")
            self.box_styles = box_styles(preamble)
        body = text[starts[0].end():ends[0].start()]
        if self.tolerant:
            body = self._close_groups_at_document_end(body)
        return roots[0].relative_to(self.root).as_posix(), body

    def _close_groups_at_document_end(self, body):
        """ADR-005: brace groups still open at ``\\end{document}`` end there.

        TeX only warns ("\\end occurred inside a group at level N") and the text
        is typeset as usual, typically ``{\\color{black} ...`` left open by a
        revision marker. Escapes and literal regions are not counted; any
        closing brace without an opener keeps the source unchanged.
        """
        lexical, depth, cursor = mask_literals(body), 0, 0
        while cursor < len(lexical):
            char = lexical[cursor]
            if char == "\\":
                cursor += 2
                continue
            if char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth < 0:
                    return body
            cursor += 1
        if depth <= 0:
            return body
        self.math_aliases_used.add(f"ADR-005 {depth} brace group(s) open at end of document closed there")
        return body + "}" * depth


def skip_space(text, pos):
    while pos < len(text) and text[pos].isspace():
        pos += 1
    return pos


def environment(text, pos, name):
    """Return body/end for a begin tag already consumed; nested tags are balanced."""
    depth, cursor = 1, pos
    pattern = re.compile(r"\\(begin|end)\s*\{" + re.escape(name) + r"\}")
    for m in pattern.finditer(text, pos):
        depth += 1 if m[1] == "begin" else -1
        if depth == 0:
            return text[cursor:m.start()], m.end()
    raise ParseError(f"Unclosed environment: {name}")


def normalize(text, aliases=None, *, inline=True):
    """Preserve semantic commands/math; remove a small explicit formatting set."""
    text = re.sub(r"\\label\s*\{[^{}]*\}", "", text)
    text = re.sub(r"\\(?:centering|raggedright|raggedleft|midrule|toprule|bottomrule|noindent|small|footnotesize|normalsize|large|Large|bfseries|itshape|rm|em)\b", "", text)
    text = re.sub(r"\\(?:hspace|vspace)\*?\s*\{[^{}]*\}", " ", text)
    # Iteratively unwrap simple formatting groups, retaining their full content.
    for _ in range(20):
        updated = re.sub(r"\\(?:textbf|textit|emph|textrm|textsf|texttt|underline|mbox)\s*\{([^{}]*)\}", r"\1", text)
        if updated == text:
            break
        text = updated
    if inline:
        text = re.sub(r"\\\((.*?)\\\)", lambda m: "$" + m[1].strip() + "$", text, flags=re.S)
    if aliases:
        def cite(m):
            keys = [aliases.get(k.strip(), k.strip()) for k in m[2].split(",")]
            return m[1] + "{" + ",".join(dict.fromkeys(keys)) + "}"
        text = re.sub(r"(\\(?:[cC]ite[a-zA-Z]*|[tT]extcite|[pP]arencite|[aA]utocite|onlinecite|nocite)\*?(?:\s*\[[^\]]*\]){0,2})\s*\{([^{}]*)\}", cite, text)
    pieces, cursor = [], 0
    while cursor < len(text):
        if text[cursor] == "\\" and cursor + 1 < len(text):
            if text[cursor + 1].isspace() and not text[cursor + 2:].strip():
                pieces.append(" ")
            else:
                pieces.append(text[cursor:cursor+2])
            cursor += 2
        else:
            pieces.append(text[cursor]); cursor += 1
    text = "".join(pieces).replace("~", " ")
    return re.sub(r"\s+", " ", text).strip()


def sentences(text):
    """Split prose periods outside math/braces; keep abbreviations, URLs and decimals."""
    start = pos = braces = 0
    math = None
    while pos < len(text):
        char = text[pos]
        if char == "\\":
            if text.startswith(r"\verb", pos):
                m = re.match(r"\\verb\*?([^a-zA-Z\s])", text[pos:])
                if m:
                    end = text.find(m[1], pos + len(m[0]))
                    if end < 0:
                        raise ParseError("Unclosed inline verbatim")
                    pos = end + 1
                    continue
            name, pos = command(text, pos)
            if re.fullmatch(r"(?:[cC]ite[a-zA-Z]*|[tT]extcite|[pP]arencite|[aA]utocite|onlinecite)", name) or name == "nocite":
                # Punctuation in prenotes/postnotes is inside the citation,
                # not a sentence boundary (e.g. cite[Ch. 5]{key}). Keep the
                # complete invocation on one leaf, including both notes.
                if text[pos:pos + 1] == "*":
                    pos += 1
                pos = options(text, pos)
                pos = options(text, pos)
                _, pos = group(text, pos)
            continue
        if char == "$":
            math = None if math else "$"
        if not math:
            braces += int(char == "{") - int(char == "}")
            if braces < 0:
                raise ParseError("Unbalanced prose braces")
            if char == "." and braces == 0:
                before = text[start:pos + 1]
                after = text[pos + 1:]
                token = before.split()[-1] if before.split() else ""
                abbreviations = r"(?:\b(?:e\.g|i\.e|et al|Fig|Figs|Eq|Eqs|Sec|Secs|Dr|Mr|Prof|vs|etc|cf|No)|\b[A-Z])\.$"
                protected = (re.search(abbreviations, before, re.I)
                             or (pos and text[pos - 1].isdigit() and after[:1].isdigit())
                             or after.startswith(".") or (pos and text[pos - 1] == "."))
                if not protected and (not after or after[0].isspace()):
                    yield before.strip()
                    start = pos + 1
        pos += 1
    if math or braces:
        raise ParseError(f"Unclosed inline math/prose group near {text[start:start+120]!r}")
    if text[start:].strip():
        yield text[start:].strip()
