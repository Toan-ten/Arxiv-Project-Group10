# ADR-003: Uninterpreted prose is kept verbatim and reported, not refused

## Status

Accepted (2026-12-04). The M2 pipeline (`scripts/m2_final_export.py`, Colab notebook)
runs tolerant only; there is no member switch and no separate parser CLI. The library
keeps strict as its default for tests (`parse_versions(..., tolerant=True)`,
`runner.run(..., tolerant=True)`). A tolerant run has its own run directory
(`definition.unverified_constructs_policy = "adr-003-v1"`), so it never reuses a strict
checkpoint.

## Date

2026-12-03

## Context

Measured on the four member ranges (M1 refactor corpus, parser `192c3d6`, 31 761
versions; `local_runs/m2_coverage_2026-12-03/analysis/m2_quality_plan_vi.md`), 13 546
versions do not reach `success`. The largest families are:

| Family | Versions |
|---|---:|
| `Unsupported prose command: \X` | 4 208 |
| `Unsupported environment: X` | 1 102 |
| Conditionals (`\if…`) | ~1 000 |
| Conflicting duplicate BibTeX field | 497 |
| Missing compilation resource | 407 |
| `.bib` above 8 MiB (102 of them ACL `anthology.bib`) | 109 |
| Unknown source encoding | 72 |

Of the 4 208 prose-command errors, 3 413 are content or unknown commands, 505 are
TeX programming and 290 are formatting. A single unknown macro such as `\affil` or
`\name` refuses the entire version, so the paper loses every sentence, formula and
figure, which the spec requires us to keep.

The spec and Q&A set the limits:

- *parsing.md, Parsing Notes*: leaves are sentences, block formulas and figures; "Tables
  also considered a type of Figure"; do not split inside commands.
- *parsing.md, LaTeX Cleanup*: "Remove unnecessary formatting commands … that do not
  contribute to semantic meaning". Removal is only for formatting.
- *parsing.md, Requirement*: "Process every publication … parse every version"; the book
  reports "the parsing success rate, the version coverage".
- *parsing.md, grading*: parser accuracy and correct cleanup.
- *Q&A general #25*: unusual reference layouts should be handled, with the attempts and
  results noted ("ứng biến tốt … điểm … cao").
- *Q&A M2 #2*: parsed results may go into the tables; whatever could not be handled is
  noted in the book.
- The repository contract still applies (`AGENTS.md` §6): no TeX execution, no guessing,
  no deleting unknown scientific text to raise the parse rate, and errors keep their
  origin.

## Decision

In tolerant mode, the parser applies the following rules. Each rule names the spec
sentence it satisfies.

1. **Unknown prose command → kept verbatim and counted.** The exact source span
   (`\name`, optional `*`, up to four immediate `[..]`/`{..}` arguments) stays in the
   sentence, just as `\ref{}`, `\cite{}` and ADR-001 counter tokens already do. Nothing
   is deleted or guessed (cleanup removes only proven formatting). The record gets
   `unverified_constructs` (`kept:<name>` counts) and a `normalization_notes` line.
2. **Still refused**: TeX programming and definitions (`\def`, `\xdef`, `\expandafter`,
   `\csname`, `\newcommand`, `\ifthenelse`, `\newif`, …), counters and lengths, case
   changes, compile-path commands (`\input`, `\include`, `\includepdf`, `\IfFileExists`),
   boxes and output primitives, `@`-commands, any `\if…`/`\else…`/`\fi…` name, a
   non-letter name, and any span that contains a blank line, more than 2 000 characters,
   or structure (`\begin`, `\end`, `\par`, sectioning, `\item`, `\bibitem`). Their
   rendered text depends on execution, so keeping the source would misstate the PDF.
3. **Known layout command → dropped with its arguments** (`\nolinenumbers`,
   `\fancypagestyle{..}{..}`, `\pagestyle`, `\setstretch`, `\tableofcontents`,
   `\hyphenpenalty=…`, …; listed in `UNVERIFIED_LAYOUT_DROP`). This is the cleanup rule
   in parsing.md. Each drop is counted (`dropped:<name>`).
4. **Unknown environment → `component` branch** named after the environment, whose
   body is parsed as prose. This follows the Parsing Notes' "higher component"
   wording. A table- or picture-like name (`tab`, `tblr`, `picture`, `fig`, `wrap`, …)
   becomes **one figure leaf** with its exact source ("Tables also considered a type
   of Figure").
   The following still refuse: an environment defined or overridden in the source; one
   whose name indicates code, mathematics, algorithms, comments or a bibliography;
   strict mode.
5. **Unreadable pseudocode → one figure leaf.** If rendering an `algorithm`,
   `algorithmic`, `algorithmicx` or `algorithm2e` environment raises a parse error,
   every node, edge and parser state it changed is rolled back. Its exact source then
   becomes a single `figure` leaf: algorithms are floats like figures, and nothing is
   kept partially. Counted as `algorithm_as_figure:<env>`.
6. **Conflicting duplicate BibTeX field → first value kept.** This is what BibTeX itself
   does ("I'm ignoring X's extra field"), so the entry matches the compiled PDF. Every
   ignored value is written to the record's `bibtex_duplicate_field_conflicts` sidecar
   (`key`, `field`, `kept`, `ignored`). Field union across entries (spec dedup) is
   unchanged.
7. **TeX-distribution input missing from arXiv → skipped in the preamble only.** A
   fixed list (`TEX_DISTRIBUTION_INPUTS`: `xy.tex`, `epsf.tex`, `tcilatex.tex`,
   `amssym.def`, `glyphtounicode.tex`, …) covers macro files that TeX Live provides,
   not paper content. A same-named local file is always read first. The same input in
   the document body, and every section file, remain mandatory.
8. **Oversized `.bib` → only cited entries.** BibTeX emits only cited entries. For a
   `.bib` above 8 MiB (cap 256 MiB) the parser keeps every `@string`/`@preamble`, each
   cited key, and the crossref parents of kept entries, in file order. With
   `\nocite{*}` every entry is needed, so the size error stands.
9. **`inputenc` encoding.** `latin9`, `cp1252`, `applemac`, `cp1251`, `cp1250`, `latin2`,
   `koi8-r` and `cp866` are accepted in addition
   to `latin1`/`ansinew`. A declaration seen in an earlier compiled file applies to
   later non-UTF-8 inputs, as `inputenc` does in TeX. The decoding is noted per file.
   Undecodable bytes still refuse.
10. **`\def` with undelimited parameters.** `\def\eqref#1{(\ref{#1})}`, with parameter
    text exactly `#1…#n`, reads like `\newcommand` with n mandatory braced arguments, as
    TeX does. Delimited parameters (`#1.`) and unbraced arguments still refuse.
11. **Definitions inside a selected literal branch.** A conditional is not a TeX group,
    so `\def`/`\let`/`\newcommand`/`\newif` in the branch selected by a literal or
    `\newif` condition executes normally. Their bodies are skipped while balancing
    `\if…\fi` (TeX does not expand them while defining). The unselected branch keeps
    TeX's token-level balancing. An undecided condition still refuses.
12. **`\IfFileExists{literal}{yes}{no}`.** The yes branch is taken when the file is in
    the version's own source. The no branch is taken when the file is absent and has a
    paper-only extension (`.tex`, `.bib`, `.bbl`, images, data), which no TeX
    distribution supplies. The pandoc idiom `\IfFileExists{pkg.sty}{\usepackage{pkg}}{}`,
    whose only effect is loading that package, takes the yes branch. Other `.sty`/`.cls`,
    names without extension and dynamic names still refuse.

## Reporting

The book must report two success rates rather than one figure:

- **clean success**: `status == "success"` and no `unverified_constructs`;
- **success with unverified constructs**: `status == "success"` with
  `unverified_constructs`, plus the top kept/dropped names and environment counts.

Alongside them it reports the duplicate-field conflicts and filtered `.bib` notes. This
satisfies "parsing success rate" and Q&A M2 #2 (note what could not be handled) without
presenting verbatim tokens as parsed semantics.

## Alternatives

- **Drop unknown commands, as the other groups' regex parsers do.** This raises the
  rate but deletes author names, units, symbols and custom terms; the spec's cleanup
  covers only formatting. Rejected.
- **Execute TeX or expand every macro.** This is outside the offline, no-execution
  contract and the Colab CPU budget. Rejected.
- **Keep refusing.** This loses whole versions for one token, against "process every
  publication / every version". Rejected as the default once the group agrees.

## Consequences

- `src/m2/*.py` changes, so the parser fingerprint changes and all four members rerun
  M2 (they must anyway after `192c3d6`).
- Leaves may contain raw `\name{..}` tokens. M3 text features already tolerate `\cite`
  tokens; the counts let M3 filter or down-weight such leaves if needed.
- Strict mode stays available and tested. Pre-existing tests pass unchanged, except
  that two public-signature assertions gained the new `tolerant=False` keyword.

## Acceptance check

- `tests/test_m2_parse_coverage.py::UnverifiedConstructTests` covers each rule in both
  modes.
- Re-measure all four ranges with `--tolerant` and compare with the strict baseline of
  `local_runs/m2_coverage_2026-12-03/`. Report clean vs unverified success, the zero
  regressions of previously successful versions (their elements must be byte-identical
  unless a rule above applies), and the top kept names for manual review.
