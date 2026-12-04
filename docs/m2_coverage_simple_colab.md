# M2 Coverage-first: notebook 5 cells

Open `notebooks/m2/M2_CoverageFirst_Simple_Colab.ipynb` on Google Colab.
Only edit STUDENT_ID, INPUT_ROOT and OUTPUT_ROOT; choose CPU/None. Run cells from top to bottom.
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

1. Configuration: select member ID, exact input directory and shared output root.
2. Mount + Setup: mount Drive, install pyarrow 26.0.1 / psutil 7.2.2, verify
   immutable checkouts and fingerprint, check exactly the chosen input directory,
   all 50 manifests/ownership/sidecars and full archive SHA-256. A unique temporary
   directory/file verifies shared-output read/write permissions, then only that
   probe is removed. This does not parse or create a Drive campaign.
3. Run / Auto Resume: two publication workers; source extraction and parsing
   in /content. Only the coordinator publishes Drive evidence. Each completed
   publication gets a checksum-verified checkpoint immediately. Cohort receipts
   follow native three-table audit and package checksum verification.
4. Report: read-only re-audit, version-weighted strict/partial/nonbody counts,
   bibliography unresolved counts, row counts, measured time and observed RAM.
5. Finalize: require every assigned cohort receipt, re-audit source packages,
   stream publication row groups unchanged into three member Parquet files.
   Keep all raw/opaque and audit evidence in raw_and_audit.zip. Do not parse.

Configuration cell has exactly three values:

```python
STUDENT_ID = "24120232"
INPUT_ROOT = "/content/drive/MyDrive/M1-pipeline-optimization-full/24120232/archives"
OUTPUT_ROOT = "/content/drive/MyDrive/M2_Group10_Output_Final"
```

The input and output directories must already exist and must not be equal or
nested, including OS-resolvable aliases. No alternative input is searched;
`archives (2)` is never substituted. Each selected cohort needs its three files
directly inside INPUT_ROOT: `cohort_NNNN_corpus.tar.gz`, `.manifest.json`,
`.tar.gz.sha256`. Optional BBL triplets retain all frozen-engine checks.
All selected archive bytes are hashed during Setup; this can take time on Drive,
with displayed progress and heartbeat. Engine input/audit checks remain intact.

All four members may choose the same shared OUTPUT_ROOT. Output is only
`<OUTPUT_ROOT>/<MSSV>/coverage-first-<identity>/`; member directories are created
by the existing coordinator. Each campaign has its own checkpoints and writer
lock. No fallback to the old default output root. Different shortcut paths on
individual accounts do not prove or disprove shared Google Drive folder-ID
equality: confirm the intended shared folder in Drive and its permissions.
The code checks resolved paths/samefile where the OS can identify aliases; it
makes no cross-account folder-ID claim. Runtime/source/checksum identity, not
input path spelling, controls reuse. The same bytes at an alias retain identity;
changed declared bytes create a different campaign. Moving to an actually
different OUTPUT_ROOT does not migrate old checkpoints. Existing data is kept.
Changing any of the three cell-1 values requires rerunning Setup.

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

Reconnect and rerun cells 1-3 with the same three values/runtime/config. Verified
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
