# Coverage-first Colab CPU export

Parser ?? ??ng b?ng ? `ca032b193a4419093a459859b9fff4f02f3bc670`, fingerprint
`ff8e58b40af6021d74867e1c5704964a533c62ade33dd9c63df3d2c3cf5db7ac`.
Notebook: `notebooks/m2/M2_CoverageFirst_Colab.ipynb`. Runtime ???c ghim immutable
b?ng commit helper ri?ng, sau ?? notebook ???c commit ri?ng ?? tr?nh SHA t? tham chi?u.
Kh?ng d?ng notebook/runtime production c?. Kh?ng t? upload Hugging Face.

## B?n th?nh vi?n

| STUDENT_ID | START_COHORT | END_COHORT |
|---|---:|---:|
|24120010|1|50|
|24120035|51|100|
|24120232|101|150|
|24120260|151|200|

Input m?c ??nh:
`/content/drive/MyDrive/M1-pipeline-optimization-full/{STUDENT_ID}/archives`.
C? th? d?ng shortcut target c? th? ho?c folder cha b?n member shortcuts.
M?i cohort c?n `cohort_NNNN_corpus.tar.gz`, `.manifest.json`, `.tar.gz.sha256`.
BBL t?y ch?n nh?ng n?u c? th? ph?i ?? ba file t??ng ?ng
`cohort_NNNN_bbl_artifacts.tar.gz`, `.manifest.json`, `.tar.gz.sha256` c?ng folder.
Thi?u triplet ho?c tr?ng cohort th? d?ng; kh?ng t?i ho?c s?a source.
M?i versions c?a m?t publication ???c parse/union trong c?ng worker.

Output M?I: `/content/drive/MyDrive/M2_CoverageFirst_Output/<STUDENT_ID>/coverage-first-<hash>/`.
Scratch: `/content/m2-coverage-first-scratch/<campaign>/`.
Kh?ng tr? output v?o `M2_Group10_Output`, checkpoint production hay repo.
Identity g?m runtime SHA, to?n b? helper hashes, parser fingerprint, member,
range, timeout, SHA archive v? sidecars; kh?ng g?m worker count hay path mount.
??i range/runtime/input s? t?o campaign kh?c, kh?ng t? migrate campaign c?.

## Ch?y

1. CPU/None; s?a member/range/input ? Configuration, gi? output namespace m?i.
2. Mount Drive; Setup x?c minh HEAD s?ch + fingerprint + c?i PyArrow/psutil.
3. Plan: ch? sidecar/header; ki?m tra ?? range, owner, kh?ng duplicate. Receipt
   hi?n di?n ph?i re-audit khi d?ng; Plan kh?ng g?i parser.
4. B?t `RUN_SMOKE=True`; Smoke ki?m tra hai publication cohort ??u, kh?ng t?o
   completion receipt cohort. Checkpoint publication c? th? d?ng khi Run ti?p.
5. B?t `RUN_EXPORT=True`, t?t c?c action kh?c; Run x? l? tu?n t? cohorts v? t?i ?a
   WORKERS publications song song. Phi?n b?n l?i c? raw recovery n?u ?? evidence.
6. Reconnect: gi? ??ng Configuration/immutable runtime. Mount/Setup/Plan, b?t
   `RUN_RESUME=True` v? t?t RUN_EXPORT. Re-audit package/checkpoint r?i skip parse
   publication h?p l?; publication d? dang ???c ch?y l?i, kh?ng nh?n b?n record.
7. Report ??c v? ki?m tra package completed, kh?ng parse. `scope_complete` ch?
   n?i ?? x? l? h?t cohort ch?n, kh?ng ph?i `dataset_ready`.
8. ?i?n 4 campaign paths c?ng runtime ? GROUP_CAMPAIGNS ?? group-report t?nh t? l?
   t? version records unique th?c t?. `all_200_cohorts_complete` ch? true khi ??
   ??ng 200 cohort. Summary JSON/CSV ???c l?u v?o group-reports/<uuid>/reports tr?n Drive sau audit.

Run all m?c ??nh kh?ng parse/resume/benchmark. M?i action ??c c?u h?nh hi?n t?i,
kh?ng capture worker/range c? t?i Setup. Kh?ng ch?y hai runtime c?ng campaign.

## Ki?m ch?ng v? durability

Coordinator t?o c?c folder b?n v?ng m?t l?n; workers ch? x? l? local scratch.
M?i publication c? gzip checkpoint v?i payload checksum + source/native audit
provenance. Ghi upload t?m, read-back SHA, rename, read-back SHA, m?i d?ng.
Package cohort ch?a ba native-schema Parquet, raw/opaque, audit, version_results,
manifest, verification v? COMPLETE. Receipt completed ch? ghi sau ki?m tra full
publication/version count, output graph/schema/checksum v? package read-back.
Cohort ZIP l? shard s? d?ng ???c, kh?ng c?n gi? to?n b? 20.000 publications trong
RAM. B?o c?o strict v? partial ri?ng, l?i v? no-source v?n ? m?u s? version.
`dataset_ready=false` lu?n gi? nguy?n: partial/unresolved kh?ng tr? th?nh d? li?u
production ?? nghi?m thu. Kh?ng t? gh?p bibliography t? phi?n b?n kh?c.

Resume ch? d?ng receipt trong campaign c?ng identity. Corrupt/foreign/thi?u
package ph?i d?ng, kh?ng silent skip. Smoke kh?ng g?i full cohort complete.
Nh?ng publication input M1 b? omitted ???c ghi ri?ng, kh?ng t?o d? li?u gi?.

Writer claim `.coverage-first-writer.lock` m?i kh?ng li?n quan lock production.
Interrupt th?ng th??ng gi?i ph?ng claim c?a ch?nh writer. Hard disconnect c? th?
?? l?i claim: d?ng runtime c? ch?c ch?n, ??i chi?u token, ??t RESUME_LOCK_TOKEN
r?i Resume. Claim c? ???c rename th?nh retired evidence; kh?ng t? x?a/takeover.
Filesystem Drive mount kh?ng c? guarantee transaction POSIX ho?c kh? n?ng nh?n
folder ID tr?ng t?n. M?t ownership/checksum ph?i d?ng. Kh?ng c? Drive API/capsule.
Notebook g?i heartbeat ra Colab, ghi log local; kh?ng block heartbeat b?i Drive
log. Khi interrupt, kill to?n process group g?m pool/version children (Colab).
Windows tests kh?ng ch?ng minh h?nh vi Colab process group hay Drive mount.

## T?c ?? v? ph?p ?o

Kh?ng ??i `src/m2/execution.py` ho?c runner: b?o to?n fingerprint v? timeout
isolation. Pool theo publication, queue bounded b?ng s? workers. K?t qu? ho?n t?t
???c audit v? l?u b?i coordinator. Local checkpoint ???c d?ng l?i cho export,
tr?nh ??c full tree qua Drive l?n n?a trong c?ng cohort. M?i checksum v?n gi?.
Tham kh?o pattern pool/coordinator t?i
https://github.com/dnhoang-2006/introds-arxiv-project/blob/main/src/parse_main.py
`run` (ProcessPoolExecutor/as_completed); kh?ng sao ch?p implementation.
Con s? parse-only c?a nh?m kh?c kh?ng t??ng ???ng end-to-end export c?a nh?m.

`--action benchmark` y?u c?u confirm_cold_benchmark=true v? 1?2 cohorts.
Ch?y 1 worker r?i 2 workers, fresh output/checkpoint/scratch m?i l??t; ch?a x?a
OS file cache n?n c?ng b? l? application-cache cold, OS cache uncontrolled.
So s?nh to?n publication output table hashes/statuses, kh?ng ch? s? row.
??y l? so s?nh concurrency c?a workflow m?i, kh?ng gi? l? ?o pipeline production
c?. Ch?a c? baseline end-to-end c? c?ng source tr?n Colab th? kh?ng b?o speedup
so v?i 5 gi? c?a l?n ch?y kh?c.

Timings receipt: copy/checksum, extraction, input audit, checkpoint re-audit,
parsing+native audit wall, checkpoint publication, export+semantic audit,
package/read-back audit, durable package publication, total cohort.
C?c stage ph?i h?p audit/export kh?ng ???c g?i l? parse-only. Parallel job times
kh?ng c?ng th?nh wall time. Resource report l?y peak t?ng RSS coordinator v? m?i
descendant ?ang s?ng m?i 100ms; c? th? ??m shared pages hai l?n v? b? l? spike.
Total process wall trong cold benchmark c?n g?m Setup context/report re-audit.
Estimate 50 = th?i gian/cohort completed trung b?nh * 50; ch? ngo?i suy t? scope
?? ?o trong m?i tr??ng ??, kh?ng ??m b?o t?c ?? Colab/corpus kh?c.

Local smoke d?ng real triplet cohort0100, output ri?ng ngo?i repo. Colab CPU,
Linux dependencies, interrupt process-group v? Drive persistence c?n pilot th?c.
Kh?ng b?o local Windows l? Colab PASS.

CLI th?t:
```bash
python -u -m scripts.m2_coverage_colab --config /content/config.json --action plan
python -u -m scripts.m2_coverage_colab --config /content/config.json --action smoke
python -u -m scripts.m2_coverage_colab --config /content/config.json --action run
python -u -m scripts.m2_coverage_colab --config /content/config.json --action resume
python -u -m scripts.m2_coverage_colab --config /content/config.json --action report
```

### B? sung stage metrics v? bytecode

`parsing_active_wall_seconds` l? ?? d?i h?p c?c kho?ng strict/recovery parsing
c?a workers (bao g?m spawn v? x?c minh source cu?i). `worker_audit_active_wall_seconds`
l? h?p c?c kho?ng worker source/native audit. Hai kho?ng c? th? ch?ng nhau khi
publication kh?c nhau ch?y song song, kh?ng c?ng ?? suy ra total wall.
`parquet_export_seconds` g?m adaptation/serialization/write; `export_audit_seconds`
?o l?n verify export ri?ng. Package/read-back audit c? timer ri?ng.

Kh?ng d?ng `-B` cho Run/Resume: d?ng bytecode cache Python ti?u chu?n, kh?ng cache
k?t qu? parse hay d?ng l?i checkpoint trong cold benchmark. Microbenchmark spawn
???c b?o ri?ng, kh?ng coi l? end-to-end speedup. Cold benchmark output th?c t? ghi
v?o namespace m?i `_cold-benchmark-<uuid>` d??i OUTPUT_ROOT (Drive n?u c?u h?nh
Drive); summary comparison c?ng ???c publish/checksum trong reports c?a l??t 2.
OS/page cache v? Python bytecode kh?ng b? x?a ?? gi? l?p m?y cold boot.

?? t?ng h?p b?n th?nh vi?n b?ng group-report, c?ng OUTPUT_ROOT ph?i d?n t?i folder
nh?m ???c share; c? th? ??t shortcut t?i folder chung trong MyDrive c?a m?i ng??i.
N?u m?i ng??i d?ng folder output ri?ng, c?n chia s? v? th?m b?n member-folder
shortcuts v?o root t?ng h?p r?i ?i?n ??ng explicit campaign paths; kh?ng copy hay
merge checkpoint t? ??ng. Group-report ch? ??c campaign, report m?i ???c checksum/publish v?o OUTPUT_ROOT/group-reports/<uuid>/reports;
kh?ng s?a b?n campaign ngu?n. B?n scratch c?n l?i ?? ki?m tra.

## S? ?o local th?c t? (kh?ng ph?i Colab)

Cohort0100, member24120035, c?ng 100 publications/153 versions v? archive g?c:

| Execution | Cold CLI wall | Strict | Partial | Failed |
|---|---:|---:|---:|---:|
|1 worker, spawn, -B|534,72s|60|78|15|
|2 workers, spawn, -B|502,45s|60|78|15|
|2 workers, spawn, bytecode m?c ??nh|305,28s|60|78|15|

Ba l??t ??u fresh output/checkpoint, cache_reused=0; c?ng full payload hash
`ef15b174307daa2a66c23b4e1519cc439451cecc1d4d42d39f23df5236ece8d1`.
48.364 elements, 64.273 hierarchy, 4.825 BibTeX, kh?ng c? success?error trong 153
records n?y. Ngu?n 5 no-TeX v?n trong m?u s?; 34 versions c? bibliography quality
UNRESOLVED ???c gi? diagnostics, kh?ng n?ng dataset_ready.

Speedup Windows t?ng h?p 1,752x (~42,9% ?t wall time h?n), kh?ng ch?ng minh Colab
nhanh t??ng t? ho?c nhanh h?n m?c 5 gi? c?a l??t production kh?c.
Ngo?i suy t? m?t cohort: kho?ng 4,17 gi?/50 cohorts theo cohort wall, ho?c 4,24 gi?
n?u nh?n cold CLI wall. ??y l? ??c t?nh Windows tr?n source0100, KH?NG ph?i d? b?o
Colab ho?c k?t qu? 200 cohorts. M?u ??u c? v?i targeted test ng?n ch?y n?n; OS v?
bytecode cache kh?ng b? x?a. Colab c?n ph?p ?o ri?ng ? ? benchmark.
Spawn microbenchmark 5 l?n: -B trung b?nh0,690s; default0,535s, kh?ng ph?i E2E.
Kh?ng thay execution.py/timeout/isolation ch? ?? ??t speedup.

`coordinator_wait_wall_seconds` l? wall c?a coordinator ch? k?t qu?, tr? th?i gian
coordinator ki?m tra/publish checkpoint. Kh?ng d?ng n? l?m th?i gian parse thu?n,
v? workers c? th? ti?p t?c parse trong l?c coordinator publish. C?c s? ?o v1 c?n
key c? parsing_and_native_audit_wall_seconds ch? c? ? ngh?a derived wait n?y.
Th?i gian parse active ? source cu?i d?ng union worker intervals nh? tr?n.
