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


## Storage recovery v2 — local writes, immutable Drive objects

Không tiếp tục chạy helper 835f6c17... trên Drive-mounted `subset_runs` đang phân mảnh.
User đã xác minh qua Drive API 29 physical folders tên 24120035, mỗi folder có
`native-f1e3b348e0fb09a14c40`, nhiều `results/0087`, chưa thấy completed markers.
Đây là evidence user cung cấp; không tuyên bố đã trực tiếp audit 29 folders.
Giữ nguyên tất cả IDs, files, locks và campaign cũ 0051–0086.

Nguyên nhân code đã xác minh: `native_config()` từng đặt native output thẳng dưới
Drive `subset_runs`; `runner.run()` và B2 writer dùng recursive mkdir, exclusive
lock files, temp-file replace và unlink như trên local filesystem. Scratch local
chỉ chứa input giải nén, không bảo vệ native checkpoint writes. Drive cho phép
same-name objects; POSIX path không phải physical identity. FileNotFoundError
ở cleanup có thể là lỗi thứ cấp; chưa chứng minh race/timing cụ thể trên FUSE.
Không sửa bằng `unlink(missing_ok=True)` và không nới native guards.

Notebook mới dùng `/content/m2-multi-local/<TOOLS_SHA>/<MSSV>/`:

- `profiles/`, `logs/`, `control/`: local, không Drive write probe/mkdir.
- `output/subset_runs/<MSSV>/native-...`: một campaign cho mỗi cohort, native locks/checkpoints giữ nguyên.
- `output/<MSSV>/consolidated_exports/`: ba Parquet + audit/provenance local.
- `scratch/`: input giải nén local, không đưa vào capsule.

Drive mount chỉ đọc M1 triplets và campaign cũ đã chọn trong SOURCE_CAMPAIGNS.
Mọi campaign dưới Drive `subset_runs` bị quarantine trong local-storage mode;
không tự chọn/ghép các physical duplicate directories. Source cũ dưới
`<MSSV>/checkpoints/native-1530088e0318cd145ed1` vẫn re-audit read-only.
Native schemas/parser fingerprint và bibliography quarantine không đổi.

### Kiểm kê read-only trước processing

Chạy Configuration → Setup → Mount/API → Inventory. `INVENTORY_PARENT_ID` phải là
exact ID của `subset_runs` hoặc parent có đúng một child `subset_runs`.
Collector lưu tất cả physical IDs, timestamps, logical paths, duplicate children,
lock locations và completed markers. `CHECKPOINT_INVENTORY=True` còn đọc từng
`papers/*/result.json` bằng file ID để verify envelope SHA256; không tự cấp cohort READY.
Sau khi đọc assessment, đặt `INVENTORY_REVIEWED=True` rồi mới Run.
CLI riêng, chỉ GET/list và ghi output local:

```text
python scripts/m2_drive_storage.py inventory --parent-id 1II418CGMQOO49TNq9z_erlt3a7oQ5z-y --student-id 24120035 --output /content/inventory-24120035.json --checkpoints
```

Colab cần authenticate_user và Google ADC; dependencies google-api-python-client/google-auth.
Nếu muốn recovery fragments 0087, cần inventory IDs/checksums trước. Chưa có completed
receipt thì không coi fragments là completed; không tự migrate hoặc merge 29 campaigns.

### Durable checkpoint publication

Chọn `PUBLICATION_FOLDER_ID` của một **existing** folder có quyền tạo file.
Không dùng mounted output path làm đích ghi. Sau mỗi cohort audit xong, notebook:
seal local capsule → checksum toàn bộ contents → Drive API resumable **create file**
theo parent ID → verify file ID, server SHA256, MD5, size, appProperties → mới chạy cohort sau.
Không tạo folders, không overwrite/update/delete objects cũ, không dùng rename trên
Drive làm transaction. Upload timeout hoặc hash thiếu/sai: dừng, giữ local/remote
object, không retry create vô hạn. Snapshot chưa acknowledged không được gọi durable.
Một runtime/one writer cho một local session; đây không phải distributed Drive mutex.
Hai runtimes có thể tạo hai immutable capsules; chọn IDs rõ ràng, duplicate cohort
receipts vẫn bị consolidation guard từ chối. Không auto latest hoặc auto union.

Capsule self-contained tích luỹ output/profiles/logs; chi phí nén, disk và upload tăng
theo coverage. Seal streaming và kiểm local disk trước khi tạo. Không auto xóa capsule
cũ để giải phóng disk. Nếu full disk/upload fail, dừng thay vì hy sinh dữ liệu.
Dữ liệu của cohort đang chạy/chưa publish có thể mất nếu VM bị xóa; cohorts đã có
acknowledged capsule vẫn durable. Không tuyên bố archive upload có distributed
atomicity: visibility/acceptance dựa trên complete immutable file + checksum, không POSIX.

### Resume và export

Mở cùng immutable notebook/helper, giữ STUDENT_ID/parser/tools/range/source paths.
Chọn rõ `RESTORE_CAPSULE_ID` và full SHA256 từ publication receipt, chạy restore
**trước** Local Profile. Download chỉ đọc Drive, restore chỉ ghi vào local root chưa tồn tại;
không overwrite/merge local files. Root restore phải đúng absolute path vì native
receipts chứa absolute paths. Plan re-audit profile/receipts/Parquet trước skip;
manifest capsule không thay cho native audit. Lock còn lại thì dừng review.

MSSV 24120035 đặt MEMBER_SLOT=2, RUN_START_COHORT=87, RUN_END_COHORT=100,
SOURCE_CAMPAIGNS giữ đúng campaign cũ 0051–0086. Không reprocess 36 cohorts cũ.
Run chỉ subset mới; Consolidate đọc cả hai nguồn, xuất ba Parquet local và publish
capsule mới chứa exports. UNRESOLVED/errors/missing coverage vẫn PARTIAL_WORKING_OUTPUT.
Group finalize cũng ghi local; không đổi GROUP_FINAL/Drive campaigns/HF.

Qualification hiện tại dùng Windows local + fake Drive-ID transport; chưa chạy
Colab/Linux hoặc thử I/O production Drive. Phải đọc inventory thật và kiểm publication
acknowledgement của cohort đầu tiên trước khi coi workflow đã được xác nhận trên Drive.


Nguồn platform: [Colab FAQ về Drive I/O](https://research.google.com/colaboratory/faq.html)
khuyến nghị giảm small-file I/O trên mount; [Drive files API](https://developers.google.com/workspace/drive/api/reference/rest/v3/files)
xác nhận `name` không bảo đảm unique trong cùng folder. Các nguồn này không tự chứng minh
race cụ thể của incident 29 folders; cần timestamps/logs/inventory thật để kết luận trigger.
Không bấm Run ở runtime cũ trong lúc kiểm kê; collector read-only không phải atomic snapshot
nếu một writer khác vẫn đang sửa cây dữ liệu.
