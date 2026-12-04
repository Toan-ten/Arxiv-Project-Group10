# Cohort 87 recovery for member 24120035

Open notebooks/m2/M2_Cohort87_FailSoft_Recovery.ipynb in Colab CPU/None.
Four cells: Setup -> Config -> Run/Resume -> Report. Only cohort 87 is selected.
Input default: /content/drive/MyDrive/M1-final-2026-12-03-full/24120035/01_archives
Shared output: /content/drive/MyDrive/M2_Group10_Output_Final
These defaults follow the latest shared M1-final layout; a different mounted
shortcut path must be entered explicitly, never discovered or substituted.

Reuse the existing SourceSafe runtime 4348ceeefd92cda7971a07b866e318e2fcf83eb6
and tools 22c4523e1b3e74e57c1de81ee4a07c68d312ee67, both immutable. The existing
publication boundary already catches ValueError from bibliography_policy,
including Missing own-version canonical bibliography mapping. The canonical
mapping guard remains unchanged. Rejected publication tables are never exported;
all manifest versions are recorded parse_error / failed. Checksum, provenance,
writer ownership and output write failures remain fatal. No parser/engine change
is needed for this notebook release; a targeted test exercises the actual guard.

The new 87-87 range has its own campaign identity under OUTPUT_ROOT/24120035.
It cannot overwrite the differently identified old 51-100 or current 88-100
campaigns. Do not stop or edit another notebook/runtime. Existing ~43 legacy
publication checkpoints are not automatically reused: runtime/profile/selection
compatibility has not been established and no migration is performed. Only 87
is reprocessed. New-campaign resume verifies its own cache and avoids reparsing.

Each completed cohort package includes the three Parquet tables with unchanged
schemas and raw/audit/provenance/status evidence. Failure counts stay in version
denominators and dataset_ready stays false. No campaign merge is performed here.
Validation is offline fixtures + notebook syntax; no actual Drive/Colab execution.
