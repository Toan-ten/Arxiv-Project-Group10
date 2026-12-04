# M2 best-effort experiment (not production output)

`python -m scripts.m2_best_effort` creates a separate lossless lexical recovery
sidecar. It does not call the native parser/exporter again or write any Parquet.
Strict results remain protected by their original fingerprint and audit hash.
Do not substitute these recovery nodes for native `elements` or report them as
strict scientific-body successes.

## Results and uncertainty

- `strict_success`: reuse an audited strict result unchanged.
- `recovered_body`: at least 80 literal prose words and two prose fragments,
  with at least two heading/math/figure/list nodes (or at least 200 prose words),
  and no more than 50% opaque source characters. These are frozen **utility
  heuristics**, not a semantic acceptance gate or proof of complete extraction.
- `failed`: insufficient useful extraction, unavailable source, or the existing
  Gatherer cannot safely establish the compilation tree.

All recovery nodes have `interpretation=lexical_unverified`. Unknown commands
and adjacent balanced arguments, unknown environments, local overrides and
unknown conditionals remain literal opaque regions. There is no unknown-command
stripping and no guessed branch execution. Unbalanced tails are retained raw,
never repaired. Equations and figures are raw source regions; figure captions
are not certified. Paragraphs split by citations/math/opaque regions are called
`prose_fragment`, not complete sentences.

The complete gathered body and an exact, nonoverlapping span ledger are saved.
This proves raw retention, not complete scientific extraction: content inside
opaque regions is still unstructured. Macro global state and provider semantics
can make the lexical hierarchy uncertain even where the graph is acyclic.
Own-version bibliography evidence and aliases are copied from the corresponding
strict version only. Missing evidence remains missing. No bibliography union,
canonical key, native schema, published profile or quality gate is changed.

## Local replay

Requires existing dependencies in `requirements-m2.txt`, the frozen paired
A/D gzip results and `plan.json` from the selective experiment. All original
publication bytes must still match both recorded source fingerprints.

```powershell
.\venv\Scripts\python.exe -X utf8 -B -m scripts.m2_best_effort `
  --evidence D:\NM_KHDL\m2_selective_recovery_20261204 `
  --output D:\NM_KHDL\best-effort-NEW-RUN `
  --workers 4
```

Use `--plan <subset.json>` for the frozen pilot or another explicitly selected
publication set; versions of each publication stay together. Existing output
directories/results are rejected rather than overwritten. If interrupted,
partial files are diagnostic evidence only; no final summary is generated.
Start another isolated experiment output directory. This helper does not migrate
or resume production checkpoints.

## Colab CPU replay (not yet executed on Colab)

This branch/diff has **not been published**. In an isolated Colab clone, apply the
reviewed patch to baseline `91034042caaaac35e2f1066d2bca860b9a87917f`, preserving
LF source bytes. Install the repository M2 requirements. Stage the frozen A/D
results and plan separately, and extract the same selected corpus into local
scratch. Do not point the output to an existing native campaign.

Remap only the absolute paths in a COPY of the plan; source bytes remain checked:

```python
import json
from pathlib import Path, PureWindowsPath
from src.m2.runner import parser_fingerprint
assert parser_fingerprint() == "ff8e58b40af6021d74867e1c5704964a533c62ade33dd9c63df3d2c3cf5db7ac"
evidence = Path("/content/ab-evidence")
corpus = Path("/content/extracted")  # contains cohort_NNNN_corpus/publication/
plan = json.loads((evidence / "plan.json").read_text())
for paper in plan:
    paper["source"] = str(corpus / paper["cohort"] / PureWindowsPath(paper["source"]).name)
Path("/content/plan-colab.json").write_text(json.dumps(plan))
```

```bash
python -B -m scripts.m2_best_effort \
  --evidence /content/ab-evidence \
  --plan /content/plan-colab.json \
  --output /content/best-effort-NEW-UNIQUE-RUN \
  --workers 2
```

Copy the completed new directory to a **new** Drive destination if desired;
never overwrite an old campaign. The helper itself does not access Drive APIs.
A/D strict runtimes in the comparison are previously measured Windows runs;
new recovery time includes cache verification, input hashing and gathering,
not a cold end-to-end strict parse. It is not a performance speedup claim.

## Focused checks

```bash
python -B -m pytest tests/test_m2_best_effort.py tests/test_m2_selective_recovery.py tests/test_m2_bulk_command_recovery.py tests/test_m2_tolerant_recovery.py tests/test_m2_final_correctness.py -q
```

Review experiment CSVs and source spans before using recovery text for analysis.
Do not label partial/uncertain recovery as the course-ready three-table dataset.
