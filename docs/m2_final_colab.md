# M2 — Một Colab notebook cho bốn thành viên

Dùng `notebooks/m2/M2_Colab.ipynb` trên Google Colab Web. Windows chỉ mở trình duyệt;
code thực thi trên Colab CPU/None. Configuration ghim immutable TOOLS_SHA của helper
đã review; Setup từ chối pin trống, branch name hoặc checkout không khớp. Parser và tools
được clone riêng để source identity không phụ thuộc publication commit của notebook.
Không thay pins/notebooks published cũ. Không tự upload Hugging Face.

## Configuration

Mapping thực từ `config/group10_id_ranges.json` tại parser commit đã ghim:

| MEMBER_SLOT | STUDENT_ID | Assigned cohorts |
|---|---|---|
| 1 | 24120010 | 0001–0050 |
| 2 | 24120035 | 0051–0100 |
| 3 | 24120232 | 0101–0150 |
| 4 | 24120260 | 0151–0200 |

Đổi STUDENT_ID và MEMBER_SLOT đúng hàng; START_COHORT/END_COHORT tính từ slot.
Helper kiểm tra mapping từ source đã ghim, từ chối ID/range không khớp.
INPUT_ROOT mặc định:
`f"/content/drive/MyDrive/M1-pipeline-optimization-full/{STUDENT_ID}/archives"`.
Đổi sang path của thư mục/shared shortcut đã mount nếu cần. Không dùng browser URL.
SHARED_OUTPUT_ROOT mặc định `/content/drive/MyDrive/M2_Group10_Output`; cả bốn người
phải trỏ tới cùng thư mục vật lý được chia sẻ và có quyền ghi. Tên MyDrive giống nhau
không chứng minh đó là cùng Drive folder. Public link không chứng minh quyền ghi.

Parser SHA: `b4e1560a8792f586de3f90d48f10e12ee20299f3`.
Fingerprint: `307044945351d46058b93fdcc5cb209b1f1f8cdaaa13233859ce5b1d473fa866`.
TOOLS_SHA phải là full immutable commit chứa đúng helper đã qualify; notebook có thể
ghim commit tools ngay trước commit publication của chính notebook, không tự tham chiếu future SHA.
Setup clone parser/tools riêng, verify Git blobs và actual SHA-256, CPU-only, dependencies.
Profile riêng từng MSSV. Không trộn helpers/checkpoints/fingerprints cũ.

## Input triplets và BBL

Mỗi INPUT_ROOT chứa trực tiếp, không recursive scan toàn Drive:

```text
cohort_NNNN_corpus.tar.gz
cohort_NNNN_corpus.manifest.json
cohort_NNNN_corpus.tar.gz.sha256
cohort_NNNN_bbl_artifacts.tar.gz             # optional, nhưng nếu có phải đủ triplet
cohort_NNNN_bbl_artifacts.manifest.json
cohort_NNNN_bbl_artifacts.tar.gz.sha256
.cohort_NNNN_corpus.tar.gz.lock              # metadata, không xóa/đổi
```

Corpus archive/sidecars/ownership/expected IDs dùng validator M1 hiện có. Missing,
corrupt, unsafe paths và duplicate inputs bị từ chối. INPUT_ROOT shortcut được resolve
trước kiểm phạm vi, không traversal tùy ý. Không tự tạo input thiếu.
BBL triplet giữ nguyên validator và native adapter; notebook tuần tự dùng workflow `m2-final-native-sequential-v3`, tách workflow v2 đã phát hành.
Plan kiểm cohort/name, archive SHA-256, manifest/per-file hashes bằng streaming tar;
không đọc cả archive vào RAM. Bounds hiện tại: 100.000 regular files, 32 MiB/file và
2 GiB tổng extracted bytes; sidecar JSON tối đa 32 MiB. Chặn links, duplicate/path
traversal, thiếu triplet, thiếu disk hoặc quá budget. Các bounds là policy kỹ thuật
candidate, không phải yêu cầu học phần. File vượt budget bị từ chối rõ, không truncate.

Plan ghi `VERIFIED_PENDING_NATIVE`, consumed=False. Run extract lại vào temp local,
kiểm identity không đổi, gọi `verified_bbl_artifacts` đối chiếu M1 manifest/index,
MSSV/arXiv ID/version và source checksums rồi truyền directory đã verified vào
`runner.run(..., bbl_artifacts=...)`. Native directory staging chỉ gặp files đã cap
32 MiB; tránh native archive.read_bytes không giới hạn theo kích thước archive.

Adapter candidate riêng trong `m2_final_export.py` kiểm exact native definition có
`bbl_artifacts_fingerprint`; không sửa `b2.execute`, guards/profiles published.
Campaign key chứa corpus identity, BBL archive/sidecar/per-file hashes, native artifact
fingerprint và helper profile. Đổi BBL làm identity khác: không Resume campaign cũ.
Chưa có automatic migration từ workflow v1 hoặc helper cũ; không overwrite kết quả cũ.

`external_bbl_usage.json` là receipt checksummed trong native wrapper. CONSUMED đòi
native bibliography entry source_file/source_provenance.sha256 hoặc conversion note
khớp đúng file/hash/own-version binding, kèm bibliography evidence. Merely forwarding
argument hoặc verify checksum chưa được tính consumed. VERIFIED_UNUSED_OR_REJECTED
cho artifacts chưa đóng góp; unused_files gồm cả index/derived metadata chưa được
đọc như BBL. Invalid required provenance bị exception, không có completion marker;
partial report recipe giữ stop_reason. Nếu không có external triplet mà source cần,
version giữ parse_error rõ ràng, không tạo bibliography thay thế.

Native policy/quarantine/schema/citation aliases không đổi. Usage được lưu trong
cohort reports, member summary/manifest và per-member summaries trong GROUP_FINAL.
Report/Finalize re-audit durable receipts; không cần tar/scratch cũ còn tồn tại.
Resume vẫn kiểm input/BBL identity hiện tại trước skip. Tests fixtures chứng minh
consumption. Qualification local trên cohort 0100 thật cũng đã PASS (chi tiết ở cuối);
chưa chạy Colab/Linux hoặc truy cập/tải Drive trong qualification Windows.

## Workflow tuần tự v3 (local, chưa phát hành)

1. **Configuration:** nhập MSSV/slot, paths và xác nhận pins một lần. Mặc định
   `RUN_50_COHORTS=False`, `GROUP_FINALIZE=False`, `ALLOW_PARTIAL_EXPORT=False`.
   `TOOLS_SHA` đang trống có chủ ý: helper mới chưa commit/publish. Setup từ chối pin
   trống và helper v2; không điền SHA cũ để vượt guard. Sau review, cần commit helper
   rồi pin notebook bằng immutable SHA mới; không thể lấy SHA tương lai trước commit.
2. **Setup:** clone parser/tools riêng, verify sạch đúng SHA, fingerprint, CPU và helper
   v3. Clone/dependency log ở local `/content`; Mount sao chép log + environment lên Drive.
3. **Mount/profile:** đọc input, resolve shared folder, probe quyền ghi/read-back;
   chỉ tạo probe của chính invocation rồi xóa probe đó. Profile mới tại
   `<SHARED>/<MSSV>/profiles/<TOOLS_SHA>/sequential-v3/`; không sửa profile/campaign cũ.
4. **Plan:** kiểm đủ 50 M1 triplets, archive/manifest/checksum, optional BBL triplets,
   profile/source/helper identity và receipts. Không parse hoặc tạo campaign. Nếu có
   campaign exact-match, audit lại từng completion marker/native receipt. Chọn cùng
   definition/hash canonical; không chọn newest hoặc copy guessed path.
5. **Run / Resume:** chỉ sau khi người dùng chủ ý đặt `RUN_50_COHORTS=True`. Kiểm Plan
   lại ngay trước xử lý. Fresh dùng `run`; existing exact matching campaign dùng
   `resume`. Không cần ô Smoke riêng, ACTION hay rearming, không cần copy campaign
   giữa cells. Mỗi cohort audit/publish durable report xong mới in `OK` hoặc
   `SKIPPED (verified)` và flush ngay; parse_error của versions vẫn là kết quả hợp lệ
   được ghi trong CSV, không gọi cohort ERROR vì lý do đó.
6. **Report:** audit campaign đã được Plan chọn; snapshot CSV/JSON bất biến, không parse.
7. **Member Finalize:** cần opt-in run và đủ 50 receipts, audit lại rồi xuất ba bảng.
   `ALLOW_PARTIAL_EXPORT=True` chỉ cho PARTIAL_WORKING_OUTPUT; không cho thiếu receipts.
8. **GROUP_FINALIZE (optional):** coordinator bật riêng, chọn rõ bốn member snapshots.
   Không tự chạy trong workflow thành viên; helper kiểm identity/ranges/duplicates/native
   values và xuất GROUP_FINAL. Không tự upload HF.

Run all mặc định không parse hoặc Member/Group Finalize. Setup/Mount có clone/install
local và ghi profile/log/probe trên Drive; Plan chỉ kiểm inputs/receipts; Report có ghi
snapshot audit nếu đã có campaign. Output ngắn tiếng Việt, evidence đầy đủ ở logs/receipts.

### Resume và safety thay Smoke

Khi runtime mất: Configuration (cùng identity, run acknowledgement có chủ ý) → Setup →
Mount → Plan → Run / Resume → Report → Finalize. Campaign identity v3 chứa parser FP/SHA,
helper/profile hashes, source triplets, range/member ownership, external BBL hashes và
scope. Chỉ một exact matching canonical candidate được tự nhận; nhiều matching paths
phải STOP/in đường dẫn để chọn rõ `CAMPAIGN`. Explicit path sai/stale/missing bị từ chối.
Không migrate v2, không dùng outputs dưới helper/FP cũ. Writer lock phải review writer
thực tế; không tự xóa lock. Native paper checkpoints dở dang chỉ reuse sau native checks
đúng source/BBL/profile identity. Đổi identity/config sau Mount bị chặn, phải chạy lại các
bước thiết lập; không âm thầm chuyển campaign.

Smoke UI cũ không được xóa guard trên release đã phát hành. v2 vẫn có workflow/profile
riêng; tests UI Smoke/arming được chạy trên notebook immutable đã phát hành tại
`739539ad9ad4a3a972c3a5a94170856ee1929230`. v3 là profile explicit mới (`freeze --sequential`,
config `workflow=m2-final-native-sequential-v3`), mismatch v2/v3 bị reject. Preflight trước
native Run kiểm identity, assignment, đủ triplets, checksums/path bounds/BBL hashes,
source ownership/version bindings, campaign definitions và native strict audits.
Không bỏ own-version evidence, quarantine hoặc checkpoint validation. Source/BBL bindings
được xác minh khi materialize từng cohort ngay trước native parse; Plan không giả vờ
đã parse hay đã chứng minh BBL CONSUMED khi mới verify archive.

Lỗi Run được lưu `events/<uuid>/{error.json,traceback.txt}` và partial report nếu storage
cho phép. Mọi helper command lưu stdout JSON/stderr đầy đủ tại
`<SHARED>/<MSSV>/logs/<TOOLS_SHA>/`; không in toàn bộ JSON/per-paper spam. Khi storage
không ghi được, không thể bảo đảm diagnostic đã durable: notebook báo log path và dừng,
không tự tạo completed marker. Không retry vô hạn/xóa checkpoints/ghi đè attempts.

## Output

```text
SHARED_OUTPUT_ROOT/
  <MSSV>/
    profiles/<TOOLS_SHA>/sequential-v3/{parser,workflow}.json
    logs/<TOOLS_SHA>/...
    checkpoints/native-<identity>/
      definition.json
      inputs/NNNN.json
      completed/NNNN.json
      metrics/NNNN.json
      cohort_reports/NNNN.json
      results/NNNN/b2-*/native/run-*/papers/.../result.json
      results/NNNN/b2-*/native/run-*/data/{elements,hierarchy,bibtex}/part-00000.parquet
      reports/<recipe-hash>/...
      finalized/<recipe-hash>/...
    huggingface_ready/
      elements.parquet
      hierarchy.parquet
      bibtex.parquet
      benchmark_summary.json
      member_manifest.json
      version_results.csv
      paper_results.csv
      cohort_results.csv
      m2_errors.csv
      error_statistics.csv
      book_summary.csv
      recipe.json
      checksums.json
      REPORT_COMPLETE.json
    reports/<recipe-hash>/...              # CSV/JSON, không duplicate bảng
    run_manifest.json
  GROUP_FINAL/
    elements.parquet
    hierarchy.parquet
    bibtex.parquet
    group_summary.json
    benchmark_summary.json
    validation_report.json
    checksums.json
    REPORT_COMPLETE.json
```

Member snapshot tạo trong staging, validate native receipts và values rồi rename;
không write ba bảng incrementally vào huggingface_ready. Existing khác identity/content
bị từ chối, không overwrite. Interrupted stages giữ lại để review; retry stage mới,
không xóa data cũ. Pointer run_manifest viết immutable sau snapshot; retry có thể hoàn
thành pointer nếu ngắt giữa rename/pointer. Không di chuyển native checkpoints.

GROUP_FINALIZE chỉ đọc bốn snapshots được chọn cùng native campaigns, không auto newest
hoặc cross-campaign guessing. Cả bốn phải đúng mapping 50 cohort; kiểm parser/tools/helper,
schemas, receipt/input provenance, per-publication native audit và table equality.
Các source archive hashes là evidence của lượt validation/materialization; group re-audit
receipts bền vững, không yêu cầu private INPUT_ROOT/scratch của thành viên còn mount.
Không tuyên bố đã tải/rehash lại original archives khi chỉ đọc durable receipts.
Duplicate publications/versions/element IDs bị từ chối; không union lại publication split.
Bibliography dedup chỉ trong native publication, không trộn works của papers khác.

Streaming row groups 4096 + SQLite uniqueness, không load toàn bộ parse trees. IDs/versions
inventory giữ gọn; từng publication/cohort được audit rồi giải phóng. Group rates lấy tổng
counts/mẫu số, không cộng hay trung bình percentages. Member diagnostics còn nguyên và
được tham chiếu bằng checksums trong group_summary. Ba bảng riêng vẫn dùng độc lập.

## Readiness và metrics

COMPLETE nghĩa đủ cohort receipts, không tự đồng nghĩa dataset_ready.
ALLOW_PARTIAL_EXPORT=False từ chối errors/omissions/quarantine chưa giải quyết.
True cho **PARTIAL_WORKING_OUTPUT**, giữ diagnostics và dataset_ready=False;
không bao giờ cho thiếu assigned cohort receipts giả thành campaign hoàn tất.
Raw body success chỉ status=success; bibliography_only/bbl_fallback không được tính.
Gate accepted và quarantine tách riêng. All-version/eligible denominators rõ trong summary.
Version coverage và publication coverage khác nhau; omissions không bịa thành versions.
Native element-before/after dedup có counters; bibliography-before không có tin cậy vẫn null.
Wall là original cohort extract/parse/write/audit, không gồm Setup/Plan/final aggregation;
sum resumed times không phải cold full-corpus benchmark. RAM sample 0.1s summed helper+
children RSS, shared pages có thể trùng. Group báo sum original times và max per-cohort RSS,
không gọi đây là end-to-end group peak. Không có benchmark thật trong task chuẩn bị.

Book đọc snapshot CSV/JSON để sinh figures/tables lúc build, không gọi crawler/parser.
Không upload Hugging Face trong notebook này.

## CLI thật và kiểm thử

`m2_final_export.py freeze --profile-dir PATH --tools-commit FULL_SHA --sequential` tạo profile v3. Không thêm `--sequential` giữ workflow v2; không thay profile cũ.
Actions `plan`, `smoke`, `run`, `resume`, `report`, `finalize`, `group_finalize` dùng
`--config CONFIG_JSON`. Helper gọi `archive.materialize`, `b2.execute`, native runner,
`coverage.audit_publication`, Arrow schemas và bibliography policy hiện có.
Local fixtures opt-in `freeze --local-development`, config `allow_local_development=true`;
notebook không dùng opt-in development.

Chưa chạy Colab/Linux/Drive thật. Cần pilot CPU: dependency wheels, available disk,
shortcut ownership, bốn người cùng folder có quyền ghi, FUSE rename/read-back/durability,
reconnect và locks. Local fixture permission failures không chứng minh Drive ACL.
Có thể cần output root mới/versioned cho release mới; không overwrite qualified snapshot.

Dung lượng cần tính cả native outputs, consolidated snapshot, huggingface_ready,
GROUP_FINAL và staging. Scratch hiện giữ các cohort đã extract; không tự xóa.
Validator dừng nếu thiếu scratch disk. Nếu cần runtime Colab mới, giữ nguyên Drive
campaign/profile và Resume: receipts verified được skip dù mất scratch.
Không suy từ fixture nhỏ rằng 50 cohort thật chắc chắn vừa một runtime/disk quota.

## External BBL thật đã qualification trên Windows

Sáu files M1 nguyên bản tại `D:/NM_KHDL/m2_external_bbl_real_input/archives/` đã được
kiểm checksum/manifest/ownership/version bindings và chạy native adapter:

```text
cohort_0100_corpus.tar.gz
cohort_0100_corpus.manifest.json
cohort_0100_corpus.tar.gz.sha256
cohort_0100_bbl_artifacts.tar.gz
cohort_0100_bbl_artifacts.manifest.json
cohort_0100_bbl_artifacts.tar.gz.sha256
```

Cohort 0100 thuộc 24120035/slot 2: 100 publications / 153 versions, 71 external BBL
eligible; 7 versions / 5 publications thực sự consume, 64 eligible-unused. Bảy consumed
versions đều bibliography_only, không phải scientific-body success. Native result có
60 body success (52 gate-accepted, 8 quarantine), 68 bibliography_only, 2 bbl_fallback,
18 parse_error, 5 empty_no_tex. Ba bảng 18.223 elements / 21.499 hierarchy / 4.825 bibtex
đúng schema; Resume 0 parser calls, 140 campaign files giữ nguyên hashes. Output vẫn
PARTIAL_WORKING_OUTPUT, dataset_ready=False. Không suy rộng thành mọi cohort đã qualify.
Sáu input files giữ nguyên bytes; không ghép hoặc sửa manifest/checksum. Source retained-BBL
2501.02727v1 là compatibility test riêng, không được tính là external consumption.

## Qualification và pilot Colab còn lại

Windows fixture tests không chứng minh Colab/Linux/Drive FUSE hoặc ACL thật. Sau khi
review/publish helper v3 và pin notebook, cần kiểm CPU/dependencies, shared physical root,
Drive write/read-back/rename, scratch/output disk, một phiên ngắt/Resume và logs.
Không đổi range member để tái sử dụng campaign khác; pilot riêng dùng generic helper
config không có member_slot, có output/profile identity riêng, không dùng để GROUP_FINAL.
Không có benchmark thật được chạy trong task này. Bằng chứng cohort 0100 ở trên là
qualification của adapter đã phát hành; không được gọi đó là Colab v3 production run.
