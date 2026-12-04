# M2 Coverage-first: notebook 5 cells

Open `notebooks/m2/M2_CoverageFirst_Simple_Colab.ipynb` on Google Colab.
Only edit STUDENT_ID; choose CPU/None. Run cells from top to bottom.
The Run cell processes the assigned 50 cohorts without another confirmation.

| MSSV | Cohorts |
|---|---|
|24120010|0001-0050|
|24120035|0051-0100|
|24120232|0101-0150|
|24120260|0151-0200|

## Immutable identities

- Parser source: `7c1482b5006eadf09f37575dc276cb92336ebc8e`.
- Execution runtime: `59abfa0d37729a0ff076808654face21872e3934`.
- Parser fingerprint: `94b3cdd49f7d6a482f0fa0d406d2ad65fb135a7ccfd9221a70bb220f465ffa46`.
- Separate orchestration checkout: immutable TOOLS_SHA in the new notebook.
  It imports the engine from the runtime checkout through PYTHONPATH. Both
  checkouts must be clean and at their exact SHA. No mixing of parser/helper
  sources, no edits to published profiles, no parser changes in this feature.

## Five cells

1. Configuration: select member ID.
2. Mount + Setup: mount Drive, install pyarrow 26.0.1 / psutil 7.2.2, verify
   immutable checkouts and fingerprint, discover inputs and verify sidecar
   headers. This does not parse or create a Drive campaign.
3. Run / Auto Resume: two publication workers; source extraction and parsing
   in /content. Only the coordinator publishes Drive evidence. Each completed
   publication gets a checksum-verified checkpoint immediately. Cohort receipts
   follow native three-table audit and package checksum verification.
4. Report: read-only re-audit, version-weighted strict/partial/nonbody counts,
   bibliography unresolved counts, row counts, measured time and observed RAM.
5. Finalize: require every assigned cohort receipt, re-audit source packages,
   stream publication row groups unchanged into three member Parquet files.
   Keep all raw/opaque and audit evidence in raw_and_audit.zip. Do not parse.

Input preference: `/content/drive/MyDrive/M1-pipeline-optimization-full/<MSSV>/archives`
(or `01_archives`). Also supports `M2_ALL_ARCHIVES/<MSSV>` and a bounded
metadata-only search of MyDrive (depth 4, at most 300 directories). Folder
shortcuts are followed with canonical-path cycle prevention. Add the shared M1
folder as a MyDrive shortcut if discovery cannot find it. Duplicate selected
cohorts or incomplete corpus/BBL triplets are errors; input is never created.
Every cohort needs `cohort_NNNN_corpus.tar.gz`, `.manifest.json`,
`.tar.gz.sha256`; optional BBL triplet is validated by the frozen engine.

Output: `/content/drive/MyDrive/M2_CoverageFirst_Candidate_Output/<MSSV>/coverage-first-<identity>/`.
Scratch: `/content/m2-coverage-first-scratch/<campaign>/`.
Final member snapshot: `<campaign>/member-export-<hash>/`, including elements,
hierarchy, bibtex Parquet; version_results JSON/CSV; benchmark_summary.json;
raw_and_audit.zip; manifest/checksums; verification.json; COMPLETE.json last.
Retries reuse verified identical files and never overwrite different bytes.
This aggregates one complete member campaign, not four member campaigns.
All versions of a publication were already unionized together by the engine.

`scope_complete` means all selected cohorts have audited receipts. It does not
mean all M1 publications were available or all versions strict. M1 omissions,
partial regions and bibliography conflicts remain visible. `dataset_ready`
always stays false. This is coverage-first working output, not a declaration
that partial data meets every final-course requirement.

## Interruptions and locks

Reconnect and rerun cells 1-3 with the same ID/runtime/config. Verified
publication checkpoints are not parsed again, and verified cohort receipts
are re-audited before skip. A failed cohort has no completion receipt.
Never run two writers for the same campaign. The notebook never deletes or
automatically takes over a lock. If a hard interruption leaves a writer claim:

1. Stop/disconnect the previous runtime and establish no writer is alive.
2. Inspect the printed campaign/owner token; preserve the lock as evidence.
3. In the existing Setup cell, after configure, explicitly set the local JSON
   `resume_lock_token` to that exact token, then run cell 3 once. The engine
   checks the token and retires (renames) the old claim, preserving its bytes.
   This is an exceptional manual recovery, never an automatic notebook step.

Do not delete checkpoints to restart. Invalid checksums/identity stop the run.
Ctrl+C signals the complete local process group. Stdout/heartbeat appears before
local log writes; no synchronous Drive logging blocks progress display. The
local logs in `/content/m2-simple-control` disappear with the runtime; audited
publication/cohort evidence is durable on Drive. Drive mount read-back hashes
and rename are used; these cannot guarantee Google Drive server-side atomicity.

## Performance and validation scope

Engine unchanged: no new process-pool/parse optimization and no claimed speedup.
Two bounded workers, local extraction/parsing, immediate durable publication
checkpoints and mandatory audits remain. Finalize keeps a verified local cohort
copy to avoid a second Drive read solely for row-group copying; this is not a
measured Colab performance claim. Local scratch must fit the member export plus
one unpacked cohort and its package. Report/finalize still incur required full
checksum reads; slow Drive can remain a bottleneck. RAM is 100ms sampled RSS sum
of coordinator+descendants per cohort (shared pages may double count), not a
precise OS high-water mark. Estimates derive only from actual completed cohorts.

Offline tests use the real parser and native export on small fixtures, including
fresh/resume, simulated interruption, no reparse, corruption, lock refusal,
interrupted final upload retry, two-cohort union and exact row-group proofs.
Windows validation does not establish Colab/Linux execution or 200-cohort results.

Local tests: `python -B -m pytest tests/test_m2_coverage_simple.py tests/test_m2_coverage_colab.py -q`.
