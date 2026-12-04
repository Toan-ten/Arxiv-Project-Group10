"""Bounded source reads, path confinement and same-version include resolution."""
from __future__ import annotations

import re
import hashlib
from pathlib import Path, PurePosixPath
from ._latex_errors import BblIntegrityError, MissingResourceError, ParseError
from ._latex_scanner import (
    command,
    group,
    literal_input_filename,
    mask_literals,
    options,
    skip_space,
    strip_comments,
)

# inputenc option -> Python codec (ADR-003 adds latin9, cp1252, applemac).
INPUTENC_CODECS = {"latin1": "latin-1", "ansinew": "cp1252", "cp1252": "cp1252",
                   "latin9": "iso-8859-15", "applemac": "mac_roman", "cp1251": "cp1251",
                   "cp1250": "cp1250", "latin2": "iso-8859-2", "koi8-r": "koi8_r", "cp866": "cp866"}

# Files distributed with TeX Live/MiKTeX that papers \input but arXiv omits.
TEX_DISTRIBUTION_INPUTS = {
    "xy", "xy.tex", "xypic", "xypic.tex", "epsf", "epsf.tex", "tcilatex", "tcilatex.tex",
    "amssym.def", "amssym.tex", "glyphtounicode", "glyphtounicode.tex", "mathdots", "epsfig",
    "psfig", "psfig.tex", "pstricks", "pstricks.tex", "texnansi.enc",
}

# ADR-005: M1 keeps only .tex/.bib/.bbl (src/m1/arxiv/source.py KEPT_SUFFIXES).
# A literal input naming one of these suffixes was a drawing or package file
# that M1 removed by contract, like an image; it carries no prose.
M1_EXCLUDED_INPUT_SUFFIXES = {
    ".tikz", ".pgf", ".pdf_tex", ".pdf_t", ".pdftex_t", ".eps_tex", ".tpx", ".tikzstyles",
    ".sty", ".cls", ".def", ".fd", ".clo", ".cfg",
}


def safe_path(root, relative, parent=None):
    if not isinstance(relative, str) or not relative or "\x00" in relative:
        raise ParseError("Invalid source path")
    if "\\" in relative or Path(relative).is_absolute() or ":" in relative:
        raise ParseError(f"Unsafe source path: {relative!r}")
    base = root if parent is None else parent
    path = base / relative
    try:
        path.resolve().relative_to(root.resolve())
    except ValueError as exc:
        raise ParseError(f"Source escapes version directory: {relative}") from exc
    for part in (path, *path.parents):
        if part.is_symlink():
            raise ParseError("Symlink in source path")
        if part == root:
            break
    return path


class SourceIncludesMixin:
    """Behavior only; Gatherer owns all mutable compilation state."""

    def read_bytes(self, path, *, limit=8 * 1024 * 1024):
        """Read bounded source bytes and verify any recorded artifact SHA-256."""
        # Bound the actual read as well as decoding: a large bibliography must
        # not be allocated in full merely to discover that it exceeds the limit.
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            raise ParseError(f"Source file exceeds {limit // (1024 * 1024)} MiB: {path.name}")
        expected = self._artifact_hashes.get(path)
        if expected is not None and hashlib.sha256(raw).hexdigest() != expected:
            raise BblIntegrityError("BBL artifact changed after verification: " + self.source_label(path))
        return raw

    def read(self, path, *, comments=True, limit=8 * 1024 * 1024):
        raw = self.read_bytes(path, limit=limit)
        if path.suffix.lower() == ".bbl":
            from .bbl_decode import decode_bbl

            text, encoding = decode_bbl(raw)
            self.encoding[self.source_label(path)] = encoding
            return strip_comments(text) if comments else text
        comments_removed = False
        tolerant = getattr(self, "tolerant", False)
        options = "|".join(map(re.escape, INPUTENC_CODECS)) if tolerant else "latin1|ansinew"
        pattern = (r"\\(?:usepackage|RequirePackage)\s*\[\s*(" + options
                   + r")\s*\]\s*\{\s*inputenc\s*\}")
        try:
            text = raw.decode("utf-8-sig")
            encoding = "utf-8"
            if tolerant and path.suffix.lower() != ".bib":
                # ADR-003: inputenc applies to every later input, as in TeX.
                declared = re.search(pattern, mask_literals(strip_comments(text)))
                if declared:
                    self.declared_input_encoding = INPUTENC_CODECS[declared[1]]
        except UnicodeDecodeError:
            lexical = mask_literals(strip_comments(raw.decode("latin-1")))
            declared = re.search(pattern, lexical)
            inherited = getattr(self, "declared_input_encoding", None) if tolerant else None
            if declared:
                encoding = INPUTENC_CODECS[declared[1]]
                text = raw.decode(encoding)
                if tolerant:
                    self.declared_input_encoding = encoding
            elif inherited:
                encoding = inherited
                try:
                    text = raw.decode(encoding)
                except UnicodeDecodeError as exc:
                    raise ParseError(f"Unknown source encoding: {path.name}") from exc
                self.math_aliases_used.add("Source decoded with root inputenc " + encoding + ": "
                                           + self.source_label(path))
            elif comments:
                # Latin-1 is only a reversible byte-to-character mapping for
                # lexing comments. Decode ALL remaining bytes strictly as UTF-8;
                # invalid active prose, escaped %, and literal blocks still fail.
                try:
                    active = strip_comments(raw.decode("latin-1")).encode("latin-1")
                    text = active.decode("utf-8-sig")
                    comments_removed = True
                except UnicodeDecodeError as exc:
                    raise ParseError(f"Unknown source encoding: {path.name}") from exc
                encoding = "utf-8 (non-UTF8 bytes confined to comments)"
                self.math_aliases_used.add("Non-UTF8 bytes confined to TeX comments: " +
                                           self.source_label(path))
            else:
                raise ParseError(f"Unknown source encoding: {path.name}")
        self.encoding[self.source_label(path)] = encoding
        return strip_comments(text) if comments and not comments_removed else text

    def resolve(self, name, current, suffix, *, use_input_path=False):
        name = name.strip()  # TeX ignores delimiter spaces around a literal filename.
        if re.search(r"[\\#{}$]", name):
            raise ParseError(f"Dynamic include/resource is unsupported: {name}")
        # A dot inside a stem (3.1_intro) is not necessarily an extension.
        # Prefer an exact file at each search location, then try the TeX/Bib
        # suffix without removing or replacing any part of the requested name.
        names = [name] if name.lower().endswith(suffix.lower()) else [name, name + suffix]
        if getattr(self, "import_dirs", None):
            # Trong tệp import, TeX thử cwd trước còn import.sty thêm thư mục import
            # vào input@path: hai tệp khác nhau cùng tên thì không xác định được.
            found = {path.resolve() for base in (current.parent, self.root) for candidate in names
                     if (path := safe_path(self.root, candidate, base)).is_file()}
            if len(found) > 1:
                raise ParseError(f"Ambiguous input inside imported file: {name}")
        for base in (current.parent, self.root):
            for candidate in names:
                path = safe_path(self.root, candidate, base)
                if path.is_file():
                    return path
        if suffix == ".tex" and use_input_path:
            # LaTeX's literal input@path is a search list, not a recursive or
            # basename fallback. Entries are relative to the compilation root.
            # Consult it only after exact local paths fail; never use it for BibTeX.
            declarations = self.caption_macro_declarations.get("input@path", [])
            if declarations:
                loaders = {"input", "include", "IfFileExists", "InputIfFileExists", "@iffileonpath"}
                if loaders & (self.macros.keys() | self.caption_macro_declarations.keys()):
                    raise ParseError("Local file-loader override requires TeX semantics for input@path")
                declaration = declarations[-1]
                definition = self.macros.get("input@path")
                if (not declaration["global_preamble"] or declaration["kind"] not in {
                        "def", "gdef", "newcommand", "renewcommand"} or not definition
                        or definition[:2] != (0, None)
                        or self.condition_symbols.get("input@path") is not True):
                    raise ParseError("Unproven/scoped input@path requires TeX semantics")
                directories, cursor = [], 0
                value = definition[2]
                while (cursor := skip_space(value, cursor)) < len(value):
                    directory, cursor = group(value, cursor)
                    if (not directory.endswith("/") or re.search(r"[\\#{}$^~]", directory)
                            or len(directories) >= 32):
                        raise ParseError("Unsupported literal input@path directory list")
                    compile_dir = self.document_root.parent if self.document_root else self.root
                    directories.append(safe_path(self.root, directory, compile_dir))
                # Validate the entire list before reading any candidate, so a
                # later rejected path cannot be bypassed by an earlier match.
                for directory in directories:
                    for candidate in names:
                        path = safe_path(self.root, candidate, directory)
                        if path.is_file():
                            self.math_aliases_used.add("Literal input@path resource: " + self.source_label(path))
                            return path
        raise MissingResourceError(f"Missing compilation resource: {names[-1]}")

    def acronym_list_inputs(self, text, path, stack=()):
        """Only literal list inputs; declarations and unknown tokens stay opaque."""
        if path in stack or len(stack)>=40:raise ParseError('Acronym list include cycle/depth limit')
        out=[];pos=0
        while pos<len(text):
            if text[pos]!='\\':out.append(text[pos]);pos+=1;continue
            name,end=command(text,pos)
            if name=='input' and name not in self.macros:
                target,end=literal_input_filename(text,end,allow_unbraced=True)
                resource=self.resolve(target,path,'.tex');value=self.read(resource)
                self.expanded_bytes+=len(value)
                if self.expanded_bytes>16*1024*1024:raise ParseError('Expanded source exceeds 16 MiB')
                rel=self.source_label(resource)
                if rel not in self.visited:self.visited.append(rel)
                out.append(self.acronym_list_inputs(value,resource,(*stack,path)))
            else:
                # Skip complete arguments: a literal input inside a declaration is not executed.
                cursor=options(text,end)
                while text[skip_space(text,cursor):skip_space(text,cursor)+1]=='{':_,cursor=group(text,cursor)
                out.append(text[pos:cursor]);end=cursor
            pos=end
        return ''.join(out)

    def included_document_body(self, path, text, stack, mode):
        """Honor explicit subfiles/standalone links, retaining the whole body."""
        probe = mask_literals(text)
        declaration = self.root_class(probe)
        if re.search(r"\\enddocument\b", probe):
            raise ParseError("Early/aliased included document terminator: " + path.name)
        starts = list(re.finditer(r"\\begin\s*\{document\}", probe))
        ends = list(re.finditer(r"\\end\s*\{document\}", probe))
        if mode == "subfile" and declaration is None and not starts and not ends:
            return text  # subfiles also accepts ordinary input fragments.
        if not declaration or len(starts) != 1 or len(ends) != 1 or starts[0].end() > ends[0].start():
            raise ParseError("Ambiguous/missing included document environment: " + path.name)
        cls, options_text = declaration
        if mode == "subfile":
            if cls != "subfiles" or not options_text:
                raise ParseError("Unverified subfile parent declaration: " + path.name)
            parent = self.resolve(options_text, path, ".tex")
            if parent not in stack:
                raise ParseError("Subfile parent is outside the active compilation path: " + path.name)
        elif cls != "standalone":
            raise ParseError("Unverified standalone input: " + path.name)
        if probe[ends[0].end():].strip():
            self.math_aliases_used.add("Post-document source excluded after explicit " +
                                       mode + " terminator: " + path.relative_to(self.root).as_posix())
        self.math_aliases_used.add("Included document body via " + mode + ": " +
                                   path.relative_to(self.root).as_posix())
        return text[starts[0].end():ends[0].start()]

    def source_label(self, path):
        """A portable label for evidence that may live beside the version, not inside it."""
        bases = [self.root, self.root.parent]
        if self.artifact_root is not None:
            bases.append(self.artifact_root)
        for base in bases:
            try:
                return path.relative_to(base).as_posix()
            except ValueError:
                continue
        return path.name

    def _expand_import(self, frame):
        """\\import{dir}{file} và \\subimport{dir}{file} của gói import, chỉ với đường dẫn literal.

        \\import tính dir từ thư mục biên dịch; \\subimport tính từ thư mục import
        hiện hành (đỉnh ngăn xếp), không theo thư mục vật lý của tệp nạp bằng \\input.
        Bản sao (*) tìm thêm TEXINPUTS nên bị từ chối. Không đoán tệp ngoài dir.
        """
        if frame.text[frame.end:frame.end + 1] == "*":
            raise ParseError("Starred import searches TEXINPUTS: " + frame.name)
        directory, end = group(frame.text, skip_space(frame.text, frame.end))
        target, frame.end = literal_input_filename(frame.text, end)
        directory = directory.strip()
        if re.search(r"[\\#{}$^~]", directory):
            raise ParseError("Dynamic import directory is unsupported")
        compile_dir = self.document_root.parent if self.document_root else self.root
        base = compile_dir if frame.name == "import" or not self.import_dirs else self.import_dirs[-1]
        folder = safe_path(self.root, directory, base) if directory not in {"", "./", "."} else base
        target = target.strip()
        names = [target] if target.lower().endswith(".tex") else [target, target + ".tex"]
        resource = next((path for path in (safe_path(self.root, name, folder) for name in names)
                         if path.is_file()), None)
        if resource is None:
            raise MissingResourceError(f"Missing compilation resource: {names[-1]}")
        self.import_dirs.append(folder)
        try:
            frame.out.append("\n" + self.expand(resource, (*frame.stack, frame.path), frame.scope_depth) + "\n")
        finally:
            self.import_dirs.pop()
        if self.document_ended:
            return 'break'
        return None

    def _tex_distribution_input(self, frame, target):
        """ADR-003: a missing file that ships with TeX distributions is not paper content.

        Only in tolerant mode, only for ``\\input`` in the preamble, and only for a
        literal name on the fixed list below; a same-named local file is always read
        first (this runs after resolution failed). Section files stay mandatory.
        """
        name = target.strip()
        if not getattr(self, "tolerant", False) or frame.name != "input" or self.document_started:
            return False
        if name.lower() not in TEX_DISTRIBUTION_INPUTS:
            return False
        if name.split(".")[0].lower() in {"xy", "xypic", "epsf"}:
            self.packages.add(name.split(".")[0].lower())
        return True

    def _absent_input_without_content(self, frame, target):
        """ADR-005 (tolerant only): absent files that carry no recoverable prose.

        * ``\\input``/``\\include`` of a literal name whose own suffix is one M1
          removes by contract (drawings, package files): omitted like an image.
        * ``\\include`` of an absent ``.tex``: LaTeX itself only warns ("No file")
          and typesets nothing, so the compiled paper has no text from it.

        Runs only after exact resolution failed; never applies to ``\\input`` of a
        missing ``.tex`` (LaTeX reports an error), BibTeX or a ``.bbl``. Each use
        is recorded in ``normalization_notes`` with the requested name.
        """
        if not getattr(self, "tolerant", False) or frame.name not in {"input", "include"}:
            return False
        name = target.strip()
        suffix = PurePosixPath(name).suffix.lower()
        if suffix in M1_EXCLUDED_INPUT_SUFFIXES:
            self.math_aliases_used.add("ADR-005 input removed by M1 source policy: " + name)
            return True
        if frame.name == "include" and suffix in {"", ".tex"}:
            self.math_aliases_used.add("ADR-005 absent include typeset as empty by LaTeX: " + name)
            return True
        return False

    def _expand_source_input(self, frame):
        if frame.name == "subfile" and frame.name in self.macros:
            raise ParseError("Locally redefined subfile requires TeX semantics")
        if frame.name == "subfile" and "subfiles" not in self.packages:
            raise ParseError("subfile requires a literal subfiles package declaration")
        braced_input = frame.text[skip_space(frame.text, frame.end):skip_space(frame.text, frame.end) + 1] == "{"
        target, frame.end = literal_input_filename(frame.text, frame.end, allow_unbraced=True)
        if frame.name != "include" or self.include_only is None or target in self.include_only:
            try:
                # Unbraced input is TeX's primitive: it does not search
                # LaTeX's input@path. Subfiles has separate import rules.
                resource = self.resolve(target, frame.path, ".tex", use_input_path=(
                    frame.name == "include" or frame.name == "input" and braced_input))
            except MissingResourceError:
                # These literal preamble imports load TeX-distribution
                # graphics definitions, just like a package declaration.
                # Never shadow a local file, scoped/body input, dynamic
                # target, prior local definitions or rejected path. Visible uses pass through
                # the normal parser (or remain in raw math/figure leaves).
                library = {"epsf": "epsf", "epsf.tex": "epsf",
                           "xy": "xy", "xy.tex": "xy",
                           "xypic": "xypic", "xypic.tex": "xypic"}.get(target)
                if (frame.name == "input" and library and not self.document_started
                        and frame.scope_depth == 0 and not self.macros
                        and not self.local_environments) or self._tex_distribution_input(frame, target):
                    if library:
                        self.packages.add(library)
                    self.math_aliases_used.add(
                        "TeX distribution library preamble input: " + target)
                    frame.out.append(" ")
                    frame.pos = frame.end
                    return 'continue'
                if self._absent_input_without_content(frame, target):
                    frame.out.append(" ")
                    frame.pos = frame.end
                    return 'continue'
                # Only missing, already-safe paths may use verified evidence.
                # A basename match cannot establish the source association.
                resource = None
                if target.lower().endswith(".bbl"):
                    requested = {safe_path(self.root, target, base).resolve()
                                 for base in (frame.path.parent, self.root)}
                    recorded = self.recorded_bbl()
                    matches = [p for p, info in self._recorded_bbl.items()
                               if p in recorded and
                               safe_path(self.root, info["bbl_path"]).resolve() in requested]
                    if len(matches) == 1:
                        resource = matches[0]
                if resource is None:
                    raise
            if resource.suffix.lower() == ".bbl":
                # A rendered bibliography is data, not executable TeX setup.
                self.register_bbl(resource, "explicit_input", frame.path, target)
            else:
                mode = "subfile" if frame.name == "subfile" else None
                if mode is None and "standalone" in self.packages:
                    probe = mask_literals(self.read(resource))
                    declaration = self.root_class(probe)
                    if declaration and declaration[0] == "standalone":
                        mode = "standalone"
                frame.out.append("\n" + self.expand(resource, (*frame.stack, frame.path), frame.scope_depth,
                                               body_mode=mode) + "\n")
                if self.document_ended:
                    return 'break'  # An explicit terminator in an input ends TeX globally.
