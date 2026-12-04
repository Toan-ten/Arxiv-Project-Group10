# Emergency M2 fail-soft recovery

Notebook: notebooks/m2/M2_FailSoft_Colab.ipynb. CPU only, two workers.
Cell 1 has STUDENT_ID, START_COHORT, END_COHORT, INPUT_ROOT, OUTPUT_ROOT.
Selected bounds must belong to the configured member. Default: 24120232,
111-150, new shared root MyDrive/M2_Group10_Output_FailSoft (create first).
Exact manual input only; selected manifests/checksums/ownership are verified.

New immutable runtime; parser source and fingerprint unchanged. New workflow
identity coverage-first-failsoft-v1. All old campaigns/checkpoints remain intact;
this notebook does not migrate or read them. Cohort 111 is intentionally rerun.
Rerunning the same new configuration resumes its verified publication cache.

A zero-edge successful render raises ParseError through the native per-version
failure path. Native sibling and bibliography handling remain in place. A local
publication parser/normalization/audit exception rejects that publication, emits
failure records for every manifest version and continues. No rejected table rows
are exported. Recovery-stage errors are recorded per version. Storage/checksum,
source-integrity, writer-ownership, RAM exhaustion and broken process pools stop
the run. This does not catch KeyboardInterrupt or silently take over locks.

Three Parquet schemas unchanged. Every version remains in the denominator;
strict_success, partial_success and failed are separate. dataset_ready=false.
Per-publication checkpoints and audited cohort packages/receipts remain durable.
Finalizing this selected new campaign is optional. Cross-runtime consolidation
with the old 101-110 outputs is deliberately not implemented; schemas match but
provenance/duplicate checks are required when combining later.

Minimal checks only: focused fail-soft/range fixtures and native smoke. No full
suite, corpus run, Drive operation or Colab execution during publication.
