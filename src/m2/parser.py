"""Compilation-path hierarchy parser; never executes TeX or external commands."""
from __future__ import annotations

import hashlib
from pathlib import Path
import re

import unicodedata
import xml.etree.ElementTree as ET
from collections import Counter

from .bibliography import parse_bibtex, unify, _top_level_bibitems, _bbl_comments, _bbl_format
from .latex import FORMATTING_BINDINGS, formatting_snapshot, restore_formatting, formatting_replacement, formatting_declaration
from .latex import Gatherer, ParseError, grouped_natbib_keys, literal_length_target, algorithm_declaration, citation_keys, command, environment, group, mask_literals, mask_root_inline_verbatim, normalize, options, listing_options, resolve_listing_options, box_options, sentences, skip_space, splice_tokens, strip_math_padding, literal_proof_redefinition, literal_abstract_redefinition, literal_abstract_alias_projection
from .bbl_thebibliography import parse_bbl, parse_bibitems
from .bbl_group_a import (prepare_version, _read_bbl_entries, _collect_bbl_key_aliases,
                          _register_bibtex_case_aliases, _tex_refsection_evidence, no_tex_bbl_entries)


from ._parser_specs import (
    CONTAINERS, CVPR_ABBREVIATIONS, DROP, DROP_ARGUMENT,
    FIGURE_ENVS, FONT_SIZE_ENVS, FORMATTING, KEEP_COMMANDS,
    KERNEL_COUNTER_MARKERS, LAYOUT_ONLY_ENVS, LEVELS, MATH_ENVS,
    SIAM_ARTICLE_CLASSES, SI_BASE_UNITS, SI_PREFIXES, SI_UNIT_COMMANDS,
    VISION_EXAMPLES, VISION_PACKAGES, _CITATION_RE, _COUNTER_PRINT_RE,
    UNVERIFIED_LAYOUT_DROP, UNVERIFIED_REFUSED_COMMANDS, UNVERIFIED_SPAN_LIMIT,
)
from ._parser_layout import (
    color_frame_projection, literal_layout_glue, literal_case_projection, literal_list_layout,
    literal_ieee_label_width, ieee_list_layout, roman_numeral, layout_column_spec,
)
from ._parser_formatting import FormattedLeaves
from ._parser_hierarchy import HierarchyContent
from ._parser_algorithms import AlgorithmContent
from ._parser_frontmatter import FrontmatterContent
from ._parser_lists import ListContent
from ._parser_environments import EnvironmentContent
from ._parser_state import ParseFrame
from ._parser_inline import InlineContent
from ._parser_commands import LayoutCommands


def bibliography_groups(raw, gatherer):
    """Expose executed bibitems in literal groups and proved font/color wrappers.

    Other command arguments remain opaque, especially unused macro bodies.
    This projects structure only; source files are never modified.
    """
    # Existing BBL style guards own conditional setup and definitions. Do not
    # change that path or project groups across an unproved conditional.
    # Leave the established reader entirely unchanged when every literal
    # marker is already top-level. In particular, harmless BBL declarations
    # must not become new failures merely because this projection exists.
    try:
        markers = _top_level_bibitems(raw)
    except ParseError:
        markers = None  # Keep the explicit diagnostic from the projection.
    if markers is not None and len(markers) == len(re.findall(r"\\bibitem\b", raw)):
        return raw
    prefix = ""
    if re.search(r"\\(?:if[a-zA-Z]*|expandafter|else|fi)\b", raw):
        markers = _top_level_bibitems(raw)
        if not markers:
            return raw
        prefix, tail = raw[:markers[0][0]], raw[markers[0][0]:]
        if re.search(r"\\(?:if[a-zA-Z]*|expandafter|else|fi)\b", tail):
            return raw
        # Keep the complete setup verbatim for parse_bbl's existing guard.
        # Only unconditional item text following it is projected.
        raw = tail
    fonts = {"small", "footnotesize", "scriptsize", "normalsize", "tiny", "bf", "it", "em", "rm", "sc", "sf", "tt"}
    wrappers = {"textbf", "textit", "emph", "textrm", "textnormal"}
    def walk(text, depth=0):
        if depth > 60:
            raise ParseError("Bibliography grouping depth exceeds 60")
        out, cursor = [], 0
        while cursor < len(text):
            if text[cursor] == "{":
                value, end = group(text, cursor)
                if r"\bibitem" in value:
                    out.append(walk(value, depth+1))
                    gatherer.math_aliases_used.add("Bibliography: literal formatting group projected")
                else:
                    out.append(text[cursor:end])
                cursor = end
                continue
            if text[cursor] != "\\":
                out.append(text[cursor]); cursor += 1; continue
            name, end = command(text, cursor)
            if name in {"def", "gdef", "edef", "xdef", "let", "newcommand", "renewcommand", "providecommand", "DeclareRobustCommand"}:
                # Definitions are not reference invocations; do not interpret
                # their parameter tokens or expose replacement-body bibitems.
                raise ParseError("Local bibliography declaration requires scoped TeX semantics: " + name)
            if name == "bibitem":
                stop = skip_space(text, end)
                if text[stop:stop+1] == "[":
                    _, stop = group(text, stop, "[", "]")
                _, stop = group(text, stop)
                out.append(text[cursor:stop]); cursor = stop; continue
            definition = gatherer.macros.get(name)
            if name in fonts and definition is None:
                out.append(text[cursor:end]); cursor = end; continue
            transparent = name in wrappers and definition is None
            color = name == "textcolor" and definition is None and bool(gatherer.packages & {"color", "xcolor"})
            if definition and definition[:2] == (1, None):
                replacement = definition[2].strip()
                transparent = bool(re.fullmatch(r"\{?\s*\\color\{[A-Za-z]+\}\s*\{?#1\}?\s*\}?", replacement)) and "color" not in gatherer.macros and bool(gatherer.packages & {"color", "xcolor"})
                color = bool(re.fullmatch(r"\\textcolor\{[A-Za-z]+\}\{#1\}", replacement)) and "textcolor" not in gatherer.macros and bool(gatherer.packages & {"color", "xcolor"})
                # A common review wrapper appends literal horizontal spacing.
                # Prove the exact zero-argument alias and literal dimension;
                # unknown trailing macros or content are never discarded.
                spacing = re.fullmatch(r"\\textcolor\{[A-Za-z]+\}\{#1\}\s*\\([A-Za-z]+)\{([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:pt|cm|mm|em|ex|in|bp|pc|sp))\}\s*", replacement)
                if spacing and gatherer.macros.get(spacing[1]) in {
                        (0, None, r"\hspace"), (0, None, r"\hspace*")}:
                    color = ("textcolor" not in gatherer.macros and "hspace" not in gatherer.macros
                             and bool(gatherer.packages & {"color", "xcolor"}))
            start = skip_space(text, end)
            if color and definition is None:
                color_name, start = group(text, start)
                if not re.fullmatch(r"[A-Za-z]+", color_name):
                    raise ParseError("Dynamic bibliography color wrapper")
            start = skip_space(text, start)
            if (transparent or color) and text[start:start+1] == "{":
                value, stop = group(text, start)
                if r"\bibitem" in value:
                    out.append(walk(value, depth+1))
                    gatherer.math_aliases_used.add("Bibliography: proved content-preserving wrapper " + name)
                    cursor = stop; continue
            if name == "color" and definition is None and gatherer.packages & {"color", "xcolor"}:
                _, stop = group(text, end)
                out.append(text[cursor:stop]); cursor = stop; continue
            if definition == (0, None, r"\color{black}") and "color" not in gatherer.macros and gatherer.packages & {"color", "xcolor"}:
                out.append(text[cursor:end]); cursor = end; continue
            # Unknown commands own their immediate balanced arguments. Never
            # expose a bibitem hidden in a macro definition or an unknown call.
            stop = end
            arity = {"href": 2, "url": 1, "path": 1, "doi": 1,
                     "textbf": 1, "textit": 1, "emph": 1, "textrm": 1, "textnormal": 1,
                     "textcolor": 2, "bibinfo": 2, "bibfield": 2}.get(name)
            consumed = 0
            while arity is None or consumed < arity:
                probe = skip_space(text, stop)
                if text[probe:probe+1] not in {"{", "["}:
                    break
                opening = text[probe]
                _, stop = group(text,probe,opening,"}" if opening=="{" else "]")
                consumed += 1
            out.append(text[cursor:stop]); cursor = stop
        return "".join(out)
    return prefix + walk(raw)


def bbl_item_group_projection(text, gatherer):
    """Reuse inline bibitem projection after an unchanged BBL setup prefix.

    Other BBL formats and setup still belong to their existing readers. A
    nested item group is not a missing key merely because its marker has
    nonzero brace depth. Unknown declarations/conditionals stay guarded.
    """
    # Biber's line-verbatim fields are not inline TeX literals. Dispatch
    # before any rendered-BBL lexer; each dedicated reader validates raw data.
    if _bbl_format(text) != "thebibliography":
        return text
    cleaned = _bbl_comments(text)
    starts = list(re.finditer(r"\\begin\s*\{thebibliography\}", cleaned))
    if len(starts) != 1:
        return text
    _, start = group(cleaned, starts[0].end())
    raw, _ = environment(cleaned, start, "thebibliography")
    markers = _top_level_bibitems(raw)
    if not markers:
        return text  # No proven boundary between setup and item declarations.
    boundary = markers[0][0]
    tail = bibliography_groups(raw[boundary:], gatherer)
    if tail == raw[boundary:]:
        return text
    return cleaned[:start + boundary] + tail + cleaned[start + len(raw):]


def bibliography_citation_probe(body, gatherer):
    """Defer source-defined cite-prefixed invocations to the existing Tree.

    Their arguments may be section labels or locator text, not cite keys.
    Mask only a balanced invocation with the exact stored arity/default;
    Tree still expands and validates its actual content before success.
    """
    probe = mask_root_inline_verbatim(mask_literals(body))
    edits, cursor = [], 0
    while cursor < len(probe):
        if probe[cursor] != "\\":
            cursor += 1
            continue
        start = cursor
        name, cursor = command(probe, cursor)
        if not re.fullmatch(r"(?:[cC]ite[a-zA-Z]*|[tT]extcite|[pP]arencite|[aA]utocite|onlinecite|nocite)", name):
            continue
        definition = gatherer.macros.get(name)
        if definition is not None:
            argc, default, _ = definition
            if argc is None:
                raise ParseError("Parameterized citation macro requires TeX semantics: " + name)
            consumed = 0
            if default is not None:
                cursor = skip_space(probe, cursor)
                if probe[cursor:cursor + 1] == "[":
                    _, cursor = group(probe, cursor, "[", "]")
                consumed = 1
            for _ in range(argc - consumed):
                _, cursor = group(probe, cursor)
            edits.append((start, cursor))
        elif name == "citestyle" and gatherer.document_class == "acmart":
            _, cursor = group(probe, cursor)
            edits.append((start, cursor))
    for start, end in reversed(edits):
        probe = probe[:start] + " " * (end - start) + probe[end:]
    return probe


LARGE_BIB_LIMIT = 256 * 1024 * 1024


def _parse_bib(gatherer, text, strings, **kwargs):
    """parse_bibtex with the ADR-005 tolerant fallback to BibTeX's brace counting.

    The escape-aware scan stays first. Only when it cannot close a delimiter is
    the same file read again the way BibTeX reads it (a backslash does not
    escape a brace); partial results of the failed attempt are discarded.
    """
    conflicts = kwargs.get("duplicate_conflicts")
    skipped = kwargs.get("skipped_entries")
    marks = (len(conflicts) if conflicts is not None else 0, len(skipped) if skipped is not None else 0)
    saved_strings = dict(strings)
    try:
        return parse_bibtex(text, strings, **kwargs)
    except ParseError as exc:
        if (not getattr(gatherer, "tolerant", False) or not str(exc).startswith(
                ("Unclosed balanced argument", "Unclosed BibTeX quoted value"))):
            raise
    if conflicts is not None:
        del conflicts[marks[0]:]
    if skipped is not None:
        del skipped[marks[1]:]
    strings.clear()
    strings.update(saved_strings)
    entries = parse_bibtex(text, strings, raw_braces=True, **kwargs)
    gatherer.math_aliases_used.add("ADR-005 .bib read with BibTeX brace counting (backslash does not escape braces)")
    return entries


def _read_bib(gatherer, path, citations):
    """Read a .bib; ADR-003 tolerant mode filters an oversized one to cited entries.

    BibTeX itself only emits cited entries, so for a .bib above the normal 8 MiB
    bound (ACL ``anthology.bib``) the parser keeps every ``@string``/``@preamble``,
    each entry whose key is cited, and the crossref parents of kept entries. With
    ``\\nocite{*}`` every entry is needed, so the size error stands.
    """
    try:
        return gatherer.read(path, comments=False)
    except ParseError as exc:
        if (not getattr(gatherer, "tolerant", False) or "exceeds 8 MiB" not in str(exc)
                or "*" in citations):
            raise
    text = gatherer.read(path, comments=False, limit=LARGE_BIB_LIMIT)
    starts = [m.start() for m in re.finditer(r"(?m)^[ \t]*@", text)] + [len(text)]
    segments = [text[a:b] for a, b in zip(starts, starts[1:])]
    head = re.compile(r"\s*@\s*([A-Za-z]+)\s*[{(]\s*([^,\s]*)")
    keyed, shared = {}, set()
    for index, segment in enumerate(segments):
        match = head.match(segment)
        if not match:
            continue
        kind = match[1].lower()
        if kind in {"string", "preamble"}:
            shared.add(index)
        elif kind != "comment":
            keyed.setdefault(match[2], []).append(index)
    wanted, queue = set(), [key for key in citations if key in keyed]
    while queue:
        key = queue.pop()
        if key in wanted:
            continue
        wanted.add(key)
        for index in keyed[key]:
            for parent in re.findall(r"(?i)\bcrossref\s*=\s*[{\"]\s*([^}\"\s]+)", segments[index]):
                if parent in keyed:
                    queue.append(parent)
    gatherer.math_aliases_used.add(
        f"Large .bib filtered to cited entries: {gatherer.source_label(path)} "
        f"({len(wanted)} of {len(keyed)} keys)")
    kept = shared | {index for key in wanted for index in keyed[key]}
    return "".join(segments[index] for index in sorted(kept))  # file order, as BibTeX reads


def bibliography(gatherer, body):
    entries = []
    gatherer.inline_bibliography = False
    pattern = re.compile(r"\\begin\s*\{thebibliography\}")
    while (match := pattern.search(mask_literals(body))):
        gatherer.inline_bibliography = True
        start = match.end()
        _, start = group(body, start)  # widest label argument
        raw, end = environment(body, start, "thebibliography")
        # Only exact source-defined, zero-argument aliases of \bibitem are
        # structural markers. Do not expand arbitrary bibliography macros or
        # commands occurring inside a field's balanced group.
        aliases = {name for name, definition in gatherer.macros.items()
                   if definition == (0, None, r"\bibitem")}
        if aliases:
            structural = "|".join(re.escape(n) for n in aliases | {"bibitem"})
            if re.search(r"\\(?:def|gdef|edef|xdef|let|newcommand|renewcommand|providecommand|DeclareRobustCommand)\s*\{?\s*\\(?:" + structural + r")(?![A-Za-z@])", raw):
                raise ParseError("Local bibliography marker redefinition requires scoped TeX semantics")
            rewritten, cursor = [], 0
            while cursor < len(raw):
                if raw[cursor] == "{":
                    _, stop = group(raw, cursor)
                elif raw[cursor] == "\\":
                    token, stop = command(raw, cursor)
                    if token in aliases:
                        rewritten.append(r"\bibitem")
                        gatherer.math_aliases_used.add("Bibliography marker alias from source: " + token + " -> bibitem")
                        cursor = stop
                        continue
                else:
                    stop = cursor + 1
                rewritten.append(raw[cursor:stop])
                cursor = stop
            raw = "".join(rewritten)
        raw = bibliography_groups(raw, gatherer)
        if re.search(r"\\(?:if[a-zA-Z]*|expandafter|else|fi)\b", raw):
            entries.extend(parse_bbl(r"\begin{thebibliography}{99}" + raw + r"\end{thebibliography}", enriched=True))
        else:
            entries.extend(parse_bibitems(raw, enriched=True))
        body = body[:match.start()] + "\n" + body[end:]
    if ("natbib" in gatherer.packages or (gatherer.document_class or "").startswith("revtex")
            or gatherer.document_class == "aa"):
        normalized = grouped_natbib_keys(body)
        if normalized != body:
            gatherer.math_aliases_used.add("Redundant groups around literal natbib keys removed")
        body = normalized
    if "shortcite" not in gatherer.macros and (
            "natbib" in gatherer.packages
            or any(p.startswith(("acl", "emnlp", "aaai", "ijcai", "naacl", "eacl")) for p in gatherer.packages)):
        # Chuẩn hóa kiểu trích năm; giữ key và kiểm tra bibliography như citeyear.
        probe = mask_root_inline_verbatim(mask_literals(body))
        edits, cursor = [], 0
        while cursor < len(probe):
            if probe[cursor] != "\\":
                cursor += 1
                continue
            token, end = command(probe, cursor)
            if token == "shortcite":
                edits.append((cursor, end))
            cursor = end
        for start, end in reversed(edits):
            body = body[:start] + r"\citeyear" + body[end:]
        if edits:
            gatherer.math_aliases_used.add("Source shortcite normalized to citeyear; citation keys unchanged")
    citations = citation_keys(bibliography_citation_probe(body, gatherer), allow_empty=getattr(gatherer, "tolerant", False))
    inline_keys = {e["key"] for e in entries}
    strings, unresolved_strings, resolution_state = {}, set(), {}
    gatherer.multibib_scoped_keys = {None: set(inline_keys)}
    gatherer.multibib_scoped_unknown = {}
    if gatherer.multibib_suffixes:
        # Mỗi list có một lần chạy BibTeX riêng. @string chỉ được chia sẻ
        # giữa các files cùng list, không lan sang bibliography khác.
        required_fields = {"title", "author", "year", "doi", "journal", "url", "booktitle", "note"}
        for scope, paths in gatherer.bibliography_scopes.items():
            scope_strings, scope_state, parsed = {}, {}, []
            for path in gatherer.bib_files:
                if path in paths:
                    batch = _parse_bib(gatherer, _read_bib(gatherer, path, citations), scope_strings,
                                         resolution_state=scope_state,
                                         duplicate_conflicts=getattr(gatherer, "bibtex_duplicate_conflicts", None),
                                         skipped_entries=getattr(gatherer, "bibtex_skipped_entries", None))
                    for entry in batch:
                        entry["source_file"] = gatherer.source_label(path)
                        entry["bibliography_scope"] = scope
                    parsed.extend(batch)
            gatherer.multibib_scoped_keys.setdefault(scope, set()).update(e["key"] for e in parsed)
            unknown = {}
            for key, fields in scope_state.get("entry_fields", {}).items():
                tokens = set().union(*(values for field, values in fields.items() if field in required_fields))
                tokens.update(value for value in scope_state.get("entries", {}).get(key, ())
                              if value.startswith("crossref-needs-evidence:"))
                if tokens:
                    unknown[key] = tokens
            gatherer.multibib_scoped_unknown[scope] = unknown
            entries.extend(parsed)
            resolution_state.setdefault("entries", {}).update(scope_state.get("entries", {}))
    else:
        for path in gatherer.bib_files:
            # BibTeX percentages inside a braced URL/abstract are data, not TeX comments.
            entries.extend(_parse_bib(gatherer, _read_bib(gatherer, path, citations), strings,
                                        unresolved_strings=unresolved_strings,
                                        resolution_state=resolution_state,
                                        duplicate_conflicts=getattr(gatherer, "bibtex_duplicate_conflicts", None),
                                         skipped_entries=getattr(gatherer, "bibtex_skipped_entries", None)))
    missing = set(citations) - {"*"} - {e["key"] for e in entries}
    # An absent bibliography file may contain shared @string definitions rather
    # than entries. It is unnecessary only when every explicit key is already
    # evidenced and all loaded fields are self-contained. Wildcards, unresolved
    # strings, empty evidence and rejected paths still require the old guard.
    gatherer.bibliography_unresolved_keys = {
        key for key, unknown in resolution_state.get("entries", {}).items() if unknown}
    needed_strings = gatherer.bibliography_unresolved_keys.intersection(citations)
    self_contained = bool(entries) and not missing and "*" not in citations and not needed_strings
    unsafe_resource = any(not item["error"].startswith("Missing compilation resource:")
                          for item in gatherer.missing_bib_resources)
    resource_needs_bbl = bool(gatherer.missing_bib_resources and (
        not inline_keys or "*" in citations))
    needs_bbl = bool(missing or resource_needs_bbl and (
        not self_contained or unsafe_resource))
    if resource_needs_bbl and not needs_bbl:
        for item in gatherer.missing_bib_resources:
            gatherer.math_aliases_used.add(
                "Unneeded bibliography resource missing; cited entries and strings self-contained: "
                + item["target"])
    if needs_bbl and not gatherer.bbl_files:
        gatherer.fallback_bbl()
    for path in gatherer.bbl_files:
        try:
            evidence = _tex_refsection_evidence(gatherer.root, gatherer, body=body)
            rendered = _read_bbl_entries(path, gatherer, use_projection=True,
                allow_missing_global=evidence["has_evidence"],
                allow_conflicting_refsections=False, aid=gatherer.arxiv_id or "")
        except ParseError as exc:
            raise ParseError(f"{gatherer.source_label(path)}: {exc}") from exc
        relative = gatherer.source_label(path)
        gatherer.multibib_scoped_keys[None].update(e["key"] for e in rendered)
        known = {e["key"] for e in entries}
        for entry in rendered:
            entry["source_file"] = relative
            # Verified .bib/inline fields take precedence; .bbl supplies absent keys.
            if entry["key"] not in known:
                entries.append(entry)
    if needs_bbl and gatherer.missing_bib_resources and not gatherer.bbl_files:
        raise ParseError(gatherer.missing_bib_resources[0]["error"] +
                         "; no .bbl associated with document root")
    if gatherer.multibib_resources_used:
        # M2 không có namespace cho nhiều bibliography trong cùng version.
        # Không để alias cuối cùng thắng nếu các danh sách định nghĩa cùng key
        # cho metadata khác nhau; giữ lỗi thay vì tạo citation sai nguồn.
        by_key = {}
        for entry in entries:
            previous = by_key.setdefault(entry["key"], entry)
            if (previous["entry_type"], previous["fields"]) != (entry["entry_type"], entry["fields"]):
                raise ParseError("Conflicting multibib key requires source-scoped mapping: " + entry["key"])
    gatherer.bbl_key_aliases = _collect_bbl_key_aliases(entries)
    _register_bibtex_case_aliases(citations, entries, gatherer)
    cited_targets = {gatherer.bbl_key_aliases.get(key, key) for key in citations}
    controls = {entry["key"] for entry in entries if entry["entry_type"].lower()=="ieeetranbstctl"}
    gatherer.bst_control_keys = controls
    # Giữ ứng viên đã đọc từ đúng version đến khi biết citation thực sự được
    # gọi sau macro expansion; không xuất các entry chỉ có trong macro chưa dùng.
    gatherer.bibliography_candidates = [e for e in entries if e["key"] not in controls]
    # Manually rendered bibitems are included even without a \cite invocation.
    entries = [e for e in entries if e["entry_type"].lower()!="ieeetranbstctl" and (e["provider"].startswith("bibitem") or e["provider"] == "harvard_bbl" or "*" in citations or e["key"] in cited_targets)]
    missing = sorted(cited_targets - {"*"} - {e["key"] for e in entries})
    return body, entries, missing


class Tree(LayoutCommands, InlineContent, EnvironmentContent, FormattedLeaves, HierarchyContent, AlgorithmContent, FrontmatterContent, ListContent):
    def __init__(self, aid, version, gatherer, aliases):
        self.aid, self.version, self.gatherer, self.aliases = aid, version, gatherer, aliases
        self.nodes, self.edges, self.warnings = [], [], []
        from .acronyms import Usage
        self.acronym_usage = Usage(gatherer)
        self.occurrences = Counter()
        self.root = self.add("document", f"Version {version} root", None, root=True)
        self.expansions = 0
        self.local_footnote_renewal = False
        self.citation_labels = {}
        self.layout_metadata = []
        self.unverified = Counter()  # ADR-003: constructs kept verbatim or dropped
        self.tolerant = False  # ADR-003 is opt-in; strict refusal by default
        self.pseudocode_depth = 0
        self.algorithm2e_depth = 0
        self.twocolumn_depth = 0
        self.keyword_depth = 0
        self.ims_keyword_stack = []
        self.optica_backmatter_depth = 0
        self.listing_options = dict(getattr(gatherer, "listing_options", {}))
        self.algorithm_keywords = {}
        self.algorithm_functions = {}
        self.algorithm_programs = {}
        for declaration in getattr(gatherer, "algorithm_initial", []):
            command_name = declaration["command"]
            target = declaration["target"]
            if target in gatherer.macros:
                raise ParseError("Conflicting local macro/algorithm declaration needs order semantics")
            if command_name in {"SetKwInput", "SetKwInOut"}:
                self.algorithm_keywords[target] = declaration["label"]
            elif command_name == "SetKwFunction":
                self.algorithm_functions[target] = declaration["label"]
            else:
                self.algorithm_programs[target] = declaration
        self.frontmatter_depth = 0
        self.credits_depth = 0
        self.icml_notice_depth = 0
        self.informs_author_depth = 0
        self.restatements = {}
        self.layout_lengths = set()
        self.column_types = {}


    def parse(self, text, parent=None, depth=0):
        bindings = formatting_snapshot(self.gatherer.macros)
        try:
            return self._parse(text, parent, depth)
        finally:
            restore_formatting(self.gatherer.macros, bindings)

    def _parse(self, text, parent=None, depth=0):
        frame = ParseFrame(self, text, parent, depth)
        while frame.pos < len(frame.text):
            if frame.text[frame.pos] == frame.scope_end:
                if not frame.formatting_scopes or frame.formatting_scopes[-1][0] != "brace":
                    raise ParseError("Unbalanced formatting scope")
                restore_formatting(self.gatherer.macros, frame.formatting_scopes.pop()[1])
                frame.pos += 1
                continue
            if frame.text[frame.pos] == "{":
                # A TeX scope may span display math/environments. Remove its grouping
                # without treating it as a prose brace that must close before a leaf.
                value, frame.end = group(frame.text, frame.pos)
                if re.search(r"\\defcitealias(?![A-Za-z@])", mask_root_inline_verbatim(mask_literals(value))):
                    raise ParseError("Scoped citation alias declaration requires explicit scope semantics")
                if re.search(r"\\lstset(?![A-Za-z@])", mask_root_inline_verbatim(mask_literals(value))):
                    raise ParseError("Scoped lstset requires explicit TeX group semantics")
                if self.algorithm2e_depth and re.search(
                        r"\\(?:SetKwInput|SetKwInOut|SetKwFunction|SetKwProg)\b",
                        mask_root_inline_verbatim(mask_literals(value))):
                    raise ParseError("Algorithm declarations in literal groups require scoped TeX semantics")
                frame.formatting_scopes.append(("brace", formatting_snapshot(self.gatherer.macros)))
                frame.text = splice_tokens(frame.text, frame.pos, value + frame.scope_end, frame.end)
                continue
            if frame.text[frame.pos] == "}":
                raise ParseError("Unmatched TeX scope")
            if frame.text.startswith("$$", frame.pos) or frame.text.startswith(r"\[", frame.pos):
                if self._scan_display_math(frame):
                    continue
            if frame.text[frame.pos] == "$" or frame.text.startswith(r"\(", frame.pos):
                if self._scan_inline_math(frame):
                    continue
            if frame.text[frame.pos] != "\\":
                if not frame.text[frame.pos].isspace():
                    frame.front_matter = False
                frame.buffer.append(frame.text[frame.pos])
                frame.pos += 1
                continue
            frame.name, frame.end = command(frame.text, frame.pos)
            declaration = formatting_declaration(frame.text, frame.pos, self.gatherer.macros)
            if declaration is not None:
                frame.pos = declaration[1]
                continue
            if frame.name in {"begingroup", "endgroup"} and frame.name not in self.gatherer.macros:
                if frame.name == "begingroup":
                    frame.formatting_scopes.append(("explicit", formatting_snapshot(self.gatherer.macros)))
                else:
                    if not frame.formatting_scopes or frame.formatting_scopes[-1][0] != "explicit":
                        raise ParseError("Unbalanced explicit formatting scope")
                    restore_formatting(self.gatherer.macros, frame.formatting_scopes.pop()[1])
                frame.pos = frame.end
                continue
            if (frame.name in FORMATTING_BINDINGS and frame.name in self.gatherer.macros
                    and not self.literal_font_override(frame.name)):
                value, after = formatting_replacement(frame.name, frame.text, frame.end, self.gatherer.macros)
                self.expansions += 1
                if self.expansions > 10000 or len(frame.text) + len(value) > 16 * 1024 * 1024:
                    raise ParseError("Formatting macro expansion limit/cycle")
                frame.text = splice_tokens(frame.text, frame.pos, value, after)
                continue
            acronym = self.acronym_usage.replace(frame.name, frame.text, frame.end)
            if acronym is not None:
                replacement, after = acronym
                frame.text = splice_tokens(frame.text, frame.pos, replacement, after)
                continue
            if (frame.name in {"ARTICLEAUTHORS", "TITLE", "ABSTRACT", "KEYWORDS", "HISTORY",
                         "MSCCLASS", "ORMSCCLASS", "SUBJECTCLASS", "AREAOFREVIEW"}
                    and self.gatherer.document_class in {"informs3", "informs4"} and frame.name not in self.gatherer.macros):
                self._command_informs_metadata(frame)
            elif (frame.name == "EMAIL" and self.informs_author_depth
                    and self.gatherer.document_class in {"informs3", "informs4"} and frame.name not in self.gatherer.macros):
                value, frame.end = group(frame.text, frame.end)
                frame.text = splice_tokens(frame.text, frame.pos, value, frame.end)
                continue
            elif (frame.name in {"answerYes", "answerNo", "answerNA", "answerTODO", "justificationTODO"}
                  and self.gatherer.packages & {"neurips_2024", "neurips_2025"}
                  and frame.name not in self.gatherer.macros):
                if self._command_neurips_answer(frame):
                    continue
            elif (frame.name == "fcolorbox" and frame.name not in self.gatherer.macros
                  and self.gatherer.packages & {"color", "xcolor"}):
                if self._command_color_frame(frame):
                    continue
            elif (frame.name == "shortcite" and frame.name not in self.gatherer.macros
                  and ("natbib" in self.gatherer.packages
                       or any(p.startswith(("acl", "emnlp", "aaai", "ijcai", "naacl", "eacl"))
                              for p in self.gatherer.packages))):
                if self._command_short_citation(frame):
                    continue
            elif (frame.name == "endnote" and "endnotes" in self.gatherer.packages
                  and frame.name not in self.gatherer.macros):
                start = skip_space(frame.text, frame.end)
                marker = None
                if frame.text[start:start + 1] == "[":
                    marker, start = group(frame.text, start, "[", "]")
                    if not re.fullmatch(r"[0-9]+", marker.strip()):
                        raise ParseError("Nonliteral endnote marker requires interpretation")
                raw, frame.end = group(frame.text, start)
                if re.search(r"\\(?:endnote|endnotemark|endnotetext)\b", mask_literals(raw)):
                    raise ParseError("Nested/split endnote requires note-state semantics")
                # Validate every note command before retaining its complete raw
                # argument in the established footnote representation.
                validator = Tree(self.aid, self.version, self.gatherer, self.aliases)
                validator.tolerant = self.tolerant
                validator.parse(raw, depth=frame.depth + 1)
                self.layout_metadata.append(dict(command=frame.name, marker=marker, raw=raw))
                self.warnings.append("Endnote normalized at its call site; complete note content retained as footnote")
                frame.text = splice_tokens(frame.text, frame.pos, r"\footnote{" + raw + "}", frame.end)
                continue
            elif (frame.name == "theendnotes" and "endnotes" in self.gatherer.packages
                  and frame.name not in self.gatherer.macros):
                self.layout_metadata.append(dict(command=frame.name, notes="retained at endnote call sites"))
                frame.end = skip_space(frame.text, frame.end)
            elif (frame.name == "defcitealias" and "natbib" in self.gatherer.packages
                  and frame.name not in self.gatherer.macros):
                self._command_citation_alias(frame)
            elif ((re.fullmatch(r"[hv](?:fil(?:l|neg)?|ss)", frame.name) or frame.name == "relax")
                  and frame.name not in self.gatherer.macros and frame.name not in DROP):
                self.layout_metadata.append(dict(command=frame.name, effect="layout glue/no-op"))
                self.warnings.append("Presentation normalized: layout glue/no-op; following content retained")
                frame.end = skip_space(frame.text, frame.end)
            elif (frame.name in {"@addtoreset", "@removefromreset"} and frame.name not in self.gatherer.macros):
                self._command_reset_relation(frame)
            elif frame.name in {"MakeUppercase", "MakeLowercase"} and frame.name not in self.gatherer.macros:
                if self._command_change_case(frame):
                    continue
            elif frame.name == "unskip" and frame.name not in self.gatherer.macros:
                # Only glue is removed; never remove punctuation, a node or math.
                while frame.buffer and not frame.buffer[-1].rstrip():
                    frame.buffer.pop()
                if frame.buffer:
                    frame.buffer[-1] = frame.buffer[-1].rstrip()
                frame.end = skip_space(frame.text, frame.end)
                self.layout_metadata.append(dict(command=frame.name))
            elif frame.name in {"nobreak", "addvspace", "penalty", "addpenalty"} and frame.name not in self.gatherer.macros:
                self._command_break_penalty(frame)
            elif frame.name in LEVELS or (frame.name == "bmhead" and frame.name not in self.gatherer.macros):
                self._command_heading(frame)
            elif (self.credits_depth and frame.name in {"ackname", "discintname"}
                  and frame.name not in self.gatherer.macros):
                frame.buffer.append({"ackname": "Acknowledgments", "discintname": "Disclosure of Interests"}[frame.name])
            elif (frame.name == "subjclass" and frame.name not in self.gatherer.macros
                  and self.gatherer.document_class in {"amsart", "amsproc", "amsbook", "tsp-short"}):
                self._command_subject_class(frame)
            elif frame.name == "abstract" and frame.name not in self.gatherer.macros:
                self._command_abstract_command(frame)
            elif frame.name in {"icmltitle", "icmlaffiliation", "icmlcorrespondingauthor", "icmlsetsymbol", "icmlkeywords"} and any(p.startswith("icml") for p in self.gatherer.packages) and frame.name not in self.gatherer.macros:
                self._command_icml_metadata(frame)
            elif frame.name == "link" and any(p.startswith("aaai") for p in self.gatherer.packages) and frame.name not in self.gatherer.macros:
                label, start = group(frame.text, frame.end)
                target, frame.end = group(frame.text, start)
                frame.buffer.append(r"\href{" + target + "}{" + label + "}")
            elif frame.name == "thebiography" and self.gatherer.document_class == "IEEEAerospaceCLS" and frame.name not in self.gatherer.macros:
                frame.flush()
                frame.headings.clear()
                self.layout_metadata.append(dict(command=frame.name))
            elif frame.name in {"eject", "flushleft", "flushright"} and frame.name not in self.gatherer.macros:
                # Page ejection/alignment declarations take no content argument.
                # Their paragraph boundary is retained; the next group is still
                # parsed normally, including headings, math and citations.
                frame.flush()
                self.layout_metadata.append(dict(command=frame.name, effect="page break" if frame.name == "eject" else "alignment"))
            elif frame.name == "arraycolsep" and frame.name not in self.gatherer.macros:
                self._command_array_spacing(frame)
            elif frame.name in {"ttfamily", "sffamily", "scshape", "Huge", "frenchspacing",
                          "medbreak", "smallbreak", "bigbreak", "goodbreak", "null", "thinspace"} and frame.name not in self.gatherer.macros:
                # Declaration/spacing của kernel không lấy group theo sau làm argument.
                self.layout_metadata.append(dict(command=frame.name))
                if frame.name in {"medbreak", "smallbreak", "bigbreak", "goodbreak", "thinspace"}:
                    frame.buffer.append(" ")
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name in {"ae", "AE", "textquotesingle", "texttrademark", "textsection",
                          "textsterling", "textperiodcentered"} and frame.name not in self.gatherer.macros:
                frame.buffer.append({"ae":"æ", "AE":"Æ", "textquotesingle":"'", "texttrademark":"™",
                    "textsection":"§", "textsterling":"£", "textperiodcentered":"·"}[frame.name])
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name in {"aa", "oe", "textquotedbl", "textdagger", "textvisiblespace"} and frame.name not in self.gatherer.macros:
                frame.buffer.append({"aa":"\u00e5", "oe":"\u0153", "textquotedbl":'"',
                               "textdagger":"\u2020", "textvisiblespace":"\u2423"}[frame.name])
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name in {"enspace", "enskip", "negthinspace", "fussy"} and frame.name not in self.gatherer.macros:
                if frame.name in {"enspace", "enskip"}:
                    frame.buffer.append(" ")
                self.layout_metadata.append(dict(command=frame.name))
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name in {"authormark", "titlemark", "corres", "presentaddress"} and self.gatherer.document_class == "WileyNJDv5" and frame.name not in self.gatherer.macros:
                value, frame.end = group(frame.text, frame.end)
                self.layout_metadata.append(dict(command=frame.name, arguments=[value]))
            elif frame.name == "datastatement" and (self.gatherer.document_class or "").startswith("ametsocV6") and frame.name not in self.gatherer.macros:
                self._command_ametsoc_data(frame)
            elif frame.name == "appendix" and (self.gatherer.document_class or "").startswith("ametsocV6") and frame.name not in self.gatherer.macros:
                self._command_ametsoc_appendix(frame)
            elif frame.name == "appendixtitle" and (self.gatherer.document_class or "").startswith("ametsocV6") and frame.name not in self.gatherer.macros:
                self._command_ametsoc_appendix_title(frame)
            elif frame.name == "hrulefill" and frame.name not in self.gatherer.macros:
                frame.buffer.append(r"\hrulefill{}")
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name == "nolinebreak" and frame.name not in self.gatherer.macros:
                start = skip_space(frame.text, frame.end); strength = None
                if frame.text[start:start+1] == "[":
                    strength, frame.end = group(frame.text, start, "[", "]")
                    if not re.fullmatch(r"[0-4]", strength):
                        raise ParseError("Unsupported line-break strength")
                self.layout_metadata.append(dict(command=frame.name, strength=strength))
            elif frame.name == "normalem" and "ulem" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                self.layout_metadata.append(dict(command=frame.name))
            elif frame.name in {"smaller", "larger"} and "relsize" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                start = skip_space(frame.text, frame.end); steps = None
                if frame.text[start:start+1] == "[":
                    steps, frame.end = group(frame.text, start, "[", "]")
                    if not re.fullmatch(r"[1-9]", steps):
                        raise ParseError("Unsupported relative font declaration")
                self.layout_metadata.append(dict(command=frame.name, steps=steps))
            elif frame.name == "justifying" and "ragged2e" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                self.layout_metadata.append(dict(command=frame.name))
            elif frame.name == "textbar" and frame.name not in self.gatherer.macros:
                frame.buffer.append("|")
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name == "arxivnumber" and self.gatherer.packages & {"jheppub", "jcappub"} and frame.name not in self.gatherer.macros:
                value, frame.end = group(frame.text, frame.end)
                self.layout_metadata.append(dict(command=frame.name, arguments=[value]))
            elif frame.name == "footref" and self.gatherer.packages & {"footmisc", "footref"} and frame.name not in self.gatherer.macros:
                label, frame.end = group(frame.text, frame.end)
                if not label or re.search(r"[\\{}\s]", label):
                    raise ParseError("Unsupported dynamic footnote reference")
                frame.buffer.append(self.formatting_projection(frame.text[frame.pos:frame.end]))  # Giữ label, không tự điền số footnote.
            elif frame.name == "IEEEoverridecommandlockouts" and self.gatherer.document_class in {"IEEEtran", "IEEEtai", "ieeecolor"} and frame.name not in self.gatherer.macros:
                self.layout_metadata.append(dict(command=frame.name))
            elif (frame.name == "copyrightyear" and self.gatherer.document_class == "acmart"
                  or frame.name == "emailAdd" and self.gatherer.packages & {"jheppub", "jcappub"}
                  or frame.name == "curraddr" and self.gatherer.document_class in {"amsart", "amsproc", "amsbook"}) and frame.name not in self.gatherer.macros:
                start = skip_space(frame.text, frame.end); marker = None
                if frame.name == "curraddr" and frame.text[start:start+1] == "[":
                    marker, start = group(frame.text, start, "[", "]")
                value, frame.end = group(frame.text, start)
                self.layout_metadata.append(dict(command=frame.name, marker=marker, arguments=[value]))
            elif frame.name == "ding" and "pifont" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                value, frame.end = group(frame.text, frame.end)
                if not value.strip().isdigit() or not 0 <= int(value) <= 255:
                    raise ParseError("Unsupported nonliteral pifont symbol")
                frame.buffer.append(self.formatting_projection(frame.text[frame.pos:frame.end]))
            elif re.fullmatch(r"fa[A-Z][A-Za-z]+", frame.name) and self.gatherer.packages & {"fontawesome", "fontawesome5"} and frame.name not in self.gatherer.macros:
                # Retain the exact icon command, never replace it by an invented
                # Unicode mapping or erase an icon that conveys information.
                frame.buffer.append("\\" + frame.name + "{}")
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name == "printcredits" and self.gatherer.document_class in {"cas-dc", "cas-sc"} and frame.name not in self.gatherer.macros:
                self.layout_metadata.append(dict(command=frame.name))
            elif frame.name == "microtypesetup" and frame.name not in self.gatherer.macros:
                self._command_microtype_setup(frame)
            elif frame.name == "widetext" and frame.name not in self.gatherer.macros:
                self._command_widetext_setup(frame)
            elif (frame.name in {"flushbottom", "normalfont", "onecolumngrid", "twocolumngrid"}
                  and frame.name not in self.gatherer.macros):
                self._command_column_grid(frame)
            elif frame.name in {"baselineskip", "parskip", "parindent"} and frame.name not in self.gatherer.macros:
                self._command_paragraph_spacing(frame)
            elif frame.name == "pagenumbering" and frame.name not in self.gatherer.macros:
                style, frame.end = group(frame.text, frame.end)
                if style.strip() not in {"arabic", "roman", "Roman", "alph", "Alph", "gobble"}:
                    raise ParseError("Unsupported page numbering style: " + style)
                self.layout_metadata.append(dict(command=frame.name, style=style.strip()))
            elif (frame.name == "@" and frame.name not in self.gatherer.macros):
                # LaTeX's sentence-space factor: no printable character and
                # no argument. Keep whitespace and the next token intact.
                self.layout_metadata.append(dict(command=frame.name))
            elif frame.name in {"textmu", "lq", "rq", "textasciitilde", "texttildelow", "textunderscore"} and frame.name not in self.gatherer.macros:
                # Kernel/textcomp glyphs. Keep tilde as a command because the
                # normalizer treats a literal ~ as a nonbreaking space.
                frame.buffer.append({"textmu": "\u00b5", "lq": "\u2018", "rq": "\u2019",
                               "textasciitilde": r"\textasciitilde{}", "texttildelow": r"\textasciitilde{}",
                               "textunderscore": "_"}[frame.name])
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name == "futurelet":
                raise ParseError("Unsupported dynamic futurelet lookahead; content was not discarded")
            elif frame.name in {"o", "O", "ss", "i", "j"} and frame.name not in self.gatherer.macros:
                frame.buffer.append({"o":"\u00f8", "O":"\u00d8", "ss":"\u00df", "i":"\u0131", "j":"\u0237"}[frame.name])
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name == "textregistered" and frame.name not in self.gatherer.macros:
                frame.buffer.append("\u00ae")
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name == "dotfill" and frame.name not in self.gatherer.macros:
                # Keep the leader token, not an invented number of dots/pages.
                frame.buffer.append(r"\dotfill{}")
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name in {"textsmaller", "textlarger"} and "relsize" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                if self._command_relative_font(frame):
                    continue
            elif frame.name == "space" and frame.name not in self.gatherer.macros:
                frame.buffer.append(" ")
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name == "degree" and "gensymb" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                frame.buffer.append("\u00b0")
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name == "pageref" and frame.name not in self.gatherer.macros:
                start = frame.end + int(frame.text[frame.end:frame.end + 1] == "*" and "hyperref" in self.gatherer.packages)
                label, frame.end = group(frame.text, start)
                if not re.fullmatch(r"[^\\{}\s]+", label):
                    raise ParseError("Unsupported dynamic page reference")
                # Page numbers require TeX compilation. Preserve the source
                # reference exactly, as for ref, rather than inventing a page.
                frame.buffer.append(self.formatting_projection(frame.text[frame.pos:frame.end]))
            elif frame.name in {"hyperlink", "hypertarget"} and "hyperref" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                if self._command_hyperlink_target(frame):
                    continue
            elif frame.name == "rotatebox" and self.gatherer.packages & {"graphicx", "graphics"} and frame.name not in self.gatherer.macros:
                if self._command_rotate_box(frame):
                    continue
            elif frame.name == "enlargethispage" and frame.name not in self.gatherer.macros:
                self._command_enlarge_page(frame)
            elif frame.name in {"strut", "raggedbottom", "leavevmode", "sl"} and frame.name not in self.gatherer.macros:
                # Strut/mode/font/page-height declarations have no visible
                # argument. Do not consume the following group or prose.
                self.layout_metadata.append(dict(command=frame.name))
                frame.end = skip_space(frame.text, frame.end)
            elif (frame.name == "nolinenumbers" and frame.name not in self.gatherer.macros
                  and (self.gatherer.packages & {"lineno", "linenoaa"}
                       or (self.gatherer.document_class or "").startswith("aastex"))):
                self.layout_metadata.append(dict(command=frame.name))
            elif (frame.name == "uat" and frame.name not in self.gatherer.macros
                  and (self.gatherer.document_class or "").startswith("aastex")):
                if self._command_aas_concept(frame):
                    continue
            elif (frame.name == "doi" and frame.name not in self.gatherer.macros
                  and (self.gatherer.document_class or "").startswith("aastex")):
                if self._command_doi(frame):
                    continue
            elif (frame.name == "submitjournal" and frame.name not in self.gatherer.macros
                  and (self.gatherer.document_class or "").startswith("aastex")):
                self._command_journal(frame)
            elif (frame.name == "dataset" and frame.name not in self.gatherer.macros
                  and (self.gatherer.document_class or "").startswith("aastex")):
                if self._command_dataset(frame):
                    continue
            elif (frame.name in {"crefname", "Crefname"} and "cleveref" in self.gatherer.packages
                  and frame.name not in self.gatherer.macros):
                self._command_reference_names(frame)
            elif (frame.name in {"farcs", "farcm", "fdg"} and frame.name not in self.gatherer.macros
                  and (self.gatherer.document_class or "").startswith("aastex")):
                # Fractional angular-unit glyphs carry scientific notation.
                # Retain the explicit token rather than inventing a number or
                # replacing its decimal-position convention by an ordinary dot.
                frame.buffer.append("\\" + frame.name + "{}")
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name == "textbackslash" and frame.name not in self.gatherer.macros:
                # Keep a literal glyph as canonical LaTeX, NOT as an active
                # backslash that could turn the following word into a command.
                frame.buffer.append(r"\textbackslash{}")
                frame.end = skip_space(frame.text, frame.end)  # control-word delimiter whitespace
            elif (frame.name == "subtitle" and frame.name not in self.gatherer.macros
                  and self.gatherer.document_class in {"aa", "acmart", "llncs"}):
                self._command_subtitle(frame)
            elif (frame.name == "received" and frame.name not in self.gatherer.macros
                  and (self.gatherer.document_class == "acmart"
                       or (self.gatherer.document_class or "").startswith("aastex"))):
                self._command_received(frame)
            elif (frame.name == "icmlEqualContribution" and frame.name not in self.gatherer.macros
                  and any(re.fullmatch(r"icml20[0-9]{2}(?:_arxiv)?", p) for p in self.gatherer.packages)):
                self._command_equal_contribution(frame)
            elif frame.name == "definecolor" and frame.name not in self.gatherer.macros:
                self._command_define_color(frame)
            elif (frame.name == "altaffiliation" and frame.name not in self.gatherer.macros
                  and ((self.gatherer.document_class or "").startswith("revtex") or (self.gatherer.document_class or "").startswith("aastex"))):
                self._command_alternative_affiliation(frame)
            elif (frame.name == "IEEEpeerreviewmaketitle" and frame.name not in self.gatherer.macros
                  and self.gatherer.document_class == "IEEEtran"):
                # IEEEtran's repeated title/page-break command has no argument.
                frame.front_matter = False
                self.layout_metadata.append(dict(command=frame.name))
                frame.buffer.append(" ")
            elif (frame.name == "qed" and frame.name not in self.gatherer.macros
                  and ("amsthm" in self.gatherer.packages or self.gatherer.document_class in {"amsart", "amsproc", "amsbook"})):
                # Keep the explicit ending marker, not an invented glyph. A
                # source-defined qedsymbol may change its visual representation.
                self.layout_metadata.append(dict(command=frame.name))
                if "qedsymbol" in self.gatherer.macros:
                    # A custom ending may contain actual words or mathematics.
                    # Route it through ordinary macro/content validation.
                    frame.text = splice_tokens(frame.text, frame.pos, r"\qedsymbol{}", frame.end)
                    continue
                frame.buffer.append(r"\qed{}")
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name == "hyperref" and frame.name not in self.gatherer.macros and "hyperref" in self.gatherer.packages:
                if self._command_hyperref(frame):
                    continue
            elif (frame.name == "onlinecite" and frame.name not in self.gatherer.macros
                  and not (self.gatherer.document_class or "").startswith("revtex")):
                raise ParseError("Undeclared REVTeX citation command: onlinecite")
            elif (frame.name == "maketitlesupplementary" and frame.name not in self.gatherer.macros
                  and self.gatherer.packages & {"cvpr", "iccv"}):
                self._command_supplement_title(frame)
            elif frame.name == "-" and frame.name not in self.gatherer.macros:
                # Discretionary word-break opportunity: no visible character
                # in normalized continuous text. Do not add a space or consume
                # any following actual hyphen/whitespace.
                pass
            elif frame.name == "uppercase" and frame.name not in self.gatherer.macros:
                if self._command_uppercase(frame):
                    continue
            elif (frame.name == "kwd" and self.ims_keyword_stack and self.gatherer.document_class == "imsart"
                  and frame.name not in self.gatherer.macros):
                if self._command_ims_keyword(frame):
                    continue
            elif frame.name == "twocolumn" and frame.name not in self.gatherer.macros:
                self._command_two_column(frame)
            elif frame.name == "resizebox" and self.gatherer.packages & {"graphicx", "graphics"} and frame.name not in self.gatherer.macros:
                if self._command_resize_box(frame):
                    continue
            elif frame.name == "fontfamily" and frame.name not in self.gatherer.macros:
                family, frame.end = group(frame.text, frame.end)
                if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,63}",family):
                    raise ParseError("Unsupported dynamic font family")
                self.layout_metadata.append(dict(command=frame.name, family=family))
            elif frame.name == "linespread" and frame.name not in self.gatherer.macros:
                factor, frame.end = group(frame.text, frame.end)
                if not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)",factor.strip()) or not 0 < float(factor) <= 10:
                    raise ParseError("Unsupported line spread factor")
                self.layout_metadata.append(dict(command=frame.name, factor=factor))
            elif frame.name == "nopagebreak" and frame.name not in self.gatherer.macros:
                start = skip_space(frame.text,frame.end)
                strength = None
                if frame.text[start:start+1] == "[":
                    strength,frame.end = group(frame.text,start,"[","]")
                    if not re.fullmatch(r"[0-4]",strength):
                        raise ParseError("Unsupported page-break strength")
                self.layout_metadata.append(dict(command=frame.name,strength=strength))
            elif frame.name in {"figurename", "tablename"} and frame.name not in self.gatherer.macros:
                # Language/style determines its visible name; preserve the token.
                frame.buffer.append("\\" + frame.name + "{}")
                frame.end = skip_space(frame.text,frame.end)
            elif (frame.name == "urladdr" and self.gatherer.document_class in {"amsart","amsproc","amsbook"}
                  or frame.name == "authors" and self.gatherer.document_class == "agujournal2019") and frame.name not in self.gatherer.macros:
                value,frame.end = group(frame.text,frame.end)
                self.layout_metadata.append(dict(command=frame.name,arguments=[value]))
            elif frame.name == "tnotetext" and self.gatherer.document_class in {"elsarticle","cas-sc","cas-dc"} and frame.name not in self.gatherer.macros:
                self._command_title_note(frame)
            elif frame.name == "pacs" and self.gatherer.document_class == "sn-jnl" and frame.name not in self.gatherer.macros:
                self._command_springer_classification(frame)
            elif frame.name == "MSC" and self.keyword_depth and self.gatherer.document_class=="elsarticle" and frame.name not in self.gatherer.macros:
                self._command_elsevier_msc(frame)
            elif frame.name == "firstsection" and self.gatherer.document_class == "vgtc" and frame.name not in self.gatherer.macros:
                # VGTC's first section is a section before maketitle, not an
                # independent recursive parse (which would lose later children).
                frame.text = splice_tokens(frame.text, frame.pos, r"\section", frame.end)
                continue
            elif frame.name == "bsp" and self.gatherer.document_class == "mnras" and frame.name not in self.gatherer.macros:
                self.layout_metadata.append(dict(command=frame.name, meaning="MNRAS typesetting marker"))
            elif frame.name == "appendixpage" and "appendix" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                # A separate title page, not the end of the compilation path.
                # Retain the marker; subsequent real appendix headings are parsed.
                frame.flush()
                self.layout_metadata.append(dict(command=frame.name, meaning="appendix title page"))
            elif frame.name == "nameref" and self.gatherer.packages & {"nameref", "hyperref"} and frame.name not in self.gatherer.macros:
                start = skip_space(frame.text, frame.end)
                if frame.text[start:start + 1] == "*":
                    if "hyperref" not in self.gatherer.packages:
                        raise ParseError("Unverified starred nameref provider")
                    start += 1
                label, frame.end = group(frame.text, start)
                if not re.fullmatch(r"[A-Za-z0-9:_.+/-]+", label):
                    raise ParseError("Unsupported dynamic name reference")
                frame.buffer.append(self.formatting_projection(frame.text[frame.pos:frame.end]))  # Never invent a referenced title.
            elif (frame.name == "ul" and self.gatherer.packages & {"soul", "soulutf8"}
                  and frame.name not in self.gatherer.macros):
                if self._command_underline_soul(frame):
                    continue
            elif (frame.name in {"newgeometry", "restoregeometry"}
                  and "geometry" in self.gatherer.packages
                  and frame.name not in self.gatherer.macros):
                self._command_geometry(frame)
            elif frame.name == "kern" and frame.name not in self.gatherer.macros:
                dimension = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)"
                match = re.match(r"\s*(" + dimension + r")(?![A-Za-z0-9.])", frame.text[frame.end:])
                if not match:
                    raise ParseError("Unsupported nonliteral kern dimension")
                frame.end += match.end()
                # Consume the dimension alone; retain adjacent groups, glyphs,
                # punctuation and scientific tokens without inventing spaces.
                self.layout_metadata.append(dict(command=frame.name, value=match[1]))
            elif frame.name == "uline" and "ulem" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                if self._command_underline_ulem(frame):
                    continue
            elif frame.name == "LinesNumbered" and "algorithm2e" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                self.layout_metadata.append(dict(command=frame.name, meaning="algorithm line numbering"))
            elif frame.name == "credit" and self.gatherer.document_class in {"cas-dc", "cas-sc"} and frame.name not in self.gatherer.macros:
                raw, frame.end = group(frame.text, frame.end)
                # Like the adjacent CAS author declarations, keep the complete
                # contribution value and its order in working metadata.
                self.layout_metadata.append(dict(command=frame.name, arguments=[raw]))
            elif frame.name == "hrule" and frame.name not in self.gatherer.macros:
                self._command_horizontal_rule(frame)
            elif frame.name == "proof" and frame.name not in self.gatherer.macros and "endproof" not in self.gatherer.macros and (
                    "amsthm" in self.gatherer.packages or self.gatherer.document_class in {"amsart", "amsproc", "amsbook", "informs3", "informs4"}):
                self._command_proof_command(frame)
            elif (frame.name == "bmsection" and self.optica_backmatter_depth
                  and self.gatherer.document_class in {"opticajnl", "optica-article", "osa-article"}
                  and frame.name not in self.gatherer.macros):
                # Optica defines this run-in heading only inside backmatter.
                title, frame.end = group(frame.text, frame.end)
                frame.text = splice_tokens(frame.text, frame.pos, r"\section*{" + title + ".}", frame.end)
                continue
            elif frame.name == "backmatter" and frame.name not in self.gatherer.macros:
                # This phase marker has no text argument and does not end the
                # document. Keep subsequent headings, notes and appendices.
                frame.front_matter = False
                frame.flush()
            elif frame.name == "lstset" and "listings" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                if frame.depth or re.search(r"\\(?:begingroup|endgroup|bgroup|egroup)\b", mask_root_inline_verbatim(mask_literals(frame.text))):
                    raise ParseError("Scoped lstset requires explicit TeX group semantics")
                raw_options, frame.end = group(frame.text, frame.end)
                self.listing_config(raw_options)  # Validate before changing this tree's state.
                updates = resolve_listing_options(raw_options, self.listing_options.get("@styles", {}))
                self.listing_options.update(updates)
                self.layout_metadata.append(dict(command=frame.name, options=updates))
            elif frame.name == "selectlanguage" and "babel" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                language, frame.end = group(frame.text, frame.end)
                if language != "english":
                    raise ParseError("Unsupported Babel language activation: " + language)
                self.layout_metadata.append(dict(command=frame.name, language=language))
            elif frame.name == "begin":
                if self._begin_environment(frame):
                    continue
            elif frame.name == "end":
                raise ParseError("Unexpected environment end")
            elif frame.name == "newtheorem":
                # A declaration in document body is not printed prose. The
                # gatherer already registers the exact environment identifier.
                start = frame.end + int(frame.text[frame.end:frame.end + 1] == "*")
                env, start = group(frame.text, start)
                start = options(frame.text, start)
                label, start = group(frame.text, start)
                frame.end = options(frame.text, start)
                if env not in self.gatherer.theorems:
                    raise ParseError("Unregistered theorem declaration: " + env)
                self.layout_metadata.append(dict(command=frame.name, environment=env, label=label))
            elif frame.name == "@namedef" and frame.name not in self.gatherer.macros:
                target, start = group(frame.text, frame.end)
                value, frame.end = group(frame.text, start)
                if not re.fullmatch(r"subjclassname@[0-9]{4}", target):
                    raise ParseError("Unsupported named definition: " + target)
                self.layout_metadata.append(dict(command=frame.name, target=target, value=value))
            elif frame.name == "renewcommand":
                # blfootnote wrappers can introduce this declaration only after
                # macro expansion. Emptying the marker does not empty the note.
                start = skip_space(frame.text, frame.end)
                start += int(frame.text[start:start + 1] == "*")
                start = skip_space(frame.text, start)
                if frame.text[start:start + 1] == "{":
                    target, start = group(frame.text, start)
                    target = target.strip()
                else:
                    target, start = command(frame.text, start)
                    target = "\\" + target
                algorithm_labels = {r"\algorithmicrequire": "Input:", r"\algorithmicensure": "Output:",
                                    r"\algorithmicif": "if", r"\algorithmicthen": "then", r"\algorithmicelse": "else",
                                    r"\algorithmicfor": "for", r"\algorithmicdo": "do", r"\algorithmicend": "end"}
                if target in algorithm_labels and "algpseudocode" in self.gatherer.packages:
                    replacement, frame.end = group(frame.text, start)
                    if replacement != r"\textbf{" + algorithm_labels[target] + "}":
                        raise ParseError("Unsupported algorithm keyword redefinition: " + target)
                    self.layout_metadata.append(dict(command=frame.name, target=target, replacement=replacement))
                    frame.pos = frame.end
                    continue
                if target != r"\thefootnote":
                    raise ParseError("Unsupported local renewcommand target: " + target)
                replacement, frame.end = group(frame.text, start)
                if replacement != "":
                    raise ParseError("Unsupported nonempty local footnote marker")
                self.local_footnote_renewal = True
                frame.buffer.append(" ")
            elif frame.name == "let":
                # This exact assignment suppresses footnote numbering, not its
                # text. Do not generalize it to arbitrary semantic aliases.
                target, start = command(frame.text, skip_space(frame.text, frame.end))
                start = skip_space(frame.text, start)
                if frame.text[start:start + 1] == "=":
                    start = skip_space(frame.text, start + 1)
                replacement, frame.end = command(frame.text, start)
                if (target, replacement) == ("WriteBookmarks", "relax") and self.gatherer.document_class in {"cas-dc", "cas-sc"}:
                    self.layout_metadata.append(dict(command=frame.name, target=target, replacement=replacement))
                elif (target, replacement) != ("thefootnote", "relax"):
                    raise ParseError("Unsupported semantic let assignment: " + target + "=" + replacement)
                frame.buffer.append(" ")
            elif frame.name == "includegraphics":
                frame.front_matter = False
                # A teaser can live in center without a figure float. Preserve
                # its source and adjacent caption as one leaf; never open binaries.
                frame.flush()
                start = frame.end + int(frame.text[frame.end:frame.end + 1] == "*")
                start = options(frame.text, start)
                target, frame.end = group(frame.text, start)
                if not target.strip():
                    raise ParseError("Empty includegraphics target")
                caption_start = skip_space(frame.text, frame.end)
                # Teaser layouts may insert vertical spacing between a graphic
                # and its caption. Look through this explicit layout command
                # only; never skip unknown text or commands to find a caption.
                while frame.text.startswith(r"\vspace", caption_start):
                    space_name, after = command(frame.text, caption_start)
                    if space_name != "vspace":
                        break
                    after += int(frame.text[after:after + 1] == "*")
                    _, after = group(frame.text, after)
                    caption_start = skip_space(frame.text, after)
                if frame.text.startswith(r"\captionof", caption_start):
                    caption_name, after = command(frame.text, caption_start)
                    if caption_name == "captionof":
                        kind, after = group(frame.text, after)
                        if kind != "figure":
                            raise ParseError("Unsupported standalone graphic caption type: " + kind)
                        after = options(frame.text, after)
                        _, frame.end = group(frame.text, after)
                if not frame.reference_section:
                    self.add("figure", frame.text[frame.pos:frame.end], frame.current())
            elif (frame.name in {"hbadness", "vbadness", "hfuzz", "vfuzz", "vskip", "hskip", "itemsep", "leftskip"}
                  and frame.name not in self.gatherer.macros):
                # Literal TeX diagnostic thresholds / layout glue only. Dynamic
                # registers and expressions are not evaluated.
                number = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
                dimension = number + r"\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)"
                value_pattern = r"[0-9]+" if frame.name.endswith("badness") else dimension
                match = re.match(r"\s*=?\s*(" + value_pattern + r")(?![A-Za-z0-9.])", frame.text[frame.end:])
                if not match:
                    raise ParseError("Unsupported nonliteral layout register: " + frame.name)
                frame.end += len(match[0])
                self.layout_metadata.append(dict(command=frame.name, value=match[1]))
            elif frame.name in {"break", "quad", "qquad"} and frame.name not in self.gatherer.macros:
                frame.buffer.append(" ")
            elif frame.name == "qedsymbol" and frame.name not in self.gatherer.macros and "amsthm" in self.gatherer.packages:
                frame.buffer.append(r"\qedsymbol")
            elif frame.name == "textasciicircum" and frame.name not in self.gatherer.macros:
                frame.buffer.append("^")
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name == "textdegree" and frame.name not in self.gatherer.macros:
                # Kernel textcomp symbol: emit the actual degree sign.
                frame.buffer.append("\u00b0")
            elif frame.name == "ce" and frame.name not in self.gatherer.macros and "mhchem" in self.gatherer.packages:
                # mhchem notation is retained verbatim; the offline parser does
                # not interpret chemical formulas.
                start = skip_space(frame.text, frame.end)
                value, frame.end = group(frame.text, start)
                frame.buffer.append(r"\ce{" + value + "}")
            elif (frame.name in {"equalcont", "cormark", "fnmark", "cortext", "fntext", "ead", "dedicatory", "pagerange", "preprint", "runningtitle", "runningauthor", "shorttitle", "shortauthors", "crefalias", "articletype"}
                  and frame.name not in self.gatherer.macros):
                if frame.name == "dedicatory":
                    raw, frame.end = group(frame.text, frame.end)
                    frame.flush()
                    if raw.strip():
                        container = self.add("component", "dedication", frame.current())
                        self.parse(raw, container, frame.depth + 1)
                else:
                    start = skip_space(frame.text, frame.end)
                    option = None
                    if frame.text[start:start + 1] == "[":
                        option, start = group(frame.text, start, "[", "]")
                    args = []
                    if frame.name not in {"cormark", "fnmark"}:
                        for _ in range(2 if frame.name == "crefalias" else 1):
                            value, start = group(frame.text, start); args.append(value)
                    elif option is None:
                        raise ParseError("Missing author marker index: " + frame.name)
                    frame.end = start
                    self.layout_metadata.append(dict(command=frame.name, option=option, arguments=args))
            elif frame.name == "appendices" and self.gatherer.document_class in {"IEEEtran", "IEEEAerospaceCLS", "IEEEtai", "ieeecolor"} and frame.name not in self.gatherer.macros:
                frame.flush()
                frame.headings.clear()
                self.layout_metadata.append(dict(command=frame.name))
            elif frame.name == "sep" and (self.gatherer.document_class in {"elsarticle", "ceurart", "cas-dc", "cas-sc"} or self.gatherer.document_class == "ifacconf" and self.keyword_depth) and frame.name not in self.gatherer.macros:
                frame.buffer.append("; ")
            elif frame.name == "@" and self.gatherer.document_class == "ceurart" and frame.name not in self.gatherer.macros:
                pass  # TeX sentence-spacing declaration, not an at-sign.
            elif frame.name == "num" and "siunitx" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                self._command_number(frame)
            elif frame.name in {"SI", "qty"} and "siunitx" in self.gatherer.packages and frame.name not in self.gatherer.macros and (frame.name != "qty" or "physics" not in self.gatherer.packages):
                self._command_quantity(frame)
            elif frame.name == "si" and "siunitx" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                self._command_unit(frame)
            elif self.algorithm2e_depth and frame.name in {"SetKwFunction", "SetKwProg"} and frame.name not in self.gatherer.macros:
                self._command_algorithm_declaration(frame)
            elif self.algorithm2e_depth and frame.name in self.algorithm_functions and frame.name not in self.gatherer.macros:
                if self._command_algorithm_function(frame):
                    continue
            elif self.algorithm2e_depth and frame.name in self.algorithm_programs and frame.name not in self.gatherer.macros:
                self._command_algorithm_program(frame)
            elif self.algorithm2e_depth and frame.name in {"KwIn", "KwOut", "KwResult", "KwRet", "KwData"} and frame.name not in self.gatherer.macros and frame.name not in self.algorithm_keywords:
                self._command_algorithm_io(frame)
            elif self.algorithm2e_depth and frame.name in {"KwTo", "Return"} and frame.name not in self.gatherer.macros:
                frame.buffer.append("to " if frame.name == "KwTo" else "return ")
                frame.end = skip_space(frame.text, frame.end)
            elif self.algorithm2e_depth and frame.name in {"tcp", "tcc"} and frame.name not in self.gatherer.macros:
                self._command_algorithm_comment(frame)
            elif self.algorithm2e_depth and frame.name == "eIf" and frame.name not in self.gatherer.macros:
                self._command_algorithm_either(frame)
            elif self.algorithm2e_depth and frame.name == "Repeat" and frame.name not in self.gatherer.macros:
                self._command_algorithm_repeat(frame)
            elif self.algorithm2e_depth and frame.name in {"For", "ForEach", "While", "If", "lIf", "ElseIf", "Else"} and frame.name not in self.gatherer.macros:
                self._command_algorithm_block(frame)
            elif self.literal_font_override(frame.name):
                # A proven, literal font-size override is layout only. Other
                # local definitions must reach the ordinary macro handler.
                self.layout_metadata.append(dict(command=frame.name, literal_font_override=True))
            elif (self.pseudocode_depth and frame.name in {"TO", "AND", "OR", "XOR", "NOT", "TRUE", "FALSE"}
                  and "algorithmic" in self.gatherer.packages
                  and not self.gatherer.packages & {"algpseudocode", "algcompatible", "algorithm2e"}
                  and frame.name not in self.gatherer.macros):
                if self._command_algorithm_keyword(frame):
                    continue
            elif (frame.name in DROP and frame.name not in self.gatherer.macros
                  and not (self.pseudocode_depth and frame.name == "AND")):
                if frame.name == "maketitle":
                    frame.front_matter = False
                if frame.name == "printbibliography" and frame.text[skip_space(frame.text, frame.end):].startswith("["):
                    raw, frame.end = group(frame.text, skip_space(frame.text, frame.end), "[", "]")
                    if not re.fullmatch(r"\s*heading\s*=\s*(?:bibintoc|bibliography|subbibintoc|subbibliography|none)\s*", raw):
                        raise ParseError("Filtered/options-based biblatex rendering is unsupported")
                    self.layout_metadata.append(dict(command=frame.name, options=raw))
                if frame.name in {"footnotemark", "authornotemark"}:
                    frame.end = options(frame.text, frame.end)
                frame.buffer.append(" ")
            elif (frame.name == "nobreakdash" and frame.name not in self.gatherer.macros
                  and "amsmath" in self.gatherer.packages):
                self._command_nobreak_dash(frame)
            elif frame.name in {"balance", "FloatBarrier"} and frame.name not in self.gatherer.macros:
                required = "balance" if frame.name == "balance" else "placeins"
                if required not in self.gatherer.packages:
                    raise ParseError("Undeclared layout package for " + frame.name)
                self.layout_metadata.append(dict(command=frame.name))
            elif frame.name == "allowdisplaybreaks" and frame.name not in self.gatherer.macros and (
                    self.gatherer.packages & {"amsmath", "mathtools"}
                    or self.gatherer.document_class in {"amsart", "amsproc", "amsbook"}):
                start = skip_space(frame.text, frame.end)
                level = None
                if frame.text[start:start + 1] == "[":
                    level, frame.end = group(frame.text, start, "[", "]")
                    if level not in {"0", "1", "2", "3", "4"}:
                        raise ParseError("Invalid allowdisplaybreaks level")
                self.layout_metadata.append(dict(command=frame.name, level=level))
            elif frame.name in {"phantom", "hphantom", "vphantom"} and frame.name not in self.gatherer.macros:
                self._command_phantom(frame)
            elif frame.name == "hypersetup" and frame.name not in self.gatherer.macros and "hyperref" in self.gatherer.packages:
                self._command_hyperref_setup(frame)
            elif (frame.name == "ion" and frame.name not in self.gatherer.macros
                  and (self.gatherer.document_class == "aa" or (self.gatherer.document_class or "").startswith("aastex"))):
                atom, start = group(frame.text, frame.end)
                stage, frame.end = group(frame.text, start)
                if (not re.fullmatch(r"[A-Z][a-z]?", atom.strip())
                        or not re.fullmatch(r"[1-9][0-9]?|[ivxIVX]+", stage.strip())):
                    raise ParseError("Unsupported nonliteral ion notation")
                frame.buffer.append(self.formatting_projection(frame.text[frame.pos:frame.end]))  # Preserve stage, never infer an ionization value.
            elif frame.name == "parbox" and frame.name not in self.gatherer.macros:
                self._command_paragraph_box(frame)
            elif frame.name == "textcircled" and frame.name not in self.gatherer.macros:
                self._command_circled_text(frame)
            elif (frame.name == "text" and frame.name not in self.gatherer.macros
                  and (self.gatherer.packages & {"amsmath", "amstext", "mathtools"}
                       or self.gatherer.document_class in {"amsart", "amsproc", "amsbook", "acmart",
                           "wlscirep", "optica-article", "informs3", "informs4"})):
                if self._command_text_wrapper(frame):
                    continue
            elif frame.name == "raisebox" and frame.name not in self.gatherer.macros:
                if self._command_raise_box(frame):
                    continue
            elif frame.name == "framebox" and frame.name not in self.gatherer.macros:
                if self._command_frame_box(frame):
                    continue
            elif frame.name in {"textquoteleft", "textquoteright", "textquotedblleft", "textquotedblright"} and frame.name not in self.gatherer.macros:
                frame.buffer.append({"textquoteleft":"‘", "textquoteright":"’", "textquotedblleft":"“", "textquotedblright":"”"}[frame.name])
                frame.end = skip_space(frame.text, frame.end)
            elif self.pseudocode_depth and frame.name in {"Comment", "COMMENT"} and frame.name not in self.gatherer.macros:
                self._command_algorithm_line_comment(frame)
            elif frame.name == "par":
                frame.flush()
            elif (frame.name == "captionof" and frame.name not in self.gatherer.macros
                   and (self.gatherer.packages & {"caption", "capt-of", "cvpr", "iccv"}
                        or self.gatherer.document_class == "acmart")):
                self._command_caption_of(frame)
            elif frame.name == "caption":
                self._command_caption(frame)
            elif frame.name == "verb":
                self._command_inline_verbatim(frame)
            elif frame.name in {"L", "l", "AA"} and frame.name not in self.gatherer.macros:
                frame.buffer.append({"L": "Ł", "l": "ł", "AA": "Å"}[frame.name])
                # TeX ignores spaces delimiting a control word: \L ojasiewicz.
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name in {"S", "P", "LaTeX", "TeX", "ldots", "dots", "textendash", "textemdash", "textpercent"}:
                frame.buffer.append({"S": "§", "P": "¶", "LaTeX": "LaTeX", "TeX": "TeX",
                               "ldots": "…", "dots": "…", "textendash": "–",
                               "textemdash": "—", "textpercent": "%"}[frame.name])
            elif (frame.front_matter and frame.name in {"author", "affil"}
                  and not "".join(frame.buffer).strip()):
                self._command_front_authors(frame)
            elif frame.name == "tikzstyle" and frame.name not in self.gatherer.macros:
                self._command_tikz_style(frame)
            elif frame.name in DROP_ARGUMENT and frame.name not in self.gatherer.macros:
                if frame.name in {"hspace", "vspace"} or (frame.name == "title" and self.gatherer.document_class == "svmult"):
                    frame.end = skip_space(frame.text, frame.end)
                    frame.end += int(frame.text[frame.end:frame.end + 1] == "*")
                frame.end = options(frame.text, frame.end)
                for _ in range({"addcontentsline": 3, "setcounter": 2, "addtocounter": 2, "fontsize": 2, "defcitealias": 2}.get(frame.name, 1)):
                    _, frame.end = group(frame.text, frame.end)
                frame.buffer.append(" ")
            elif (frame.name in {"lhead", "chead", "rhead", "lfoot", "cfoot", "rfoot"}
                  and "fancyhdr" in self.gatherer.packages
                  and frame.name not in self.gatherer.macros):
                self._command_page_header(frame)
            elif (frame.name in {"fancyhead", "fancyfoot", "fancyhf", "markboth", "markright"}
                  and frame.name not in self.gatherer.macros):
                self._command_page_marks(frame)
            elif (frame.name == "IEEEPARstart" and frame.name not in self.gatherer.macros
                  and self.gatherer.document_class in {"IEEEtran", "ieeetran", "IEEEtai", "ieeecolor"}):
                if self._command_ieee_initial(frame):
                    continue
            elif (frame.name == "IEEEraisesectionheading" and frame.name not in self.gatherer.macros
                  and self.gatherer.document_class == "IEEEtran"):
                if self._command_ieee_heading(frame):
                    continue
            elif (frame.name == "ccsdesc" and frame.name not in self.gatherer.macros
                  and self.gatherer.document_class == "acmart"):
                self._command_acm_classification(frame)
            elif (frame.name in {"setstretch", "onehalfspacing", "singlespacing", "doublespacing"}
                  and frame.name not in self.gatherer.macros and "setspace" in self.gatherer.packages):
                self._command_line_spacing(frame)
            elif (frame.name == "theoremstyle" and frame.name not in self.gatherer.macros
                  and ("amsthm" in self.gatherer.packages or self.gatherer.document_class in {"amsart","amsproc","amsbook"})):
                self._command_theorem_style(frame)
            elif (frame.name == "settopmatter" and self.gatherer.document_class == "acmart"
                  and frame.name not in self.gatherer.macros):
                self._command_acm_topmatter(frame)
            elif (frame.name in {"IEEEpubid","IEEEpubidadjcol","IEEEdisplaynontitleabstractindextext"}
                  and self.gatherer.document_class == "IEEEtran" and frame.name not in self.gatherer.macros):
                self._command_ieee_publication_notice(frame)
            elif (frame.name == "say" and "dirtytalk" in self.gatherer.packages
                  and frame.name not in self.gatherer.macros):
                if self._command_spoken_quote(frame):
                    continue
            elif (frame.name in {"DontPrintSemicolon","PrintSemicolon","SetNoFillComment","SetAlgoNoLine"}
                  and self.algorithm2e_depth and "algorithm2e" in self.gatherer.packages
                  and frame.name not in self.gatherer.macros):
                self.layout_metadata.append(dict(command=frame.name))
            elif (frame.name == "SetAlgoLined" and frame.name not in self.gatherer.macros
                  and "algorithm2e" in self.gatherer.packages):
                self.layout_metadata.append(dict(command=frame.name))
            elif frame.name in {"nobreak", "allowbreak", "boldmath", "unboldmath"} and frame.name not in self.gatherer.macros:
                # Break/spacing penalties and math font declarations have no
                # visible characters; surrounding content is retained.
                pass
            elif (frame.name in {"degr", "arcdeg", "arcmin", "arcsec"}
                  and frame.name not in self.gatherer.macros
                  and ((self.gatherer.document_class or "").startswith("aastex")
                       or frame.name == "arcsec" and self.gatherer.document_class == "aa")):
                frame.buffer.append({"degr": "°", "arcdeg": "°", "arcmin": "′", "arcsec": "″"}[frame.name])
                frame.end = skip_space(frame.text, frame.end)
            elif (frame.name == "pacs" and frame.name not in self.gatherer.macros
                  and (self.gatherer.document_class or "").startswith("revtex")):
                self._command_revtex_classification(frame)
            elif (frame.name == "IEEEtitleabstractindextext" and frame.name not in self.gatherer.macros
                  and self.gatherer.document_class == "IEEEtran"):
                self._command_ieee_abstract(frame)
            elif (frame.name in {"funding", "data"} and frame.name not in self.gatherer.macros
                  and self.gatherer.document_class == "iopjournal"):
                self._command_iop_backmatter(frame)
            elif (frame.name in {"correspondingauthor", "revised", "accepted", "published"}
                  and frame.name not in self.gatherer.macros
                  and (self.gatherer.document_class or "").startswith("aastex")):
                value, frame.end = group(frame.text, frame.end)
                self.layout_metadata.append(dict(command=frame.name, arguments=[value]))
            elif (frame.name in {"acknowledgments", "acks"} or frame.name == "acknowledgements" and (self.gatherer.document_class or "").startswith("revtex")) and frame.name not in self.gatherer.macros:
                self._command_acknowledgments(frame)
            elif (frame.name in {"crefrange", "Crefrange"} and frame.name not in self.gatherer.macros
                  and "cleveref" in self.gatherer.packages):
                self._command_reference_range(frame)
            elif (frame.name in {"facility", "facilities", "software"} and frame.name not in self.gatherer.macros
                  and (self.gatherer.document_class or "").startswith("aastex")):
                self._command_aas_facilities(frame)
            elif (frame.name in {"counterwithin", "counterwithout"} and frame.name not in self.gatherer.macros
                  and "chngcntr" in self.gatherer.packages):
                self._command_counter_relation(frame)
            elif (frame.name == "numberwithin" and frame.name not in self.gatherer.macros
                  and ("amsmath" in self.gatherer.packages
                       or self.gatherer.document_class in {"amsart", "amsproc", "amsbook", "informs3", "informs4", "optica-article", "wlscirep"})):
                self._command_number_within(frame)
            elif (frame.name == "bstctlcite" and self.gatherer.document_class in {"IEEEtran","IEEEtai","ieeecolor"}
                  and frame.name not in self.gatherer.macros):
                self._command_bibliography_control(frame)
            elif frame.name == "setlength" and frame.name not in self.gatherer.macros:
                if self._command_set_length(frame):
                    continue
            elif frame.name in {"newline", "indent"} and frame.name not in self.gatherer.macros:
                frame.buffer.append(" ")
            elif (frame.name == "subref" and frame.name not in self.gatherer.macros
                  and self.gatherer.packages & {"subcaption", "subfig", "subfigure"}):
                start = frame.end + int(frame.text[frame.end:frame.end + 1] == "*")
                _, frame.end = group(frame.text, start)
                frame.buffer.append(self.formatting_projection(frame.text[frame.pos:frame.end]))
            elif frame.name == "cleardoublepage" and frame.name not in self.gatherer.macros:
                frame.buffer.append(" ")
                self.layout_metadata.append(dict(command=frame.name))
            elif frame.name == "romannumeral" and frame.name not in self.gatherer.macros:
                integer = re.match(r"\s*([+-]?[0-9]+)", frame.text[frame.end:])
                if (not integer or len(integer[1].lstrip("+-")) > 5
                        or not -3999 <= int(integer[1]) <= 3999):
                    raise ParseError("Unsupported Roman expression: bounded literal integer required")
                stop = frame.end + integer.end()
                if frame.text[stop:stop + 1] == "\\":
                    terminator, after = command(frame.text, stop)
                    if terminator != "relax" or terminator in self.gatherer.macros:
                        raise ParseError("Unsupported expandable Roman-number terminator")
                    stop = after
                elif frame.text[stop:stop + 1].isspace():
                    stop += 1  # one integer-terminating space is consumed by TeX
                frame.buffer.append(roman_numeral(int(integer[1])).lower())
                frame.end = stop
            elif frame.name == "scalebox" and frame.name not in self.gatherer.macros and self.gatherer.packages & {"graphicx", "graphics"}:
                if self._command_scale_box(frame):
                    continue
            elif frame.name == "newcolumntype" and frame.name not in self.gatherer.macros:
                self._command_column_type(frame)
            elif frame.name == "linebreak" and frame.name not in self.gatherer.macros:
                start = skip_space(frame.text, frame.end)
                strength = None
                if frame.text[start:start + 1] == "[":
                    strength, frame.end = group(frame.text, start, "[", "]")
                    if strength.strip() not in {"0", "1", "2", "3", "4"}:
                        raise ParseError("Unsupported linebreak strength: " + strength)
                frame.buffer.append(" ")
                self.layout_metadata.append(dict(command=frame.name, strength=strength))
            elif frame.name == "textbullet" and frame.name not in self.gatherer.macros:
                frame.buffer.append("\u2022")
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name == "newlength" and frame.name not in self.gatherer.macros:
                self._command_new_length(frame)
            elif frame.name == "addtolength" and frame.name not in self.gatherer.macros:
                self._command_add_length(frame)
            elif frame.name in {"centerline", "leftline"} and frame.name not in self.gatherer.macros:
                if self._command_alignment_line(frame):
                    continue
            elif frame.name == "makebox":
                if self._command_make_box(frame):
                    continue
            elif frame.name == "rule":
                start = options(frame.text, frame.end)
                _, start = group(frame.text, start)
                _, frame.end = group(frame.text, start)
                frame.buffer.append(" ")
            elif self.pseudocode_depth and frame.name in {"Return", "RETURN"} and frame.name not in self.gatherer.macros:
                frame.buffer.append("return ")
            elif self.pseudocode_depth and frame.name == "Call" and frame.name not in self.gatherer.macros:
                if self._command_algorithm_call(frame):
                    continue
            elif frame.name == "chreplaced" and "changes" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                self._command_changed_text(frame)
            elif frame.name == "texorpdfstring" and "hyperref" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                if self._command_pdf_string(frame):
                    continue
            elif frame.name == "phantomsection" and "hyperref" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                self.layout_metadata.append(dict(command=frame.name))
            elif (frame.name == "text" and frame.name not in self.gatherer.macros and (
                    self.gatherer.packages & {"amsmath", "amstext", "mathtools"}
                    or self.gatherer.document_class in {"siamart171218", "siamart220329"}
                    or self.gatherer.document_class in {"revtex4", "revtex4-1", "revtex4-2"}
                    and "amsmath" in self.gatherer.class_options)):
                if self._command_math_text(frame):
                    continue
            elif frame.name == "smash" and frame.name not in self.gatherer.macros:
                if self._command_smash(frame):
                    continue
            elif frame.name == "startcontents" and frame.name not in self.gatherer.macros:
                start = skip_space(frame.text, frame.end)
                if frame.text[start:start + 1] == "[":
                    _, start = group(frame.text, start, "[", "]")
                frame.end = start
                frame.buffer.append(" ")
            elif self.algorithm2e_depth and frame.name in {"SetKwInOut", "SetKwInput"} and frame.name not in self.gatherer.macros:
                self._command_algorithm_input(frame)
            elif self.algorithm2e_depth and frame.name in self.algorithm_keywords:
                self._command_algorithm_custom_input(frame)
            elif self.algorithm2e_depth and frame.name in {"BlankLine", "Indp", "Indm"} and frame.name not in self.gatherer.macros:
                self.layout_metadata.append(dict(command=frame.name))
                frame.buffer.append(" ")
            elif frame.name in {"doparttoc", "faketableofcontents", "parttoc"} and "minitoc" in self.gatherer.packages and frame.name not in self.gatherer.macros:
                self.layout_metadata.append(dict(command=frame.name))
            elif frame.name in {"looseness"} and frame.name not in self.gatherer.macros:
                number = re.match(r"\s*=?\s*([+-]?[0-9]+)(?![A-Za-z0-9.])", frame.text[frame.end:])
                if not number:
                    raise ParseError("Unsupported nonliteral paragraph looseness")
                frame.end += len(number[0])
                self.layout_metadata.append(dict(command=frame.name, value=number[1]))
            elif frame.name in {"printAffiliationsAndNotice", "printAffiliationsAndNoticefootnote"} and any(p.startswith("icml") for p in self.gatherer.packages) and frame.name not in self.gatherer.macros:
                self._command_icml_notice(frame)
            elif frame.name == "addtocontents" and frame.name not in self.gatherer.macros:
                target, start = group(frame.text, frame.end)
                content, frame.end = group(frame.text, start)
                if target != "toc":
                    raise ParseError("Unsupported auxiliary contents target: " + target)
                self.layout_metadata.append(dict(command=frame.name, target=target, content=content))
            elif frame.name == "today" and frame.name not in self.gatherer.macros:
                # The source does not establish its compilation date. Preserve
                # the unresolved token instead of inventing today's timestamp.
                frame.buffer.append(r"\today{}")
                self.warnings.append("Source compilation date remains unresolved: \\today")
            elif frame.name in {"big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr", "biggl", "biggr", "Biggl", "Biggr"} and frame.name not in self.gatherer.macros:
                self._command_sized_delimiter(frame)
            elif frame.name in {"textless", "textgreater"} and frame.name not in self.gatherer.macros:
                frame.buffer.append("<" if frame.name == "textless" else ">")
                frame.end = skip_space(frame.text, frame.end)
            elif frame.name == "textmd" and frame.name not in self.gatherer.macros:
                if self._command_medium_text(frame):
                    continue
            elif frame.name in FORMATTING or frame.name in {"fbox", "hbox"}:
                if self._command_formatting_wrapper(frame):
                    continue
            elif frame.name in {"textcolor", "colorbox"} and frame.name not in self.gatherer.macros:
                if self._command_text_color(frame):
                    continue
            elif frame.name == "thefootnote" and self.local_footnote_renewal:
                # Scoping/counter evaluation is not implemented; never expand
                # a stale preamble definition after a local marker change.
                raise ParseError("Explicit footnote marker after local renewal requires scoped TeX semantics")
            elif (frame.name in VISION_EXAMPLES and self.gatherer.packages & VISION_PACKAGES
                  and not (frame.name == "ie" and "cvpr" in self.gatherer.packages)
                  and frame.name not in self.gatherer.macros):
                value = VISION_EXAMPLES[frame.name]
                if frame.text[frame.end:frame.end + 1] == ".":
                    frame.end += 1  # the package's onedot avoids a duplicated period
                frame.buffer.append(value)
                family = "CVPR/ICCV" if self.gatherer.packages & {"cvpr", "iccv"} else "Vision template"
                self.warnings.append(family + " convention: \\" + frame.name + " -> " + value
                                     + "; original style file not interpreted")
            elif (frame.name in CVPR_ABBREVIATIONS and "cvpr" in self.gatherer.packages
                  and frame.name not in self.gatherer.macros):
                value = CVPR_ABBREVIATIONS[frame.name]
                if frame.text[frame.end:frame.end + 1] == ".":
                    frame.end += 1  # cvpr's onedot avoids a duplicated period.
                frame.buffer.append(value)
                self.warnings.append("CVPR convention: \\" + frame.name + " -> " + value + "; original style file not interpreted")
            elif frame.name in self.restatements and frame.name not in self.gatherer.macros:
                self._command_restatement(frame)
            elif frame.name in self.gatherer.macros:
                if self._command_local_macro(frame):
                    continue
            elif frame.name in {"'", '"', chr(96), "^", "~", "=", ".", "c", "v", "u", "H", "r", "d", "k"}:
                if self._command_accent(frame):
                    continue
            elif frame.name == "ensuremath":
                value, frame.end = group(frame.text, frame.end)
                frame.buffer.append("$" + value + "$")
            elif frame.name == "citestyle" and self.gatherer.document_class == "acmart":
                # ACM selects citation presentation, not a bibliography entry.
                # Local redefinitions have already passed through the macro arm.
                style, frame.end = group(frame.text, frame.end)
                if style.strip() not in {"acmnumeric", "acmauthoryear"}:
                    raise ParseError("Unsupported ACM citation style: " + style)
                self.layout_metadata.append(dict(command=frame.name, arguments=[style]))
            elif (bool(_COUNTER_PRINT_RE.fullmatch(frame.name)) and frame.name not in self.gatherer.macros
                  and (frame.name[3:] in self.gatherer.counters or frame.name in KERNEL_COUNTER_MARKERS
                       and (frame.name != "thechapter" or self.gatherer.document_class in {"book", "report", "memoir", "scrbook", "scrreprt"}))):
                # A counter print renders a value decided by \the<counter>'s own
                # definition, which 22% of sources override and this parser does not
                # interpret. Keep the token instead of inventing a number; the same
                # policy already keeps \ref and \cite literal. See ADR-001.
                frame.buffer.append("\\" + frame.name)
                self.layout_metadata.append(dict(command=frame.name, counter_marker=True))
            elif frame.name in KEEP_COMMANDS or _CITATION_RE.fullmatch(frame.name) or frame.name == "nocite":
                self._command_reference_tokens(frame)
            elif frame.name in {"%", "&", "_", "#", "$", "{", "}"}:
                frame.buffer.append("\\" + frame.name)
            elif frame.name in {" ", "\t", "\r", ",", ";", ":", "!", "\\", "\n", "/"}:
                if frame.name == "\\":
                    frame.end += int(frame.text[frame.end:frame.end + 1] == "*")
                    frame.end = options(frame.text, frame.end)
                frame.buffer.append(" ")
            else:
                self._command_unverified(frame)
            frame.pos = frame.end
        frame.flush()
        if frame.formatting_scopes:
            raise ParseError("Unclosed formatting scope")
        return frame.current()

    def _command_unverified(self, frame):
        """ADR-003: keep an uninterpreted prose command verbatim instead of refusing the version.

        Programming, counter and compilation-path commands still refuse (their text is
        not what the PDF shows). Known layout-only commands are dropped with their
        arguments, as parsing.md's cleanup asks. Any other command keeps its exact
        source span, ``\\name`` with its immediate ``[..]``/``{..}`` arguments, like
        ``\\ref``/``\\cite`` and ADR-001 counter tokens; nothing is guessed or deleted.
        """
        name = frame.name
        refused = ParseError(f"Unsupported prose command: \\{name}")
        if (not self.tolerant or name in UNVERIFIED_REFUSED_COMMANDS or name.startswith(("if", "else", "fi"))
                or "@" in name or not re.fullmatch(r"[A-Za-z]+\*?", name)):
            raise refused
        text, end = frame.text, frame.end
        if name in UNVERIFIED_LAYOUT_DROP:
            for kind in UNVERIFIED_LAYOUT_DROP[name]:
                if kind == "s":
                    end += int(text[end:end + 1] == "*")
                elif kind == "o":
                    end = options(text, end)
                elif kind == "m":
                    _, end = group(text, skip_space(text, end))
                else:  # "=": literal register assignment
                    match = re.compile(r"\s*=?\s*-?\d+(?:\.\d+)?\s*(?:pt|em|ex|cm|mm|in|bp|sp)?").match(text, end)
                    if not match:
                        raise refused
                    end = match.end()
            frame.end = end
            self.unverified["dropped:" + name] += 1
            self.warnings.append("ADR-003 layout command dropped: \\" + name)
            return
        if name == "PARstart":
            # IEEE drop cap: \PARstart{C}{ombinatorial} prints "Combinatorial".
            first, cursor = group(text, skip_space(text, end))
            rest, cursor = group(text, skip_space(text, cursor))
            frame.buffer.append(first + rest)
            frame.end = cursor
            self.unverified["projected:PARstart"] += 1
            return
        end += int(text[end:end + 1] == "*")
        for _ in range(4):
            after = skip_space(text, end)
            if text[after:after + 1] == "[":
                end = options(text, after)
            elif text[after:after + 1] == "{":
                _, end = group(text, after)
            else:
                break
        span = text[frame.pos:end]
        if (len(span) > UNVERIFIED_SPAN_LIMIT or re.search(r"\n\s*\n", span)
                or re.search(r"\\(begin|end|par\b|(sub)*section|chapter|paragraph|item\b|bibitem)", span[1:])):
            raise refused
        frame.buffer.append(self.acronym_usage.raw(span))
        frame.end = end
        self.unverified["kept:" + name] += 1
        self.warnings.append("ADR-003 uninterpreted command kept verbatim: \\" + name)


def validate_multibib_citations(gatherer, nodes):
    """Giữ evidence đúng list sau khi macro đã sinh citation source keys."""
    if not gatherer.multibib_suffixes:
        return
    for node in nodes:
        text = mask_root_inline_verbatim(mask_literals(node["content"] or ""))
        pos = 0
        while pos < len(text):
            if text[pos] != "\\":
                pos += 1
                continue
            name, end = command(text, pos)
            if not (_CITATION_RE.fullmatch(name) or name == "nocite"):
                pos = end
                continue
            start = end + int(text[end:end + 1] == "*")
            start = options(text, options(text, start))
            _, after = group(text, start)
            keys = set(citation_keys(text[pos:after], allow_empty=getattr(gatherer, "tolerant", False)))
            if "*" in keys:
                raise ParseError("Multibib wildcard requires source-scoped bibliography selection")
            scope = None
            for suffix in sorted(gatherer.multibib_suffixes, key=len, reverse=True):
                if name == "cite" + suffix:
                    scope = suffix
                    break
                if name.endswith(suffix) and name[:-len(suffix)] in {
                        "citet", "citep", "citealt", "citealp", "citeauthor", "citeyear", "citeyearpar", "Cite", "Citet"}:
                    raise ParseError("Unsupported multibib citation form: " + name)
            missing = keys - gatherer.multibib_scoped_keys.get(scope, set())
            if missing:
                raise ParseError("Cited bibliography entries unavailable in multibib list "
                                 + (scope or "default") + ": " + ", ".join(sorted(missing)))
            unknown = gatherer.multibib_scoped_unknown.get(scope, {})
            unresolved = set().union(*(unknown.get(key, set()) for key in keys))
            if unresolved:
                raise ParseError("Unresolved BibTeX strings in multibib list "
                                 + (scope or "default") + ": " + ", ".join(sorted(unresolved)))
            pos = after


def error_origin(message, gatherer):
    """Name where a failure comes from, so corpus gaps are not reported as parser gaps.

    Only the prose/environment families are split, because those are the ones that
    conflate an unimplemented construct with a dependency the M1 corpus never
    downloaded. Every other family is a syntax decision and stays as it was.
    """
    head, _, tail = (message or "").partition(":")
    head, tail = head.strip(), tail.strip()
    if head not in {"Unsupported prose command", "Unsupported environment"}:
        # Deliberately neutral: families such as "Missing compilation resource" are
        # not unsupported syntax, and labelling them as such is the mistake this
        # field exists to prevent. The family name stays in `error`.
        return "other"
    if gatherer is None:
        return "unknown"
    name = tail.lstrip("\\").strip()
    if name in gatherer.macros or name in gatherer.local_environments:
        # The source defines it, so refusing it is a parser limitation, not a gap.
        return "source_defined"
    if gatherer.packages:
        # The declared package set does not establish this command's provider.
        return "unknown"
    return "undeclared"


def _render_version(aid, version, gatherer, body, aliases, tolerant=False):
    tree = Tree(aid, version, gatherer, aliases)
    tree.tolerant = tolerant
    tree.parse(body)
    return tree.nodes, tree.edges, tree.warnings, tree.layout_metadata, dict(sorted(tree.unverified.items()))


def parse_versions(aid, sources, *, version_executor=None, bbl_fallback=False, artifact_root=None,
                   tolerant=False, no_tex_bbl_sources=()):
    """Keep cross-version bibliography union; optionally bound each version's work.

    ``tolerant`` enables ADR-003: uninterpreted prose commands/environments are kept
    verbatim (or dropped when layout-only) and counted in ``unverified_constructs``
    instead of refusing the version. The default keeps the strict contract.

    ``no_tex_bbl_sources`` lists ``(version, path)`` of M1 ``no_tex_source``
    versions whose directory holds only a checksum-verified ``.bbl``. They stay
    ``empty_no_tex`` (no elements/hierarchy); a readable BBL adds bibliography
    rows after TeX versions, so it never changes keys chosen by parsed sources.
    """
    prepared, records, good, recovered = {}, [], {}, {}
    def execute(version, function, arguments):
        return (function(*arguments) if version_executor is None else
                version_executor(version, function, arguments))
    # Caller selection order must not alter union rows, IDs or checkpoint bytes.
    for version, path in sorted(sources, key=lambda item: item[0]):
        args = (aid, version, path, bbl_fallback, artifact_root, tolerant)
        try:
            gatherer, body, entries, record, valid = execute(
                version, _prepare_version, args)
        except TimeoutError:
            record = dict(version=version, status="parse_error", root=None,
                          included_files=[], bibliography_status=None,
                          error="Parse timeout; retryable on resume", error_origin="timeout", retryable=True)
            valid = False
        records.append(record)
        if valid or record["status"] in {"bibliography_only", "bbl_fallback"}:
            prepared[version] = (gatherer, body, entries, record)
            (good if valid else recovered)[version] = entries
    for version, path in sorted(no_tex_bbl_sources, key=lambda item: item[0]):
        record = dict(version=version, status="empty_no_tex", root=None, included_files=[],
                      bibliography_status=None, error=None)
        try:
            entries, note = no_tex_bbl_entries(aid, version, path)
        except (ParseError, OSError, UnicodeError) as exc:
            bbls = sorted(p for p in Path(path).rglob("*.bbl") if p.is_file())
            record["bbl_conversion_note"] = dict(
                arxiv_id=aid, version=version,
                bbl_path="; ".join(p.relative_to(path).as_posix() for p in bbls),
                bbl_sha256="; ".join(hashlib.sha256(p.read_bytes()).hexdigest() for p in bbls),
                source_layout="corpus_no_tex", status="not_converted", entries=0, reason=str(exc))
        else:
            record.update(bibliography_status="bbl", bibliography_files=[note["bbl_path"]],
                          bibliography_evidence=entries, bbl_conversion_note=note,
                          bibliography_sources=[dict(kind=".bbl", paths=[note["bbl_path"]])],
                          bbl_provenance=dict(bbl_path=note["bbl_path"], bbl_sha256=note["bbl_sha256"],
                                              entries=len(entries), source_layout=note["source_layout"]))
            prepared[version] = (None, None, entries, record)
            recovered[version] = entries
        records.append(record)
    # Success đi trước để bibliography được cứu không đổi key/alias đã có.
    while True:
        recovered = {r["version"]: recovered[r["version"]] for r in records if r["version"] in recovered}
        merges = []
        rows, aliases, conflicts = unify(aid, {**good, **recovered}, primary_versions=good, merges=merges)
        rendered, failed = {}, []
        for version in good:
            gatherer, body, entries, record = prepared[version]
            bbl_key_aliases = getattr(gatherer, "bbl_key_aliases", {})
            render_aliases = dict(aliases[version])
            for alias, target in bbl_key_aliases.items():
                if target in aliases[version] and alias not in render_aliases:
                    render_aliases[alias] = aliases[version][target]
            try:
                rendered[version] = execute(version, _render_version,
                    (aid, version, gatherer, body, render_aliases, tolerant))
            except TimeoutError:
                record.update(error="Parse timeout; retryable on resume", error_origin="timeout", retryable=True)
                failed.append(version)
            except ParseError as exc:
                record.update(error=str(exc), error_origin=error_origin(str(exc), gatherer))
                failed.append(version)
            else:
                if not rendered[version][1]:
                    # Only the document root: everything was bibliography or nothing.
                    # A tree without content is not a parsed body (2502.09277 v2).
                    message = "No body content outside the bibliography"
                    del rendered[version]
                    record.update(error=message, error_origin=error_origin(message, gatherer))
                    failed.append(version)
        if not failed:
            break
        for version in failed:
            if good[version]:
                recovered[version] = good[version]
                rec = prepared[version][3]
                rec["status"] = "bibliography_only"
                if isinstance(rec.get("bbl_conversion_note"), dict):
                    rec["bbl_conversion_note"]["status"] = "bbl_fallback"
                    rec["bbl_conversion_note"]["reason"] = rec["error"]
                    rec["bbl_provenance"] = dict(
                        bbl_path=rec["bbl_conversion_note"]["bbl_path"],
                        bbl_sha256=rec["bbl_conversion_note"]["bbl_sha256"],
                        entries=len(good[version]),
                        source_layout=rec["bbl_conversion_note"]["source_layout"],
                        tex_error=rec["error"],
                    )
            del good[version]
    elements, hierarchy = {}, []
    for version in good:
        gatherer, body, entries, record = prepared[version]
        nodes, edges, warnings, layout_metadata, unverified = rendered[version]
        for node in nodes:
            previous = elements.setdefault(node["element_id"], node)
            if previous != node:
                raise ParseError("Element ID collision")
        hierarchy.extend(edges)
        record.update(status="success", error=None, error_origin=None, element_count=len(nodes),
                      edge_count=len(edges), bibliography_count=len(entries), citation_aliases=aliases[version])
        if gatherer.bbl_key_aliases:
            record["source_citation_aliases"] = {
                key: aliases[version][target] for key, target in gatherer.bbl_key_aliases.items()
                if target in aliases[version]}
        for item in record.get("bibliography_source_aliases", []):
            item["canonical_key"] = aliases[version][item["projected_key"]]
        notes = set(warnings) | gatherer.math_aliases_used
        if notes:
            record["normalization_notes"] = sorted(notes)
        if layout_metadata:
            record["layout_metadata"] = layout_metadata
        if getattr(gatherer, "bibtex_duplicate_conflicts", None):
            # ADR-003 sidecar: first value kept (BibTeX semantics), ignored ones listed.
            record["bibtex_duplicate_field_conflicts"] = gatherer.bibtex_duplicate_conflicts
        if getattr(gatherer, "bibtex_skipped_entries", None):
            # ADR-005 sidecar: entries BibTeX itself would skip.
            record["bibtex_skipped_entries"] = gatherer.bibtex_skipped_entries
        if unverified:
            # ADR-003: success with constructs kept verbatim (or layout dropped);
            # reported separately from clean success in coverage statistics.
            record["unverified_constructs"] = unverified
    for version, entries in recovered.items():
        record = prepared[version][3]
        for item in record.get("bibliography_source_aliases", []):
            item["canonical_key"] = aliases[version][item["projected_key"]]
        record.update(element_count=0, edge_count=0, bibliography_count=len(entries),
                      citation_aliases=aliases[version])
        if record["status"] != "empty_no_tex":
            record["body_parse_error"] = dict(status="parse_error", error=record["error"],
                                              error_origin=record["error_origin"])
    payload = dict(elements=list(elements.values()), hierarchy=hierarchy, bibtex=rows,
                   versions=records, bibliography_conflicts=conflicts)
    if merges:  # ADR-004 sidecar; absent when no relaxed merge happened.
        payload["bibliography_merges"] = merges
    return payload


def _prepare_version(aid, version, path, bbl_fallback=False, artifact_root=None, tolerant=False):
    """Nối bộ chuẩn bị phiên bản với parser cây mà không import ngược."""
    def make_tree(*args, **kwargs):
        tree = Tree(*args, **kwargs)
        tree.tolerant = tolerant  # ADR-003 validation must match the final render
        return tree
    def reader(gatherer, body):
        if tolerant:
            gatherer.bibtex_duplicate_conflicts = []
            gatherer.bibtex_skipped_entries = []
        return bibliography(gatherer, body)
    return prepare_version(
        aid, version, path, bbl_fallback, artifact_root,
        Tree=make_tree, error_origin=error_origin, bibliography_reader=reader,
        citation_validator=validate_multibib_citations, tolerant=tolerant,
    )
