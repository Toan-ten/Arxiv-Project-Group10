"""Compilation-path bibliography registration and verified BBL associations."""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from ._latex_errors import ParseError
from ._latex_scanner import command, group
from ._latex_includes import safe_path
from ._latex_scanner import options, skip_space


class BibliographySourcesMixin:
    """Behavior only; Gatherer owns all mutable compilation state."""

    def validate_multibib_title(self, raw, chain=(), depth=0, budget=None):
        """Chỉ chấp nhận title literal hoặc font/source wrappers đã chứng minh."""
        if len(chain) >= 16 or depth >= 40:
            raise ParseError("Multibib title expansion depth limit")
        budget = [0] if budget is None else budget
        pos = 0
        while pos < len(raw):
            budget[0] += 1
            if budget[0] > 10000:
                raise ParseError("Multibib title expansion budget exceeded")
            if raw[pos] == "{":
                value, pos = group(raw, pos)
                self.validate_multibib_title(value, chain, depth + 1, budget)
            elif raw[pos] == "\\":
                name, pos = command(raw, pos)
                if name in self.macros:
                    history = self.caption_macro_declarations.get(name, [])
                    definition = self.macros[name]
                    if (name in chain or len(history) != 1 or not history[0]["global_preamble"]
                            or history[0]["definition"] != definition
                            or definition[:2] != (0, None)):
                        raise ParseError("Unverified/redefined multibib title macro: " + name)
                    self.validate_multibib_title(definition[2], (*chain, name), depth + 1, budget)
                elif name in {"textbf", "textit", "emph", "textrm", "textsf", "texttt", "textsc"}:
                    value, pos = group(raw, pos)
                    self.validate_multibib_title(value, chain, depth + 1, budget)
                elif name not in {"LaTeX", "TeX", " ", "\\", "&", "%", "_", "#"}:
                    raise ParseError("Unverified multibib title command: " + name)
            elif raw[pos] in "#$^":
                raise ParseError("Dynamic multibib title requires execution semantics")
            else:
                pos += 1

    def register_bbl(self, path, association, source, target):
        if path not in self.bbl_files:
            self.bbl_files.append(path)
            self.bbl_evidence.append(dict(
                file=self.source_label(path), association=association,
                source_file=self.source_label(source), target=target))

    def recorded_bbl(self):
        """Return only file-level, identity-bound M1 evidence, never globbed files."""
        if self._recorded_bbl is None:
            from .artifacts import verified_bbl_artifacts
            self._recorded_bbl = verified_bbl_artifacts(
                self.root, self.arxiv_id, self.version, artifact_root=self.artifact_root)
            self._artifact_hashes.update({p: info["sha256"]
                                          for p, info in self._recorded_bbl.items()})
        return list(self._recorded_bbl)

    def fallback_bbl(self, cited=False):
        # A source can cite keys without ever issuing \bibliography (the rendered
        # bibliography was uploaded instead), so an explicit request is not the
        # only legitimate reason to look for the root's own .bbl.
        if not self.bibliography_requests and not cited:
            return
        if any(name in self.macros for name in ("jobname", "bibliography")):
            raise ParseError("Cannot associate .bbl with locally redefined jobname/bibliography")
        candidates = []
        for raw in (self.document_root.with_suffix(".bbl"),
                    self.root / (self.document_root.stem + ".bbl")):
            path = safe_path(self.root, raw.relative_to(self.root).as_posix())
            if path.is_file() and path not in candidates:
                candidates.append(path)
        if len(candidates) > 1:
            raise ParseError("Ambiguous .bbl files for document root: " + self.document_root.name)
        if not candidates:
            # Missing local bibliography: require verified same-version M1 evidence,
            # and an unambiguous association. Uploaded BBL is not a compilation log.
            recorded = self.recorded_bbl()
            matching = [path for path in recorded if path.stem == self.document_root.stem]
            if len(matching) == 1:
                recorded = matching
            if len(recorded) == 1:
                self.register_bbl(recorded[0], "m1_bbl_artifact", self.document_root, recorded[0].name)
                return
            if self.bibliography_requests:
                local_matches, expected_labels = set(), set()
                for request in self.bibliography_requests:
                    source = safe_path(self.root, request["source_file"])
                    for value in request["target"].split(","):
                        target = value.strip()
                        if not target or re.search(r"[\\#{}$]", target):
                            raise ParseError("Dynamic bibliography request fallback")
                        logical = str(PurePosixPath(target).with_suffix(".bbl")) if PurePosixPath(target).suffix else target + ".bbl"
                        found = None
                        for base in (source.parent, self.root):
                            candidate = safe_path(self.root, logical, base)
                            expected_labels.add(candidate.relative_to(self.root).as_posix())
                            if found is None and candidate.is_file():
                                found = candidate
                        if found is not None:
                            local_matches.add(found)
                if len(local_matches) == 1:
                    match = next(iter(local_matches))
                    self.register_bbl(match, "bibliography_request", self.document_root,
                                      match.relative_to(self.root).as_posix())
                    return
                if len(local_matches) > 1:
                    raise ParseError("Ambiguous .bbl files for bibliography request: " + self.document_root.name)
                rec_matches = [path for path in recorded
                               if self._recorded_bbl[path]["bbl_path"] in expected_labels]
                if len(rec_matches) == 1:
                    self.register_bbl(rec_matches[0], "m1_bbl_artifact", self.document_root,
                                      self._recorded_bbl[rec_matches[0]]["bbl_path"])
                    return
            return
        if candidates:
            self.register_bbl(candidates[0], "document_jobname", self.document_root,
                              self.document_root.stem + ".bbl")

    def _expand_multibib_declaration(self, frame):
        if self.document_started or frame.scope_depth or self.environment_depth:
            raise ParseError("Scoped/body multibib declaration requires execution semantics")
        suffixes, start = group(frame.text, frame.end)
        titles, frame.end = group(frame.text, start)
        names = [value.strip() for value in suffixes.split(",")]
        if (not names or any(not re.fullmatch(r"[A-Za-z]+", value) for value in names)
                or len(names) != len(set(names)) or set(names) & self.multibib_suffixes):
            raise ParseError("Dynamic/duplicate multibib suffix declaration")
        # Dấu phẩy trong một nhóm title không chia danh sách. Không
        # thực thi title; bibliography headings không thuộc cây nội dung.
        count, cursor = 1, 0
        while cursor < len(titles):
            if titles[cursor] == "{":
                _, cursor = group(titles, cursor)
            elif titles[cursor] == "\\":
                _, cursor = command(titles, cursor)
            else:
                count += int(titles[cursor] == ",")
                cursor += 1
        if count != len(names) or not titles.strip():
            raise ParseError("Multibib suffix/title counts differ")
        generated = {prefix + suffix for suffix in names
                     for prefix in ("cite", "nocite", "bibliography", "bibliographystyle")}
        if generated & self.macros.keys() or generated & {"bibliographystyle"}:
            raise ParseError("Local override conflicts with multibib declaration")
        self.validate_multibib_title(titles)
        self.multibib_suffixes.update(names)
        self.multibib_titles.update({suffix: titles for suffix in names})
        for suffix in names:
            self.bibliography_scopes.setdefault(suffix, set())
        frame.out.append(" ")

    def _expand_biblatex_field_format(self, frame):
        if self.document_started or frame.scope_depth:
            raise ParseError("Scoped/body bibliography format declaration is unsupported")
        start = options(frame.text, frame.end)
        target, start = group(frame.text, start)
        replacement, frame.end = group(frame.text, start)
        self.biblatex_rendering.append(dict(command=frame.name, target=target, raw=replacement))
        frame.out.append(" ")

    def _expand_biblatex_rendering_macro(self, frame):
        if self.document_started or frame.scope_depth:
            raise ParseError("Scoped/body bibliography rendering declaration is unsupported")
        start = frame.end + int(frame.text[frame.end:frame.end + 1] == "*")
        target, start = group(frame.text, start)
        start = options(frame.text, options(frame.text, start))
        replacement, frame.end = group(frame.text, start)
        self.biblatex_rendering.append(dict(command=frame.name, target=target, raw=replacement))
        frame.out.append(" ")  # already-rendered .bbl data is read separately

    def _expand_bibliography_request(self, frame):
        if frame.name not in {"bibliography", "addbibresource"}:
            if frame.text[skip_space(frame.text, frame.end):skip_space(frame.text, frame.end) + 1] == "[":
                raise ParseError("Unsupported optional multibib resource syntax")
            self.validate_multibib_title(self.multibib_titles[frame.name[len("bibliography"):]])
            self.multibib_resources_used = True
        start = options(frame.text, frame.end)
        targets, frame.end = group(frame.text, start)
        for target in targets.split(","):
            requested = dict(command=frame.name, target=target.strip(),
                             source_file=frame.path.relative_to(self.root).as_posix())
            self.bibliography_requests.append(requested)
            try:
                bib = self.resolve(target.strip(), frame.path, ".bib")
            except ParseError as exc:
                if not str(exc).startswith(("Missing compilation resource:",
                                           "Source escapes version directory:")):
                    raise
                # Never read outside vN. The root's local .bbl may supply
                # the rendered list even when the original .bib is absent.
                self.missing_bib_resources.append(dict(requested, error=str(exc)))
            else:
                scope = None if frame.name in {"bibliography", "addbibresource"} else frame.name[len("bibliography"):]
                self.bibliography_scopes.setdefault(scope, set()).add(bib)
                if bib not in self.bib_files:
                    self.bib_files.append(bib)
        frame.out.append(" ")
