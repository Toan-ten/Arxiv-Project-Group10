"""Math, citation tokens and local macro expansion on the owning Tree."""
from __future__ import annotations

from ._parser_layout import layout_column_spec
from ._parser_layout import literal_layout_glue
from ._parser_specs import DROP
from ._parser_specs import DROP_ARGUMENT
from ._parser_specs import FORMATTING
from ._parser_specs import KEEP_COMMANDS
from ._parser_specs import KERNEL_COUNTER_MARKERS
from ._parser_specs import LEVELS
from .latex import ParseError
from .latex import box_options
from .latex import command
from .latex import group
from .latex import listing_options
from .latex import literal_length_target
from .latex import skip_space
import re


class LayoutCommands:
    """Behavior only; state is supplied by Tree and its current ParseFrame."""

    def _command_reset_relation(self, frame):
        counter, start = group(frame.text, frame.end)
        within, frame.end = group(frame.text, start)
        known = self.gatherer.counters | {n[3:] for n in KERNEL_COUNTER_MARKERS}
        if counter not in known or within not in known or counter == within:
            raise ParseError("Unsupported counter dependency: " + counter + "/" + within)
        self.layout_metadata.append(dict(command=frame.name, counter=counter, within=within))
        self.warnings.append("Presentation normalized: counter reset declaration; literal references retained")

    def _command_break_penalty(self, frame):
        if frame.name == "addvspace":
            value, frame.end = group(frame.text, frame.end)
            if not literal_layout_glue(value):
                raise ParseError("Unsupported nonliteral vertical spacing")
        elif frame.name == "addpenalty":
            value, frame.end = group(frame.text, frame.end)
            if not re.fullmatch(r"[+-]?[0-9]{1,10}", value.strip()) or abs(int(value)) > 2147483647:
                raise ParseError("Unsupported nonliteral layout penalty")
        elif frame.name == "penalty":
            integer = re.match(r"\s*([+-]?[0-9]{1,10})(?![0-9.])", frame.text[frame.end:])
            if not integer or abs(int(integer[1])) > 2147483647:
                raise ParseError("Unsupported nonliteral layout penalty")
            value, frame.end = integer[1], frame.end + integer.end()
        else:
            value = None
            frame.end = skip_space(frame.text, frame.end)
        self.layout_metadata.append(dict(command=frame.name, value=value))

    def _command_array_spacing(self, frame):
        # Literal dimension assignment only; never discard arbitrary TeX.
        start = skip_space(frame.text, frame.end)
        if frame.text[start:start + 1] == "=":
            start = skip_space(frame.text, start + 1)
        dimension = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)"
        if frame.text[start:start + 1] == "{":
            value, frame.end = group(frame.text, start)
            if not re.fullmatch(dimension, value.strip()):
                raise ParseError("Unsupported arraycolsep value")
        else:
            match = re.match(dimension + r"(?![A-Za-z])", frame.text[start:])
            if not match:
                raise ParseError("Unsupported arraycolsep value")
            value, frame.end = match[0], start + match.end()
        self.layout_metadata.append(dict(command=frame.name, arguments=[value]))

    def _command_microtype_setup(self, frame):
        if "microtype" not in self.gatherer.packages:
            raise ParseError("Undeclared microtype layout command")
        raw_options, frame.end = group(frame.text, frame.end)
        seen = set()
        for option in raw_options.split(","):
            pair = re.fullmatch(r"\s*(protrusion|expansion|activate|tracking|kerning|spacing)\s*=\s*(true|false)\s*", option)
            if not pair or pair[1] in seen:
                raise ParseError("Unsupported/dynamic or duplicate microtype layout option")
            seen.add(pair[1])
        self.layout_metadata.append(dict(command=frame.name, options=raw_options))

    def _command_widetext_setup(self, frame):
        # REVTeX's grid opener has no argument; a following TeX group
        # remains ordinary content. Galley mode opens a list instead,
        # so require explicit source-backed two-column mode here.
        opts = self.gatherer.class_options
        if (self.gatherer.document_class not in {"revtex4-1", "revtex4-2"}
                or not opts & {"twocolumn", "reprint"}
                or any(re.search(r"[^A-Za-z0-9_.=+-]", option) for option in opts)
                or opts & {"onecolumn", "preprint", "manuscript", "galley"}
                or "widetext" in self.gatherer.local_environments
                or {"endwidetext", "widetext@grid", "endwidetext@grid",
                    "onecolumngrid", "prep@math@patch"} & self.gatherer.macros.keys()):
            raise ParseError("Unverified/local REVTeX widetext command mode")
        frame.flush()  # The verified grid opener begins with a paragraph break.
        self.layout_metadata.append(dict(command=frame.name, mode="revtex-grid"))

    def _command_column_grid(self, frame):
        if (frame.name in {"onecolumngrid", "twocolumngrid"}
                and not ("ltxgrid" in self.gatherer.packages
                         or (self.gatherer.document_class or "").startswith(("revtex", "aastex")))):
            raise ParseError("Undeclared grid command: " + frame.name)
        # Font selection is a declaration, not a one-argument command.
        # Following groups, math and citations remain in the parse stream.
        if frame.name == "normalfont":
            frame.end = skip_space(frame.text, frame.end)
        else:
            frame.buffer.append(" ")
        self.layout_metadata.append(dict(command=frame.name))

    def _command_paragraph_spacing(self, frame):
        # A direct literal glue-register assignment, not a dimension
        # expression or a command to drop along with following prose.
        number = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
        dimension = number + r"\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)(?![A-Za-z@])"
        match = re.match(r"\s*=?\s*" + dimension
                         + r"(?:\s+plus\s+" + dimension + r")?"
                         + r"(?:\s+minus\s+" + dimension + r")?", frame.text[frame.end:])
        if not match:
            raise ParseError("Unsupported nonliteral " + ("baseline" if frame.name == "baselineskip" else "paragraph") + " glue assignment")
        frame.end += match.end()
        tail = frame.text[frame.end:]
        if re.match(r"\s*(?:plus|minus)(?![A-Za-z@])", tail):
            raise ParseError("Unsupported nonliteral " + ("baseline" if frame.name == "baselineskip" else "paragraph") + " glue stretch/shrink")
        self.layout_metadata.append(dict(command=frame.name, value=match[0].strip()))

    def _command_enlarge_page(self, frame):
        start = frame.end + int(frame.text[frame.end:frame.end + 1] == "*")
        length, frame.end = group(frame.text, start)
        scaled = re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\\baselineskip",length.strip())
        literal = re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)",length.strip())
        if not literal and not (scaled and "baselineskip" not in self.gatherer.macros):
            raise ParseError("Unsupported nonliteral page enlargement")
        self.layout_metadata.append(dict(command=frame.name, length=length))

    def _command_reference_names(self, frame):
        target, start = group(frame.text, frame.end)
        singular, start = group(frame.text, start)
        plural, frame.end = group(frame.text, start)
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", target):
            raise ParseError("Unsupported dynamic cleveref name target")
        if not all(re.fullmatch(r"[A-Za-z .-]+", v) for v in (singular, plural)):
            raise ParseError("Unsupported executable cleveref name")
        self.layout_metadata.append(dict(command=frame.name, target=target, singular=singular, plural=plural))

    def _command_define_color(self, frame):
        start = skip_space(frame.text, frame.end)
        kind = None
        if frame.text[start:start + 1] == "[":
            kind, start = group(frame.text, start, "[", "]")
            if kind.strip() != "named":
                raise ParseError("Unsupported definecolor type: " + kind)
        color, start = group(frame.text, start)
        model, start = group(frame.text, start)
        spec, frame.end = group(frame.text, start)
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9:_-]*", color.strip()):
            raise ParseError("Unsupported nonliteral color name: " + color)
        model = model.strip()
        if model == "named":
            if not re.fullmatch(r"[A-Za-z][A-Za-z0-9:_-]*", spec.strip()):
                raise ParseError("Unsupported nonliteral named color: " + spec)
        elif model == "HTML" and "xcolor" in self.gatherer.packages:
            if not re.fullmatch(r"[0-9A-Fa-f]{6}", spec.strip()):
                raise ParseError("Invalid literal HTML color")
        else:
            models = {"rgb": (3, 1), "RGB": (3, 255), "gray": (1, 1), "cmyk": (4, 1)}
            if model not in models:
                raise ParseError("Unsupported definecolor model: " + model)
            count, maximum = models[model]
            values = [v.strip() for v in spec.split(",")]
            if (len(values) != count or any(
                not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", v)
                or not 0 <= float(v) <= maximum for v in values)):
                raise ParseError("Unsupported nonliteral/out-of-range color specification: " + spec)
        self.layout_metadata.append(dict(command=frame.name, type=kind, color=color, model=model, specification=spec))

    def _command_geometry(self, frame):
        if frame.name == "newgeometry":
            raw, frame.end = group(frame.text, frame.end)
            # Only the literal layout subset observed in source. Never
            # discard executable macros or unknown option values.
            dimension = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)"
            single = r"(?:left|right|top|bottom|inner|outer|textwidth|textheight|headheight|headsep|footskip)\s*=\s*" + dimension
            pair = r"(?:margin|hmargin|vmargin)\s*=\s*(?:" + dimension + r"|\{\s*" + dimension + r"\s*,\s*" + dimension + r"\s*\})"
            flag = r"(?:includehead|includefoot|includeheadfoot|heightrounded)(?:\s*=\s*(?:true|false))?"
            option = r"(?:" + single + "|" + pair + "|" + flag + ")"
            if not re.fullmatch(r"\s*" + option + r"(?:\s*,\s*" + option + r")*\s*,?\s*", raw):
                raise ParseError("Unsupported nonliteral geometry options")
            self.layout_metadata.append(dict(command=frame.name, options=raw))
        else:
            self.layout_metadata.append(dict(command=frame.name))

    def _command_horizontal_rule(self, frame):
        frame.flush()
        cursor, dimensions = frame.end, []
        while True:
            start = skip_space(frame.text, cursor)
            keyword = re.match(r"(?:width|height|depth)\b", frame.text[start:])
            if not keyword:
                break
            value_start = skip_space(frame.text, start + len(keyword[0]))
            value = re.match(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)(?![A-Za-z])", frame.text[value_start:])
            if not value:
                raise ParseError("Unsupported dynamic hrule dimension")
            cursor = value_start + len(value[0])
            dimensions.append((keyword[0], value[0]))
        frame.end = cursor
        self.layout_metadata.append(dict(command=frame.name, dimensions=dimensions))

    def _command_hyperref_setup(self, frame):
        raw, frame.end = group(frame.text, frame.end)
        for key, value in box_options(raw):
            if key in {"colorlinks", "hidelinks", "bookmarks", "bookmarksopen", "bookmarksnumbered", "breaklinks"}:
                if value is not None and value not in {"true", "false"}:
                    raise ParseError("Unsupported hyperref flag: " + key)
            elif key in {"linkcolor", "citecolor", "urlcolor", "filecolor", "anchorcolor", "allcolors"}:
                if value is None or not re.fullmatch(r"[A-Za-z0-9!._-]+", value):
                    raise ParseError("Unsupported hyperref color: " + key)
            else:
                raise ParseError("Unsupported hyperref setup key: " + key)
        self.layout_metadata.append(dict(command=frame.name, options=raw))

    def _command_paragraph_box(self, frame):
        start, placement = skip_space(frame.text, frame.end), []
        for _ in range(3):
            if frame.text[start:start + 1] != "[":
                break
            option, start = group(frame.text, start, "[", "]")
            placement.append(option)
            start = skip_space(frame.text, start)
        if (placement and placement[0].strip() not in {"t", "c", "b"}
                or len(placement) == 3 and placement[2].strip() not in {"t", "c", "b", "s"}):
            raise ParseError("Unsupported parbox alignment")
        width, start = group(frame.text, start)
        for value in [width, *placement[1:2]]:
            if (not re.fullmatch(r"[+]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp|\\(?:textwidth|linewidth|columnwidth))", value.strip())
                    and not re.fullmatch(r"\\(?:textwidth|linewidth|columnwidth)", value.strip())):
                raise ParseError("Unsupported nonliteral parbox dimension: " + value)
            if self.gatherer.macros.keys() & set(re.findall(r"\\([A-Za-z]+)", value)):
                raise ParseError("Locally redefined parbox dimension")
        raw, frame.end = group(frame.text, start)
        self.layout_metadata.append(dict(command=frame.name, width=width, placement=placement))
        frame.flush()
        self.parse(raw, frame.current(), frame.depth + 1)

    def _command_tikz_style(self, frame):
        if "tikz" not in self.gatherer.packages:
            raise ParseError("Unsupported tikzstyle provider")
        style, start = group(frame.text, frame.end)
        start = skip_space(frame.text, start)
        if frame.text[start:start + 1] != "=":
            raise ParseError("Unsupported tikzstyle assignment")
        start = skip_space(frame.text, start + 1)
        settings, frame.end = group(frame.text, start, "[", "]")
        self.layout_metadata.append(dict(command=frame.name, style=style, settings=settings))

    def _command_page_header(self, frame):
        # Legacy fancyhdr selectors take optional even-page content,
        # then mandatory odd-page content. Neither is document prose.
        start, even_page = skip_space(frame.text, frame.end), None
        if frame.text[start:start + 1] == "[":
            even_page, start = group(frame.text, start, "[", "]")
        odd_page, frame.end = group(frame.text, start)
        self.layout_metadata.append(dict(command=frame.name, even_page=even_page,
                                         odd_page=odd_page))

    def _command_page_marks(self, frame):
        # Running headers/footers are layout metadata. Keep their raw
        # arguments for audit; do not mix repeated page furniture into
        # document prose, or execute the commands inside those values.
        start = skip_space(frame.text, frame.end)
        placement = None
        if frame.name.startswith("fancy") and frame.text[start:start + 1] == "[":
            placement, start = group(frame.text, start, "[", "]")
        args = []
        for _ in range(2 if frame.name == "markboth" else 1):
            value, start = group(frame.text, start)
            args.append(value)
        frame.end = start
        self.layout_metadata.append(dict(command=frame.name, placement=placement, arguments=args))

    def _command_line_spacing(self, frame):
        value = None
        if frame.name == "setstretch":
            value, frame.end = group(frame.text, frame.end)
            if not re.fullmatch(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)", value.strip()) or float(value) <= 0:
                raise ParseError("Unsupported nonliteral line spacing: " + value)
        self.layout_metadata.append(dict(command=frame.name, value=value))

    def _command_theorem_style(self, frame):
        style, frame.end = group(frame.text, frame.end)
        if style.strip() not in {"plain","definition","remark"}:
            raise ParseError("Unknown/dynamic theoremstyle: " + style)
        self.layout_metadata.append(dict(command=frame.name, style=style))

    def _command_acm_topmatter(self, frame):
        if frame.depth != 0:
            raise ParseError("Nested ACM settopmatter needs scope semantics")
        settings, frame.end = group(frame.text, frame.end)
        for key, value in listing_options(settings, ordered=True):
            valid = (key in {"printacmref","printccs","printfolios"} and value in {"true","false"}
                     or key == "authorsperrow" and value is not None and re.fullmatch(r"[1-9][0-9]?",value))
            if not valid:
                raise ParseError("Unsupported ACM topmatter setting: " + key)
        self.layout_metadata.append(dict(command=frame.name, options=settings))

    def _command_counter_relation(self, frame):
        start = skip_space(frame.text, frame.end)
        starred = frame.text[start:start + 1] == "*"
        if starred:
            start += 1
        counter, start = group(frame.text, start)
        within, frame.end = group(frame.text, start)
        known = {"part", "section", "subsection", "subsubsection", "paragraph",
                 "subparagraph", "equation", "figure", "table", "footnote",
                 "enumi", "enumii", "enumiii", "enumiv", "page"}
        if self.gatherer.document_class in {"book", "report", "amsbook", "svmono"}:
            known.add("chapter")
        if counter not in known or within not in known or counter == within:
            raise ParseError("Unsupported counter dependency: " + counter + "/" + within)
        # These commands change numbering/reset relationships only.
        # Keep the declared effect and literal references; no invented numbers.
        self.layout_metadata.append(dict(command=frame.name, counter=counter, within=within, starred=starred))

    def _command_number_within(self, frame):
        counter, start = group(frame.text, frame.end)
        within, frame.end = group(frame.text, start)
        if counter not in {"equation", "figure", "table"} or within not in LEVELS:
            raise ParseError("Unsupported counter dependency: " + counter + "/" + within)
        self.layout_metadata.append(dict(command=frame.name, counter=counter, within=within))

    def _command_set_length(self, frame):
        target, start = literal_length_target(frame.text, frame.end)
        value, frame.end = group(frame.text, start)
        known = {r"\parskip", r"\parindent", r"\tabcolsep", r"\columnsep",
                 r"\abovedisplayskip", r"\belowdisplayskip", r"\abovedisplayshortskip", r"\belowdisplayshortskip", r"\textfloatsep", r"\floatsep", r"\dbltextfloatsep",
                 r"\spaceskip", r"\intextsep", r"\topsep", r"\partopsep", r"\abovecaptionskip", r"\belowcaptionskip", r"\headheight", r"\footskip", r"\jot", r"\bibsep", r"\itemsep", r"\leftskip", r"\parsep", r"\baselineskip"}
        known |= {r"\arraycolsep", r"\fboxsep", r"\fboxrule"}
        if "algorithm2e" in self.gatherer.packages:
            known.add(r"\algomargin")
        if target.strip().removeprefix("\\") in self.layout_lengths:
            literal = re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)", value.strip())
            scaled = re.fullmatch(r"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+))\s*\\(textwidth|linewidth|columnwidth)", value.strip())
            if not literal and not (scaled and scaled[2] not in self.gatherer.macros):
                raise ParseError("Unsupported declared layout length value: " + value)
            self.layout_metadata.append(dict(command=frame.name, target=target, value=value))
            frame.pos = frame.end
            return True
        if target.strip().lstrip("\\") in self.gatherer.macros:
            raise ParseError("Locally redefined layout register: " + target)
        scaled_baseline = (target.strip() == r"\baselineskip" and re.fullmatch(
            r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*\\baselineskip", value.strip()))
        if not scaled_baseline and (target.strip() not in known or not literal_layout_glue(value)):
            raise ParseError("Unsupported nonliteral layout length assignment: " + target + "=" + value)
        self.layout_metadata.append(dict(command=frame.name, target=target, value=value))

    def _command_column_type(self, frame):
        if not self.gatherer.packages & {"array", "tabularx", "tabulary", "colortbl"}:
            raise ParseError("Unverified array column-type package")
        target, start = group(frame.text, frame.end)
        if not re.fullmatch(r"[A-Za-z]", target) or target in "lcrpmbX":
            raise ParseError("Unsupported custom column name: " + target)
        start, argc = skip_space(frame.text, start), 0
        if frame.text[start:start + 1] == "[":
            count, start = group(frame.text, start, "[", "]")
            if not re.fullmatch(r"[0-9]", count):
                raise ParseError("Unsupported custom column argument count")
            argc = int(count)
        spec, frame.end = group(frame.text, start)
        layout_column_spec(spec, argc, self.gatherer)
        if target in self.column_types and self.column_types[target] != (argc, spec):
            raise ParseError("Conflicting custom column declaration: " + target)
        self.column_types[target] = (argc, spec)
        self.layout_metadata.append(dict(command=frame.name, target=target, argc=argc, specification=spec,
                                         interpretation="pure layout; table body retained"))

    def _command_new_length(self, frame):
        start = skip_space(frame.text, frame.end)
        if frame.text[start:start + 1] == "{":
            target, frame.end = group(frame.text, start)
            match = re.fullmatch(r"\s*\\([A-Za-z]+)\s*", target)
            if not match:
                raise ParseError("Unsupported nonliteral length declaration")
            target = match[1]
        else:
            target, frame.end = command(frame.text, start)
        reserved = set(LEVELS) | DROP | DROP_ARGUMENT | KEEP_COMMANDS | FORMATTING | {
            "begin", "end", "documentclass", "input", "include", "cite", "newlength",
            "textwidth", "linewidth", "columnwidth", "baselineskip", "parskip", "tabcolsep"}
        if (not re.fullmatch(r"[A-Za-z]+", target) or target in reserved
                or target in self.gatherer.macros or target in self.layout_lengths):
            raise ParseError("Unsafe/duplicate length declaration: " + target)
        self.layout_lengths.add(target)
        self.layout_metadata.append(dict(command=frame.name, target=target))

    def _command_add_length(self, frame):
        start = skip_space(frame.text, frame.end)
        if frame.text[start:start + 1] == "{":
            target, start = group(frame.text, start)
        else:
            target_name, start = command(frame.text, start)
            target = "\\" + target_name
        value, frame.end = group(frame.text, start)
        known = {r"\linewidth", r"\textwidth", r"\columnwidth", r"\tabcolsep",
                 r"\parskip", r"\parindent", r"\itemsep", r"\parsep", r"\columnsep",
                 r"\textheight", r"\topmargin", r"\baselineskip", r"\textfloatsep", r"\floatsep", r"\dbltextfloatsep", r"\bibsep"}
        if (target.strip().removeprefix("\\") in self.gatherer.macros
                or target.strip() not in known or not re.fullmatch(
                r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)\s*(?:pt|em|ex|mm|cm|in|bp|pc|sp)", value.strip())):
            raise ParseError("Unsupported nonliteral layout length increment: " + target + "=" + value)
        self.layout_metadata.append(dict(command=frame.name, target=target, value=value))
