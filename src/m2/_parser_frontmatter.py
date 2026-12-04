"""Provider-specific author, affiliation and frontmatter grammars."""
from __future__ import annotations

from ._parser_specs import INFORMS_ARTICLE_CLASSES

from ._parser_specs import LEVELS
from .latex import ParseError
from .latex import command
from .latex import environment
from .latex import group
from .latex import listing_options
from .latex import mask_literals
from .latex import mask_root_inline_verbatim
from .latex import options
from .latex import skip_space
from .latex import splice_tokens
import re


class FrontmatterContent:
    """Behavior only: instance state remains owned and initialized by Tree."""

    def informs_authors(self, raw, parent, depth):
        """INFORMS AUTHOR/AFF groups, preserving source order and group identity."""
        if {"AUTHOR", "AFF", "EMAIL"} & self.gatherer.macros.keys():
            raise ParseError("Local INFORMS author command override requires interpretation")
        pos, active, records = 0, None, []
        while (pos := skip_space(raw, pos)) < len(raw):
            if raw[pos] != "\\":
                raise ParseError("Unsupported text in INFORMS author grammar")
            name, end = command(raw, pos)
            if name not in {"AUTHOR", "AFF"}:
                raise ParseError("Unsupported INFORMS author command: " + name)
            value, pos = group(raw, end)
            if name == "AUTHOR":
                if not value.strip():
                    raise ParseError("Empty INFORMS author group")
                active = self.add("component", "author", parent)
                records.append(dict(name=value, affiliations=[]))
                self.parse(value, active, depth+1)
            else:
                if active is None:
                    raise ParseError("INFORMS affiliation has no preceding author group")
                records[-1]["affiliations"].append(value)
                affiliation = self.add("component", "affiliation", active)
                self.informs_author_depth += 1
                try:
                    self.parse(value, affiliation, depth+1)
                finally:
                    self.informs_author_depth -= 1
        if not records:
            raise ParseError("Empty INFORMS authors declaration")
        self.layout_metadata.append(dict(command="ARTICLEAUTHORS", raw=raw, authors=records))

    def ims_aug(self, text, parent, depth):
        """Read literal IMS declarations, retaining fields and explicit relationships.

        ead declares data (it does not print it); printead prints a labelled
        contact. Never infer ownership from declaration order or another version.
        """
        semantic = {"author", "address", "ead", "printead", "fnms", "snm", "inits",
                    "degs", "roles", "orcid", "thanksref", "thankstext", "runauthor", "and"}
        if semantic & self.gatherer.macros.keys():
            raise ParseError("Locally redefined IMS author metadata")
        authors, addresses, contacts, notes, declarations = [], [], {}, {}, []
        pending, thanks_refs = [], []

        def labels(value):
            result = [v.strip() for v in value.split(",")]
            if not result or any(not re.fullmatch(r"[A-Za-z0-9:_. -]+", v) for v in result):
                raise ParseError("Unsupported/dynamic IMS metadata label: " + value)
            return result

        def argument(raw, pos):
            optional = None
            pos = skip_space(raw, pos)
            if raw[pos:pos + 1] == "[":
                optional, pos = group(raw, pos, "[", "]")
            value, pos = group(raw, pos)
            return optional, value, pos

        def contact(optional, value, owner):
            config = listing_options(optional or "")
            if set(config) - {"label", "email", "url"} or any(
                    config[k] != "true" for k in set(config) & {"email", "url"}):
                raise ParseError("Unsupported IMS ead options")
            key = config.get("label", "").strip()
            if not key or len(labels(key)) != 1 or key in contacts:
                raise ParseError("Missing/duplicate IMS contact label: " + key)
            # Keep escaped address characters; arbitrary TeX in an address would
            # require executing ead's protected expansion, so remains explicit.
            if not value.strip() or re.search(r"[{}\r\n]|\\(?![_%&#~])", value):
                raise ParseError("Unsupported/dynamic IMS contact value")
            contacts[key] = dict(value=value, author=owner, options=config)
            return ""

        def project(raw, role, record, owner=None, level=0):
            if level > 32:
                raise ParseError("IMS author metadata nesting exceeds 32")
            out, pos = [], 0
            while pos < len(raw):
                if raw[pos] == "{":
                    inner, end = group(raw, pos)
                    out.append("{" + project(inner, role, record, owner, level + 1) + "}")
                elif raw[pos] == "\\":
                    name, end = command(raw, pos)
                    if name in {"fnms", "snm", "inits", "degs", "roles"} and role == "author":
                        value, end = group(raw, end)
                        record.setdefault("name_fields", []).append(dict(command=name, value=value))
                        # IMS renders these name fields inside author@fmt;
                        # retain initials as well as full names, without guessing.
                        out.append(project(value, role, record, owner, level + 1))
                    elif name == "ead" and role == "author":
                        opt, value, end = argument(raw, end)
                        contact(opt, value, owner)
                    elif name == "orcid" and role == "author":
                        value, end = group(raw, end)
                        if record.get("orcid") or not re.fullmatch(r"\s*\d{4}-\d{4}-\d{4}-[\dX]{4}\s*", value):
                            raise ParseError("Unsupported/duplicate IMS ORCID")
                        record["orcid"] = value.strip()
                    elif name == "thanksref" and role == "author":
                        value, end = group(raw, end)
                        refs = labels(value)
                        record.setdefault("thanks_refs", []).extend(refs)
                        thanks_refs.extend(refs)
                    elif name == "printead" and role == "address":
                        star = raw[end:end + 1] == "*"
                        opt, value, end = argument(raw, end + int(star))
                        config = listing_options(opt or "")
                        if set(config) - {"presep", "text"}:
                            raise ParseError("Unsupported IMS printead options")
                        refs = labels(value)
                        if config.get("text") and len(refs) != 1:
                            raise ParseError("IMS printead display text requires one contact")
                        record.setdefault("contact_refs", []).extend(refs)
                        record.setdefault("contact_prints", []).append(dict(refs=refs, options=config, starred=star))
                        # Delay rendering until every declaration has been read:
                        # forward references are legal, unresolved ones are not.
                        token = "IMSCONTACTPLACEHOLDER" + str(len(pending)) + "END"
                        if token in text:
                            raise ParseError("IMS metadata placeholder collision")
                        pending.append((token, refs, config))
                        out.append(token)
                    elif name in semantic or name in {"begin", "end"} or name.startswith("if"):
                        raise ParseError("Unsupported IMS metadata command context: " + name)
                    else:
                        # Scientific text, math, citations, accents and local text
                        # macros go through Tree; no unknown-command stripping.
                        out.append(raw[pos:end])
                else:
                    out.append(raw[pos]); end = pos + 1
                pos = end
            return "".join(out)

        pos = 0
        while (pos := skip_space(text, pos)) < len(text):
            if text[pos] == ",":
                declarations.append(dict(separator=",")); pos += 1; continue
            if text[pos] != "\\":
                raise ParseError("Unsupported text in IMS aug declarations")
            name, end = command(text, pos)
            if name == "and":
                declarations.append(dict(separator="and")); pos = end; continue
            if name == "orcid":
                if not authors or not declarations or declarations[-1].get("command") != "author":
                    raise ParseError("IMS ORCID has no adjacent author")
                value, end = group(text, end)
                project("\\orcid{" + value + "}", "author", authors[-1], len(authors) - 1)
                pos = end
                continue
            if name not in {"author", "address", "ead", "runauthor", "thankstext"}:
                raise ParseError("Unsupported IMS aug declaration: " + name)
            if name == "thankstext":
                key, end = group(text, end)
                value, end = group(text, end)
                if len(labels(key)) != 1 or key in notes:
                    raise ParseError("Duplicate IMS author note")
                notes[key] = value
                declarations.append(dict(command=name, label=key, raw=value, projected=value))
            else:
                opt, value, end = argument(text, end)
                record = dict(command=name, optional=opt, raw=value)
                if name == "author":
                    record["affiliations"] = labels(opt) if opt and opt.strip() else []
                    authors.append(record)
                    record["projected"] = project(value, name, record, len(authors) - 1)
                elif name == "address":
                    record["labels"] = labels(opt) if opt and opt.strip() else []
                    addresses.append(record)
                    record["projected"] = project(value, name, record)
                elif name == "ead":
                    contact(opt, value, None)
                elif opt is not None:
                    raise ParseError("Unsupported IMS runauthor optional argument")
                declarations.append(record)
            pos = end
        known_addresses = [k for address in addresses for k in address["labels"]]
        if len(known_addresses) != len(set(known_addresses)):
            raise ParseError("Duplicate IMS address label")
        for author in authors:
            if set(author["affiliations"]) - set(known_addresses):
                raise ParseError("IMS author affiliation unavailable")
        if set(known_addresses) & notes.keys():
            raise ParseError("Conflicting IMS address/note label")
        if set(thanks_refs) - (set(known_addresses) | notes.keys()):
            raise ParseError("IMS author note unavailable")
        for _, refs, _ in pending:
            if set(refs) - contacts.keys():
                raise ParseError("IMS contact evidence unavailable: " + ",".join(refs))
        if not authors:
            raise ParseError("IMS aug has no author declaration")
        self.layout_metadata.append(dict(environment="aug", provider="imsart", raw=text,
            authors=authors, addresses=addresses, contacts=contacts, notes=notes, declarations=declarations))
        for declaration in declarations:
            name = declaration.get("command")
            if name not in {"author", "address", "thankstext"}:
                continue  # Auxiliary declarations remain in the evidence above.
            visible = declaration["projected"]
            for token, refs, config in pending:
                rendered = config.get("text") or "; ".join(r"\url{" + contacts[k]["value"] + "}" for k in refs)
                visible = visible.replace(token, config.get("presep", "") + rendered)
            container = self.add("component", {"author": "author", "address": "affiliation", "thankstext": "author note"}[name], parent)
            self.parse(visible, container, depth + 1)

    def frontmatter(self, text, parent, depth):
        """Keep template title/author fields as evidence and parse real content."""
        out, pos = [], 0
        metadata = {"title", "runtitle", "author", "address", "ead", "paperid"}
        if self.gatherer.document_class == "ifacconf":
            metadata.add("thanks")
        while pos < len(text):
            if text[pos] != "\\":
                out.append(text[pos])
                pos += 1
                continue
            name, end = command(text, pos)
            if name == "begin":
                env, start = group(text, end)
                # Do not interpret title-like words inside abstracts or keywords
                # as author metadata; normal recursive parsing validates them.
                raw, after = environment(text, start, env)
                out.append(text[pos:after])
                pos = after
                continue
            if name in metadata and name not in self.gatherer.macros:
                start = skip_space(text, end)
                optional = None
                if text[start:start + 1] == "[":
                    optional, start = group(text, start, "[", "]")
                value, end = group(text, start)
                self.layout_metadata.append(dict(command=name, frontmatter_class=self.gatherer.document_class, optional=optional, arguments=[value]))
                # Author/address lists sometimes separate declarations with a
                # literal comma. It belongs to that metadata, not an empty leaf.
                stop = skip_space(text, end)
                if text[stop:stop + 1] == ",":
                    self.layout_metadata[-1]["trailing_separator"] = ","
                    end = stop + 1
                out.append(" ")
            else:
                out.append(text[pos:end])
            pos = end
        self.frontmatter_depth += 1
        try:
            self.parse("".join(out), parent, depth)
        finally:
            self.frontmatter_depth -= 1

    def _command_informs_metadata(self, frame):
        if (frame.name in {"ARTICLEAUTHORS", "HISTORY", "FUNDING"}
                and self.gatherer.class_options & {"blindrev", "dblanonrev"}):
            raise ParseError("INFORMS blinded metadata requires visibility semantics")
        if self.informs_author_depth:
            raise ParseError("Nested INFORMS frontmatter declaration")
        raw, frame.end = group(frame.text, frame.end)
        frame.flush()
        labels = {"ARTICLEAUTHORS":"authors", "TITLE":"title", "ABSTRACT":"abstract",
                  "KEYWORDS":"keywords", "HISTORY":"history", "MSCCLASS":"MSC classification",
                  "ORMSCCLASS":"OR/MS classification", "SUBJECTCLASS":"subject classification",
                  "AREAOFREVIEW":"area of review", "FUNDING":"funding"}
        container = self.add("component", labels[frame.name], frame.current())
        if frame.name == "ARTICLEAUTHORS":
            self.informs_authors(raw, container, frame.depth+1)
        else:
            self.parse(raw, container, frame.depth+1)
            self.layout_metadata.append(dict(command=frame.name, raw=raw))

    def _command_neurips_answer(self, frame):
        # Official 2024/2025 styles define one OPTIONAL argument and
        # zero mandatory arguments. The TODO definitions do not use #1.
        if "textcolor" in self.gatherer.macros or (frame.name.endswith("TODO") and "bf" in self.gatherer.macros):
            raise ParseError("Local NeurIPS checklist formatting override changes expansion")
        start = skip_space(frame.text, frame.end)
        optional = ""
        if frame.text[start:start+1] == "[":
            optional, frame.end = group(frame.text, start, "[", "]")
        else:
            frame.end = start  # TeX's optional-argument lookahead consumes separator spaces.
        labels = {"answerYes":"[Yes]", "answerNo":"[No]", "answerNA":"[NA]",
                  "answerTODO":"[TODO]", "justificationTODO":"[TODO]"}
        visible = labels[frame.name] + (" " + optional if not frame.name.endswith("TODO") else "")
        self.layout_metadata.append(dict(command=frame.name, optional=optional))
        frame.text = splice_tokens(frame.text, frame.pos, visible, frame.end)
        return True

    def _command_subject_class(self, frame):
        # AMS title metadata, not a prose macro to discard. Preserve
        # both the optional classification edition and its actual codes.
        # Local definitions still take precedence over this convention.
        if frame.depth != 0:
            raise ParseError("Nested AMS subject classification is unsupported")
        frame.flush()
        start = skip_space(frame.text, frame.end)
        edition = None
        if frame.text[start:start + 1] == "[":
            edition, start = group(frame.text, start, "[", "]")
        raw, frame.end = group(frame.text, start)
        label = "subject classification" + (" (" + edition + ")" if edition is not None else "")
        container = self.add("component", label, frame.current())
        self.parse(raw, container, frame.depth + 1)

    def _command_abstract_command(self, frame):
        frame.front_matter = False
        frame.flush()
        start = skip_space(frame.text, frame.end)
        if self.gatherer.document_class == "svmult" and frame.text[start:start + 1] == "*":
            start += 1  # Springer unheaded abstract; retain its full body.
        if self.gatherer.document_class == "WileyNJDv5" and frame.text[start:start+1] == "[":
            label, start = group(frame.text, start, "[", "]")
            if label.strip().casefold() != "abstract":
                raise ParseError("Unsupported Wiley abstract label")
            self.layout_metadata.append(dict(command=frame.name, label=label))
        raw, frame.end = group(frame.text, start)
        if not frame.reference_section:
            container = self.add("component", "abstract", frame.current())
            self.parse(raw, container, frame.depth + 1)

    def _command_icml_metadata(self, frame):
        args, start = [], frame.end
        for _ in range(2 if frame.name in {"icmlaffiliation", "icmlcorrespondingauthor", "icmlsetsymbol"} else 1):
            value, start = group(frame.text, start)
            args.append(value)
        frame.end = start
        self.layout_metadata.append(dict(command=frame.name, arguments=args))

    def _command_ametsoc_data(self, frame):
        if frame.depth != 0:
            raise ParseError("Nested data-availability declaration")
        frame.flush()
        frame.headings.clear()
        frame.reference_section, frame.reference_rank = False, None
        division = self.add("component", "data availability statement", frame.current())
        frame.headings.append((LEVELS["section"], division))

    def _command_ametsoc_appendix(self, frame):
        if frame.depth != 0:
            raise ParseError("Nested AMETSOC appendix declaration")
        start = skip_space(frame.text, frame.end); marker = None
        if frame.text[start:start+1] == "[":
            marker, frame.end = group(frame.text, start, "[", "]")
            if not re.fullmatch(r"[A-Z]", marker):
                raise ParseError("Unsupported AMETSOC appendix marker")
        frame.flush()
        frame.headings.clear()
        frame.reference_section, frame.reference_rank = False, None
        division = self.add("component", "appendix" + (" " + marker if marker else ""), frame.current())
        self.ametsoc_appendix = division
        frame.headings.append((LEVELS["part"], division))
        self.layout_metadata.append(dict(command=frame.name, marker=marker))

    def _command_ametsoc_appendix_title(self, frame):
        if not getattr(self, "ametsoc_appendix", None) or not any(eid==self.ametsoc_appendix for _,eid in frame.headings):
            raise ParseError("Appendix title without active AMETSOC appendix")
        title, frame.end = group(frame.text, frame.end)
        frame.flush()
        while frame.headings and frame.headings[-1][0] >= LEVELS["section"]:
            frame.headings.pop()
        heading = self.add("heading", title, frame.current())
        frame.headings.append((LEVELS["section"], heading))

    def _command_aas_concept(self, frame):
        # AASTeX UAT links display the first argument; the second is
        # a literal thesaurus concept ID, not scientific prose.
        label, start = group(frame.text, frame.end)
        concept_id, frame.end = group(frame.text, start)
        identifier = concept_id.strip()
        if identifier and not re.fullmatch(r"[0-9]+", identifier):
            raise ParseError("Unsupported dynamic AASTeX UAT identifier")
        if not identifier:
            self.warnings.append("AASTeX UAT label has no concept identifier; target remains unverified")
        self.layout_metadata.append(dict(command=frame.name, label=label,
                                         concept_id=identifier or None))
        frame.text = splice_tokens(frame.text, frame.pos, label, frame.end)
        return True

    def _command_doi(self, frame):
        identifier, frame.end = group(frame.text, frame.end)
        if not re.fullmatch(r"10\.[0-9]{4,9}/[^\s{}\\]+", identifier):
            raise ParseError("Unsupported dynamic AASTeX DOI identifier")
        target = "https://doi.org/" + identifier
        self.layout_metadata.append(dict(command=frame.name, identifier=identifier, target=target))
        frame.text = splice_tokens(frame.text, frame.pos, r"\href{" + target + "}{" + identifier + "}", frame.end)
        return True

    def _command_journal(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        frame.flush()
        container = self.add("component", "submission journal", frame.current())
        self.layout_metadata.append(dict(command=frame.name, arguments=[raw]))
        self.parse(raw, container, frame.depth + 1)

    def _command_dataset(self, frame):
        start = skip_space(frame.text, frame.end)
        target = None
        if frame.text[start:start + 1] == "[":
            target, start = group(frame.text, start, "[", "]")
        label, frame.end = group(frame.text, start)
        original_target = target
        if target is not None:
            prefixed = re.fullmatch(r"doi:\s*(10\.[0-9]{4,9}/[^\s{}\\]+)", target)
            if prefixed:
                target = "https://doi.org/" + prefixed[1]
            elif re.fullmatch(r"10\.[0-9]{4,9}/[^\s{}\\]+", target):
                target = "https://doi.org/" + target
            elif not re.fullmatch(r"https?://[^\s{}\\]+", target):
                raise ParseError("Unsupported dynamic AASTeX dataset target")
        self.layout_metadata.append(dict(command=frame.name, identifier=original_target, target=target, label=label))
        if target is None:
            frame.text = splice_tokens(frame.text, frame.pos, label, frame.end)
        else:
            frame.text = splice_tokens(frame.text, frame.pos, r"\href{" + target + "}{" + label + "}", frame.end)
        return True

    def _command_subtitle(self, frame):
        if frame.depth != 0:
            raise ParseError("Nested title subtitle requires template semantics")
        raw, frame.end = group(frame.text, frame.end)
        self.layout_metadata.append(dict(command=frame.name, arguments=[raw]))
        if raw.strip():
            frame.flush()
            container = self.add("component", "subtitle", frame.current())
            self.parse(raw, container, frame.depth + 1)

    def _command_received(self, frame):
        if frame.depth != 0:
            raise ParseError("Nested received metadata requires template semantics")
        start, stage = skip_space(frame.text, frame.end), None
        if frame.text[start:start + 1] == "[":
            stage, start = group(frame.text, start, "[", "]")
            if self.gatherer.document_class != "acmart" or stage not in {"revised", "accepted"}:
                raise ParseError("Unsupported received metadata stage: " + stage)
        raw, frame.end = group(frame.text, start)
        self.layout_metadata.append(dict(command=frame.name, stage=stage, arguments=[raw]))
        if raw.strip():
            frame.flush()
            container = self.add("component", "received" + (" (" + stage + ")" if stage else ""), frame.current())
            self.parse(raw, container, frame.depth + 1)

    def _command_equal_contribution(self, frame):
        if not self.icml_notice_depth:
            raise ParseError("ICML equal-contribution marker outside author notice")
        # Preserve the semantic marker verbatim. The unavailable style
        # may choose its wording/footnote marker; do not invent either.
        frame.buffer.append(r"\icmlEqualContribution{}")
        frame.end = skip_space(frame.text, frame.end)
        self.warnings.append("ICML author notice retains equal-contribution marker; original style wording not interpreted")

    def _command_alternative_affiliation(self, frame):
        if not frame.front_matter or frame.depth != 0 or "".join(frame.buffer).strip():
            raise ParseError("REVTeX altaffiliation outside front matter is unsupported")
        start = skip_space(frame.text, frame.end)
        prefix = None
        if frame.text[start:start + 1] == "[":
            prefix, start = group(frame.text, start, "[", "]")
        value, frame.end = group(frame.text, start)
        # Like author/affiliation, retain this as front-matter evidence,
        # not scientific prose; do not consume the following abstract.
        self.layout_metadata.append(dict(command=frame.name, prefix=prefix, arguments=[value]))

    def _command_supplement_title(self, frame):
        # CVPR/ICCV render a repeated paper title plus this fixed division
        # label. The existing title-metadata policy omits the repeat,
        # but keep the supplement boundary and ALL following content.
        frame.flush()
        frame.front_matter = frame.reference_section = False
        frame.reference_rank = None
        frame.headings.clear()
        marker = self.add("heading", "Supplementary Material", self.root)
        frame.headings.append((LEVELS["section"], marker))
        convention = "cvpr" if "cvpr" in self.gatherer.packages else "iccv"
        self.layout_metadata.append(dict(command=frame.name, convention=convention, repeated_title="document title metadata"))
        self.warnings.append(convention.upper() + " supplementary title convention; original style file not interpreted")

    def _command_ims_keyword(self, frame):
        cursor = skip_space(frame.text, frame.end)
        prefix = "" if self.ims_keyword_stack[-1] else ", "
        if frame.text[cursor:cursor + 1] == "[":
            prefix, cursor = group(frame.text, cursor, "[", "]")
        value, frame.end = group(frame.text, cursor)
        self.ims_keyword_stack[-1] = False
        # Legacy IMS kwd's optional argument replaces the separator,
        # e.g. Primary / ; secondary . Parse every visible token.
        frame.text = splice_tokens(frame.text, frame.pos, prefix + "{" + value + "}", frame.end)
        return True

    def _command_two_column(self, frame):
        frame.flush()
        start = skip_space(frame.text, frame.end)
        if frame.text[start:start + 1] == "[":
            raw, frame.end = group(frame.text, start, "[", "]")
            self.twocolumn_depth += 1
            try:
                self.parse(raw, frame.current(), frame.depth + 1)
            finally:
                self.twocolumn_depth -= 1
        self.layout_metadata.append(dict(command=frame.name))

    def _command_title_note(self, frame):
        start=skip_space(frame.text,frame.end);marker=None
        if frame.text[start:start+1]=="[":
            marker,start=group(frame.text,start,"[","]")
            if not re.fullmatch(r"[A-Za-z0-9:,_ -]+",marker):
                raise ParseError("Unsupported title-note marker")
        raw,frame.end=group(frame.text,start);frame.flush()
        note=self.add("component","title note",frame.current())
        self.parse(raw,note,frame.depth+1)
        self.layout_metadata.append(dict(command=frame.name,marker=marker,raw=raw))

    def _command_springer_classification(self, frame):
        start=skip_space(frame.text,frame.end);label=None
        if frame.text[start:start+1]=="[":
            label,start=group(frame.text,start,"[","]")
        value,frame.end=group(frame.text,start)
        if label is not None and not re.fullmatch(r"[A-Za-z -]+",label):
            raise ParseError("Unsupported classification label")
        self.layout_metadata.append(dict(command=frame.name,label=label,arguments=[value]))
        if value.strip():
            frame.flush()
            classification = self.add("component", label or "PACS classification", frame.current())
            self.parse(value, classification, frame.depth + 1)

    def _command_elsevier_msc(self, frame):
        start=skip_space(frame.text,frame.end);edition=None
        if frame.text[start:start+1]=="[":
            edition,start=group(frame.text,start,"[","]")
            if not re.fullmatch(r"\d{4}",edition):
                raise ParseError("Unsupported MSC edition")
        value=frame.text[start:]
        probe=re.sub(r"\\sep\b",";",value)
        if not re.fullmatch(r"[0-9A-Z;,\s-]+",probe):
            raise ParseError("Unsupported MSC classification tokens")
        frame.flush()
        classification=self.add("component","MSC classification",frame.current())
        self.parse(probe,classification,frame.depth+1)
        self.layout_metadata.append(dict(command=frame.name,edition=edition,arguments=[value]))
        frame.end=len(frame.text)

    def _command_proof_command(self, frame):
        if "proof" in self.gatherer.local_environments:
            raise ParseError("Local proof declaration requires command semantics")
        start = skip_space(frame.text, frame.end)
        title = None
        if self.gatherer.document_class in INFORMS_ARTICLE_CLASSES:
            title, start = group(frame.text, start)
        elif frame.text[start:start+1] == "[":
            title, start = group(frame.text, start, "[", "]")
        probe = mask_root_inline_verbatim(mask_literals(frame.text))
        cursor, nesting, stop = start, 0, None
        while cursor < len(probe):
            if probe[cursor] == "\\":
                token_start = cursor
                token, cursor = command(probe, cursor)
                if token == "proof" and not nesting:
                    raise ParseError("Nested proof command requires scope semantics")
                if token == "endproof" and not nesting:
                    stop, frame.end = token_start, cursor
                    break
            else:
                nesting += int(probe[cursor] == "{") - int(probe[cursor] == "}")
                if nesting < 0:
                    raise ParseError("Unbalanced proof command body")
                cursor += 1
        if stop is None:
            raise ParseError("Unclosed proof command body")
        frame.flush()
        container = self.add("component", "proof", frame.current())
        if title is not None:
            self.parse(title, container, frame.depth + 1)
        self.parse(frame.text[start:stop], container, frame.depth + 1)

    def _command_caption_of(self, frame):
        start = skip_space(frame.text, frame.end)
        starred = frame.text[start:start + 1] == "*"
        start += int(starred)
        kind, start = group(frame.text, start)
        if kind not in {"figure", "table"}:
            raise ParseError("Unsupported captionof type: " + kind)
        start = options(frame.text, start)
        value, frame.end = group(frame.text, start)
        frame.flush()
        if not frame.reference_section:
            container = self.add("component", kind + " caption", frame.current())
            self.parse(value, container, frame.depth + 1)
        if self.gatherer.packages & {"cvpr", "iccv"}:
            self.warnings.append("CVPR/ICCV caption convention; original style file not interpreted")

    def _command_caption(self, frame):
        frame.front_matter = False
        frame.flush()
        start = options(frame.text, frame.end)
        value, frame.end = group(frame.text, start)
        if not frame.reference_section:
            caption = self.add("component", "caption", frame.current())
            self.parse(value, caption, frame.depth + 1)

    def _command_front_authors(self, frame):
        # Springer declarations: optional star, optional affiliation
        # indices, then one balanced argument (including nested names
        # and addresses). Like existing author handling, these are
        # publication metadata, not hierarchy prose. Never expand or
        # skip beyond the closing brace into the abstract/body.
        start = skip_space(frame.text, frame.end)
        start += int(frame.text[start:start + 1] == "*")
        start = options(frame.text, start)
        value, frame.end = group(frame.text, start)
        if frame.name == "author" and self.gatherer.document_class in {"ceurart", "cas-dc", "cas-sc"}:
            tail = skip_space(frame.text, frame.end)
            if frame.text[tail:tail + 1] == "[":
                author_options, frame.end = group(frame.text, tail, "[", "]")
                self.layout_metadata.append(dict(command=frame.name, author=value, options=author_options))
        frame.buffer.append(" ")

    def _command_ieee_initial(self, frame):
        first, start = group(frame.text, frame.end)
        start = skip_space(frame.text, start)
        if frame.text[start:start + 1] == "{":
            rest, frame.end = group(frame.text, start)
        elif re.fullmatch(r"[A-Za-z0-9]", frame.text[start:start + 1]):
            # A TeX undelimited argument can be one literal token.
            # Consume exactly that token, never the rest of the word.
            rest, frame.end = frame.text[start], start + 1
        else:
            raise ParseError("Unsupported nonliteral IEEEPARstart continuation")
        if not re.fullmatch(r"[A-Za-z0-9]", first):
            raise ParseError("Unsupported nonliteral IEEEPARstart initial")
        frame.text = frame.text[:frame.pos] + first + rest + frame.text[frame.end:]
        return True

    def _command_ieee_heading(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        if not re.match(r"\s*\\(?:section|subsection|subsubsection)(?![A-Za-z])", raw):
            raise ParseError("IEEE raised heading requires an explicit section")
        # Splice into the same parse context so following content uses
        # that section as its parent, not a fresh recursive context.
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
        return True

    def _command_acm_classification(self, frame):
        start = skip_space(frame.text, frame.end)
        weight = None
        if frame.text[start:start + 1] == "[":
            weight, start = group(frame.text, start, "[", "]")
        raw, frame.end = group(frame.text, start)
        container = self.add("component", "classification", frame.current())
        self.parse(raw, container, frame.depth + 1)
        self.layout_metadata.append(dict(command=frame.name, weight=weight, raw=raw))

    def _command_ieee_publication_notice(self, frame):
        if frame.name == "IEEEpubid":
            raw, frame.end = group(frame.text, frame.end)
            if "copyright" in self.gatherer.macros:
                raise ParseError("Local IEEE publication notice glyph")
            frame.flush()
            notice = self.add("component","publication notice",frame.current())
            # Replace the exact kernel glyph token only, preserving
            # longer commands, escaped backslashes and literal text.
            probe = mask_root_inline_verbatim(mask_literals(raw))
            edits, cursor = [], 0
            while cursor < len(probe):
                if probe[cursor] != "\\":
                    cursor += 1
                    continue
                token, stop = command(probe, cursor)
                if token == "copyright":
                    edits.append((cursor, stop))
                cursor = stop
            display = raw
            for start, stop in reversed(edits):
                display = display[:start] + "\u00a9" + display[stop:]
            self.parse(display,notice,frame.depth+1)
            self.layout_metadata.append(dict(command=frame.name, arguments=[raw]))
        elif frame.name == "IEEEdisplaynontitleabstractindextext":
            # The existing IEEEtitleabstractindextext handler emits the
            # stored abstract once. Moving its display is layout only.
            if getattr(self, "_ieee_display_seen", False):
                raise ParseError("Repeated IEEE abstract display needs placement semantics")
            self._ieee_display_seen = True
            self.layout_metadata.append(dict(command=frame.name, stored_abstract_emitted_once=True))
        else:
            self.layout_metadata.append(dict(command=frame.name))

    def _command_revtex_classification(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        self.layout_metadata.append(dict(command=frame.name, arguments=[raw]))
        if raw.strip():
            frame.flush()
            container = self.add("component", "PACS classification", frame.current())
            self.parse(raw, container, frame.depth + 1)

    def _command_ieee_abstract(self, frame):
        # IEEEtran wraps abstract and index terms in one balanced group;
        # parse the inner content instead of discarding the wrapper.
        raw, frame.end = group(frame.text, frame.end)
        self.layout_metadata.append(dict(command=frame.name, arguments=[raw]))
        frame.flush()
        self.parse(raw, frame.current(), frame.depth + 1)

    def _command_iop_backmatter(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        frame.flush()
        if frame.depth == 0:
            frame.headings.clear()
        label = "funding" if frame.name == "funding" else "data availability"
        container = self.add("component", label, frame.current())
        self.layout_metadata.append(dict(command=frame.name, arguments=[raw]))
        self.parse(raw, container, frame.depth + 1)

    def _command_acknowledgments(self, frame):
        frame.flush()
        start = skip_space(frame.text, frame.end)
        declaration = (frame.name in {"acknowledgments", "acknowledgements"} and frame.text[start:start + 1] != "{"
                       and ((self.gatherer.document_class or "").startswith("revtex") or ((self.gatherer.document_class or "").startswith(("aastex", "ametsocV6")) or self.gatherer.document_class == "spie" or self.gatherer.packages & {"jheppub", "jcappub"})))
        if not declaration:
            raw, frame.end = group(frame.text, frame.end)
        if frame.depth == 0:
            # Backmatter is a peer division of the research sections.
            frame.headings.clear()
        frame.reference_section, frame.reference_rank = False, None
        container = self.add("component", "acknowledgments", frame.current())
        if declaration:
            # REVTeX's declaration starts a division; it does not take
            # the next token as an argument or consume later sections.
            frame.headings.append((LEVELS["section"], container))
        else:
            self.parse(raw, container, frame.depth + 1)

    def _command_aas_facilities(self, frame):
        frame.flush()
        raw, frame.end = group(frame.text, frame.end)
        container = self.add("component", frame.name, frame.current())
        self.parse(raw, container, frame.depth + 1)

    def _command_icml_notice(self, frame):
        start = skip_space(frame.text, frame.end)
        notice = None
        if frame.text[start:start + 1] == "{":
            notice, frame.end = group(frame.text, start)
            if notice.strip():
                frame.flush()
                container = self.add("component", "author notice", frame.current())
                self.icml_notice_depth += 1
                try:
                    self.parse(notice, container, frame.depth + 1)
                finally:
                    self.icml_notice_depth -= 1
        self.layout_metadata.append(dict(command=frame.name, notice=notice))
