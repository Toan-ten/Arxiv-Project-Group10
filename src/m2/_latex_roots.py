"""Conservative document-role evidence and bounded root/include graphs."""
from __future__ import annotations

import re
import hashlib
from ._latex_errors import BblIntegrityError, ParseError
from ._latex_scanner import (
    command,
    group,
    literal_input_filename,
    mask_literals,
    mask_root_inline_verbatim,
    options,
    skip_space,
    strip_comments,
)
from ._latex_macros import latex_replacement
from ._latex_normalization import normalize
from ._latex_includes import safe_path


def supplement_evidence(probe, *, title_pattern=None):
    """Recognize explicit document roles, never filenames or incidental prose.

    The probe has comments/literals masked. Balanced groups are skipped, so a
    label inside a macro definition is not a title invocation. This is a bounded
    lexical policy, not TeX execution; uncertain declarations stay ambiguous.
    """
    evidence, pos, body, front = [], 0, False, False
    classes = begins = ends = 0
    role_class = None
    # These commands supply lexical role evidence only while their standard
    # meaning has not been overridden. Counter labels do not execute a title.
    role_dependencies = {"title", "subtitle", "section", "chapter", "Large", "LARGE",
                         "huge", "Huge", "textbf", "protect", "documentclass", "begin", "end",
                         "setcounter", "pagenumbering", "makeatletter", "makeatother",
                         "arabic", "alph", "Alph", "roman", "Roman", "preprint"}
    phrase = re.compile(title_pattern or r"\b(?:supplemental materials?|supplemental information|supplementary materials?|supplementary document|supplementary information|supporting information|supplementary(?=\s*:))\b", re.I)
    def explicit_role(label):
        if title_pattern is not None:
            return phrase.search(label)

        # Prove the role label itself, not the scientific title that follows.
        # Unknown commands before the role can swallow it and remain unsafe.
        pieces, cursor = [], 0
        while cursor < len(label):
            if label[cursor] == "\\":
                name, end = command(label, cursor)
                pieces.append(" " if name == " " else label[cursor:end])
                cursor = end
            else:
                pieces.append(label[cursor]); cursor += 1
        visible = "".join(pieces).replace("{", " ").replace("}", " ")
        visible = re.sub(r"^\s*(?:\\(?:Large|LARGE|huge|Huge)\b\s*)+", "", visible)
        boundary = r"(?:^|[:\u2013\u2014]|\s-\s|\\\\)\s*(?:[-(]\s*)?"
        ending = r"(?:[\s.})]*$|\s+(?:for|to|of|supporting\s+the\s+article)\b|\s*[:\u2013\u2014)]|\s*-\s*$|\s*\\\\)"
        match = re.search(boundary + "(?:" + phrase.pattern + ")" + ending, visible, re.I)
        if not match:
            # Nhãn vai trò trong ngoặc ở cuối title là bằng chứng tường minh;
            # không suy ra vai trò từ độ dài, filename hoặc từ supplementary
            # xuất hiện giữa một tiêu đề khoa học.
            match = re.search(r"\s+\(\s*(?:" + phrase.pattern + r")\s*\)\s*[.:]?\s*$", visible, re.I)
        if not match:
            return None
        cursor = 0
        while cursor < match.end():
            if visible[cursor] == "\\":
                name, cursor = command(visible, cursor)
                if name not in {"textbf", "Large", "LARGE", "huge", "Huge", "\\", " ", "protect"}:
                    return None
            else:
                cursor += 1
        return match


    try:
        while pos < len(probe):
            pos = skip_space(probe, pos)
            if pos >= len(probe):
                break
            if probe[pos] == "{":
                _, pos = group(probe, pos)
                front = False
                continue
            if probe[pos] != "\\":
                front = False
                pos += 1
                continue
            name, pos = command(probe, pos)
            if name == "let":
                target, pos = command(probe, skip_space(probe, pos))
                pos = skip_space(probe, pos)
                if probe[pos:pos + 1] == "=":
                    pos = skip_space(probe, pos + 1)
                source, pos = command(probe, pos)
                role_commands = {"title", "subtitle", "section", "chapter", "Large", "LARGE", "huge", "Huge", "textbf", "protect", "documentclass", "begin", "end", "let"}
                if target in role_commands | role_dependencies or source in {"csname", "expandafter"}:
                    return []
                continue
            if name in {"def", "gdef"}:
                target, pos = command(probe, skip_space(probe, pos))
                pos = skip_space(probe, pos)
                if probe[pos:pos + 1] != "{":
                    return []  # Parameterized definitions need TeX semantics.
                value, pos = group(probe, pos, inline_literals=False)
                counter = target.removeprefix("the")
                counter_label = (target.startswith("the") and counter in {
                    "equation", "figure", "table", "section", "subsection"} and re.fullmatch(
                        r"[A-Za-z0-9 .()-]*\\(?:arabic|alph|Alph|roman|Roman)\s*\{" + counter + r"\}", value))
                if target in role_dependencies or ("\\" in value and not counter_label):
                    return []
                continue  # Literal metadata, e.g. CTeXPreproc, cannot change roles.
            if name.startswith("if") or name in {"else", "fi", "edef", "xdef", "catcode"}:
                return []
            if name in {"newcommand", "renewcommand", "providecommand", "DeclareRobustCommand"}:
                pos = skip_space(probe, pos)
                if probe[pos:pos + 1] == "*":
                    pos = skip_space(probe, pos + 1)
                if probe[pos:pos + 1] == "{":
                    target, pos = group(probe, pos)
                    target = target.strip().lstrip("\\")
                else:
                    target, pos = command(probe, pos)
                if target in role_dependencies:
                    return []
                pos = options(probe, options(probe, pos))
                _, pos = latex_replacement(probe, pos)
                continue
            if name == "documentclass":
                classes += 1
                pos = skip_space(probe, pos)
                opts = ""
                if probe[pos:pos + 1] == "[":
                    opts, pos = group(probe, pos, "[", "]")
                role_class, pos = group(probe, pos)
                if any(re.fullmatch(r"manuscript\s*=\s*suppinfo", v.strip()) for v in opts.split(",")):
                    evidence.append(dict(kind="class_option", value="manuscript=suppinfo"))
            elif body and front and name in {"makeatletter", "makeatother"}:
                continue
            elif body and front and name == "preprint":
                stamp, pos = group(probe, pos)
                if role_class not in {"revtex4", "revtex4-1", "revtex4-2"} or not re.fullmatch(r"[A-Za-z0-9/._ -]+", stamp):
                    return []
            elif body and front and name == "setcounter":
                counter, pos = group(probe, pos)
                number, pos = group(probe, pos)
                if counter not in {"equation", "figure", "table", "section", "subsection", "page"} or not re.fullmatch(r"-?[0-9]+", number):
                    return []
            elif body and front and name == "pagenumbering":
                style, pos = group(probe, pos)
                if style not in {"arabic", "alph", "Alph", "roman", "Roman", "gobble"}:
                    return []
            elif name in {"begin", "end"}:
                env, pos = group(probe, pos)
                if env == "document":
                    if name == "begin":
                        begins += 1
                        body = front = True
                    else:
                        ends += 1
                        body = front = False
                        # Anything after the document is not its title.
                        if probe[pos:].strip():
                            break
            elif name in {"title", "subtitle", "section", "chapter"}:
                pos = skip_space(probe, pos)
                if probe[pos:pos + 1] == "*":
                    pos += 1
                pos = options(probe, pos)
                value, pos = group(probe, pos)
                label = normalize(value)
                is_heading = name in {"section", "chapter"}
                eligible = (body and front) if is_heading else (not body or front)
                role_match = explicit_role(label)
                if eligible and role_match and (not is_heading or re.fullmatch(phrase.pattern + r"[\s.:]*", label, re.I)):
                    evidence.append(dict(kind=name, value=value))
                if body:
                    front = False
            elif body and front and name in {"Large", "LARGE", "huge", "Huge", "textbf"}:
                start = skip_space(probe, pos)
                if probe[start:start + 1] == "{":
                    value, pos = group(probe, start)
                    if explicit_role(normalize(value)):
                        evidence.append(dict(kind="opening_display_title", value=value))
                    front = False
            elif body and name not in {"centering", "noindent", "raggedright", "raggedleft"}:
                front = False
    except ParseError:
        return []
    return evidence if classes == begins == ends == 1 else []


def mask_inactive_root_blocks(raw_probe):
    """Mask only self-contained, literal, non-nested iffalse blocks for roots.

    No conditional is executed. Any active command outside the blocks, nested
    or unknown condition, else, malformed boundary, or literal scanner ambiguity
    leaves the ENTIRE probe unchanged. This intentionally favors ambiguity.
    """
    probe = strip_comments(raw_probe, strict_urls=False)
    # strip_comments removes comment environments. In skipped TeX their scanner
    # does not run, so hidden else/fi tokens cannot be certified from that view.
    if re.search(r"\\begin\s*\{comment\}", raw_probe):
        return probe
    spans, pos = [], 0
    while pos < len(probe):
        if probe[pos] in "{}":
            return probe  # Group/macro argument semantics are not root evidence.
        if probe[pos] != "\\":
            pos += 1
            continue
        try:
            name, after = command(probe, pos)
        except ParseError:
            return probe
        if name != "iffalse":
            return probe  # Includes definitions/aliases/engine predicates.
        start, cursor = pos, after
        while cursor < len(probe):
            if probe[cursor] != "\\":
                cursor += 1
                continue
            try:
                token, end = command(probe, cursor)
            except ParseError:
                return probe
            if token == "fi":
                spans.append((start, end))
                pos = end
                break
            if token.startswith("if") or token in {"else", "or", "verb", "url", "path", "href"}:
                return probe
            if token in {"begin", "end"}:
                try:
                    env, _ = group(probe, end)
                except ParseError:
                    return probe
                if env in {"verbatim", "verbatim*", "lstlisting", "comment"}:
                    return probe  # Such scanners do not execute in skipped TeX.
            cursor = end
        else:
            return probe
    if not spans:
        return probe
    masked = list(probe)
    for start, end in spans:
        masked[start:end] = ["\n" if c == "\n" else " " for c in probe[start:end]]
    return "".join(masked)


def mask_uncalled_root_macro_definitions(probe):
    """Mask isolated, balanced declarations, never execute macro replacements.

    Outside invocations (other than harmless literal primitives) or dynamic
    declaration syntax leave the whole probe unchanged. Ordinary groups are
    scanned, not discarded, so they cannot hide an active documentclass.
    """
    latex = {"newcommand", "renewcommand", "providecommand", "DeclareRobustCommand"}
    primitive = {"def", "gdef"}
    reserved = latex | primitive | {
        "documentclass", "begin", "end", "input", "include", "subfile",
        "usepackage", "iffalse", "iftrue", "fi", "else", "relax", "par", "noindent"}
    spans, pos = [], 0
    try:
        while pos < len(probe):
            if probe[pos] != "\\":
                pos += 1
                continue
            start = pos
            name, pos = command(probe, pos)
            if name in {"relax", "par", "noindent"}:
                continue
            if name not in latex | primitive:
                return probe  # Includes calls, aliases, conditionals and csname.
            pos = skip_space(probe, pos)
            if name in latex and probe[pos:pos + 1] == "*":
                pos = skip_space(probe, pos + 1)
            if name in latex and probe[pos:pos + 1] == "{":
                target, pos = group(probe, pos)
                if not re.fullmatch(r"\s*\\[A-Za-z@]+\s*", target):
                    return probe
                target = target.strip()[1:]
            else:
                target, pos = command(probe, pos)
                if not re.fullmatch(r"[A-Za-z@]+", target):
                    return probe
            if target in reserved:
                return probe
            pos = skip_space(probe, pos)
            if name in latex:
                count = 0
                if probe[pos:pos + 1] == "[":
                    value, pos = group(probe, pos, "[", "]")
                    if not re.fullmatch(r"[0-9]", value.strip()):
                        return probe
                    count = int(value)
                    pos = skip_space(probe, pos)
                    if probe[pos:pos + 1] == "[":
                        if count == 0:
                            return probe
                        _, pos = group(probe, pos, "[", "]")
            else:
                brace = probe.find("{", pos)
                if brace < 0:
                    return probe
                parameters = re.sub(r"\s+", "", probe[pos:brace])
                if not re.fullmatch(r"(?:#[1-9])*", parameters):
                    return probe
                if parameters != "".join(f"#{i}" for i in range(1, len(parameters) // 2 + 1)):
                    return probe
                pos = brace
            _, pos = latex_replacement(probe, pos)
            spans.append((start, pos))
    except ParseError:
        return probe
    masked = list(probe)
    for start, end in spans:
        masked[start:end] = ["\n" if c == "\n" else " " for c in probe[start:end]]
    return "".join(masked)


def root_selection_probe(raw_probe):
    """Root evidence only; source expansion always reads the original file."""
    return mask_uncalled_root_macro_definitions(
        mask_root_inline_verbatim(mask_literals(mask_inactive_root_blocks(raw_probe))))


def root_document_inputs(probe, *, packages=None, preamble_only=False, fragment=False, strict=False, preamble_inputs=False):
    """Find only explicit, unconditional document-body input/include edges.

    This is root-selection evidence, not conditional execution. Macro bodies,
    comments and literal text cannot introduce edges. Uncertain control flow
    supplies no evidence; normal expansion remains responsible for validation.
    """
    inputs, pos, body = [], 0, fragment
    try:
        while (pos := skip_space(probe, pos)) < len(probe):
            if probe[pos] in "{[":
                opening = probe[pos]
                _, pos = group(probe, pos, opening, "}" if opening == "{" else "]")
                continue
            if probe[pos] != "\\":
                pos += 1
                continue
            name, pos = command(probe, pos)
            if (name.startswith("if") and name != "iff") or name in {
                    "else", "fi", "let", "catcode", "csname", "expandafter",
                    "includeonly", "endinput", "edef", "xdef"}:
                if packages is not None:
                    packages.clear()
                if strict:
                    raise ParseError("Uncertain control flow in root input graph")
                return []
            if name in {"def", "gdef", "newcommand", "renewcommand",
                        "providecommand", "DeclareRobustCommand"}:
                pos = skip_space(probe, pos)
                if probe[pos:pos + 1] == "*":
                    pos = skip_space(probe, pos + 1)
                if probe[pos:pos + 1] == "{":
                    target, pos = group(probe, pos)
                    target = target.strip().lstrip("\\")
                else:
                    target, pos = command(probe, pos)
                if target in {"input", "include", "subfile", "usepackage", "begin", "end", "documentclass"}:
                    if packages is not None:
                        packages.clear()
                    if strict:
                        raise ParseError("Redefined structural command in root input graph")
                    return []
                if name not in {"def", "gdef"}:
                    pos = options(probe, options(probe, pos))
                _, pos = (group(probe, pos, inline_literals=False) if name in {"def", "gdef"} else latex_replacement(probe, pos))
            elif name in {"usepackage", "RequirePackage"} and not body:
                value, pos = group(probe, options(probe, pos))
                if packages is not None and not re.search(r"[\\#{}]", value):
                    packages.update(v.strip() for v in value.split(","))
            elif name in {"begin", "end"}:
                env, pos = group(probe, pos)
                if env == "document":
                    if name == "end" or preamble_only:
                        break
                    body = True
            elif name == "enddocument":
                break
            elif name in {"input", "include", "subfile"}:
                target, pos = literal_input_filename(probe, pos, allow_unbraced=name == "input")
                if body or preamble_inputs:
                    inputs.append((name, target))
    except ParseError:
        if packages is not None:
            packages.clear()
        if strict:
            raise
        return []
    return inputs


_SECTIONING = re.compile(r"\\(?:part|chapter|section|subsection|subsubsection|paragraph)\*?\s*(?:\[[^\]]*\])?\s*\{([^{}]*)\}")
_REFERENCE_TITLE = re.compile(r"\s*(?:references?|bibliography|literature cited|works cited)\s*", re.I)
_BODY_STRUCTURE = re.compile(r"\\(?:input|include|import|subimport|subfile|maketitle|title|author|begin\s*\{(?:abstract|figure|table|equation|align)\*?\})(?![A-Za-z@])")
_BIBLIOGRAPHY_ONLY = re.compile(r"\\(?:bibliography|printbibliography|nocite|bibliographystyle)(?![A-Za-z@])")


def reference_list_document_evidence(probe):
    """A document whose whole body is one reference list is not the publication.

    Accepted only when the body has no sectioning except a single References or
    Bibliography heading (or no heading and only bibliography commands), and no
    include, title, abstract, float or display math. Anything else gives no role.
    """
    text = re.sub(r"(?<!\\)%[^\n]*", "", probe)
    begin = re.search(r"\\begin\s*\{document\}", text)
    end = re.search(r"\\end\s*\{document\}", text)
    if not begin or not end or end.start() < begin.end():
        return []
    body = text[begin.end():end.start()]
    if _BODY_STRUCTURE.search(body):
        return []
    headings = _SECTIONING.findall(body)
    if len(headings) == 1 and _REFERENCE_TITLE.fullmatch(headings[0]):
        return [dict(kind="independent_auxiliary_role", value="reference_list_document",
                     source_evidence=dict(heading=headings[0].strip()))]
    if not headings and _BIBLIOGRAPHY_ONLY.search(body) and not re.sub(
            r"\\(?:bibliographystyle|bibliography|printbibliography|nocite)(?![A-Za-z@])\s*(?:\[[^\]]*\])?\s*(?:\{[^{}]*\})?|\\[A-Za-z]+|\s", "", body):
        return [dict(kind="independent_auxiliary_role", value="reference_list_document",
                     source_evidence=dict(heading=None))]
    return []


def auxiliary_document_evidence(probe):
    """Recognize literal independent response/letter/change-note roles only."""
    cls, author, packages, letter = None, None, [], False
    classes = begins = ends = 0
    pos = 0
    try:
        while (pos := skip_space(probe, pos)) < len(probe):
            if probe[pos] == "{":
                _, pos = group(probe, pos)
                continue
            if probe[pos] != "\\":
                pos += 1
                continue
            name, pos = command(probe, pos)
            if name in {"def", "gdef"}:
                target, after = command(probe, skip_space(probe, pos))
                brace = probe.find("{", after)
                if brace < 0:
                    return []
                replacement, pos = group(probe, brace, inline_literals=False)
                if target in {"documentclass","title","author","usepackage","makelettertitle","begin","end"} or re.search(r"\\(?:documentclass|title|author|usepackage|makelettertitle|begin|end)\b", replacement):
                    return []
                continue
            if name.startswith("if") or name in {"else","fi","let","edef","xdef","catcode"}:
                return []
            if name in {"newcommand","renewcommand","providecommand","DeclareRobustCommand"}:
                pos = skip_space(probe, pos)
                pos += int(probe[pos:pos+1] == "*")
                pos = skip_space(probe, pos)
                if probe[pos:pos+1] == "{":
                    target, pos = group(probe, pos)
                    target = target.strip().lstrip("\\")
                else:
                    target, pos = command(probe, pos)
                if target in {"documentclass","author","usepackage","makelettertitle","begin","end"}:
                    return []
                pos = options(probe, options(probe, pos))
                _, pos = latex_replacement(probe, pos)
            elif name in {"documentclass","usepackage"}:
                pos = skip_space(probe, pos)
                opts = ""
                if probe[pos:pos+1] == "[":
                    opts, pos = group(probe, pos, "[", "]")
                value, pos = group(probe, pos)
                if name == "documentclass":
                    classes += 1;cls = value
                else:
                    packages.append((value,{v.strip() for v in opts.split(',')}))
            elif name == "author":
                author, pos = group(probe, options(probe, pos))
            elif name in {"begin","end"}:
                env, pos = group(probe, pos)
                if env == "document":
                    if name == "begin":begins += 1
                    else:ends += 1
            elif name == "makelettertitle":
                letter = True
    except ParseError:
        return []
    if classes != 1 or begins != 1 or ends != 1:
        return []
    if any(p == "cvpr" and "rebuttal" in opts for p,opts in packages):
        return [dict(kind="independent_auxiliary_role",value="cvpr_author_response")]
    if cls == "moderncv" and letter:
        return [dict(kind="independent_auxiliary_role",value="cover_letter")]
    if author and re.fullmatch(r"summary of changes(?: over (?:the )?workshop paper)?", normalize(author), re.I):
        return [dict(kind="independent_auxiliary_role",value="summary_of_changes")]
    return []


class RootDiscoveryMixin:
    """Behavior only; Gatherer owns all mutable compilation state."""

    @staticmethod
    def root_class(probe):
        """Read a literal leading class; do not execute definitions/conditions."""
        probe = probe.removeprefix("\ufeff").removeprefix("\xef\xbb\xbf")
        pos = skip_space(probe, 0)
        if not probe.startswith(r"\documentclass", pos):
            return None
        try:
            name, pos = command(probe, pos)
            if name != "documentclass":
                return None
            opts = ""
            pos = skip_space(probe, pos)
            if probe[pos:pos + 1] == "[":
                opts, pos = group(probe, pos, "[", "]")
            cls, pos = group(probe, pos)
            return cls.strip(), opts.strip()
        except ParseError:
            return None

    def root_copy_signature(self, path, probe):
        """Prove a narrow mirror case, not merely matching manuscript titles.

        No input graph or directory-dependent bibliography can be assumed
        equivalent. Only same-jobname byte copies with identical local TeX/Bib
        resources are eligible; other duplicate drafts remain ambiguous.
        """
        if re.search(r"\\(?:input|include|subfile|import|subimport|includeonly|"
                     r"jobname|IfFileExists|InputIfFileExists|openin|read)\b", probe):
            return None
        try:
            for match in re.finditer(r"\\(?:bibliography|addbibresource|usepackage)\b", probe):
                value, _ = group(probe, options(probe, match.end()))
                if re.search(r"[/\\#{}$]", value) or ".." in value:
                    return None
        except ParseError:
            return None
        files, total = {}, 0
        for candidate in path.parent.iterdir():
            if candidate.suffix.lower() not in {".tex", ".bib", ".bbl", ".sty", ".cls", ".cfg"} or not candidate.is_file():
                continue
            safe_path(self.root, candidate.relative_to(self.root).as_posix())
            total += candidate.stat().st_size
            if total > 16 * 1024 * 1024 or len(files) >= 128:
                return None
            files[candidate.name] = hashlib.sha256(candidate.read_bytes()).hexdigest()
        return path.name, tuple(sorted(files.items()))

    def _mirror_subtree_signature(self, path, probe, root_dirs):
        """Khử trùng lặp bản sao toàn thư mục (kể cả khi dùng \\input/\\include tương đối)."""
        if re.search(r"\\(?:jobname|IfFileExists|InputIfFileExists|openin|read|import|subimport)\b", probe):
            return None
        try:
            for match in re.finditer(r"\\(?:input|include|subfile|bibliography|addbibresource|usepackage)\b", probe):
                raw_target = match.group(0)
                if raw_target in {r"\input", r"\include", r"\subfile"}:
                    value, _ = literal_input_filename(probe, match.end(), allow_unbraced=True)
                else:
                    value, _ = group(probe, options(probe, match.end()))
                if value.startswith("/") or re.search(r"[\\#{}$]", value) or ".." in value:
                    return None
        except ParseError:
            return None
        base = path.parent
        excluded_subdirs = {d for d in root_dirs if d != base and d.is_relative_to(base)}
        files, total = {}, 0
        for candidate in sorted(base.rglob("*")):
            if candidate.is_symlink():
                return None
            if not candidate.is_file():
                continue
            if any(candidate.is_relative_to(sub) for sub in excluded_subdirs):
                continue
            safe_path(self.root, candidate.relative_to(self.root).as_posix())
            total += candidate.stat().st_size
            if total > 16 * 1024 * 1024 or len(files) >= 256:
                return None
            files[candidate.relative_to(base).as_posix()] = hashlib.sha256(candidate.read_bytes()).hexdigest()
        return path.name, tuple(sorted(files.items()))

    def root_preamble_packages(self, parent, probe, root_probes):
        """Packages proven through literal preamble fragments, with all-or-nothing evidence."""
        packages, visited, total = set(), set(), 0

        def walk(path, source, chain):
            nonlocal total
            if path in chain or len(chain) >= 40 or len(visited) >= 128:
                raise ParseError("Root preamble graph cycle/depth/file limit")
            if path in visited:
                return
            visited.add(path)
            edges = root_document_inputs(source, packages=packages, preamble_only=True,
                                         strict=True, preamble_inputs=True)
            for name, target in edges:
                if name != "input":
                    raise ParseError("Unsupported preamble include semantics")
                child = self.resolve(target, path, ".tex").resolve()
                if child in root_probes:
                    raise ParseError("Independent document in preamble graph")
                with child.open("rb") as stream:
                    raw = stream.read(8 * 1024 * 1024 + 1)
                total += len(raw)
                if len(raw) > 8 * 1024 * 1024 or total > 16 * 1024 * 1024:
                    raise ParseError("Root preamble graph size limit")
                source = root_selection_probe(raw.decode("latin-1"))
                if re.search(r"\\(?:documentclass|begin|end)\s*\{(?:document|[^{}]*)\}", source):
                    raise ParseError("Unverified environment in root preamble fragment")
                walk(child, source, (*chain, path))
        try:
            walk(parent, probe, ())
        except (ParseError, OSError):
            return set()
        return packages

    def root_include_relations(self, parent, probe, root_probes):
        """Bounded literal edges through fragments, with no speculative execution.

        Complete independent document candidates are terminal vertices. A cycle,
        uncertain fragment, unsafe path or resource limit invalidates the whole
        traversal; no partially collected evidence can suppress another root.
        """
        relations, visited, byte_count = [], {parent}, 0

        def walk(path, source, chain, fragment):
            nonlocal byte_count
            if len(chain) >= 40:
                raise ParseError("Root input graph depth limit")
            inputs = root_document_inputs(source, fragment=fragment, strict=True)
            for name, target in inputs:
                child = self.resolve(target, path, ".tex").resolve()
                if child in chain:
                    raise ParseError("Root input graph include cycle")
                if len(relations) >= 1024:
                    raise ParseError("Root input graph edge limit")
                relations.append((path, name, target, child, chain))
                if child in root_probes or child.suffix.lower() == ".bbl":
                    continue
                if child in visited:
                    continue
                if len(visited) >= 128:
                    raise ParseError("Root input graph file limit")
                visited.add(child)
                with child.open("rb") as stream:
                    raw = stream.read(8 * 1024 * 1024 + 1)
                byte_count += len(raw)
                if len(raw) > 8 * 1024 * 1024 or byte_count > 16 * 1024 * 1024:
                    raise ParseError("Root input graph source size limit")
                child_probe = root_selection_probe(raw.decode("latin-1"))
                if re.search(r"\\(?:documentclass|enddocument)\b|\\(?:begin|end)\s*\{document\}", child_probe):
                    raise ParseError("Unverified document boundary in root input fragment")
                walk(child, child_probe, (*chain, child), True)

        try:
            walk(parent, probe, (parent,), False)
        except (ParseError, OSError):
            return []
        return relations

    def _root_from_recorded_jobname(self, mains, roots):
        """ADR-002: chọn root khi đúng một candidate trùng jobname của .bbl ghi cho chính version.

        Tên .bbl là \\jobname của lần biên dịch thật; LaTeX đọc nó ở thư mục biên dịch,
        nên .bbl phải cùng thư mục với root. Không xét kích thước, tên tệp hay nội dung.
        Bằng chứng BBL lỗi toàn vẹn, không khớp hoặc khớp nhiều candidate: giữ lỗi cũ.
        """
        evidence = {}
        for path in sorted(self.root.rglob("*.bbl")):
            if path.is_file() and not path.is_symlink():
                label = path.relative_to(self.root).as_posix()
                evidence.setdefault(label, "version_source")
        try:
            recorded = self.recorded_bbl()
        except BblIntegrityError:
            return None
        for path in recorded:
            evidence.setdefault(self._recorded_bbl[path]["bbl_path"], "m1_bbl_artifact")
        jobnames = {}
        for label, source in evidence.items():
            parent, _, name = label.rpartition("/")
            if name.lower().endswith(".bbl"):
                jobnames.setdefault((parent, name[:-4]), []).append(dict(bbl_path=label, source=source))
        def key(path):
            relative = path.relative_to(self.root).as_posix()
            parent, _, name = relative.rpartition("/")
            return parent, name[:-4] if name.lower().endswith(".tex") else name
        matches = [path for path in mains if key(path) in jobnames]
        if len(matches) != 1:
            return None
        chosen = matches[0]
        return dict(policy="recorded_bbl_jobname", decision="ADR-002",
                    selected=chosen.relative_to(self.root).as_posix(),
                    jobname_evidence=jobnames[key(chosen)],
                    excluded_documents=[path.relative_to(self.root).as_posix()
                                        for path in sorted(roots) if path != chosen])

    def _discover_roots(self):
        roots, roles, probes = [], {}, {}
        for path in sorted(self.root.rglob("*.tex")):
            # Root detection only needs ASCII syntax; do not decode/parse unused auxiliaries.
            raw_probe = path.read_bytes().decode("latin-1")
            if r"\documentclass" not in raw_probe:
                continue  # no literal root can match, regardless of file name
            probe = root_selection_probe(raw_probe)
            if re.search(r"\\documentclass(?:\s*\[[^\]]*\])?\s*\{", probe):
                roots.append(path)
                probes[path] = probe
                roles[path] = (supplement_evidence(probe) or auxiliary_document_evidence(probe)
                              or reference_list_document_evidence(probe))
                if not roles[path]:
                    templates = supplement_evidence(probe, title_pattern=r"^(?:Instructions for \*ACL Proceedings|LuaLaTeX and XeLaTeX Template for \*ACL Style Files)$")
                    if templates:
                        roles[path] = [dict(kind="independent_auxiliary_role",value="explicit_template_documentation",source_evidence=templates)]
                declaration = self.root_class(probe)
                if not roles[path] and declaration and declaration[0] == "osa-supplemental-document":
                    roles[path] = [dict(kind="class_role", value="osa-supplemental-document")]
        copies = []
        if len(roots) > 1:
            signatures, subtree_sigs, unique = {}, {}, []
            root_dirs = {p.parent for p in roots}
            # A shallow representative is chosen only AFTER equivalence is
            # established from bytes/resources, never from a preferred filename.
            for path in sorted(roots, key=lambda p: (len(p.relative_to(self.root).parts),
                                                     p.relative_to(self.root).as_posix())):
                signature = self.root_copy_signature(path, probes[path])
                if signature is not None and signature in signatures:
                    copies.append(dict(
                        file=path.relative_to(self.root).as_posix(),
                        equivalent_to=signatures[signature].relative_to(self.root).as_posix(),
                        evidence="identical_jobname_source_and_local_tex_bib_resources"))
                else:
                    sub_sig = self._mirror_subtree_signature(path, probes[path], root_dirs) if signature is None else None
                    if sub_sig is not None and sub_sig in subtree_sigs:
                        copies.append(dict(
                            file=path.relative_to(self.root).as_posix(),
                            equivalent_to=subtree_sigs[sub_sig].relative_to(self.root).as_posix(),
                            evidence="identical_subtree_source_and_local_tex_bib_resources"))
                    else:
                        unique.append(path)
                        if signature is not None:
                            signatures[signature] = path
                        if sub_sig is not None:
                            subtree_sigs[sub_sig] = path
            roots = unique
        if len(roots) > 1:
            # A literal declaration in an explicitly included fragment does not
            # make it an independent document. Do not discard unlinked files or
            # independent documents, even when their names suggest a supplement.
            fragments = {path for path in roots if not re.search(
                r"\\(?:begin|end)\s*\{document\}", probes[path])}
            for parent in roots:
                if parent in fragments or roles[parent]:
                    continue
                parent_packages = self.root_preamble_packages(parent, probes[parent], probes)
                for current, name, target, child, chain in self.root_include_relations(
                        parent, probes[parent], probes):
                    kind = "included_document_fragment" if child in fragments else None
                    if child in probes and child not in fragments:
                        declaration = self.root_class(probes[child])
                        if declaration and declaration[0] == "standalone" and "standalone" in parent_packages:
                            kind = "included_document_body"
                        elif declaration and declaration[0] == "subfiles" and name == "subfile" and "subfiles" in parent_packages:
                            try:
                                if self.resolve(declaration[1], child, ".tex") in chain:
                                    kind = "included_document_body"
                            except ParseError:
                                pass
                    if kind:
                        evidence = dict(
                            kind=kind, parent=current.relative_to(self.root).as_posix(),
                            command=name, target=target)
                        if len(chain) > 1:
                            evidence["via"] = [p.relative_to(self.root).as_posix() for p in chain]
                        roles[child] = [evidence]
            for path in roots:
                if roles[path] or path in fragments:
                    continue
                declaration = self.root_class(probes[path])
                if not declaration or declaration[0] != "subfiles" or not declaration[1]:
                    continue
                try:
                    parent = self.resolve(declaration[1], path, ".tex").resolve()
                    if parent not in roots or parent == path:
                        continue
                    packages = self.root_preamble_packages(parent, probes[parent], probes)
                except ParseError:
                    continue
                if "subfiles" not in packages:
                    continue
                roles[path] = [dict(kind="included_document_body",
                                    parent=parent.relative_to(self.root).as_posix(),
                                    command="documentclass", target=declaration[1])]
            # Included document bodies/fragments are not independent roots.
        self.candidate_roots = [
            path for path in roots
            if not any(e.get("kind") in {"included_document_fragment", "included_document_body"} for e in roles[path])
        ]
        self.root_roles = roles
        self.root_probes = probes
        return roots, roles, probes, copies
