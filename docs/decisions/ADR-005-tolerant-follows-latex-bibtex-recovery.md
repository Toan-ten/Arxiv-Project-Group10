# ADR-005: Tolerant mode follows what LaTeX and BibTeX do when they recover

## Status

Accepted (2026-12-04). Tolerant mode only (ADR-003 switch); strict behavior is
unchanged. The parser fingerprint changes, so every member reruns M2.

## Date

2026-12-04

## Context

The first full M2 run with ADR-003/ADR-004 (parser `c1aa01d`, notebook tolerant, 21 233
versions across 133 cohorts) left 6 273 versions without a body tree
(`parse_error`, `bibliography_only`, `bbl_fallback`). Several large families were
refusals of source that LaTeX or BibTeX compile with only a warning, or of files that
M1 removes by contract:

| Family (c1aa01d run) | Versions |
|---|---:|
| `Unsupported conditional/dynamic compilation command` (104 of them `\if`) | 441 |
| `Unverified caption command` | 395 |
| `Unclosed balanced argument` | 379 |
| `Missing compilation resource` (130 with a non-TeX suffix such as `.tikz`, `.pdf_tex`, `.sty`) | 255 |
| `Unsupported/empty citation key syntax` (97 empty, 51 containing `*`) | 192 |
| `Unsafe/empty BibTeX citation key` + `no citation key separator` | 107 |

The rule from parsing.md and AGENTS.md stands: no guessed root, no deleted prose,
no invented values. Each change below reproduces the compiler's own recovery and is
recorded on the version.

## Decision

In tolerant mode:

1. **Inputs of a file type M1 removes.** M1 keeps only `.tex`, `.bib`, `.bbl`
   (`src/m1/arxiv/source.py`, `KEPT_SUFFIXES`). A literal `\input`/`\include` whose own
   suffix is a drawing or package file (`.tikz`, `.pgf`, `.pdf_tex`, `.pdf_t`,
   `.pdftex_t`, `.eps_tex`, `.tpx`, `.tikzstyles`, `.sty`, `.cls`, `.def`, `.fd`, `.clo`,
   `.cfg`) is omitted like an image. Note: `ADR-005 input removed by M1 source policy: <name>`.
2. **`\include` of an absent `.tex`.** LaTeX prints "No file x.tex" and typesets
   nothing, so the paper has no text from it. Note:
   `ADR-005 absent include typeset as empty by LaTeX: <name>`. An absent `\input{x}`
   is a LaTeX error and still refuses the version.
3. **Citation items.** An empty item (`\cite{a,}`, `\cite{}`) requests no entry
   (LaTeX prints "?"): it is dropped from the key list and from the rewritten
   citation (`citation_keys(..., allow_empty=True)`); strict mode still refuses it.
   A key containing `*` is a legal BibTeX key and is accepted in both modes; only
   the bare `*` stays reserved to `\nocite`.
4. **BibTeX entries BibTeX skips.** An entry with an empty or unsafe key is skipped
   ("I'm skipping whatever remains of this entry") and listed in the version sidecar
   `bibtex_skipped_entries`. `@misc{key}` (key closed by the entry delimiter) is an
   entry with no fields.
5. **BibTeX brace counting.** When the escape-aware scan cannot close a `.bib`
   delimiter, the file is read again the way BibTeX reads it: a backslash does not
   escape a brace (`{Temkin, H.\}` ends at that brace). Results of the failed attempt
   are discarded. Note: `ADR-005 .bib read with BibTeX brace counting ...`.
6. **`\if0<newline>`.** The end of line after the first character is a TeX space
   token, so the comparison is false. Only a literal letter, digit or brace may
   precede it.
7. **Preamble patches.** `\patchcmd`, `\xpatchcmd` (5 arguments), `\apptocmd`,
   `\pretocmd`, `\xapptocmd`, `\xpretocmd` (4 arguments) before `\begin{document}`
   change package internals, never paper text, and their arguments hold unbalanced
   `\else`/`\fi`. They are skipped whole. Note:
   `ADR-005 preamble patch skipped: \<command> <target>`.
8. **Groups open at `\end{document}`.** TeX warns "\end occurred inside a group" and
   typesets the text normally (typically `{\color{black} ...` left open by a revision
   marker). The missing `}` are appended at the end of the body. Literal regions and
   escaped braces are not counted; if any `}` has no opener, the source is left as is.
9. **Caption commands.** An uninterpreted caption command keeps its exact span in the
   raw figure leaf and is counted as `unverified_constructs["caption:<name>"]`,
   like ADR-003 prose. Programming, conditional and `@` commands still refuse.
10. **PoS `\acknowledgments`.** With the `pos` package it is a declaration that starts
    the acknowledgements division, as with REVTeX and JHEP.

## Not changed

- Several `\documentclass` roots without recorded jobname evidence still refuse
  (139 versions in the c1aa01d run). arXiv's ordering of top-level files is not
  recorded by M1.
- A cited key without a bibliography entry still refuses the version (283 versions):
  allowing it requires relaxing the own-version citation evidence check in
  `scripts/m2_b2_audit.py`, which this ADR does not do.
- `\ifdefined\X` for a command the source never defines stays unsupported: packages
  may define it.

## Consequences

- Measured on cohorts 0087, 0111, 0119, 0151, 0152 (819 versions, without the
  external BBL artifacts): `success` 501 → 523, no version that was `success` changes
  status or element count.
- New version fields: `bibtex_skipped_entries`; new `unverified_constructs` keys
  `caption:<name>`; new `normalization_notes` entries listed above.
- Tests: `tests/test_m2_adr005_tolerant.py`.
