"""Shared command signatures and environment categories; no per-parse state."""
from __future__ import annotations

import re


_CITATION_RE = re.compile(r"(?:[cC]ite[a-zA-Z]*|[tT]extcite|[pP]arencite|[aA]utocite|onlinecite)")
_COUNTER_PRINT_RE = re.compile(r"the[A-Za-z]+")
FONT_SIZE_ENVS = {"tiny", "large", "Large", "LARGE", "huge", "Huge"}

LEVELS = {"part": 0, "chapter": 1, "section": 2, "subsection": 3,
          "subsubsection": 4, "paragraph": 5, "subparagraph": 6}
MATH_ENVS = {"equation", "equation*", "align", "align*", "alignat", "alignat*",
             "gather", "gather*", "multline", "multline*", "displaymath", "eqnarray", "eqnarray*"}
# A tikz diagram is a drawn figure, so its source is one leaf rather than prose or an
# unsupported environment; tikzcd is the commutative-diagram variant.
FIGURE_ENVS = {"figure", "figure*", "table", "table*", "longtable", "tabular", "tabular*",
               "tikzpicture", "tikzpicture*", "tikzcd", "tikzcd*", "SCfigure"}
# An environment in this set changes appearance or numbering only, so its content is
# reparsed into the current parent instead of becoming a component of its own.
LAYOUT_ONLY_ENVS = {"tiny", "scriptsize", "footnotesize", "small", "normalsize",
                    "large", "Large", "LARGE", "huge", "Huge", "singlespace"}
CONTAINERS = {"abstract", "abstract*", "center", "quote", "quotation", "flushleft", "flushright",
              "keywords", "keyfindingbox",
              "theorem", "lemma", "proof", "proposition", "corollary", "definition",
              "remark", "example", "algorithm", "algorithmic", "algorithmicx",
              "acknowledgments", "acknowledgements", "acks", "appendices", "appendix"}
KEEP_COMMANDS = {"url", "href", "path", "ref", "eqref", "autoref", "cref", "Cref",
                 "footnote", "footnotetext", "thanks", "textsuperscript", "textsubscript", "ensuremath",
                 "tikz", "collaboration", "IEEEaftertitletext", "lefttitle"}
# Providers observed in source templates or already supported by the parser.
# A date-shaped class name alone is not proof of provider semantics.
SIAM_ARTICLE_CLASSES = {"siamltex", "siamart1116", "siamart171218", "siamart190516", "siamart220329", "siamart250211", "siamart251216",
                        "siamonline171218", "siamonline220329", "siamonline250211"}
FORMATTING = {"textbf", "textit", "emph", "textrm", "textsf", "texttt", "underline", "mbox",
              "textsc", "textnormal", "textup", "textsl", "rlap", "enquote", "textquote", "keywords"}
DROP = {"maketitle", "newpage", "clearpage", "pagebreak", "noindent", "centering", "raggedright",
        "raggedleft", "small", "footnotesize", "normalsize", "large", "Large", "bfseries",
        "itshape", "rm", "em", "appendix", "tableofcontents", "printbibliography",
        "sloppy", "protect", "hfill", "vfill", "medskip", "smallskip", "bigskip", "qedhere",
        "begingroup", "endgroup", "footnotemark", "authornotemark", "xspace", "nocopyright", "and",
        "bf", "it", "tt", "sf", "onecolumn", "makeatletter", "makeatother",
        "huge", "LARGE", "selectfont", "upshape", "tiny", "scriptsize", "sc", "rmfamily",
        "AND", "ninept"}
DROP_ARGUMENT = {"label", "bibliographystyle", "date", "pagestyle", "thispagestyle", "index",
                 "refstepcounter", "newcounter", "setcopyright", "newcounter", "setcopyright",
                 "vspace", "hspace", "addcontentsline", "setcounter", "addtocounter",
                 "title", "author", "affiliation", "institute", "address", "email",
                 "titlerunning", "authorrunning", "authornote", "orcid", "captionsetup", "color", "fontsize",
                 "usetikzlibrary", "pgfplotsset", "tikzset", "ioptwocol",
                 "refstepcounter", "newcounter", "stepcounter", "sisetup", "tikzstyle", "graphicspath",
                 "copyrightyear", "copyrightclause", "RUNAUTHOR", "RUNTITLE", "editor",
                 "conference", "TITLE"}

# Lệnh chuẩn đã gặp trong caption thật (corpus 24120260), giữ nguyên token trong lá
# figure/table: ký hiệu kernel/textcomp/amssymb/gensymb, khai báo font, ngắt/khoảng cách.
# Không thêm lệnh đổi nội dung (\uppercase, \romannumeral) hay chưa rõ nguồn (\cf, \eref).
CAPTION_SOURCE_TOKENS = {
    "checkmark", "dag", "degree", "lq", "o", "/", "textmu", "textdegree", "textbullet",
    "textless", "textquotesingle", "textdagger", "textnumero",
    "ttfamily", "normalfont", "sl", "boldmath", "selectfont",
    "break", "allowbreak", "smallskip", "quad", "noindent", "raggedright",
}
# Số đối số bắt buộc (sau đối số tùy chọn) của lệnh ký hiệu/kích thước trong caption.
CAPTION_NOTATION_ARITY = {
    "ce": 1,                                    # mhchem
    "num": 1, "si": 1, "SI": 2, "qty": 2,       # siunitx
    "ion": 2,                                   # aastex
    "cellcolor": 1, "rule": 2, "includegraphics": 1, "fontsize": 2, "larger": 0,
    "vphantom": 1, "phantom": 1, "smash": 1, "tablefootnote": 1,
}

SI_PREFIXES = {"y", "z", "a", "f", "p", "n", "u", "m", "c", "d", "da", "h", "k",
               "M", "G", "T", "P", "E", "Z", "Y"}
SI_BASE_UNITS = {"m", "g", "s", "A", "K", "mol", "cd", "Hz", "N", "Pa", "J", "W",
                 "C", "V", "F", "S", "Wb", "T", "H", "lm", "lx", "Bq", "Gy", "Sv",
                 "kat", "L", "eV"}
SI_UNIT_COMMANDS = ({
    # Spelled-out names and siunitx prefixes/qualifiers.
    "micro", "mu", "milli", "centi", "deci", "nano", "pico", "kilo", "mega",
    "giga", "tera", "per", "squared", "cubed", "square", "cubic",
    "metre", "meter", "second", "hertz", "gram", "kilogram", "kelvin", "tesla",
    "volt", "electronvolt", "joule", "watt", "ampere", "pascal", "percent", "%",
    "degree", "degreeCelsius", "celsius", "litre", "liter", "minute", "hour",
    "day", "tonne", "hectare", "bar", "bel", "decibel", "neper", "permille",
    "astronomicalunit", "atomicmassunit", "dalton",
} | SI_BASE_UNITS
  | {prefix + unit for prefix in SI_PREFIXES for unit in SI_BASE_UNITS})

# Documented by cvpr-org/author-kit, cvpr.sty (onedot definitions). Local
# definitions take precedence. This is not a general package interpreter.
CVPR_ABBREVIATIONS = {"etc": "etc.", "ie": "i.e."}
VISION_EXAMPLES = {"eg": "e.g.", "ie": "i.e.", "etal": "et al."}
VISION_PACKAGES = {"cvpr", "iccv", "wacv", "eccvabbrv"}
# Kernel counters always exist, so \the<name> for them needs no declaration.
# The parser never evaluates them; it keeps the token (ADR-001).
KERNEL_COUNTER_MARKERS = {
    "thepart", "thechapter", "thesection", "thesubsection", "thesubsubsection",
    "theparagraph", "thesubparagraph", "thepage", "theequation", "thefigure",
    "thetable", "thefootnote", "theenumi", "theenumii", "theenumiii", "theenumiv",
}

# ADR-003: prose-level constructs the parser does not interpret.
# Commands that program TeX, change counters/lengths, or decide which files are
# compiled can never be kept as prose: their text is not what the PDF shows.
UNVERIFIED_REFUSED_COMMANDS = {
    "def", "edef", "xdef", "gdef", "global", "let", "futurelet", "expandafter", "noexpand",
    "csname", "endcsname", "relax", "afterassignment", "aftergroup", "bgroup", "egroup",
    "begingroup", "endgroup", "catcode", "chardef", "mathchardef", "countdef", "dimendef",
    "toks", "newif", "newtoggle", "toggletrue", "togglefalse", "settoggle", "iftoggle",
    "ifthenelse", "whiledo", "uIf", "uElseIf", "uElse", "ElseIf", "newcommand", "renewcommand",
    "providecommand", "DeclareRobustCommand", "NewDocumentCommand", "RenewDocumentCommand",
    "ProvideDocumentCommand", "DeclareDocumentCommand", "newenvironment", "renewenvironment",
    "NewDocumentEnvironment", "DeclareMathOperator", "newtcolorbox", "DeclareTColorBox",
    "newcounter", "setcounter", "addtocounter", "stepcounter", "refstepcounter",
    "counterwithin", "counterwithout", "numberwithin", "setlength", "addtolength",
    "newlength", "settowidth", "settoheight", "arabic", "roman", "Roman", "alph", "Alph",
    "fnsymbol", "value", "the", "number", "romannumeral", "uppercase", "lowercase",
    "MakeUppercase", "MakeLowercase", "makeatletter", "makeatother", "ignorespaces",
    "AtBeginDocument", "AtEndDocument", "AddToShipoutPicture", "AddToShipoutPictureBG",
    "AddToShipoutPictureFG", "includepdf", "input", "include", "subfile", "import",
    "subimport", "IfFileExists", "InputIfFileExists", "vbox", "hbox", "vtop", "box",
    "setbox", "unhbox", "unvbox", "copy", "write", "immediate", "openout", "closeout",
    "special", "pdfoutput", "loop", "repeat", "foreach", "pgfmathsetmacro", "directlua",
    "item", "bibitem", "bibliography", "printbibliography", "addbibresource", "nocite",
}
# Layout-only commands dropped with their arguments (ADR-003, parsing.md cleanup rule).
# Argument specs: o = optional [..], m = mandatory {..}, s = optional star,
# = = TeX register assignment (``\hyphenpenalty=10000``).
UNVERIFIED_LAYOUT_DROP = {
    "nolinenumbers": "", "linenumbers": "o", "mainmatter": "", "frontmatter": "", "backmatter": "",
    "fancypagestyle": "mm", "pagestyle": "m", "thispagestyle": "m", "fancyhead": "om",
    "fancyfoot": "om", "fancyhf": "om", "lhead": "om", "chead": "om", "rhead": "om",
    "lfoot": "om", "cfoot": "om", "rfoot": "om", "hyphenpenalty": "=", "exhyphenpenalty": "=",
    "tolerance": "=", "emergencystretch": "=", "widowpenalty": "=", "clubpenalty": "=",
    "RestyleAlgo": "m", "SetAlgoLined": "", "SetAlgoNoLine": "", "SetKwInOut": "mm",
    "setlist": "om", "tcbset": "m", "printcontents": "ommom", "setstretch": "m",
    "doublespacing": "", "singlespacing": "", "onehalfspacing": "", "linespread": "m",
    "pagecolor": "m", "enlargethispage": "sm", "listoffigures": "", "listoftables": "",
    "tableofcontents": "", "balance": "", "sloppy": "", "fussy": "", "raggedbottom": "",
    "flushbottom": "", "allowdisplaybreaks": "o", "captionsetup": "om",
    # Seen in the 04/12 sample: page breaking, line numbering, IEEE reference
    # triggers, journal header/footer slots and counter-from-label assignments.
    "needspace": "m", "Needspace": "sm", "LinesNotNumbered": "", "LinesNumbered": "",
    "IEEEtriggeratref": "m", "IEEEtriggercmd": "m", "starttwocolumn": "", "dochead": "m",
    "pageonefooter": "m", "setcounterref": "mm", "addtocounterref": "mm", "nopagebreak": "o",
    "cleardoublepage": "",
}
# Environment names that hold code, display mathematics or tables. A code or
# math body cannot be parsed as prose; a table-like body becomes one figure leaf
# ("Tables also considered a type of Figure", parsing.md).
UNVERIFIED_ENV_REFUSED_RE = r"(?i)(verbatim|listing|minted|code|lstlisting|equation|align|gather|multline|eqn|cases|math|array|matrix|prooftree|algorithm|algorithmic|comment|bibliograph|references|thebib|python|pycon|bash|shell|console|julia|matlab|rcode|sql|json|yaml)"
UNVERIFIED_ENV_TABLE_RE = r"(?i)(tab|longtable|tblr|tabu|picture|overpic|fig|wrap|floatrow)"
UNVERIFIED_SPAN_LIMIT = 2000

# Pseudocode environments that fall back to one figure leaf on a parse error (ADR-003).
ALGORITHM_FALLBACK_RE = r"algorithm\*?|algorithmic|algorithmicx|algorithm2e|algorithm2e\*|procedure|function"
