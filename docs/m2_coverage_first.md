# M2 coverage_first: xu?t ba b?ng v?i tr?ng th?i partial r? r?ng

??y l? ch? ?? th? nghi?m **opt-in** qua `scripts.m2_coverage_first`, kh?ng thay
strict parser, `scripts.run_m2`, `runner.py`, `execution.py` ho?c production gates.
Kh?ng nh?p k?t qu? n?y v?o campaign native/MultiRun c?. Kh?ng g?i partial l? strict.

## H?p ??ng

- Gi? nguy?n to?n b? rows strict v? BibTeX union t? verified D evidence.
- Th?m `partial_success` cho version c? ph?n body xu?t ???c; c?n l?i `failed`
  ho?c `diagnostic_only`. Status n?m ? sidecar, kh?ng th?m c?t v?o Parquet.
- Minimum partial gate: m?t document root, topology/ownership/source order h?p l?,
  >=20 prose words ngo?i References (ho?c >=5 words k?m formula/figure h?u ?ch),
  regions xu?t ra c? brace/literal v? outer environment boundaries h?p l?.
- Kh?ng ?p d?ng ng??ng opaque<=50% c?a utility experiment c?; partial c? th? r?t thi?u.
  T? l? opaque v? M3 risk ph?i lu?n ???c c?ng b?. Gate n?y kh?ng ch?ng minh TeX
  compiler equivalence, ??ng m?i local macro state hay hierarchy ??y ??.
- Inline math ?i c?ng sentence; display math gi? raw trong `block_formula`;
  figure/table/caption gi? raw trong `figure`. List d?ng kinds native hi?n c?.
- Unknown/opaque/literal regions kh?ng ???c t?o kind m?i. Gi? ?? nguy?n v?n ? raw
  sidecar, c? source span v? li?n k?t t?i version. M?t s? n?i dung kh?ng c? main rows.
- Ch? canonicalize citation khi c? explicit own-version alias tr? t?i key BibTeX
  ?? t?n t?i. Citation ch?a x?c minh gi? literal v? c? diagnostic ri?ng. Kh?ng t?o
  entry ho?c d?ng evidence c?a sibling. Wildcard nocite kh?ng ???c bi?n th?nh fake cite.
- IDs partial c? namespace `cf1`; root ri?ng t?ng version. Nonroot gi?ng content/kind
  v? occurrence trong m?t publication ???c dedup deterministic gi?a partial versions.
  Kh?ng g?p namespace partial v?i strict, ?? gi? nguy?n IDs strict.
- `dataset_ready=false`, `PARTIAL_COVERAGE_FIRST` lu?n ?i c?ng export. M3 ch?a ???c
  qualification cho c?c partial; c?n l?c/??nh gi? ri?ng. Kh?ng b? sidecar khi b?n giao.

## ??u v?o v? output

D?ng l?i nguy?n b? paired evidence (A-results, D-results, plan.json) c?a selective
experiment, v? full recovery gzip files t? `m2_best_effort`. Input source v?n ph?i
kh?p fingerprints A/D. Helper recovery ph?i kh?p hash code ?? t?o cached results.

```powershell
.\venv\Scripts\python.exe -X utf8 -B -m scripts.m2_coverage_first `
  --mode coverage_first `
  --evidence D:\NM_KHDL\m2_selective_recovery_20261204 `
  --recovery D:\NM_KHDL\m2_best_effort_recovery_20261204\full `
  --output D:\NM_KHDL\coverage-first-NEW-UNIQUE-RUN
```

Output m?i g?m:

```text
OUTPUT/
  elements.parquet
  hierarchy.parquet
  bibtex.parquet
  version_results.json
  version_results.csv
  manifest.json
  verification.json
  COMPLETE.json
  raw/<publication-key>.json.gz
  audit/<publication-key>.json.gz
```

`raw` l? b?n sao immutable c?a recovery envelope: `recoveries["<version>"]`
ch?a `source_body`, hash, nodes/spans, warnings v? bibliography evidence g?c.
`audit` ch?a mapping element ID t?i covering source span, c?c v?ng kh?ng xu?t,
canonical citation notes v? m?i `UNVERIFIED_*` citation. Span sentence l? v?ng ph?
ngu?n, kh?ng nh?t thi?t m?t literal substring sau b? formatting/gh?p inline math.

Ba file Parquet d?ng ??ng Arrow schemas native. Writer/verification ??c theo t?ng
publication row group; kh?ng gi? to?n b? c?y corpus trong memory. Verification
ki?m tra checksum, schemas, topology, owner, exact table receipt v? s? rows.
Global set c?a IDs v?n t?n memory theo s? elements.

Output ?? t?n t?i lu?n b? t? ch?i. N?u b? ng?t tr??c COMPLETE, ?? l? incomplete
attempt; gi? nguy?n ?? ch?n ?o?n v? ch?y l?i v?o th? m?c m?i. Ch? ?? n?y kh?ng t?
migrate/resume production checkpoints v? kh?ng t? publish l?n Drive/Hugging Face.

```bash
python -B -m scripts.m2_coverage_first --verify /path/to/completed-output
```

Verify ch? ??c; thi?u COMPLETE, sai checksum/schema/receipt th? FAIL.

## Colab CPU ? ch?a ki?m ch?ng tr?n Colab

Checkout **immutable commit SHA trong b?o c?o b?n giao** v?o clone ri?ng, gi? LF;
install `requirements-m2.txt`. ??y l? replay/export cho t?p evidence ?? chu?n b?,
kh?ng ph?i CLI t? discovery/parse to?n 32.203 versions t? ??u.

??t A/D evidence ? `/content/ab-evidence`, recovery cache ? `/content/recovery-full`,
source ?? extract ? `/content/extracted/cohort_NNNN_corpus/<publication>/`.
Mount/copy d? li?u b?ng thao t?c c?a ng??i d?ng; helper kh?ng g?i Drive API.
Ch?y tr?n local scratch `/content`, kh?ng d?ng native campaign/output c?.

```python
import json
from pathlib import Path, PureWindowsPath
from src.m2.runner import parser_fingerprint
assert parser_fingerprint() == "ff8e58b40af6021d74867e1c5704964a533c62ade33dd9c63df3d2c3cf5db7ac"
plan = json.loads(Path("/content/ab-evidence/plan.json").read_text())
for paper in plan:
    paper["source"] = str(Path("/content/extracted") / paper["cohort"] / PureWindowsPath(paper["source"]).name)
Path("/content/plan-colab.json").write_text(json.dumps(plan))
```

```bash
python -B -m scripts.m2_coverage_first --mode coverage_first \
  --evidence /content/ab-evidence --recovery /content/recovery-full \
  --plan /content/plan-colab.json --output /content/coverage-first-NEW-RUN
python -B -m scripts.m2_coverage_first --verify /content/coverage-first-NEW-RUN
```

Adapter stream theo publication n?n kh?ng c? --workers; kh?ng b?a c? CLI.
N?u c?n t?o recovery cache m?i, helper best-effort h? tr? `--workers 2`, output
ph?i m?i. L?u to?n b? export+sidecar v?o m?t destination m?i sau khi verify, kh?ng
ch? copy ba Parquet r?i b? provenance. Kh?ng c?ng th?i gian cache replay v?i c?c
strict benchmark c? ?? g?i l? cold end-to-end corpus benchmark.

## Tests

```bash
python -B -m pytest tests/test_m2_coverage_first.py tests/test_m2_best_effort.py tests/test_m2_selective_recovery.py tests/test_m2_bulk_command_recovery.py tests/test_m2_tolerant_recovery.py tests/test_m2_final_correctness.py -q
```
