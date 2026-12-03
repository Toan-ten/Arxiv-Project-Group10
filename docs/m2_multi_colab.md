# M2 — Multi-run Recovery / Consolidated Export

Notebook mới: `notebooks/m2/M2_MultiRun_Colab.ipynb`.
Helper mới: `scripts/m2_multi_export.py`. Notebook/helper production cũ giữ nguyên.
Không cần dừng các phiên Colab đang dùng immutable SHA cũ để phát hành bản nâng cấp.

## Cấu hình và chạy phần còn thiếu

Giữ `STUDENT_ID`, `MEMBER_SLOT`, input/shared paths và parser pins đúng như notebook cũ.
Official scope lấy từ `config/group10_id_ranges.json`, luôn 50 cohorts mỗi MSSV.
`RUN_START_COHORT` / `RUN_END_COHORT` chỉ chọn processing subset bên trong scope đó.

Ví dụ MSSV 24120232 có campaign A đã hoàn tất 0101–0129:

```python
STUDENT_ID = "24120232"
MEMBER_SLOT = 3
RUN_START_COHORT = 130
RUN_END_COHORT = 150
SOURCE_CAMPAIGNS = ["/content/drive/MyDrive/M2_Group10_Output/24120232/checkpoints/native-ACTUAL_ID"]
RUN_CAMPAIGNS = []
RUN_50_COHORTS = True
EXPORT_VERIFIED_COHORTS = True
ALLOW_PARTIAL_EXPORT = True
GROUP_FINALIZE = False
```

Thay ACTUAL_ID bằng đường dẫn thực, không suy từ ví dụ. `SOURCE_CAMPAIGNS` phải được chọn rõ.
Nếu helper không tìm duy nhất original profile theo checksum trong `profiles/`, dùng:

```python
SOURCE_CAMPAIGNS = [{
    "campaign": "/.../original-native-campaign",
    "profile_dir": "/.../original-tools-profile-containing-workflow-and-parser-json",
}]
```

Không chọn reports/finalized/huggingface_ready thay campaign. Không sửa definition.json hay SHA cũ.
Chạy Configuration → Setup → Mount → Plan → Run/Resume → Report → Consolidate.
Plan audit sources, skip cohorts cũ đã verified và chia pending thành khoảng liên tục riêng.
Run chỉ xử lý khoảng cần làm. Nếu lỗi, dừng giữ receipts/logs và chạy Report cell kế tiếp.
Sau mất runtime, chạy lại cùng cấu hình và Plan; native campaigns mới được nhận bằng exact identity,
completed receipts audit lại rồi skip. Có lock thì dừng review, không xóa lock hoặc overwrite attempts.

Muốn chỉ xuất dữ liệu đã có: `RUN_50_COHORTS=False`, chọn sources và
`EXPORT_VERIFIED_COHORTS=True`. Không cần chạy parser hoặc đủ 50 cohort.

## Tương thích helper cũ

Allowlist ghim Git SHA và SHA-256 của native helper: 921d0beda7fb..., ef949d52c3b9...,
fbd7df5d1dac.... Native receipt/table/BBL-usage audits đã được đối chiếu bằng AST.
Bản ef và fbd chỉ khác null-handling trong producer `artifact_bindings`; audit completed results
không đổi. Exporter mới verify original profile, parser manifest/source/helper hashes từ immutable
Git objects, parser fingerprint, policy và native receipts; không execute arbitrary old helper code
hoặc đổi provenance cũ thành SHA mới. Old/local profiles chỉ được dùng với opt-in development
trong offline tests; notebook production không bật chế độ đó.

Không accept helper tùy ý, parser khác, bibliography policy khác, receipt hỏng, root/path chưa mount,
cohort trùng hoặc source không đúng MSSV. Nếu chưa chứng minh compatibility, dừng đúng operation;
không rewrite metadata để ép ghép. Có thể dùng workflow gốc xuất riêng.

Không cần original input tar còn mount khi consolidate: native receipts chứa triplet hashes và
verified extraction/native identity. Đây là re-audit durable evidence, không tuyên bố đã rehash
archive gốc vắng mặt. Khi Run/Resume vẫn phải có input và checksum chính xác như cũ.

## Partial export và snapshot

Export 5/50, 29/50, 40/50 hoặc 50/50 đều có ba Parquet đúng schema. Chỉ lấy completed cohorts
đã audit. Missing cohorts và missing publications/versions/errors/quarantine không bị bịa thành 0
hoặc success. Thiếu scope hoặc còn lỗi phải `PARTIAL_WORKING_OUTPUT`, `dataset_ready=False`;
đủ 50 không tự READY. Partial table export cần `ALLOW_PARTIAL_EXPORT=True` rõ ràng.
Report nhẹ không có Parquet, không cần partial acknowledgement.

```text
SHARED_OUTPUT_ROOT/
  subset_runs/<MSSV>/native-<identity>/...   # native checkpoints + receipts mới
  <MSSV>/profiles/<TOOLS_SHA>/multi-run-v1/{multi.json,native/...}
  <MSSV>/logs/<TOOLS_SHA>/...
  <MSSV>/multi_reports/<report_id>/...      # CSV/JSON, không parser
  <MSSV>/consolidated_exports/<export_id>/
    elements.parquet
    hierarchy.parquet
    bibtex.parquet
    export_manifest.json
    validation_report.json
    benchmark_summary.json
    version_results.csv
    m2_errors.csv
    checksums.json
    REPORT_COMPLETE.json
  GROUP_CONSOLIDATED/<export_id>/...       # optional, không chạm GROUP_FINAL cũ
```

Export ID theo recipe + source receipt hashes + exporter identity. Ghi staging riêng, kiểm schema,
counts, exact values, SQLite uniqueness và checksums rồi publish. Existing khác content bị reject,
không overwrite. Nguồn read-only; có thể giữ old sessions chạy, chỉ capture receipts đã hoàn tất.
Old writer locks không bị xóa hoặc coi là quyền sửa dữ liệu cũ.

## Group aggregation

Coordinator chọn bốn `consolidated_exports/<id>` snapshots mới trong MEMBER_SNAPSHOTS,
bật GROUP_FINALIZE riêng. Exporter audit lại original native sources, MSSV/range và ba bảng;
partial coverage giữ nguyên missing lists, không fake đủ 200. Không dùng member snapshot v1
huggingface_ready trực tiếp cho Group mới; hãy consolidate từ campaign gốc rồi chọn snapshot mới.
Group output tách `GROUP_CONSOLIDATED`, không sửa `GROUP_FINAL` hoặc tự upload Hugging Face.

## CLI

```text
python scripts/m2_multi_export.py freeze --profile-dir PROFILE --tools-commit FULL_TOOLS_SHA
python scripts/m2_multi_export.py plan --config CONFIG_JSON
python scripts/m2_multi_export.py run --config CONFIG_JSON
python scripts/m2_multi_export.py report --config CONFIG_JSON
python scripts/m2_multi_export.py consolidate --config CONFIG_JSON
python scripts/m2_multi_export.py audit --config CONFIG_WITH_EXPORT_PATH
python scripts/m2_multi_export.py group_finalize --config CONFIG_JSON
```

Parser chạy từ clean pinned checkout riêng; tools helper được gọi bằng path trong tools checkout.
Notebook tự thiết lập PYTHONPATH và profiles đúng; không gọi helper bằng checkout parser mới tùy ý.
Local tests dùng explicit development opt-in; không áp dụng vào production campaign.

Qualification Windows với tiny fixtures không chứng minh Colab/Linux/Drive FUSE/ACL. Trước Run
thật kiểm shared physical folder, permissions, available disk và logs. Không có full-corpus run,
Drive access hoặc HF upload trong task triển khai này.

## Cohort 0124: eligibility của external BBL

MultiRun lọc external BBL bindings theo source status `success` trước verifier; không
thay status, không bỏ publication/version khỏi native selection. Record `no_tex_source`
được giữ thành `empty_no_tex` khi thực sự không có TeX; source lỗi vẫn hiện trong kết quả.
Policy non-null sai kiểu vẫn bị từ chối. Source đủ điều kiện vẫn đi qua verifier nguyên
bản, bao gồm checksum, source ownership, version/index bindings và provenance.

Bản cập nhật chỉ nằm trong MultiRun adapter; `m2_final_export.py`, parser và notebook
production cũ giữ nguyên. Native source profiles của MultiRun `0b49b63aca64...` được
qualify riêng: native helper/audit bytes không đổi, receipts gốc được re-audit độc lập.
Không Resume campaign cũ bằng profile mới. Để giữ 0101–0123: chọn campaign cũ trong
SOURCE_CAMPAIGNS; đặt RUN_START_COHORT=124, RUN_END_COHORT=150; Plan → Run/Resume
chỉ chạy phần mới. Consolidate đọc cả nguồn cũ và mới, không migrate/relabel receipts.


## Cohort 0087: empty bibliography placeholder

Đã xác minh checkpoint production `2507.20303v1`, root `arXiv_version.tex`:
source có `\bibitem{}` trống; native parser giữ alias `"" → ""` và một dòng
BibTeX `misc` không metadata. Pinned policy nhầm alias rỗng với mapping vắng mặt.
MultiRun chỉ nhận diện placeholder hoàn toàn trống, có alias **trong chính version**
và dòng native BibTeX tương ứng. Placeholder được giữ nguyên trong checkpoint/Parquet,
ghi issue `EMPTY_BIBLIOGRAPHY_PLACEHOLDER`, publication vẫn `UNRESOLVED`.
Không dựng reference, không chuyển thành metadata đã xác minh hoặc cấp dataset READY.
Entry có nội dung/metadata, alias thiếu, target sai hoặc thiếu native row vẫn FAIL;
projected aliases, manual References và conflict policies cũ vẫn được kiểm tra.
Cả native-only và external-BBL paths dùng adapter riêng; parser/published helpers không đổi.

MSSV 24120035: giữ campaign `native-1530088e0318cd145ed1` trong `SOURCE_CAMPAIGNS`,
đặt `MEMBER_SLOT=2`, `RUN_START_COHORT=87`, `RUN_END_COHORT=100`.
Dùng notebook mới, tạo tools profile/campaign subset mới; **không** Resume campaign cũ
bằng tools SHA mới và không sửa definition/receipts cũ. Plan re-audit 0051–0086 rồi
Run chỉ xử lý 0087–0100; Consolidate đọc hai campaigns với nguyên provenance.
Profile production `fbd7df5d...` và native helper bytes đã có trong compatibility registry;
profile MultiRun `612457dc...` cũng được đối chiếu native helper bytes không đổi.
Khả năng ghép được kiểm thử bằng fixture original immutable helper; 36 receipts thật
trên Drive vẫn phải PASS re-audit tại Plan. Không suy từ fixture rằng chúng đã được kiểm tra.
Native cache 0087 cũ chỉ là attempt chưa certified: không thêm nó vào SOURCE_CAMPAIGNS,
không tạo completion marker thủ công và không di chuyển/ghi đè nó.


## Plan re-audit: candidate local, chưa phát hành

Plan không chạy parser cho source campaigns đã có completion receipts. Nó vẫn phải
kiểm tra source/helper identity, checksum từng evidence, publication/version ownership,
content/citations/bibliography quarantine và so sánh từng dòng của ba Parquet với checkpoints.
Vì vậy 36 cohort có thể cần đọc lượng dữ liệu lớn; marker tồn tại không đủ để skip audit.

Bản candidate thêm stderr progress `Cohort NNNN: re-audit started/verified` và heartbeat
`Chi tiết: Plan heartbeat ...` mỗi 10 giây, gồm stage/path và bytes đã đọc khi hash.
Stage phân biệt scan links, read/hash nguồn, decode JSON local, semantic audit,
Parquet row equality và xác minh source không đổi. Không có timeout tự bỏ qua audit.
Sau source re-audit, Plan còn hash corpus/BBL triplets của range mới; heartbeat ghi range đó.

Cache đọc chỉ tồn tại trong thư mục OS temporary cho **một cohort**, không phải campaign
hay receipt cache. Mỗi lần Plan mới đều đọc/hash nguồn lại. Hash, JSON decoding và Parquet
audits dùng cùng bytes đã đọc; không giữ raw JSON của mọi cohort trong RAM. Metadata file
được so sánh trước/sau copy, khi dùng lại và khi kết thúc; thay đổi quan sát được làm FAIL.
Cache được dọn khi return/exception/KeyboardInterrupt; hard-kill VM có thể để lại temp local,
không ghi marker hoặc thay đổi source Drive. Cần đủ local disk cho evidence của một cohort.
Filesystem không cung cấp snapshot atomic: không chạy writer khác trên source trong lúc audit.

Đường MyDrive và `.shortcut-targets-by-id` chỉ tương đương khi OS `resolve()` chứng minh
chúng về đúng cùng campaign. Không thay chuỗi prefix để ép match, không rewrite receipt,
không chấp nhận hai bản copy trùng tên/hash; links bên trong campaign vẫn bị từ chối.
Nếu mount cung cấp hai view không resolve tương đương, dừng để xác minh đường dẫn gốc.
Để tránh quét tìm profile, có thể chọn source bằng dictionary chứa `campaign` và
`profile_dir` gốc có `workflow.json`/`parser.json`; profile hash vẫn phải khớp definition.

Helper candidate có bytes mới: sau review cần commit/pin helper và freeze profile mới.
Không dùng profile hiện tại để giả nhận helper mới. Giữ 0051–0086 trong SOURCE_CAMPAIGNS
chỉ đọc; RUN range vẫn 0087–0100. Không Resume campaign cũ bằng identity mới, không tự
chọn hay hợp nhất 29 thư mục phân mảnh. Chưa truy cập hoặc đo latency trên Drive thật.
Notebook hiện còn ghim helper đã phát hành; chưa đổi pin trong lượt review này.


### Log transport cho invoke — candidate chưa phát hành

Không chỉ đổi thứ tự print/flush: ghi Drive đồng bộ vẫn có thể chặn heartbeat tiếp theo.
Trong lúc helper chạy, stdout/stderr được spool tại `CONTROL/logs/<action-uuid>/` trên
local runtime. Stderr raw bytes được giữ nguyên, còn các dòng Cohort/Chi tiết được in
ngay; không open/write/flush log Drive trong vòng đọc stderr. Native results/checkpoints
vẫn ở vị trí Drive mount như trước; đây chỉ là buffering log, không phải storage workflow mới.

Sau helper exit, notebook in rõ stage sync và mới copy stdout/stderr/receipt sang LOG_DIR.
SHA-256 được kiểm trước/sau; marker `.logs_complete.json` chỉ được ghi khi mọi log khớp.
Không ghi đè file đã tồn tại: nếu khác checksum thì dừng và giữ cả local/Drive copies.
Marker này xác nhận log, không xác nhận cohort hoàn tất hay dataset READY.

Khi bấm Stop: chỉ process tree của invocation được terminate, wait có giới hạn và kill
fallback nếu cần; không xóa locks hoặc receipts. Log local và receipt INTERRUPTED được giữ,
không khởi động background uploader và không chờ Drive để hoàn tất Stop. Sau review có thể
đồng bộ riêng logs bằng `export_helper.publish_command_logs(LAST_LOG_DIR, LOG_DIR)`;
không chạy lại parser. Nếu copy thất bại/đã ghi một phần, không tự xóa/overwrite để retry.

Nếu Drive sync sau khi helper exit bị chậm thì cell vẫn có thể phải chờ, nhưng helper đã
kết thúc và local logs còn nguyên. Hard reset/xóa VM trước khi sync có thể làm mất log local.
Mount/Profile ban đầu vẫn dùng Drive như trước. Không tuyên bố đã kiểm thử FUSE hoặc
Linux/Colab thực tế từ các Windows/fake-Drive tests.

Notebook candidate có capability guard yêu cầu `run_logged_command`; TOOLS_SHA cũ sẽ bị
chặn rõ ràng. Sau review phải commit/pin immutable helper mới rồi mới chạy Colab; chưa
đổi pin hoặc nhận profile cũ thay cho helper mới trong lượt chuẩn bị này.

## Explicit source cohort selection và dependency preflight

Source dạng string hoặc dictionary chỉ có campaign/profile_dir vẫn chọn mọi completion
receipt như trước. Không tự bỏ receipt hỏng. Dictionary mới hỗ trợ:

```python
SOURCE_CAMPAIGNS = [{
    "campaign": SHARED_OUTPUT_ROOT + "/24120010/checkpoints/native-a51d4b34298313ae225c",
    # Có thể thêm profile_dir gốc đã xác minh để tránh tìm profile theo hash.
    "include_cohorts": [*range(1, 18), *range(22, 43)],
    "exclusion_reasons": {
        "18": "MISSING_REQUIRED_ATTEMPT: attempts/a87de7e4468347e1af613db73c0f4c73.json"
    },
}]
RUN_START_COHORT = 18
RUN_END_COHORT = 50
RUN_CAMPAIGNS = []
RUN_50_COHORTS = False
EXPORT_VERIFIED_COHORTS = False
ALLOW_PARTIAL_EXPORT = True
```

include_cohorts phải là list integer không rỗng, không trùng, trong range của source;
mỗi cohort được chọn phải có completion receipt. exclusion_reasons là lời giải thích
được cấu hình rõ cho cohort không chọn; không phải một audit PASS hoặc chứng minh
mới về nguyên nhân mất file. Không có fallback tự loại cohort khi audit lỗi.

Chỉ 38 cohort 0001–0017, 0022–0042 của nguồn cũ được audit/reuse. Cohort 0018 cũ
không được đọc payload để audit, không được xóa/sửa receipt hay tái tạo attempt. Full
campaign ownership/profile identity và scan links vẫn giữ nguyên. Selection và lý do
được lưu tại recipe.sources[].source_selection trong Plan/manifest; audit_export tái
sử dụng selection đã đóng băng, không lấy selection hiện tại từ notebook để thay thế.

Preflight đọc completion/processed JSON như index chưa tin cậy, kiểm đường dẫn được
bảo vệ và sự tồn tại của input receipt, metrics, attempt, B2 identity, quality cùng
mọi dependency trong checksum index. Preflight của tất cả nguồn được chọn hoàn tất
trước audit nội dung/Parquet của cohort đầu tiên. Nó không hash toàn bộ payload,
không thay checksum/provenance/native audit và không bảo đảm file không đổi về sau;
full audit vẫn là điều kiện bắt buộc. Không có persistent PASS cache. Source payload
của cohort không chọn không được audit; scan tên/links của campaign vẫn có thể đi qua
thư mục đó. Writer lock nguồn chỉ được quan sát và giữ nguyên.

Nếu cả 38 nguồn PASS, Plan subset 0018–0050 phải có đúng pending 0018–0021 và
0043–0050, tổng 12. Cell 5 hoàn tất subset là 33/33; Report/Consolidate cộng sources
ngoài subset để đạt coverage 50/50. Các kết quả dở dang của nguồn cũ không tự được
migrate/reuse; chạy mới có thể parse lại chúng, giữ nguyên bản cũ. Report không parse
và không tạo Parquet; Consolidate/audit_export kiểm lại ba bảng, dedup/ownership và
exact native rows. Một cohort được chọn fail sẽ dừng operation.

Trước sử dụng, phải pin TOOLS_SHA tới full immutable commit chứa bản vá này rồi chạy
Setup. Notebook không tự tải HEAD mới nhất: giữ pin 568bcef... sẽ vẫn chạy helper cũ
không hiểu selection. Commit local chưa push sẽ chưa dùng được từ GitHub/Colab;
không thay pin thành SHA chưa tồn tại trên remote rồi coi như release đã phát hành.
Parser SHA/fingerprint giữ nguyên. Không dùng native profile cũ làm profile của helper
mới. Profile mới được freeze riêng; original source profiles/receipts giữ provenance.

Configuration -> Setup -> Mount/Profile -> Plan; chỉ khi source audit/12 pending đúng
mới chủ ý bật RUN_50_COHORTS và Run. Giữ cả hai campaign mới khi phục hồi runtime.
Sau Run: Report phải đủ 50 cohort, không trùng publication; mới bật
EXPORT_VERIFIED_COHORTS để Consolidate. ALLOW_PARTIAL_EXPORT=True cần đặt trước
export để cho phép output có errors/omissions/quarantine với nhãn đúng; không bỏ qua
integrity errors hoặc cấp dataset_ready=True. Kiểm coverage và validation_report,
không coi ba file Parquet tồn tại là đủ điều kiện FINAL. Không Group Finalize/HF upload.
