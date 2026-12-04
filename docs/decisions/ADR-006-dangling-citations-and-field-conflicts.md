# ADR-006: Dangling citations stay literal; competing BibTeX fields are settled by rule

## Status

Accepted (2026-12-04). Rule 1 applies in tolerant mode only (ADR-003 switch); strict
behavior is unchanged. Rule 2 changes the release quality policy
(`b2-bibliography-semantic-quarantine-v3`). The parser fingerprint changes, so every
member reruns M2.

## Date

2026-12-04

## Context

parsing.md asks for the tree "a reader of the final PDF sees", for references to be
deduplicated by choosing one key and "unionizing the fields", and leaves the handling of
edge cases to the group, to be reported in the Book (general Q&A #23.4, #25).
Two rules in this repository were stricter than that and removed content:

| Rule (c1aa01d run) | Effect |
|---|---|
| A `\cite` key with no entry in any bibliography of the version refused the version | 283 versions without a body tree |
| Two versions giving different values for one field of the same canonical entry (e.g. `year` 2024 / 2025) marked the whole publication `UNRESOLVED` | every `success` version of the publication counted as quarantined; the export became `PARTIAL_WORKING_OUTPUT` |

LaTeX itself prints `?` for an undefined citation and typesets the rest of the
sentence. The native union (`unify`) already keeps the value of the earliest version in
version order; the quarantine only refused to call that value certified.

## Decision

1. **Dangling citations (tolerant).** A cited key that no bibliography of the version
   defines, after macro expansion, case aliases and BibLaTeX key aliases, no longer
   refuses the version. The sentence keeps `\cite{...}` with the key unchanged, and the
   version records `unresolved_citation_keys` (sorted, final list). The own-version
   citation audit (`scripts/m2_b2_audit.py`, `scripts/m2_b2_bbl_audit.py`) accepts a key
   without evidence only if it is declared there, and rejects a declared key that does
   have evidence in the version. Multibib scoped lists (`parser.py`) are not changed.
2. **Competing field values.** `bibliography_policy` reports them in
   `resolved_field_conflicts` with `status: RESOLVED_BY_RULE`,
   `rule: adr-006-earliest-version-value`, the exported (`kept`) value and every observed
   value with its version, key, file and raw SHA-256. They no longer add to `issues` or
   to `unresolved_publications`. Source-scoped BBL union conflicts and native union
   conflicts follow the same rule.
3. **Still `UNRESOLVED`.** A reference list typed in the body
   (`MANUAL_BIBLIOGRAPHY_IN_CONTENT`) and conflicting independent bibliography scopes
   (`SUPPLEMENT_BIBLIOGRAPHY_IDENTITY_CONFLICT`) still quarantine the publication:
   no fixed rule settles them.
4. **Reported indicators.** Cohort, member and group summaries and
   `scripts/m2_book_data.py` report `versions_with_unresolved_citations`,
   `unresolved_citation_keys` and `resolved_field_conflicts`. The Book states the rule
   and the counts.

## Consequences

- Measured with the parser alone (no quality gate) on cohorts 0087, 0111, 0119, 0151,
  0152 (819 versions, same harness as ADR-005): `success` 523 → 529 (3 from
  `parse_error`, 3 from `bbl_fallback`); no version changes status otherwise. The
  quarantine effect of rule 2 is not measured by that harness and is reported by the
  rerun's `quality.json`.
- More versions keep their body tree; the dangling key stays visible in `elements`
  and M3 sees it as a BibTeX key absent from `bibtex`.
- The earliest-version value may be the older, not the corrected, value. All values
  remain in `quality.json` for review; the choice is a documented rule, not an
  adjudication of which value is true.
- Tests: `tests/test_m2_adr006_unresolved_and_conflicts.py`; release, workflow and
  no-TeX tests updated to the new policy.
