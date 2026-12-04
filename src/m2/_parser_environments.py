"""Environment boundaries, provider validation and structured body dispatch."""
from __future__ import annotations

from ._parser_layout import ieee_list_layout
from ._parser_layout import literal_layout_glue
from ._parser_layout import literal_list_layout
from ._parser_specs import CONTAINERS
from ._parser_specs import DROP
from ._parser_specs import DROP_ARGUMENT
from ._parser_specs import FIGURE_ENVS
from ._parser_specs import FONT_SIZE_ENVS
from ._parser_specs import FORMATTING
from ._parser_specs import KEEP_COMMANDS
from ._parser_specs import LAYOUT_ONLY_ENVS
from ._parser_specs import LEVELS
from ._parser_specs import MATH_ENVS
from ._parser_specs import SIAM_ARTICLE_CLASSES
from ._parser_specs import ALGORITHM_FALLBACK_RE
from ._parser_specs import UNVERIFIED_ENV_REFUSED_RE
from ._parser_specs import UNVERIFIED_ENV_TABLE_RE
from .latex import ParseError
from .latex import box_options
from .latex import command
from .latex import environment
from .latex import group
from .latex import listing_options
from .latex import literal_abstract_alias_projection
from .latex import literal_abstract_redefinition
from .latex import literal_proof_redefinition
from .latex import mask_literals
from .latex import mask_root_inline_verbatim
from .latex import options
from .latex import skip_space
from .latex import splice_tokens
import re
import xml.etree.ElementTree as ET


class EnvironmentContent:
    def _begin_environment(self, frame):
        env, start = group(frame.text, frame.end)
        layout_override = self.gatherer.layout_environment_overrides.get(env)
        samepage = (env in {"samepage", "sloppy"} and env not in self.gatherer.local_environments
                    and not {env, "end" + env} & self.gatherer.macros.keys())
        if (env in self.gatherer.literal_abstract_environments
                and not literal_abstract_redefinition(
                    *self.gatherer.environment_definitions[env], self.gatherer.macros, self.gatherer.local_environments)):
            raise ParseError("Local command override in literal abstract replacement")
        if (env in self.gatherer.literal_proof_environments
                and not literal_proof_redefinition(
                    *self.gatherer.environment_definitions[env], self.gatherer.macros)):
            raise ParseError("Local command override in literal proof replacement")
        if (env == "proof" and self.gatherer.macros.get("proof", ())[:2] == (0, None)
                and self.gatherer.macros.get("endproof", ())[:2] == (0, None)):
            before = self.gatherer.macros["proof"][2]
            after = self.gatherer.macros["endproof"][2]
            if (re.fullmatch(r"\{\s*\\it\s+Proof\.\s*\}\s*\\ ", before)
                    and re.fullmatch(r"\\hfill\s*\$\s*\\Box\s*\$\s*\\par\s*\\vskip\s*"
                                     r"\d+(?:\.\d+)?mm\s*", after)
                    and not {"it", "hfill", "par", "vskip"} & self.gatherer.macros.keys()):
                layout_override = (before, after)
        if (env in FIGURE_ENVS | CONTAINERS | LAYOUT_ONLY_ENVS
                and (env in self.gatherer.local_environments
                     and env not in self.gatherer.environment_definitions
                     or {env, "end" + env} & self.gatherer.macros.keys())
                and layout_override is None):
            # Do not let a named built-in hide a local replacement body.
            raise ParseError("Unsupported environment: " + env)
        if not samepage and env not in {"CJK","CJK*","math"} | FONT_SIZE_ENVS | {"singlespace"}:
            frame.front_matter = False
            frame.flush()
        if env not in {"verbatim", "verbatim*", "lstlisting"}:
            start = skip_space(frame.text, start)
        optional_title = None
        if not samepage and env not in {"verbatim", "verbatim*"} | FONT_SIZE_ENVS | {"singlespace"} and frame.text[start:start + 1] == "[":
            optional_title, start = group(frame.text, start, "[", "]")
        if env in {"verbatim", "verbatim*", "lstlisting"}:
            closing = r"\end{" + env + "}"
            stop = frame.text.find(closing, start)
            if stop < 0:
                raise ParseError("Unclosed literal environment: " + env)
            raw, frame.end = frame.text[start:stop], stop + len(closing)
        else:
            raw, frame.end = environment(frame.text, start, env)
        if (getattr(self, "tolerant", False) and re.fullmatch(ALGORITHM_FALLBACK_RE, env)
                and not getattr(self, "_algorithm_fallback_active", False)):
            return self._environment_algorithm_fallback(frame, env, layout_override, optional_title, raw, samepage)
        return self._begin_environment_dispatch(frame, env, layout_override, optional_title, raw, samepage)

    def _environment_algorithm_fallback(self, frame, env, layout_override, optional_title, raw, samepage):
        """ADR-003: a pseudocode block the parser cannot read becomes ONE figure leaf.

        Algorithms are floats like figures; on a ParseError raised while rendering
        this environment, every node/edge/state change it made is rolled back and its
        exact source becomes a single ``figure`` leaf. Nothing is partially kept.
        """
        state = (len(self.nodes), len(self.edges), self.occurrences.copy(), len(self.warnings),
                 len(self.layout_metadata), self.unverified.copy(), dict(self.citation_labels),
                 self.pseudocode_depth, self.algorithm2e_depth, set(self.acronym_usage.used),
                 self.acronym_usage.count, frame.text, frame.end, list(frame.buffer))
        source = frame.text[frame.pos:frame.end]
        self._algorithm_fallback_active = True
        try:
            return self._begin_environment_dispatch(frame, env, layout_override, optional_title, raw, samepage)
        except ParseError as exc:
            (nodes, edges, self.occurrences, warnings, layout, self.unverified, labels,
             self.pseudocode_depth, self.algorithm2e_depth, used, count,
             frame.text, frame.end, buffer) = state
            del self.nodes[nodes:], self.edges[edges:], self.warnings[warnings:], self.layout_metadata[layout:]
            self.citation_labels.clear()
            self.citation_labels.update(labels)
            self.acronym_usage.used, self.acronym_usage.count = used, count
            frame.buffer[:] = buffer
            self.add("figure", source, frame.current(), literal=True)
            self.unverified["algorithm_as_figure:" + env] += 1
            self.warnings.append(f"ADR-003 algorithm kept as one figure leaf ({env}): {exc}")
            return None
        finally:
            self._algorithm_fallback_active = False

    def _begin_environment_dispatch(self, frame, env, layout_override, optional_title, raw, samepage):
        if frame.reference_section:
            pass
        elif env in {"verbatim", "verbatim*"}:
            if optional_title is not None:
                raise ParseError("Unsupported literal environment option")
            self.add("verbatim", r"\begin{" + env + "}" + raw + r"\end{" + env + "}", frame.current(), literal=True)
        elif env == "lstlisting" and "listings" in self.gatherer.packages:
            self._environment_lstlisting(frame, env, optional_title, raw)
        elif env in {"CJK","CJK*"} and self.gatherer.packages & {"CJK","CJKutf8"}:
            if self._environment_cjk(frame, env, optional_title, raw):
                return True
        elif env == "math":
            if env in self.gatherer.local_environments or optional_title is not None or "$" in raw or re.search(r"\\(?:begin|end)\b", raw):
                raise ParseError("Unsupported/local inline math environment")
            frame.buffer.append("$" + raw.strip() + "$")
            frame.front_matter = False
        elif env == "adjustwidth" and "changepage" in self.gatherer.packages:
            if self._environment_adjustwidth(frame, env, optional_title, raw):
                return True
        elif env == "displayquote" and "csquotes" in self.gatherer.packages:
            if env in self.gatherer.local_environments or optional_title is not None:
                raise ParseError("Unsupported displayquote attribution/options")
            quote = self.add("component", "quotation", frame.current())
            self.parse(raw, quote, frame.depth + 1)
        elif env == "framed" and "framed" in self.gatherer.packages:
            if env in self.gatherer.local_environments or optional_title is not None or self.gatherer.macros.keys() & {"FrameCommand", "MakeFramed", "FrameRestore"}:
                raise ParseError("Unsupported local framed setup")
            container = self.add("component", "framed", frame.current())
            self.parse(raw, container, frame.depth + 1)
        elif env in {"compactitem", "compactenum"} and "paralist" in self.gatherer.packages:
            if env in self.gatherer.local_environments or optional_title is not None:
                raise ParseError("Unsupported compact list options/local definition")
            container = self.add("itemize" if env == "compactitem" else "enumerate", env, frame.current())
            self.items(raw, container, frame.depth + 1)
        elif env == "tabularx" and self.gatherer.packages & {"tabularx", "ltablex", "xltabular"}:
            if env in self.gatherer.local_environments:
                raise ParseError("Locally redefined tabularx")
            # Giữ kích thước, column spec và mọi cell như đường tabular hiện có.
            self.add("figure", raw, frame.current())
        elif env in {"IEEEeqnarray", "IEEEeqnarray*"} and (
                self.gatherer.document_class in {"IEEEtran", "IEEEtai", "ieeecolor"}
                or "IEEEtrantools" in self.gatherer.packages):
            self._environment_ieeeeqnarray(frame, env, optional_title, raw)
        elif env == "mdframed" and "mdframed" in self.gatherer.packages:
            if env in self.gatherer.local_environments or optional_title is not None or not self.gatherer.mdframed_default_setup:
                raise ParseError("Unsupported mdframed setup/options/local definition")
            container=self.add("component",env,frame.current())
            self.parse(raw,container,frame.depth+1)
        elif env == "enumerate*" and "enumitem" in self.gatherer.packages and self.gatherer.enumitem_inline:
            self._environment_enumerate(frame, env, optional_title, raw)
        elif env == "@twocolumnfalse" and self.twocolumn_depth:
            if env in self.gatherer.local_environments or optional_title is not None:
                raise ParseError("Unsupported local column title wrapper")
            self.parse(raw,frame.current(),frame.depth+1)
        elif env == "quoting" and "quoting" in self.gatherer.packages:
            if env in self.gatherer.local_environments or optional_title is not None:
                raise ParseError("Unsupported/local quoting environment semantics")
            container = self.add("component", env, frame.current())
            self.parse(raw, container, frame.depth + 1)
        elif env == "highlights" and self.gatherer.document_class in {"elsarticle", "cas-sc", "cas-dc"}:
            if env in self.gatherer.local_environments or optional_title is not None:
                raise ParseError("Unsupported/local highlights semantics")
            container = self.add("component", env, frame.current())
            self.items(raw, container, frame.depth + 1)
        elif env == "graphicalabstract" and self.gatherer.document_class == "elsarticle":
            if env in self.gatherer.local_environments or optional_title is not None:
                raise ParseError("Unsupported/local graphical abstract semantics")
            container = self.add("component", env, frame.current())
            self.parse(raw, container, frame.depth + 1)  # Keep text and figure nodes.
        elif env in {"sidewaystable", "sidewaystable*"} and ("rotating" in self.gatherer.packages or self.gatherer.document_class == "sn-jnl"):
            if env in self.gatherer.local_environments:
                raise ParseError("Locally redefined sideways table")
            if optional_title is not None and not re.fullmatch(r"[!htbpH ]*", optional_title):
                raise ParseError("Unsupported sideways table placement")
            self.layout_metadata.append(dict(environment=env, placement=optional_title))
            self.add("figure", raw, frame.current())  # Same raw table semantics as table.
        elif env == "tcolorbox" and "tcolorbox" in self.gatherer.packages:
            self._environment_tcolorbox(frame, env, optional_title, raw)
        elif env in {"AMS", "MSCcodes"} and self.gatherer.document_class in SIAM_ARTICLE_CLASSES:
            if (optional_title is not None or env in self.gatherer.local_environments
                    or {env, "end" + env} & self.gatherer.macros.keys()):
                raise ParseError("Unsupported/local AMS classification environment")
            container = self.add("component", "AMS subject classification", frame.current())
            self.parse(raw, container, frame.depth + 1)
        elif env in {"IEEEbiography", "IEEEbiographynophoto"} and self.gatherer.document_class == "IEEEtran":
            if env in self.gatherer.local_environments or env == "IEEEbiographynophoto" and optional_title is not None:
                raise ParseError("Unsupported/local IEEE biography semantics")
            person, cursor = group(raw, 0)  # Never guess a missing mandatory name.
            container = self.add("component", "biography: " + person, frame.current())
            self.layout_metadata.append(dict(environment=env, person=person, picture=optional_title))
            self.parse(raw[cursor:], container, frame.depth + 1)
        elif env in self.gatherer.environment_definitions:
            self._environment_source_defined(frame, env, optional_title, raw)
        elif samepage:
            # Kernel penalties only: splice in the same parse context so
            # sentence boundaries and headings survive beyond the wrapper.
            self.layout_metadata.append(dict(environment=env))
            frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
            return True
        elif env in {"list", "trivlist"}:
            self._environment_list(frame, env, optional_title, raw)
        elif env in {"IEEEdescription", "IEEEitemize", "IEEEenumerate"} and (
                self.gatherer.document_class in {"IEEEtran", "IEEEtai", "ieeecolor"}
                or "IEEEtrantools" in self.gatherer.packages):
            if env in self.gatherer.local_environments or {env, "end" + env} & self.gatherer.macros.keys():
                raise ParseError("Locally redefined IEEE list requires execution semantics")
            ieee_list_layout(optional_title or "", self.gatherer)
            container = self.add({"IEEEdescription":"description", "IEEEitemize":"itemize", "IEEEenumerate":"enumerate"}[env], env, frame.current())
            self.layout_metadata.append(dict(environment=env, setup=optional_title))
            self.items(raw, container, frame.depth + 1)
        elif env in {"dmath", "dmath*", "dgroup", "dgroup*"} and "breqn" in self.gatherer.packages:
            self._environment_breqn(frame, env, optional_title, raw)
        elif env == "restatable":
            self._environment_restatable(frame, env, optional_title, raw)
        elif env == "teaserfigure" and self.gatherer.document_class == "acmart":
            if env in self.gatherer.local_environments or optional_title is not None:
                raise ParseError("Unsupported/local ACM teaserfigure semantics")
            self.add("figure", raw, frame.current())
        elif env == "acknowledgement" and self.gatherer.document_class == "aa":
            if env in self.gatherer.local_environments or optional_title is not None:
                raise ParseError("Unsupported/local A&A acknowledgement semantics")
            if frame.depth == 0:
                frame.headings.clear()
            container = self.add("component", env, frame.current())
            self.parse(raw, container, frame.depth + 1)
        elif env in {"small", "footnotesize", "scriptsize", "normalsize", "titlepage", "NoHyper"}:
            if optional_title is not None:
                raise ParseError("Unexpected option on layout environment: " + env)
            self.parse(raw, frame.current(), frame.depth + 1)
        elif env in {"spacing", "multicols", "multicols*", "strip"}:
            self._environment_spacing(frame, env, optional_title, raw)
        elif env in {"flalign", "flalign*"}:
            if (not self.gatherer.packages & {"amsmath", "mathtools"}
                    or env in self.gatherer.local_environments or optional_title is not None):
                raise ParseError("Unverified/local flalign environment")
            self.add("block_formula", r"\begin{equation}\begin{aligned}" + raw.strip()
                     + r"\end{aligned}\end{equation}", frame.current())
        elif env == "minipage":
            # Vertical alignment, optional height/inner alignment and
            # width affect layout; every character of its body survives.
            cursor = options(raw, 0)
            cursor = options(raw, cursor)
            width, cursor = group(raw, cursor)
            self.layout_metadata.append(dict(environment=env, width=width, alignment=optional_title))
            self.parse(raw[cursor:], frame.current(), frame.depth + 1)
        elif env == "widetext" and (self.gatherer.document_class or "").startswith("revtex"):
            self.parse(raw, frame.current(), frame.depth + 1)
        elif env in {"wrapfigure", "wraptable"} and "wrapfig" in self.gatherer.packages:
            # Both wrapfig floats share placement, optional overhang and
            # width arguments; retain the full float source as one leaf.
            _, cursor = group(raw, 0)  # placement
            cursor = options(raw, cursor)  # overhang
            _, cursor = group(raw, cursor)  # width
            self.add("figure", frame.text[frame.pos:frame.end], frame.current())
        elif env == "links" and any(p.startswith("aaai") for p in self.gatherer.packages):
            if optional_title is not None:
                raise ParseError("Unsupported links option")
            container = self.add("component", "links", frame.current())
            self.parse(raw, container, frame.depth + 1)
        elif env == "icmlauthorlist" and any(p.startswith("icml") for p in self.gatherer.packages):
            self._environment_icmlauthorlist(frame, env, optional_title, raw)
        elif env == "indented" and self.gatherer.document_class == "iopart":
            container = self.add("component", env, frame.current())
            self.items(raw, container, frame.depth + 1)
        elif env == "biographywithpic" and self.gatherer.document_class == "IEEEAerospaceCLS":
            person, cursor = group(raw, 0)
            picture, cursor = group(raw, cursor)
            container = self.add("component", "biography: " + person, frame.current())
            self.layout_metadata.append(dict(environment=env, person=person, picture=picture))
            self.parse(raw[cursor:], container, frame.depth + 1)
        elif env == "aug" and self.gatherer.document_class == "imsart":
            if (optional_title is not None or env in self.gatherer.local_environments
                    or {env, "end" + env} & self.gatherer.macros.keys()):
                raise ParseError("Unsupported/local IMS aug semantics")
            self.ims_aug(raw, self.add("component", "aug", frame.current()), frame.depth + 1)
        elif env == "frontmatter":
            if optional_title is not None or env in self.gatherer.local_environments:
                raise ParseError("Unsupported/local frontmatter environment semantics")
            container = self.add("component", "frontmatter", frame.current())
            self.frontmatter(raw, container, frame.depth + 1)
        elif (env == "backmatter" and self.gatherer.document_class in
              {"opticajnl", "optica-article", "osa-article"}):
            self._environment_backmatter(frame, env, optional_title, raw)
        elif (env == "ack" and (self.gatherer.document_class in {"ecai", "ifacconf"}
                  or any(re.fullmatch(r"(?:neurips|nips)_\d{4}", p) for p in self.gatherer.packages))
              or env == "acknowledgement" and self.gatherer.document_class in {"achemso", "cup-journal"}):
            if optional_title is not None or env in self.gatherer.local_environments:
                raise ParseError("Unsupported/local acknowledgment environment")
            container = self.add("component", "acknowledgments", frame.current())
            self.parse(raw, container, frame.depth + 1)
        elif (env == "suppinfo" and self.gatherer.document_class == "achemso"
              or env == "Practitionernotes" and self.gatherer.document_class == "wiley-article"):
            if optional_title is not None or env in self.gatherer.local_environments:
                raise ParseError("Unsupported/local template content environment: " + env)
            container = self.add("component", env, frame.current())
            self.parse(raw, container, frame.depth + 1)
        elif env == "funding" and self.gatherer.document_class == "imsart":
            if self._environment_funding(frame, env, optional_title, raw):
                return True
        elif env == "keyword" and self.gatherer.document_class == "imsart":
            self._environment_keyword(frame, env, optional_title, raw)
        elif (env == "IEEEkeywords" and self.gatherer.document_class in {"IEEEtran", "IEEEtai", "ieeecolor"}
              or env in {"keyword", "keywords"} and (
              self.gatherer.document_class in {"elsarticle", "IEEEtran", "ceurart", "mnras", "cas-dc", "cas-sc", "interact", "l4dc2025", "autart", "imsart", "siamltex", "siamart1116", "JFM-FLM_Au", "ifacconf"}
              or env == "keywords" and (
                  self.gatherer.packages & {"spconf", "jmlr2e"}
                  or self.gatherer.document_class == "jmlr"
                  or self.gatherer.document_class in SIAM_ARTICLE_CLASSES))):
            self._environment_ieeekeywords(frame, env, optional_title, raw)
        elif (env in {"algorithm", "algorithm*"} or env == "algorithm2e" and self.gatherer.algorithm2e_alias) and "algorithm2e" in self.gatherer.packages and not re.search(r"\\begin\s*\{algorithmic\}", raw):
            self._environment_algorithm2e(frame, env, raw)
        elif env == "sloppypar":
            if env in self.gatherer.local_environments:
                raise ParseError("Locally redefined sloppypar requires environment semantics")
            # Standard paragraph line-breaking tolerance, not a
            # semantic component. Keep all text under its real parent.
            self.parse(raw, frame.current(), frame.depth + 1)
        elif env == "IEEEkeywords" and self.gatherer.document_class in {"IEEEtran", "ieeetran", "IEEEtai", "ieeecolor"}:
            if optional_title is not None:
                raise ParseError("Unsupported optional argument on " + env)
            if env in self.gatherer.local_environments:
                raise ParseError("Locally redefined IEEEkeywords requires environment semantics")
            container = self.add("component", "keywords", frame.current())
            self.parse(raw, container, frame.depth + 1)
        elif env == "subequations" and (self.gatherer.packages & {"amsmath", "mathtools"}
                or self.gatherer.document_class in {"acmart", "amsart", "amsproc", "amsbook", "jmlr", "siamart171218", "siamart220329"}
                or (self.gatherer.document_class or "").startswith("revtex")):
            if optional_title is not None:
                raise ParseError("Unsupported optional argument on " + env)
            if env in self.gatherer.local_environments:
                raise ParseError("Locally redefined subequations requires environment semantics")
            container = self.add("component", env, frame.current())
            self.parse(raw, container, frame.depth + 1)
        elif env == "CCSXML" and self.gatherer.document_class == "acmart":
            self._environment_ccsxml(frame, env, optional_title, raw)
        elif env == "empheq" and "empheq" in self.gatherer.packages:
            self._environment_empheq(frame, env, optional_title, raw)
        elif env in MATH_ENVS:
            self.add("block_formula", r"\begin{equation}" + _equation_body(env, raw).strip()
                     + r"\end{equation}", frame.current())
        elif (env in {"deluxetable", "deluxetable*"}
              and (self.gatherer.document_class or "").startswith("aastex")):
            if env in self.gatherer.local_environments:
                raise ParseError("Locally redefined AASTeX table requires environment semantics")
            # Like tabular/longtable, one table leaf retains its full
            # alignment, caption, cells, notes and citation commands.
            self.add("figure", raw, frame.current())
        elif env == "threeparttable" and "threeparttable" in self.gatherer.packages:
            self._environment_threeparttable(frame, env, optional_title, raw)
        elif (env in {"sidewaysfigure", "sidewaysfigure*"}
              and "rotating" in self.gatherer.packages):
            self._environment_rotating(frame, env, optional_title, raw)
        elif env == "tocentry" and self.gatherer.document_class == "achemso":
            self._environment_tocentry(frame, env, optional_title, raw)
        elif env == "longtable*" and "longtable" in self.gatherer.packages and self.gatherer.packages & {"ltcaption", "caption"}:
            self._environment_longtable(frame, env, optional_title, raw)
        elif env in FIGURE_ENVS:
            self.add("figure", raw, frame.current(), acronym_float=env in {"figure", "figure*", "table", "table*", "SCfigure"})
        elif env == "inparaenum" and "paralist" in self.gatherer.packages:
            self._environment_inparaenum(frame, env, optional_title, raw)
        elif env in {"itemize", "enumerate", "description"}:
            list_id = self.add(env, env, frame.current())
            self.items(raw, list_id, frame.depth + 1)
        elif env == "algorithmic":
            container = self.add("component", env, frame.current())
            self.algorithmic(raw, container, frame.depth + 1)
        elif env == "credits" and self.gatherer.document_class == "llncs":
            self._environment_credits(frame, env, optional_title, raw)
        elif env == "algorithm*" and self.gatherer.packages & {"algorithm", "algorithm2e"}:
            if env in self.gatherer.local_environments:
                raise ParseError("Locally redefined algorithm* requires environment semantics")
            container = self.add("component", env, frame.current())
            self.parse(raw, container, frame.depth + 1)
        elif (env == "nolinenumbers" and env not in self.gatherer.local_environments
              and (self.gatherer.packages & {"lineno", "linenoaa"}
                   or (self.gatherer.document_class or "").startswith("aastex"))):
            # The scoped environment changes line numbering only.
            # Reparse all content, including abstract/math/citations.
            self.layout_metadata.append(dict(environment=env))
            self.parse(raw, frame.current(), frame.depth + 1)
        elif (env in FONT_SIZE_ENVS | {"singlespace"}
              and not {env, "end" + env} & self.gatherer.macros.keys()):
            if env == "singlespace" and "setspace" not in self.gatherer.packages:
                raise ParseError("Unsupported singlespace provider")
            self.layout_metadata.append(dict(environment=env))
            frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw), frame.end)
            return True
        elif (env == "landscape" and self.gatherer.packages & {"lscape", "pdflscape"}
              and env not in self.gatherer.local_environments):
            self.layout_metadata.append(dict(environment=env))
            self.parse(raw, frame.current(), frame.depth + 1)
        elif (env == "IEEEproof" and self.gatherer.document_class in {"IEEEtran", "IEEEtai", "ieeecolor"}
              and env not in self.gatherer.local_environments):
            container = self.add("component", "proof", frame.current())
            if optional_title is not None:
                self.parse(optional_title, container, frame.depth + 1)
            self.parse(raw, container, frame.depth + 1)
        elif (env == "subequations" and self.gatherer.packages & {"amsmath", "mathtools"}
              and env not in self.gatherer.local_environments):
            if optional_title is not None:
                raise ParseError("Unsupported subequations options")
            container = self.add("component", env, frame.current())
            self.parse(raw, container, frame.depth + 1)
        elif env in {"defn", "thm", "lem", "pf", "rem"} and self.gatherer.document_class == "ifacconf":
            if env in self.gatherer.local_environments:
                raise ParseError("Locally redefined IFAC theorem/proof environment")
            container = self.add("component", {"defn":"definition", "thm":"theorem", "lem":"lemma", "pf":"proof", "rem":"remark"}[env], frame.current())
            if optional_title is not None:
                self.parse(optional_title, container, frame.depth + 1)
            self.parse(raw, container, frame.depth + 1)
        elif env in CONTAINERS - {"keywords"} or env in self.gatherer.theorems:
            self._environment_container(frame, env, layout_override, optional_title, raw)
        else:
            self._environment_unverified(frame, env, optional_title, raw)

    def _environment_unverified(self, frame, env, optional_title, raw):
        """ADR-003: an uninterpreted environment keeps its content instead of refusing the version.

        A source-defined environment (its definition may inject or hide text), and one
        that holds code or display mathematics, still refuse. A table/picture-like
        environment becomes one figure leaf with its exact source. Any other becomes a
        ``component`` branch named after the environment whose body is parsed as prose.
        """
        if (not self.tolerant or env in self.gatherer.local_environments
                or {env, "end" + env} & self.gatherer.macros.keys()
                or re.search(UNVERIFIED_ENV_REFUSED_RE, env)):
            raise ParseError(f"Unsupported environment: {env}")
        if re.search(UNVERIFIED_ENV_TABLE_RE, env):
            self.add("figure", frame.text[frame.pos:frame.end], frame.current())
            self.unverified["figure_env:" + env] += 1
            self.warnings.append("ADR-003 uninterpreted table/picture environment kept as figure: " + env)
            return
        container = self.add("component", env, frame.current())
        if optional_title is not None:
            self.parse(optional_title, container, frame.depth + 1)
        self.parse(raw, container, frame.depth + 1)
        self.unverified["component_env:" + env] += 1
        self.warnings.append("ADR-003 uninterpreted environment parsed as component: " + env)


    def _environment_tcolorbox(self, frame, env, optional_title, raw):
        # Only text title and explicit presentation keys. Hooks,
        # overlays and arbitrary key execution remain unsupported.
        if env in self.gatherer.local_environments:
            raise ParseError("Locally redefined tcolorbox requires environment semantics")
        title = None
        style_options_seen = 0
        def resolve_box(raw_options, chain=()):
            nonlocal style_options_seen
            if len(chain) > 12:
                raise ParseError("tcolorbox style recursion limit")
            for key,value in box_options(raw_options):
                style_options_seen += 1
                if style_options_seen > 1024:
                    raise ParseError("tcolorbox style expansion limit")
                if value is None and key in self.gatherer.box_styles:
                    if key in chain:
                        raise ParseError("tcolorbox style cycle: " + key)
                    yield from resolve_box(self.gatherer.box_styles[key], (*chain,key))
                else:
                    yield key,value
        global_options = self.gatherer.box_styles.get("@global", [])
        for key,value in [*global_options, *resolve_box(optional_title or "")]:
            if key == "title" and value is not None:
                if title is not None:
                    raise ParseError("Duplicate tcolorbox title")
                title = value
            elif key in {"enhanced", "breakable", "center", "sharp corners"} and value is None:
                pass
            elif key in {"fonttitle", "fontupper", "fontlower"} and value is not None:
                if self.gatherer.macros.keys() & set(re.findall(r"\\([A-Za-z]+)",value)):
                    raise ParseError("Locally redefined tcolorbox font: " + key)
                cursor = 0
                while (cursor := skip_space(value, cursor)) < len(value):
                    if value[cursor] != "\\":
                        raise ParseError("Unsupported tcolorbox font: " + key)
                    token, cursor = command(value, cursor)
                    if token == "color" and self.gatherer.packages & {"color", "xcolor"}:
                        color, cursor = group(value, cursor)
                        if not re.fullmatch(r"[A-Za-z0-9!._:-]+", color):
                            raise ParseError("Unsupported dynamic tcolorbox font color")
                    elif token not in {"bfseries", "ttfamily", "itshape", "small", "footnotesize", "scriptsize", "normalfont"}:
                        raise ParseError("Unsupported tcolorbox font: " + key)
            elif key == "width" and value is not None:
                if self.gatherer.macros.keys() & set(re.findall(r"\\([A-Za-z]+)",value)):
                    raise ParseError("Locally redefined tcolorbox width")
                if not re.fullmatch(r"[0-9.]*\\(?:textwidth|linewidth|columnwidth)|[0-9.]+(?:pt|cm|mm|em|ex)",value):
                    raise ParseError("Unsupported tcolorbox width")
            elif key == "boxsep" and value is not None and re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:pt|cm|mm|em|ex|in|bp|pc|sp)", value):
                pass  # Literal interior padding, with no content hook.
            elif key in {"colback", "colframe", "coltitle", "colbacktitle", "boxrule", "arc", "left", "right", "top", "bottom", "rounded corners"} and value is not None and re.fullmatch(r"[A-Za-z0-9!._ -]+",value):
                pass
            else:
                raise ParseError("Unsupported tcolorbox key: " + key)
        self.layout_metadata.append(dict(environment=env, options=optional_title))
        container = self.add("component", env, frame.current())
        if title is not None:
            heading = self.add("component", "box title", container)
            self.parse(title, heading, frame.depth + 1)
        self.parse(raw, container, frame.depth + 1)

    def _environment_source_defined(self, frame, env, optional_title, raw):
        argc, default, before, after = self.gatherer.environment_definitions[env]
        values = []
        if default is not None:
            values.append(optional_title if optional_title is not None else default)
        elif optional_title is not None:
            raise ParseError("Unexpected option on source-defined environment: " + env)
        cursor = 0
        for _ in range(argc - len(values)):
            value, cursor = group(raw, cursor)
            values.append(value)
        for i, value in reversed(list(enumerate(values, 1))):
            before = before.replace("#" + str(i), value)
            after = after.replace("#" + str(i), value)
        container = self.add("component", env, frame.current())
        self.layout_metadata.append(dict(environment=env, source_begin=before, source_end=after))
        if env in self.gatherer.literal_abstract_environments:
            before = literal_abstract_alias_projection(before)
            after = literal_abstract_alias_projection(after)
        self.parse(before + "\n" + raw[cursor:] + "\n" + after, container, frame.depth + 1)

    def _environment_restatable(self, frame, env, optional_title, raw):
        if env in self.gatherer.local_environments or "thm-restate" not in self.gatherer.packages:
            raise ParseError("Unverified restatable package/environment declaration")
        theorem, cursor = group(raw, 0)
        replay, cursor = group(raw, cursor)
        if theorem not in self.gatherer.theorems:
            raise ParseError("Unregistered restatable theorem: " + theorem)
        reserved = set(LEVELS) | DROP | DROP_ARGUMENT | KEEP_COMMANDS | FORMATTING | {
            "begin", "end", "documentclass", "input", "include", "cite", "newcommand", "bibliography"}
        if (not re.fullmatch(r"[A-Za-z]{1,64}", replay) or replay in reserved
                or replay in self.gatherer.macros or replay in self.restatements):
            raise ParseError("Unsafe/duplicate restatable replay name: " + replay)
        statement = raw[cursor:]
        self.restatements[replay] = (theorem, optional_title, statement)
        container = self.add("component", theorem, frame.current())
        self.layout_metadata.append(dict(environment=env, theorem=theorem, replay=replay,
                                         heading=optional_title, body=statement))
        if optional_title:
            self.parse(optional_title, container, frame.depth + 1)
        self.parse(statement, container, frame.depth + 1)

    def _environment_spacing(self, frame, env, optional_title, raw):
        required = "setspace" if env == "spacing" else "cuted" if env == "strip" else "multicol"
        if required not in self.gatherer.packages or env in self.gatherer.local_environments:
            raise ParseError("Unverified/local layout environment: " + env)
        cursor, values = 0, []
        if env == "spacing":
            if optional_title is not None:
                raise ParseError("Unsupported spacing optional argument")
            factor, cursor = group(raw, cursor)
            if not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", factor.strip()) or not 0 < float(factor) <= 10:
                raise ParseError("Unsupported nonliteral spacing factor")
            values.append(factor)
        elif env.startswith("multicols"):
            if optional_title is not None:
                raise ParseError("Column count must precede multicols optional heading")
            count, cursor = group(raw, cursor)
            if not count.strip().isdigit() or not 2 <= int(count) <= 20:
                raise ParseError("Unsupported nonliteral multicols count")
            values.append(count)
            cursor = skip_space(raw, cursor)
            if raw[cursor:cursor + 1] == "[":
                heading, cursor = group(raw, cursor, "[", "]")
                self.parse(heading, frame.current(), frame.depth + 1)
                cursor = skip_space(raw, cursor)
                if raw[cursor:cursor + 1] == "[":
                    prespace, cursor = group(raw, cursor, "[", "]")
                    if not re.fullmatch(r"[+-]?[0-9.]+(?:pt|em|ex|mm|cm|in)", prespace.strip()):
                        raise ParseError("Unsupported multicols prespace")
                    values.append(prespace)
        elif optional_title is not None:
            raise ParseError("Unsupported strip optional argument")
        self.layout_metadata.append(dict(environment=env, arguments=values))
        self.parse(raw[cursor:], frame.current(), frame.depth + 1)

    def _environment_backmatter(self, frame, env, optional_title, raw):
        if (optional_title is not None or env in self.gatherer.local_environments
                or {env, "end" + env, "bmsection"} & self.gatherer.macros.keys()):
            raise ParseError("Unsupported/local Optica backmatter semantics")
        # A peer division of the article, containing real prose,
        # lists and headings; never a block to discard.
        if frame.depth == 0:
            frame.headings.clear()
        container = self.add("component", env, frame.current())
        self.optica_backmatter_depth += 1
        try:
            self.parse(raw, container, frame.depth + 1)
        finally:
            self.optica_backmatter_depth -= 1

    def _environment_keyword(self, frame, env, optional_title, raw):
        if (env in self.gatherer.local_environments
                or {env, "end" + env, "sep"} & self.gatherer.macros.keys()):
            raise ParseError("Unsupported/local IMS keyword semantics")
        config = listing_options(optional_title or "")
        classification = config.get("class", "KWD")
        if set(config) - {"class"} or classification not in {"KWD", "AMS", "MSC", "MSC2010", "MSC2020"}:
            raise ParseError("Unsupported/dynamic IMS keyword class")
        self.layout_metadata.append(dict(environment=env, classification=classification,
                                         options=optional_title, raw=raw))
        container = self.add("component", "keywords", frame.current())
        self.ims_keyword_stack.append(True)
        try:
            self.parse(raw, container, frame.depth + 1)
        finally:
            self.ims_keyword_stack.pop()

    def _environment_empheq(self, frame, env, optional_title, raw):
        if env in self.gatherer.local_environments:
            raise ParseError("Locally redefined empheq")
        equation_env, cursor = group(raw, 0)
        if equation_env not in {"equation", "equation*", "align", "align*", "gather", "gather*"}:
            raise ParseError("Unsupported empheq equation environment")
        decoration = (optional_title or "").strip()
        if decoration not in {"", r"box=\fbox", r"left=\empheqlbrace"}:
            raise ParseError("Unsupported empheq decoration")
        if (decoration == r"box=\fbox" and "fbox" in self.gatherer.macros
                or decoration == r"left=\empheqlbrace" and "empheqlbrace" in self.gatherer.macros):
            raise ParseError("Locally redefined empheq decoration")
        formula = raw[cursor:].strip()
        aligned = equation_env.rstrip("*") in {"align", "gather"}
        if aligned:
            wrapper = "aligned" if equation_env.startswith("align") else "gathered"
            formula = r"\begin{" + wrapper + "}" + formula + r"\end{" + wrapper + "}"
        if decoration == r"left=\empheqlbrace":
            formula = r"\left\{" + formula + r"\right."
        self.layout_metadata.append(dict(environment=env, equation_environment=equation_env, decoration=decoration))
        self.add("block_formula", r"\begin{equation}" + formula + r"\end{equation}", frame.current())

    def _environment_longtable(self, frame, env, optional_title, raw):
        if (env in self.gatherer.local_environments or {env, "end" + env} & self.gatherer.macros.keys()
                or optional_title is not None and optional_title.strip() not in {"l", "c", "r"}):
            raise ParseError("Unsupported/local longtable* semantics")
        group(raw, 0)  # Mandatory balanced column specification.
        probe = mask_root_inline_verbatim(mask_literals(raw))
        cursor = 0
        while cursor < len(probe):
            if probe[cursor] != "\\":
                cursor += 1
                continue
            token, cursor = command(probe, cursor)
            if token == "caption" and probe[skip_space(probe, cursor):skip_space(probe, cursor) + 1] != "*":
                raise ParseError("Numbered caption is invalid in ltcaption longtable*")
        self.layout_metadata.append(dict(environment=env, placement=optional_title))
        self.add("figure", raw, frame.current())

    def _environment_container(self, frame, env, layout_override, optional_title, raw):
        if env in {"appendices", "appendix"} and frame.depth == 0:
            # An explicit appendix division is not a child of the
            # last main-text section (e.g. Springer Declarations).
            frame.headings.clear()
        container = self.add("component", env, frame.current())
        if layout_override is not None:
            self.layout_metadata.append(dict(environment=env, source_begin=layout_override[0],
                                             source_end=layout_override[1], literal_layout_override=True))
            if env == "proof":
                # Preserve the explicitly written end-of-proof math
                # marker as well as the proof's scientific content.
                raw += r" $\Box$"
        # Optional theorem/proof headings contain visible prose and
        # citations; unlike float placement, they are not layout.
        if optional_title is not None and (env == "proof" or env in self.gatherer.theorems):
            self.parse(optional_title, container, frame.depth + 1)
        if ((env == "proof" or env in self.gatherer.theorems)
                and ("amsthm" in self.gatherer.packages
                     or self.gatherer.document_class in {"amsart", "amsproc", "amsbook"})
                and env not in self.gatherer.local_environments):
            self.items(raw, container, frame.depth + 1, allow_prefix=True)
        else:
            self.parse(raw, container, frame.depth + 1)

    def _environment_lstlisting(self, frame, env, optional_title, raw):
        if env in self.gatherer.local_environments:
            raise ParseError("Locally redefined lstlisting requires environment semantics")
        config = self.listing_config(optional_title)
        self.layout_metadata.append(dict(environment=env, options=config, raw_options=optional_title))
        container = self.add("component", "code listing", frame.current())
        for key in ("caption", "title"):
            if config.get(key):
                caption = self.add("component", key, container)
                self.parse(config[key], caption, frame.depth + 1)
        self.add("verbatim", r"\begin{lstlisting}" + raw + r"\end{lstlisting}", container, literal=True)

    def _environment_cjk(self, frame, env, optional_title, raw):
        if env in self.gatherer.local_environments or optional_title is not None:
            raise ParseError("Unsupported/local CJK environment")
        encoding,cursor=group(raw,0);family,cursor=group(raw,cursor)
        if encoding!="UTF8" or not re.fullmatch(r"[A-Za-z0-9_-]+",family):
            raise ParseError("Unsupported CJK encoding/font")
        if any(not enc.startswith("utf-8") for fname, enc in self.gatherer.encoding.items()
               if not fname.lower().endswith(".bbl")):
            raise ParseError("CJK UTF8 requires verified UTF-8 source")
        self.layout_metadata.append(dict(environment=env,encoding=encoding,family=family))
        frame.text=splice_tokens(frame.text,frame.pos,raw[cursor:],frame.end)
        return True

    def _environment_adjustwidth(self, frame, env, optional_title, raw):
        if env in self.gatherer.local_environments or optional_title is not None:
            raise ParseError("Unsupported adjustwidth options/local definition")
        left, cursor = group(raw, 0)
        right, cursor = group(raw, cursor)
        if not all(literal_layout_glue(x) for x in (left, right)):
            raise ParseError("Unsupported dynamic adjustwidth margins")
        self.layout_metadata.append(dict(environment=env, left=left, right=right))
        frame.text = splice_tokens(frame.text, frame.pos, frame.scoped(raw[cursor:] + "\n\n"), frame.end)
        return True

    def _environment_ieeeeqnarray(self, frame, env, optional_title, raw):
        if env in self.gatherer.local_environments or optional_title is not None:
            raise ParseError("Unsupported IEEEeqnarray options/local definition")
        columns, cursor = group(raw, 0)
        if columns not in {"rCl", "rcl"}:
            raise ParseError("Unsupported IEEEeqnarray column specification")
        self.layout_metadata.append(dict(environment=env, columns=columns))
        self.add("block_formula", r"\begin{equation}\begin{aligned}" + raw[cursor:].strip() + r"\end{aligned}\end{equation}", frame.current())

    def _environment_enumerate(self, frame, env, optional_title, raw):
        if env in self.gatherer.local_environments:
            raise ParseError("Locally redefined inline enumerate")
        if optional_title is not None and not re.fullmatch(r"\s*label\s*=\s*\(\\(?:roman|alph|arabic)\*\)\s*",optional_title):
            raise ParseError("Unsupported inline enumeration options")
        container=self.add("enumerate","enumerate*",frame.current())
        self.layout_metadata.append(dict(environment=env,options=optional_title))
        self.items(raw,container,frame.depth+1)

    def _environment_list(self, frame, env, optional_title, raw):
        if env in self.gatherer.local_environments or {env, "end" + env} & self.gatherer.macros.keys() or optional_title is not None:
            raise ParseError("Unverified/local kernel list semantics: " + env)
        cursor, setup = 0, []
        if env == "list":
            label, cursor = group(raw, cursor)
            settings, cursor = group(raw, cursor)
            if label.strip():
                raise ParseError("Nonempty kernel list label requires label rendering semantics")
            setup = literal_list_layout(settings, self.gatherer)
        container = self.add("description", env, frame.current())
        self.layout_metadata.append(dict(environment=env, setup=setup))
        self.items(raw[cursor:], container, frame.depth + 1)

    def _environment_breqn(self, frame, env, optional_title, raw):
        if (env in self.gatherer.local_environments or {env, "end" + env} & self.gatherer.macros.keys()
                or optional_title is not None):
            raise ParseError("Unsupported/local breqn environment semantics: " + env)
        if re.search(r"\\(?:condition|dsuspend|enddsuspend|dintertext)\b", raw):
            raise ParseError("Breqn content command requires dedicated interpretation")
        self.layout_metadata.append(dict(environment=env))
        if env.startswith("dgroup"):
            container = self.add("component", env, frame.current())
            self.parse(raw, container, frame.depth + 1)
        else:
            self.add("block_formula", r"\begin{equation}" + raw.strip() + r"\end{equation}", frame.current())

    def _environment_icmlauthorlist(self, frame, env, optional_title, raw):
        if optional_title is not None:
            raise ParseError("Unsupported ICML author list option")
        cursor, authors = 0, []
        while (cursor := skip_space(raw, cursor)) < len(raw):
            token, cursor = command(raw, cursor)
            if token != "icmlauthor":
                raise ParseError("Unsupported ICML author-list command: " + token)
            author, cursor = group(raw, cursor)
            indices, cursor = group(raw, cursor)
            authors.append(dict(author=author, indices=indices))
        self.layout_metadata.append(dict(environment=env, authors=authors))

    def _environment_funding(self, frame, env, optional_title, raw):
        if (optional_title is not None or env in self.gatherer.local_environments
                or "acks" in self.gatherer.local_environments
                or {"funding", "endfunding", "fundingname", "acks", "endacks"} & self.gatherer.macros.keys()):
            raise ParseError("Unsupported/local IMS funding semantics")
        # IMS funding delegates to acks with the Funding heading;
        # keep the prose and its section relationship, not a drop.
        self.layout_metadata.append(dict(environment=env, provider="imsart", raw=raw))
        frame.text = splice_tokens(frame.text, frame.pos, "\\section*{Funding}" + raw + "\\par ", frame.end)
        return True

    def _environment_ieeekeywords(self, frame, env, optional_title, raw):
        if optional_title is not None:
            raise ParseError("Unsupported keyword environment optional argument: " + env)
        if env in self.gatherer.local_environments:
            raise ParseError("Unsupported/local keyword environment semantics: " + env)
        if env == "IEEEkeywords" and {env, "end" + env} & self.gatherer.macros.keys():
            raise ParseError("Locally redefined IEEE keyword environment")
        container = self.add("component", "keywords", frame.current())
        self.keyword_depth += 1
        try:
            self.parse(raw, container, frame.depth + 1)
        finally:
            self.keyword_depth -= 1

    def _environment_algorithm2e(self, frame, env, raw):
        container = self.add("component", env, frame.current())
        saved = (self.algorithm_keywords.copy(), self.algorithm_functions.copy(), self.algorithm_programs.copy())
        self.algorithm2e_depth += 1
        try:
            self.parse(raw, container, frame.depth + 1)
        finally:
            self.algorithm2e_depth -= 1
            self.algorithm_keywords, self.algorithm_functions, self.algorithm_programs = saved

    def _environment_ccsxml(self, frame, env, optional_title, raw):
        if optional_title is not None:
            raise ParseError("Unsupported optional argument on " + env)
        if env in self.gatherer.local_environments:
            raise ParseError("Locally redefined CCSXML requires environment semantics")
        if re.search(r"<!DOCTYPE|<!ENTITY", raw, re.I):
            raise ParseError("Unsupported CCSXML entity declaration")
        try:
            ET.fromstring(raw)
        except ET.ParseError as exc:
            raise ParseError("Malformed ACM classification XML: " + str(exc)) from exc
        self.layout_metadata.append(dict(command=env, raw=raw))

    def _environment_threeparttable(self, frame, env, optional_title, raw):
        if (env in self.gatherer.local_environments
                or {env, "end" + env} & self.gatherer.macros.keys()
                or optional_title not in {None, "t", "b", "c"}):
            raise ParseError("Unsupported/local threeparttable semantics")
        # Follow the existing table-leaf contract. Preserve the whole
        # source wrapper, caption, alignment, cells and tablenotes;
        # these are not an ordinary prose list or a disposable frame.
        placement = "[" + optional_title + "]" if optional_title else ""
        self.layout_metadata.append(dict(environment=env, placement=optional_title))
        self.add("figure", r"\begin{threeparttable}" + placement + raw
                 + r"\end{threeparttable}", frame.current())

    def _environment_rotating(self, frame, env, optional_title, raw):
        if (env in self.gatherer.local_environments
                or {env, "end" + env} & self.gatherer.macros.keys()
                or optional_title is not None and not re.fullmatch(r"[!htbpH ]*", optional_title)):
            raise ParseError("Unsupported/local rotating float semantics: " + env)
        # Rotation changes placement, not scientific content. Reuse
        # the figure/table leaf path with all cells, subfigures,
        # caption text, math and citation tokens kept intact.
        placement = "[" + optional_title + "]" if optional_title is not None else ""
        self.layout_metadata.append(dict(environment=env, placement=optional_title))
        self.add("figure", "\\begin{" + env + "}" + placement + raw
                 + "\\end{" + env + "}", frame.current())

    def _environment_tocentry(self, frame, env, optional_title, raw):
        if (env in self.gatherer.local_environments
                or {env, "end" + env} & self.gatherer.macros.keys()
                or optional_title is not None):
            raise ParseError("Unsupported/local achemso TOC graphic semantics")
        # The graphical abstract is visible content. Preserve its
        # complete wrapper/body as a figure; never discard it as
        # a navigation table of contents or ordinary page layout.
        self.add("figure", r"\begin{tocentry}" + raw + r"\end{tocentry}", frame.current())

    def _environment_inparaenum(self, frame, env, optional_title, raw):
        if env in self.gatherer.local_environments:
            raise ParseError("Locally redefined inparaenum requires environment semantics")
        if optional_title is not None and re.search(r"[\\{}$]", optional_title):
            raise ParseError("Unsupported dynamic inparaenum label format")
        list_id = self.add("enumerate", "inparaenum", frame.current())
        self.layout_metadata.append(dict(environment=env, inline=True, label_format=optional_title))
        self.items(raw, list_id, frame.depth + 1)

    def _environment_credits(self, frame, env, optional_title, raw):
        if env in self.gatherer.local_environments:
            raise ParseError("Locally redefined LLNCS credits requires environment semantics")
        if optional_title is not None:
            raise ParseError("Unsupported LLNCS credits option")
        # Labels are interpreted at their command/heading position,
        # never by substituting over literal code or the whole body.
        self.layout_metadata.append(dict(environment=env))
        self.credits_depth += 1
        try:
            self.parse(raw, frame.current(), frame.depth + 1)
        finally:
            self.credits_depth -= 1


_ALIGNAT_COLUMNS = re.compile(r"\s*\{\s*(\d+)\s*\}")
_SHOVE = re.compile(r"\\shove(?:left|right)(?![A-Za-z@])\s*")


def _unwrap_shove(raw):
    """Drop multline's \\shoveleft/\\shoveright, keeping each braced argument."""
    out, cursor = [], 0
    for match in _SHOVE.finditer(raw):
        if match.start() < cursor:
            continue
        if match.end() >= len(raw) or raw[match.end()] != "{":
            raise ParseError("Unbraced multline shove argument")
        body, end = group(raw, match.end())
        out.append(raw[cursor:match.start()] + body)
        cursor = end
    return "".join(out) + raw[cursor:]


def _equation_body(env, raw):
    """Body of the unified ``equation`` envelope for an amsmath display environment.

    ``equation`` holds one line, so multi-line displays get the matching inner
    environment: align/eqnarray -> aligned, alignat{n} -> alignedat{n}, and
    gather/multline with a line break -> gathered (multline's shove commands
    only position a line).
    """
    name = env.rstrip("*")
    if name in {"align", "eqnarray"}:
        return r"\begin{aligned}" + raw + r"\end{aligned}"
    if name == "alignat":
        columns = _ALIGNAT_COLUMNS.match(raw)
        if columns is None:
            raise ParseError("alignat without a literal column count")
        return (r"\begin{alignedat}{" + columns[1] + "}" + raw[columns.end():]
                + r"\end{alignedat}")
    if name in {"gather", "multline"} and "\\\\" in raw:
        if name == "multline":
            raw = _unwrap_shove(raw)
        return r"\begin{gathered}" + raw.strip() + r"\end{gathered}"
    return raw
