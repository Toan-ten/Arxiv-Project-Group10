# M2 evidence-backed coverage ports (experimental)

No production notebook, campaign, schema, fuzzy bibliography identity or published profile is changed. This candidate requires a new runtime identity and fresh campaign; never resume f5ed336 checkpoints under it.

## Measured A/B

Same frozen 433 publications / 890 versions, identical source fingerprints:

| Metric | Baseline | Candidate |
| --- | ---: | ---: |
| Strict body | 341 | 341 |
| Partial body | 515 | 516 |
| Failed/diagnostic-only | 34 | 33 |
| Body export coverage | 96.1798% | 96.2921% |
| Nonempty own-version BibTeX passing native mapping/schema audit | 846 | 848 |
| Nonempty BibTeX with publication quality CLEAR | 545 | 545 |
| Elements | 313915 | 314270 |
| Hierarchy | 464679 | 464967 |
| BibTeX rows | 26579 | 26726 |

All 341 old strict body trees, aliases and own-version evidence remain exact. Existing BibTeX rows are unchanged: 147 rows are added. One old-success publication gains 14 bibliography rows from a sibling version. Partial control changes are verified forward canonical citation rewrites, with identical source-body hashes and hierarchy counts. An inverse alias comparison is ambiguous when multiple source keys share a canonical key; it must not be used to adjudicate metadata.

The additional frozen sample is separate: 9 publications / 11 versions, strict 3 -> 4, partial 1 -> 4, failed 7 -> 3. Root selection recovers 2508.08484v1 (strict), 2508.08928v1 (partial), and 2501.05040v1 from the main sample (partial). Import recovers 2508.08068v1 and 2508.08442v1 (partial). Do not extrapolate the selected sample to all 200 cohorts.

Citation-case aliases recover bibliography mappings for 2508.09051v2 and 2507.17060v2. The latter exposes conflicting source years 1976/1981: publication 2507.17060 remains UNRESOLVED, including its two partial versions. No metadata winner is invented; dataset_ready remains false. Native schema/provenance validity is not semantic acceptance.

No measured additional body recovery is attributed to encoding, caption notation, or existing-file conditionals in these samples. External artifact context has fixture evidence, not a new real-external-artifact consumption claim.

## Implementation boundaries

- A unique same-version retained/verified BBL jobname can select one compilation root; ambiguous jobnames and invalid artifact integrity still fail.
- Literal import/subimport requires the import provider, confined paths, balanced arguments, cycle limits and no ambiguous nested input.
- Declared inputenc codecs extend decoding; unknown undecodable scientific bytes still fail.
- IfFileExists only selects a branch for an existing same-version file. Missing filtered images or unverified packages never prove false/true.
- Caption notation retains raw arguments; existing local macro handling takes precedence.
- Case aliases apply to classic BibTeX only, with one unambiguous case-folded key; no fuzzy title/author dedup is added.
- Quality re-gather receives the same verified external-BBL root as parsing.

Port provenance: project commits 192c3d6342c37d615c146e596f0382a894b52cbb and 3a4998df2dde59874a6f7a37d5bcb2bbb8bc96bd. Only selected rules are adapted; branch cleanup, tolerant success relabeling, math projection and ADR-004 are excluded.

## Validation and timing scope

230 unique targeted tests PASS; 1 Windows symlink-creation test SKIP (privilege 1314). Includes native BBL Fresh/Resume, three Arrow schemas, checkpoint corruption, source ownership, writer locks and live archive Run/Resume. No full suite or 200-cohort benchmark is claimed.

Baseline source matches all 45 source hashes and fingerprint of the audited prior replay. Baseline native audit and recovery evidence were reverified; 151 fresh publication payloads also match exactly. The full candidate was reparsed: 433/433 publications, 890 versions, no final harness errors/timeouts. Its local harness wall time is 1199.60 s, including parsing/recovery/audit/schema checks/JSON evidence writes, excluding a complete archive-to-Parquet cohort run. It is not a Colab performance benchmark. The early pilot had one timeout under concurrent load; it is not counted in the final result.

Fresh extra-sample harness wall times were 46.70 s and 43.31 s. Background local tasks were active, so no controlled speedup is claimed. Baseline cache verification time is not parser wall time; summed process seconds are not parallel wall time.

External evidence: D:/NM_KHDL/m2_coverage_ports_20261204 (frozen plan/source snapshot, A/B results, checksums, CSVs and pytest XML). No corpus or results belong in Git.

## Optional Colab pilot after publishing this experimental branch

Do not edit or repin the published notebook. Make a personal copy of M2_CoverageFirst_Colab.ipynb. Only after the experimental commits have been pushed and independently fetched, set RUNTIME_SHA to the full final helper commit; set PARSER_SOURCE_SHA to the parser-port commit and PARSER_FINGERPRINT to the value below. These three values must match the helper's immutable pins. The repository notebook deliberately retains f5ed336.

Use a new OUTPUT_ROOT, e.g. /content/drive/MyDrive/M2_CoveragePorts_Output. Keep INPUT_ROOTS and the member's assigned range. Run Setup -> Plan -> Smoke -> Run; use Resume only for the new candidate campaign. Do not migrate or consolidate old-fingerprint outputs. A one-cohort pilot is recommended before a 50-cohort run. No Colab/Linux execution or production Drive access has been performed here.

The existing CLI is:

```bash
python -B -m scripts.m2_coverage_colab --config /content/candidate-config.json --action plan
python -B -m scripts.m2_coverage_colab --config /content/candidate-config.json --action smoke
python -B -m scripts.m2_coverage_colab --config /content/candidate-config.json --action run
python -B -m scripts.m2_coverage_colab --config /content/candidate-config.json --action resume
python -B -m scripts.m2_coverage_colab --config /content/candidate-config.json --action report
```

Parser fingerprint: `94b3cdd49f7d6a482f0fa0d406d2ad65fb135a7ccfd9221a70bb220f465ffa46`.

Parser source commit: `7c1482b5006eadf09f37575dc276cb92336ebc8e`. The final helper commit is the immutable runtime SHA; it is recorded in the external release identity after commit to avoid a self-reference.
