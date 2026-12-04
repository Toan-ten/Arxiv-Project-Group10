# ADR-004: One reference written with different spellings gets one citation key

## Status

Accepted (2026-12-04). Applies to every run (strict and tolerant), because it implements
a spec requirement that the exact rule under-serves. It changes keys and aliases that M3
labels refer to; M3 maps old labels through the per-version alias table.

## Date

2026-12-04

## Context

*parsing.md, Deduplication*: "Duplicated reference entries inside each version or across
different versions of a single publication should be properly handled. If different
citation keys … refer to the same underlying reference content, a single citation key
should be chosen", with `\cite` renaming and field union (grading: "both deduplication
levels").

`bibliography._same` merges two entries only on equal DOIs, or on an exactly equal
title **and** exactly equal author string. On the M2 snapshot used by M3
(`local_runs/m3_group/group_snapshot_m2temp`) the `bibtex` table still has, within one
paper, 2 198 (24120260), 2 445 (24120232) and 3 111 (24120010) pairs of rows with the
same title; 1 548 / 1 563 / 1 962 of them have compatible authors and no DOI or year
conflict. Inspected examples are the same work:

- the same key `EI05` in two versions, `Joachim Escher` vs `Escher, Joachim`, which the
  exact rule even split into `EI05` and `EI05__<hash>`;
- `Regol, F.` vs `Regol, Florence`;
- `Harnois-D\'eraps` vs `Harnois-Déraps`.

Other same-title pairs are different records and must stay apart: an arXiv preprint
(2024, arXiv DOI) and its ApJ version (2025, journal DOI); two entries for one model with
years 2023 and 2024.

## Decision

When the exact rule fails, two entries are the same work (`_same_work`) when all hold:

1. Titles are equal after folding TeX accents (`\'e`, `{\"u}`, `\v{c}`, `\o`, `\ss`),
   Unicode diacritics, case and punctuation, and the folded title has at least 15
   characters.
2. Author lists are compatible, in order: equal surnames; a written given name equals the
   other or is its initial (`F.` ~ `Florence`, but `Ann` ≁ `Amy`); `Given Surname` and
   `Surname, Given` read alike. Lists of different length match only when the shorter
   ends with `others`/`et al.` and is a prefix of the longer.
3. Nothing contradicts: two different DOIs, two different years, or two different R
   package releases keep the entries apart.

A new entry joins a group only if it is the same work as **every** member of that group
(no chaining through a less specific entry such as `Hill, A.`) and fits exactly **one**
group; otherwise it stays a separate key. The exact rule, key choice (version-ordered
first key), field union and conflict list are unchanged, so nothing the exact rule merged
is split.

Stored values are not rewritten: folding is used only for comparison.

Each relaxed merge is recorded in the paper payload as `bibliography_merges`
(`citation_key`, `merged_key`, `version`, `rule: "adr-004-v1"`); the key is absent when no
relaxed merge happened.

## Consequences

- `src/m2/*.py` changes, so the parser fingerprint changes; members rerun M2.
- Keys/aliases change for affected papers. M3 must re-check labels on
  `(arxiv_id, citation_key)` pairs listed in `bibliography_merges` (AGENTS.md §6 rule 7).
- `test_real_radford_key_overlap_*` now expects `Alec Radford` / `Radford, Alec` with the
  same title and year to merge.

## Acceptance check

- `tests/test_m2_parse_coverage.py::RelaxedReferenceIdentityTests`.
- Re-parse every paper with same-title unmerged pairs plus random controls; controls must
  be byte-identical, no merge may carry a DOI/year conflict, and a manual review of
  sampled merges and kept-apart pairs reports correct/incorrect counts.
