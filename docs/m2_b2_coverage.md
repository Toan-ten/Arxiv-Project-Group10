# B2 coverage-only benchmark trên Google Colab CPU

Notebook: [`m2_b2_coverage_benchmark.ipynb`](../notebooks/m2/m2_b2_coverage_benchmark.ipynb).
Helper: `python -X utf8 -B -m scripts.m2_b2_coverage <action> --config <json>`.

Đây là phép đo **coverage**, không thay benchmark hiệu năng cuối và không tạo dataset nộp bài. Không thay notebook pilot, full export, parser hoặc các historical guards.

## Trạng thái phát hành

Coverage CPU candidate đã qualification từ clean checkout. Notebook ghim runtime `e112678454000c667cfc8d9e864eddd60c20bc32`; source/helper/profile bytes được đối chiếu với Git blobs tại chính SHA đó. Candidate này dùng để đo coverage, chưa phải final performance benchmark hoặc dataset release. Colab/Drive thật chưa được chạy trong qualification.

SHA pilot `e48cdad3a03ada2a5a07e7e26ce91407a05dea2d` và publication `985089c1467c0a15cb7f59e8b92d5ef7fe46d483` được giữ nguyên, không dùng làm coverage runtime.

Parser B2 giữ fingerprint `bbda6403d1fa8e88b0f7c3fd768b421d099f21d9348f436beb2edfdace6fad8e`. Profile riêng `config/m2_b2_coverage_source.json` ghim source, helper coverage, các helper/policy cũ, requirements và assigned ranges. Runtime còn đối chiếu Git blob của từng file với commit được ghim; không chỉ kiểm tra HEAD hoặc fingerprint parser.

Runtime source được commit trước; notebook publication ghim SHA runtime trong commit riêng để tránh self-reference. Không repin manifest pilot hoặc historical guards. `local_qualification=True` chỉ dành cho kiểm thử local trước commit; mọi report gắn `UNCOMMITTED_LOCAL_QUALIFICATION`, campaign identity khác runtime đã commit. Notebook không bật chế độ này. Qualification release dùng strict committed identity, không dùng local bypass.

Clean runtime qualification: 41 targeted tests PASS, Plan/Smoke/Run/Resume/Report với fixture và strict identity PASS; 0 Parquet export. Với 3 publications thật (10 versions), full payload được đối chiếu với native evidence đã verified. Đây không phải kết quả coverage một cohort đầy đủ.

## Input và cấu hình

Mỗi root trong `INPUT_DRIVE_DIRS` phải trực tiếp chứa đủ:

- `cohort_NNNN_corpus.tar.gz`
- `cohort_NNNN_corpus.manifest.json`
- `cohort_NNNN_corpus.tar.gz.sha256`

Không cần đổi cấu trúc corpus hoặc copy dữ liệu trên Drive. Có thể liệt kê trực tiếp bốn shortcut đã mount, ví dụ `/content/drive/MyDrive/M2_ALL_ARCHIVES/24120010`, `.../24120035`, `.../24120232`, `.../24120260` nếu mỗi shortcut trực tiếp chứa triplets. Nếu file nằm dưới `archives/`, thêm tầng đó. Mỗi root tường minh được resolve một lần; không đi đệ quy theo shortcut. Link bên trong archive/extracted files vẫn bị từ chối. Thiếu/trùng cohort hoặc triplet, checksum/assigned range sai đều dừng ở Plan.

Mặc định `START_COHORT = END_COHORT = 101`. Muốn nhiều cohort, dùng range liên tiếp trong 1–200; phải có đủ input cho toàn bộ range. `STUDENT_ID` là người chạy, không giới hạn owner của cohort. Output riêng: `/content/drive/MyDrive/ArxivGroup10/<STUDENT_ID>/m2-b2-coverage/<STUDENT_ID>/coverage-<identity>/`.

## Các bước Colab

1. Mở notebook coverage mới, chọn CPU trong Runtime → Change runtime type.
2. Configuration: nhập MSSV, giữ COVERAGE_COMMIT đã ghim, mặc định range 101–101 và chỉnh các input roots thực tế.
3. Mount: mount Drive. Chưa parse và chưa tạo campaign.
4. Setup: clone đúng SHA, kiểm tra checkout sạch, profile hash, source/helper pins và CPU; cài `requirements-m2.txt` trong runtime Colab.
5. Plan: đọc/verify tất cả triplets, in campaign và fingerprint; không ghi campaign hoặc input.
6. Smoke: xử lý publication đầu tiên **cùng toàn bộ versions**, trong campaign smoke riêng. Giữ range 101–101 cho lần đầu.
7. Run: chạy coverage cohort 101. Chỉ sau khi kiểm tra kết quả mới mở rộng range. Đổi range tạo campaign khác; không tự di chuyển cache giữa ranges hoặc fingerprints.
8. Khi bị ngắt: mở lại đúng release, Configuration → Mount → Setup → Plan → **Resume**. Không cần chạy Run trước Resume. Scratch mất thì re-extract từ archive đã pin; receipt còn trên Drive được verify rồi skip, không parse lại publication đã audit.
9. Report: đọc metrics receipts/markers, không gọi parser hoặc yêu cầu scratch. Output chỉ gồm bốn report files. Nếu có invariant violation, giữ dữ liệu, xem partial report và sửa nguyên nhân; không tự retry vô hạn.

Run/Smoke/Resume/Report ghi output Drive; Configuration/Setup/Plan không ghi campaign lên Drive. Không có ô upload Hugging Face hoặc migration campaign cũ. Chỉ chọn Run hoặc Resume theo trạng thái; không dùng Run all để chạy cả hai ô liên tiếp. Nếu hard-stop để lại `.b2-writer.lock`, không tự xóa: xác minh invocation trước đã chấm dứt, giữ snapshot và chỉ xử lý lock thủ công sau review. Không sửa receipts/markers để ép Resume.

## Audit không Parquet và Resume

Parser xử lý trọn publication để giữ cross-version union/canonical IDs. Trong RAM, helper kiểm tra JSON representation, official column types bằng Arrow, hierarchy/cycles/version root, unique canonical keys, citation/wildcard và **own-version bibliography evidence**. Tiếp đó chạy đúng `bibliography_policy()` và manual-References guard của B2, gồm source compilation path. Bibliography conflict không bị chọn giá trị thắng; raw success vẫn quarantine ở publication level.

Không gọi `runner.run()`, `export_parquet()` hoặc Parquet reader/writer. Sau mỗi publication chỉ giữ compact version/paper metrics, quality evidence, source/identity hashes và receipt chứng nhận audit tại thời điểm parse; không lưu toàn bộ scientific prose hay trees (quality evidence có thể giữ mẫu ngắn). Chỉ giữ trees của publication đang xử lý; publication lớn vẫn có thể dùng nhiều RAM.

Receipt publication và cohort marker được ghi bất biến, atomic, checksum-verified. Resume kiểm tra lại archive/source manifests, source fingerprint, identity, receipt hash/counters/selection và marker. Receipt coverage **không phải native checkpoint**, không thể dùng để xuất Parquet hoặc trộn với pilot/full export. Report xác minh receipt chain và archive pins, không giả vờ re-audit full tree đã không lưu. SHA-256 là kiểm tra integrity/provenance, không là chữ ký chống người sửa đồng thời mọi artifacts.

`reports/<content-hash>/` chứa đúng:

- `benchmark_summary.json`: identity, counters, denominators, per-cohort statistics, top error families, quarantine provenance, checksums ba CSV.
- `version_results.csv`: status/gate/quarantine/error/root và counts mỗi version.
- `paper_results.csv`: counts và all-version outcomes mỗi publication, parse+audit seconds.
- `m2_errors.csv`: parse/input/unavailable errors và quarantined raw successes.

`definition.json`, `inputs/`, `receipts/`, `completed/` là internal Resume evidence, không phải dataset. Snapshot report hoàn chỉnh không bị ghi đè. Khi Run bị ngắt, partial snapshot chỉ chứa publication đã audit; Report về sau dùng cohort completion markers để tránh gọi một cohort dở dang là hoàn tất.

## Đọc tỷ lệ và runtime

Các fraction là 0–1, nhân 100 để hiển thị %. `raw_success_fraction_all` và `gate_accepted_fraction_all` dùng mọi versions đã verified, gồm empty/no-source/input-error. Eligible denominator = `success + parse_error`; missing source/input errors báo riêng. Quarantined versions nằm trong raw success, không nằm trong gate-accepted success. Paper success đòi hỏi **mọi version** success/accepted; metric `all_versions_processed` riêng cho success hoặc no-TeX hợp lệ, không quarantine. Partial report không ngoại suy phần chưa chạy; mẫu số 0 trả `null`, không giả 0%.

Runtime trong summary là tổng publication parse + in-memory audit + quality policy, không gồm staging/fingerprinting/archive/report I/O và không cộng thời gian Resume cache như một lần parse mới. Vì vậy không so trực tiếp với end-to-end benchmark cũ. Không có số đo Colab thật trong lượt chuẩn bị này. Không Parquet/trees trên Drive sẽ giảm đáng kể output I/O/disk; tốc độ parser không được cải thiện và chưa có hệ số speedup đo được. Plan/Resume vẫn đọc archive/source để kiểm tra integrity, nên Drive latency còn đáng kể. Scratch giữ bản extract; theo dõi free disk, không chạy full200 trước pilot. Parser timeout không bị đóng thành completed receipt; cần Resume sau review.

## Kiểm thử offline

```powershell
.\venv\Scripts\python.exe -X utf8 -B -m pytest tests/test_m2_b2_coverage.py tests/test_m2_b2_pilot_notebook.py tests/test_m2_b2_release.py tests/test_m2_b2_workflow.py tests/test_m2_b2_colab_readiness.py -q
```

Tests mới có guard chặn mọi lời gọi native/Parquet trong coverage, các mẫu số, quarantine, lỗi thật, Resume/partial, corruption/provenance, timeout, triplet duplicate/missing, range 1–200 và notebook byte pins. Một test tham chiếu dùng storage adapter trong RAM cho strict auditor nguyên bản để đối chiếu checkpoint/table equality và own-version invariants; không xuất file Parquet ngay cả trong qualification.
