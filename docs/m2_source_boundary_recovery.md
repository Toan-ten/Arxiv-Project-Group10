# Source-boundary fail-soft emergency recovery

Notebook: notebooks/m2/M2_FailSoft_SourceSafe_Colab.ipynb.
Set student/range/manual input/output in cell 1; default 24120232, 111-150.
Input: /content/drive/MyDrive/M1-final-2026-12-03-full/24120232/01_archives
Output: /content/drive/MyDrive/M2_Group10_Output_Final
The existing shared root is required. The new runtime/workflow identity creates
its own campaign under the member directory; no old campaign is read, deleted,
overwritten or migrated. Cohort 111 intentionally starts fresh, including its
42 old publications. Outputs 101-110 remain intact. Subsequent interruptions
resume the NEW campaign with the same immutable runtime/configuration.

Default publication boundaries catch Exception: malformed source paths, missing
local includes, decoding, parsing, normalization, payload audit and recovery
errors are recorded locally. Recovery errors retain valid native results.
If version isolation is impossible, every manifest version of the rejected
publication is counted failed. Empty tables are legitimate failure output;
no scientific rows or bibliography are invented. Failure payloads use the
coordinator-validated manifest and source fingerprint, without re-opening the
broken path to record its failure. Failure-only bibliography quality is UNRESOLVED.

Fatal errors still propagate from source/archive/checkpoint checksum validation,
checkpoint/export publication, output writes and writer ownership. True
resource/device errors (ENOSPC, ENOMEM, EMFILE, ENFILE, EIO, quota/stale storage),
MemoryError, integrity violations and broken worker pools are fatal even at a
publication boundary. IsADirectoryError, NotADirectoryError and other local
OSError are not automatically storage failures. KeyboardInterrupt is not caught
as a failed publication. No automatic writer-lock deletion or takeover.

Parser fingerprint and three Arrow/Parquet schemas are unchanged. Failed
versions remain in denominators and error reports. dataset_ready remains false.
Old/new output consolidation remains a separate provenance-aware task.
Validation is limited to source-directory regression, middle-publication failure,
empty checkpoint/export, resume and actual output failure; no broad suite or
corpus campaign is run during this emergency publication.
