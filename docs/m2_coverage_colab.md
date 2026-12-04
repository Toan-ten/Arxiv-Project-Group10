# Coverage-first Colab CPU export

Notebook: `notebooks/m2/M2_CoverageFirst_Colab.ipynb`.
Runtime immutable: `f5ed336341e1669cd1f0c84d37cc3419ea826050`.
Parser source: `ca032b193a4419093a459859b9fff4f02f3bc670`.
Fingerprint: `ff8e58b40af6021d74867e1c5704964a533c62ade33dd9c63df3d2c3cf5db7ac`.
Không thay parser, execution.py, runner.py, profile hay notebook production.

## Cấu hình bốn thành viên

| STUDENT_ID | START_COHORT | END_COHORT |
|---|---:|---:|
|24120010|1|50|
|24120035|51|100|
|24120232|101|150|
|24120260|151|200|

Input mặc định: `/content/drive/MyDrive/M1-pipeline-optimization-full/{STUDENT_ID}/archives`.
Có thể dùng shortcut target cụ thể hoặc folder cha chứa bốn member shortcuts.
Mỗi cohort cần `cohort_NNNN_corpus.tar.gz`, `.manifest.json`, `.tar.gz.sha256`.
BBL tùy chọn, nhưng nếu có phải đủ triplet tương ứng `_bbl_artifacts` cùng folder.
Thiếu/trùng input thì dừng; không tải hoặc sửa source M1.

Output mới: `/content/drive/MyDrive/M2_CoverageFirst_Output/<STUDENT_ID>/coverage-first-<hash>/`.
Scratch: `/content/m2-coverage-first-scratch/<campaign>/`.
Identity gồm runtime SHA, helper hashes, parser fingerprint, member, range, timeout,
SHA archive và sidecars; không gồm worker count hoặc mount path. Đổi input/range/runtime
sẽ tạo campaign khác, không tự migrate hay reuse production checkpoint.

## Thứ tự chạy

1. Chọn CPU/None, sửa Configuration cho đúng member và range.
2. Mount Drive; Setup kiểm tra clean HEAD, immutable SHA và fingerprint; cài PyArrow26.0.1/psutil7.2.2.
3. Plan chỉ đọc sidecar/header và kiểm tra đủ cohort/owner. Receipt hiện diện chưa phải audit PASS.
4. Bật RUN_SMOKE=True; kiểm tra hai publication đầu. Smoke không tạo completed cohort receipt.
5. Bật RUN_EXPORT=True, tắt các action khác. Run xử lý tuần tự cohorts, tối đa WORKERS publications song song.
6. Reconnect: giữ đúng cấu hình; chạy lại1–4, bật RUN_RESUME=True, tắt RUN_EXPORT rồi chạy ô Resume.
7. Report re-audit package completed, không parse. Partial/errors/no-TeX giữ trong mẫu số.
8. Group-report: điền bốn campaign paths cùng runtime. Cần quyền đọc/shared output root hoặc member-folder shortcuts.
   Report mới được publish vào OUTPUT_ROOT/group-reports/<uuid>/reports; không sửa các campaign nguồn.
   Chỉ all_200_cohorts_complete=true khi đủ200 cohort unique. Không ngoại suy từ mẫu890.

Run all mặc định không parse/resume/benchmark. Mỗi action đọc cấu hình hiện tại, không capture giá trị cũ tại Setup.
Chỉ một runtime ghi mỗi campaign. Không upload Hugging Face tự động.

## Dữ liệu và Resume

Workers chỉ xử lý local scratch; coordinator ghi Drive. Queue kết quả bounded theo số workers.
Mọi versions của một publication ở cùng worker để giữ publication union/canonical keys.
Checkpoint publication gzip có checksum, source fingerprint và native audit provenance.
Upload file tạm, kiểm tra read-back SHA, rename và kiểm tra lại rồi mới sử dụng.

Package cohort chứa ba Parquet đúng native schemas, raw/opaque, audit, version_results JSON/CSV,
manifest, verification và COMPLETE. Receipt completed chỉ ghi sau kiểm tra publication/version
completeness, graph/schema/checksum và package read-back. Mỗi ZIP là một shard cohort.
Không giữ parse trees của cả20.000 publications trong RAM. Local checkpoint dùng cho export,
tránh đọc lại full tree từ Drive trong cùng cohort.

Resume re-audit output/package hoặc checkpoint trước khi skip parse. Corrupt/foreign/missing
phải dừng, không silent skip. Omitted M1 publications được ghi riêng, không tạo dữ liệu giả.
Strict/partial tách biệt; bibliography UNRESOLVED và citation chưa xác minh giữ diagnostics.
`dataset_ready=false` luôn giữ nguyên; scope_complete không đồng nghĩa dataset production ready.

Writer claim mới không liên quan lock production. Interrupt thông thường giải phóng claim của
chính writer. Hard disconnect: chắc chắn runtime cũ đã dừng, đối chiếu token rồi đặt
RESUME_LOCK_TOKEN. Claim cũ giữ thành retired evidence, không tự xóa hay tự takeover.
Filesystem Drive mount không bảo đảm POSIX transaction hoặc phát hiện folder ID trùng tên;
mất ownership/checksum phải dừng. Không có Drive API/capsule.
Notebook in heartbeat ra Colab và ghi log local; không block heartbeat bởi Drive logging.
Interrupt gửi signal tới toàn process group, gồm pool và version children; cần pilot Colab để xác nhận thực tế.

## Performance và phép đo

Dùng bounded ProcessPoolExecutor theo publication, chỉ coordinator publish.
Tham khảo pattern pool/coordinator ở `src/parse_main.py::run`:
https://github.com/dnhoang-2006/introds-arxiv-project/blob/main/src/parse_main.py
Không sao chép implementation. Parse-only của nhóm khác không tương đương end-to-end export.
Không sửa timeout/isolation hay scientific parser. Bỏ -B cho Run để dùng bytecode Python tiêu chuẩn;
không cache kết quả parse trong cold benchmark. OS/page cache không bị xóa để giả lập cold boot.

Cold benchmark cần opt-in, chạy1–2 cohorts, workers1 rồi2, fresh output/checkpoint/scratch mỗi lượt.
Output ở namespace _cold-benchmark-<uuid> dưới OUTPUT_ROOT; comparison JSON được publish trong
reports lượt2. Chỉ công nhận nếu toàn payload/statuses bằng nhau. Đây là workflow mới workers1/2,
không giả là phép đo production pipeline cũ. Benchmark outputs không tự nhập vào campaign Run50.

Timers gồm copy/checksum, extraction, input audit, checkpoint re-audit, publication parsing,
checkpoint publication, Parquet adaptation/write, export audit, package/read-back audit và total cohort.
parsing_active_wall_seconds là hợp các khoảng strict/recovery worker; worker_audit_active_wall_seconds
là hợp các khoảng source/native audit. Chúng có thể chồng nhau, không cộng để suy ra total wall.
coordinator_wait_wall_seconds trừ thời gian coordinator publish, không được gọi là parse thuần.
Key cũ parsing_and_native_audit_wall_seconds trong số đo v1 chỉ có ý nghĩa derived coordinator wait.
RSS là tổng parent+descendants lấy mẫu100ms; shared pages có thể đếm lặp và spike có thể bị bỏ lỡ.

## Số đo Windows thực tế, không phải Colab

Cùng cohort0100, 100 publications/153 versions, ba lượt cold output/checkpoint:

| Execution | Cold CLI wall | Strict | Partial | Failed |
|---|---:|---:|---:|---:|
|1 worker, spawn, -B|534,72s|60|78|15|
|2 workers, spawn, -B|502,45s|60|78|15|
|2 workers, spawn, bytecode mặc định|305,28s|60|78|15|

Cả ba cache_reused=0, full payload bằng nhau;48.364 elements,64.273 hierarchy,4.825 BibTeX.
Hash: `ef15b174307daa2a66c23b4e1519cc439451cecc1d4d42d39f23df5236ece8d1`.
Không có success→error trong153 records.5 no-TeX vẫn trong mẫu số,34 versions có bibliography
quality UNRESOLVED được ghi rõ, không nâng dataset_ready.

Speedup Windows1,752x, giảm khoảng42,9% wall. Không chứng minh Colab nhanh tương tự hoặc so với
mốc5 giờ production khác. Ngoại suy một cohort: khoảng4,17 giờ/50 theo cohort wall,4,24 giờ nếu
nhân cold CLI wall. Chỉ là ước tính Windows/source0100, không dự báo Colab hoặc kết quả200 cohorts.
Mẫu đầu có vài targeted test ngắn chạy nền; OS/bytecode cache không bị xóa. Colab cần đo riêng.
Spawn microbenchmark5 lần: -B trung bình0,690s; mặc định0,535s, không phải E2E.

CLI thực tế:
```bash
python -u -m scripts.m2_coverage_colab --config /content/config.json --action plan
python -u -m scripts.m2_coverage_colab --config /content/config.json --action smoke
python -u -m scripts.m2_coverage_colab --config /content/config.json --action run
python -u -m scripts.m2_coverage_colab --config /content/config.json --action resume
python -u -m scripts.m2_coverage_colab --config /content/config.json --action report
```
Local smoke và cold runs đã dùng triplet thật0100.43 targeted workflow/export tests PASS,
3 rechecks PASS sau làm rõ tên metric. Chưa chạy Colab/Linux/Drive persistence hoặc full200.
