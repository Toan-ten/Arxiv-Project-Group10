# Hợp đồng đầu vào M3 — `m3-input-contract-v1`

Trạng thái: đề xuất ngày 30/11/2026 (thẻ M3-V2-02), chờ Tuấn Anh và Đạt xác nhận. Hợp đồng quy định cách M1 chính thức và M2 cuối của bốn thành viên được nhận vào M3, để thay snapshot dev mà không làm lệch nhãn hay split.

Phạm vi: 4 thành viên, mỗi người 5.000 vị trí ID theo `config/group10_id_ranges.json`. Snapshot dev hiện tại là `m3-dev-2026-11-30` (M1 cũ + M2 tạm), chỉ dùng để phát triển.

## 1. Schema chuẩn của năm bảng đầu vào

Kiểu Arrow viết tường minh và giống nhau ở mọi shard của mọi thành viên. Nguồn trong mã: `canonical_schemas()` trong `src/m3/schemas.py` (script kiểm hợp đồng dùng chung schema này); `papers`/`references` trùng `src/m1_tables.py` của hợp đồng `m1-tables-v3`, ba bảng M2 trùng writer `src/m2/runner.py`.

| Bảng | Cột (kiểu, `NOT NULL` khi ghi rõ) | Khóa |
|---|---|---|
| `papers` | `arxiv_id` string NOT NULL, `title` string, `authors` list<string>, `submission_date` string, `revised_dates` list<string>, `venue` string | `arxiv_id` |
| `references` | `arxiv_id` string NOT NULL, `ref_arxiv_id` string NOT NULL, `ref_title` string, `ref_authors` list<string>, `ref_submission_date` string, `ref_s2_id` string | `(arxiv_id, ref_arxiv_id)` |
| `elements` | `element_id` string NOT NULL, `arxiv_id` string NOT NULL, `kind` dictionary<int32, string> NOT NULL, `content` string | `element_id` |
| `hierarchy` | `arxiv_id` string NOT NULL, `version` int64 NOT NULL, `element_id` string NOT NULL, `parent_id` string NOT NULL | `(arxiv_id, version, element_id, parent_id)` |
| `bibtex` | `arxiv_id` string NOT NULL, `citation_key` string NOT NULL, `entry_type` dictionary<int32, string> NOT NULL, `title` string, `authors` list<string>, `year` int64, `doi`, `journal`, `url` string | `(arxiv_id, citation_key)` |

Ngày là `YYYY-MM-DD` (UTC). Khóa không được null hay chuỗi rỗng. Mọi `element_id` và `parent_id` của `hierarchy` phải có trong `elements` của cùng bài. `arxiv_id` của bài phải thuộc dải của thành viên; `ref_arxiv_id` không bị kiểm dải.

Đối chiếu với snapshot dev (`group_input_quality.json`):

| Khác biệt | Thành viên | Cần sửa ở |
|---|---|---|
| `papers.arxiv_id`, `references.arxiv_id`, `references.ref_arxiv_id` khai báo nullable | cả 4 | M1 chạy lại bằng runtime `54e13ad` (m1-tables-v3 đã khai báo NOT NULL) |
| `elements`, `hierarchy`, `bibtex`: khóa nullable; `kind`, `entry_type` là string thay vì dictionary | 24120010 | M2 cuối |

## 2. Điều kiện nhận M1

- Nhận thư mục `official/` do `run_m1_official_export_member()` tạo (`manifest.json` + `data/{papers,references}/part-*.parquet`), không nhận bảng làm việc.
- `python scripts/verify_m1_group_tables.py --member MSSV=DIR ...` (nhánh `fix/m1-final-handoff`) báo `PASS` cho cả bốn thành viên. Lệnh này đã kiểm cùng `code_commit`, `tables_contract = m1-tables-v3`, checksum, schema, dải ID và trùng ID giữa thành viên.
- `code_commit` là runtime `54e13ad6ef806546e8c720341c5d502f3f306f35`, hoặc commit kế tiếp được cả nhóm ghim chung.
- Bài có `source_exceptions` (lỗi source vĩnh viễn, ví dụ HTTP 404) vẫn có hàng `papers`; M3 dùng được metadata nhưng bài không có M2 thì không vào pool ghép.

## 3. Gói M2 cuối của mỗi thành viên

```text
<goi_m2_MSSV>/
  data/elements/*.parquet
  data/hierarchy/*.parquet
  data/bibtex/*.parquet
  checksums.json            {đường dẫn tương đối: sha256} cho mọi tệp trong gói
  coverage_by_version.csv   arxiv_id,version,status[,bibliography_status,error]
  key_aliases.csv           arxiv_id,version,old_key,new_key,reason
  entry_diff.csv            (khuyến nghị) arxiv_id,citation_key,change,fields_changed
  README.md                 parser commit, fingerprint, ngày tạo, phạm vi cohort
```

- **Parser commit** ghi trong README và giống nhau cho cả bốn thành viên.
- **`coverage_by_version.csv`** có một dòng cho mọi phiên bản đã phát hiện của mọi vị trí được giao. `status` thuộc `success`, `parse_error`, `empty_no_tex`, `source_unavailable`, `input_error`, `timeout`, `checksum_error`.
- **`key_aliases.csv`** bắt buộc, kể cả khi rỗng (chỉ có dòng tiêu đề). Mỗi dòng ghi một `cite`/`nocite` của phiên bản `version` đã đổi `old_key` thành `new_key` khi hợp nhất bibliography. `new_key` phải có trong `bibtex` của gói. Mẫu: `templates/m3_contract/key_aliases.csv`.
- **`entry_diff.csv`** không bắt buộc: `check_m3_input_contract.py --baseline-bibtex` tự tính diff từ hai bộ `bibtex`. Nếu gửi, `change` thuộc `added`, `removed`, `renamed`, `merged`, `split`, `content_changed`. Mẫu: `templates/m3_contract/entry_diff.csv`.

Kiểm gói:

```bash
python scripts/check_m3_input_contract.py --member MSSV --package <goi_m2_MSSV> \
    --baseline-bibtex <snapshot_dev>/members/MSSV/<bibtex> --labels labels.csv --output contract_MSSV.json
```

Gói chỉ được nhận khi báo cáo có `status: PASS`.

## 4. Đối chiếu nhãn khi dữ liệu đổi

Nhãn gắn với `(arxiv_id, citation_key)` và fingerprint snapshot đã dùng khi gán.

| Trường hợp (so với snapshot dev) | Xử lý |
|---|---|
| Entry không đổi | Giữ nhãn. |
| Đổi tên, alias không mơ hồ (`renamed`) | Chuyển nhãn sang `new_key` (dựa vào báo cáo alias của công cụ kiểm hợp đồng, rồi rà lại CSV và fingerprint). |
| Một `old_key` ứng với nhiều `new_key` (`split`/alias mơ hồ) | Đưa vào hàng đợi rà lại; không chép nhãn sang nhiều entry. |
| Nội dung đổi (`content_changed`) hoặc entry bị xóa (`removed`) | Đưa vào hàng đợi rà lại; nhãn thủ công do Tuấn Anh quyết định. |
| Entry mới (`added`) trong bài đã gán nhãn thủ công | Gán nhãn bổ sung trước khi chốt; bài tự động chạy lại matcher cùng `rule_version`. |
| Tập references của bài đổi | Rà lại mọi nhãn dương của bài; ứng viên có thể đã mất hoặc mới xuất hiện. |

Không chuyển nhãn test sang entry khác khi chưa có quyết định của người giữ đáp án test. Tệp `pools.json` v2 giữ pool theo `arxiv_id`; bài thủ công mất dữ liệu làm dừng lượt chạy, bài tự động mất dữ liệu được thay bằng reserve theo thứ tự đã khóa. Split của lượt chạy mới loại các bài TEST đã xem trong `test_history.json`; xem [giao thức M3](m3.md).

## 5. Cổng dữ liệu cuối

- **02/12/2026 08:00 giờ Việt Nam** (thẻ M3-V2-12). Dữ liệu được nhận theo từng thành viên và từng bảng.
- Phần đạt mục 2 hoặc 3 trước cổng được dùng cho lượt chạy cuối. Phần chưa đạt giữ snapshot dev và được ghi là giới hạn trong README dataset và poster.
- Không nhận bản sửa sau cổng cho lượt chạy cuối. Sau 08:00, model chỉ được huấn luyện lại bằng `model_config.json` đã khóa ở thẻ M3-V2-08.

## 6. Đầu mối

Mỗi thành viên chạy và gửi M1 `official/` của chính dải mình. M1 nằm trên Drive của người chạy, tại `M1-pipeline-optimization-full/<MSSV>/exports/<selection_fingerprint>/official/`; thư mục được chia sẻ cho người nhận (chỉ đọc).

| MSSV | Người gửi M1 `official/` | Nơi đặt M1 | Người gửi gói M2 | Nơi đặt M2 | Người nhận |
|---|---|---|---|---|---|
| 24120010 | Trần Văn Tấn Khôi | Chưa có link chia sẻ | Chưa xác nhận | Chưa có | Lê Thành Đạt |
| 24120035 | Lê Thành Đạt | Drive của Đạt, `24120035/exports/3fc4cb65…/official/` (đang chạy lại bằng `54e13ad`) | Chưa xác nhận | Chưa có | Lê Thành Đạt |
| 24120232 | Nguyễn Văn Toàn | Drive của Toàn, `24120232/exports/32e381c2…/official/` (export bị chặn ở `3f1362c`; chạy lại bằng `54e13ad`) | Nguyễn Văn Toàn | Gói M2 tạm: thư mục bàn giao Drive `1M2eS7LRdX7eV8TjFnfK4xFsKD0w3kEyR` (thiếu `key_aliases.csv`); gói cuối chưa có | Lê Thành Đạt |
| 24120260 | Trương Tuấn Anh | Drive của Anh, `24120260/exports/5b755b46…/official/` (bản `f4e9127`, cần export lại bằng `54e13ad`) | Chưa xác nhận | Chưa có | Lê Thành Đạt |

Các ô "Chưa xác nhận"/"Chưa có" phải được điền trước cổng ở mục 5; phần không có đầu mối sẽ giữ snapshot dev. Người nhận chạy `verify_m1_group_tables.py` và `check_m3_input_contract.py`, đính kèm báo cáo vào thẻ M3-V2-12.

## 7. Bằng chứng thử hợp đồng (30/11/2026)

Thư mục `local_runs/m3_group/m3v2_02_contract/` (workspace, không thuộc repo):

- `check_24120232_m2temp.json`: gói M2 tạm của Toàn. Kết quả `FAIL` với một vi phạm duy nhất: thiếu `key_aliases.csv`, vì gói hiện tại chưa xuất alias. Checksum, schema, khóa, dải ID, hierarchy và độ phủ 5.000 vị trí đều đạt; diff so với snapshot dev bằng 0.
- `check_24120232_demo_key_change.json`: bản sao của gói trên, có một key đổi tên (kèm alias) và một entry đổi tiêu đề. Kết quả `PASS`; `renamed: 1`, `content_changed: 1`; nhãn của key đổi tên được chuyển theo alias, nhãn của entry đổi nội dung được đưa vào hàng đợi rà lại, nhãn không đổi giữ nguyên.
