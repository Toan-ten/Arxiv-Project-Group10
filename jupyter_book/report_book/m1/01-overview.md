# Tổng quan và phạm vi thu thập

## 1. Mục tiêu và kiến trúc pipeline 5 pha của Giai đoạn 1

Giai đoạn 1 xây dựng tập dữ liệu thô từ kho lưu trữ mở arXiv và đồ thị trích dẫn Semantic Scholar để làm đầu vào cho bước phân tích cú pháp ở Giai đoạn 2 và mô hình đối sánh trích dẫn ở Giai đoạn 3.

Bộ dữ liệu M1 cuối được chạy lại từ đầu ngày 03–04/12/2026 trên mã nguồn đã tổ chức lại (nhánh `refactor/m1-structure`), với runtime chốt khai báo theo từng thành viên trong `config/m1_final_runtimes.json`:

| **Thành viên** | **Runtime (`M1_RUNTIME_COMMIT`)** | **Ghi chú** |
| :--- | :--- | :--- |
| Trần Văn Tấn Khôi, Nguyễn Văn Toàn, Trương Tuấn Anh | `1fb4f6f` (`1fb4f6f0b30461a1ce0a95bde2bec0205c1dc1cf`) | Runtime chung của đợt chạy lại |
| Lê Thành Đạt | `f08804f` (`f08804fbcfeb2850c0306eb8cff173930ed47fe5`) | `1fb4f6f` cộng thêm một sửa lỗi ở pha S2 (mục 2 bên dưới) |

Hai runtime có cùng chính sách thu thập, kiểm định và cùng hợp đồng bảng `m1-tables-v3`. `f08804f` chỉ thêm một bước: khi pha S2 chạy trên máy ảo mới chưa có corpus cục bộ, pha này khôi phục archive của lô từ Drive trước khi so tiêu đề/tác giả arXiv với bản ghi S2 lệch danh tính. Thiếu bước này, ba bài của Lê Thành Đạt (`2507.19111`, `2507.21205`, `2507.21307`, lô 75/96/97) bị kẹt ở `arxiv_identity_mismatch` ở mọi lần chạy lại. Dữ liệu chạy bằng runtime cũ `54e13ad` (02/12/2026) không tương thích với bố cục mới nên không được dùng cho các số liệu trong sách.

Sổ tay Colab `notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb` nhập API công khai từ `src.m1_workflow` (xuất lại từ `src.m1_phases`; phần triển khai nằm trong các gói `src.m1.{arxiv,s2,http,runtime,storage,archive,validation,tables,phases}`) để điều phối pipeline 5 pha tuần tự:

```{mermaid}
flowchart LR
    P1["1. Pha arXiv<br/>run_m1_arxiv_member()<br/>Kaggle index + Atom lô 20<br/>Tải /src/{id}vN & lọc ảnh"] --> P2["2. Pha Semantic Scholar<br/>run_m1_s2_member()<br/>batch_m1 lô 100<br/>+ fallback phân trang"]
    P2 --> P3["3. Pha kiểm định<br/>run_m1_validation_member()<br/>Quy tắc m1-validation-v2<br/>Hợp nhất S2 trong bộ nhớ"]
    P3 --> P4["4. Pha chuẩn hóa<br/>run_m1_normalization_member()<br/>Hợp đồng m1-tables-v3<br/>Bảng làm việc & BBL audit"]
    P4 --> P5["5. Xuất bản chính thức<br/>run_m1_official_export_member()<br/>Kiểm _official_blockers<br/>Shard Parquet & manifest"]
```

Trách nhiệm từng pha:
1. **Thu thập arXiv (`run_m1_arxiv_member()`):** Yêu cầu `KAGGLE_API_TOKEN` để chuẩn bị và xác minh snapshot/index Kaggle trước khi discovery. Quét toàn bộ 20.000 vị trí ID được giao qua Atom API (`id_list` tối đa 20 ID/request), xác định danh sách mọi phiên bản (`v1..vN`), tải từng phiên bản qua `https://export.arxiv.org/src/{id}vN`, loại bỏ tệp hình ảnh và áp dụng chính sách trích xuất `source-extract-v2`, `html-submission-v1`, `zip-signature-v1`, `bbl-exception-v1`.
2. **Thu thập Semantic Scholar (`run_m1_s2_member()`):** Yêu cầu `SEMANTIC_SCHOLAR_API_KEY`. Gọi chiến lược `batch_m1` (lô tối đa 100 ID) lấy metadata và references, tự động chuyển về phân trang đối với bài thiếu danh sách hoặc lệch `referenceCount`, lưu toàn bộ bằng chứng vào checkpoint S2 độc lập (không ghi đè corpus arXiv).
3. **Kiểm định bằng chứng (`run_m1_validation_member()`, quy tắc `m1-validation-v2`):** Khôi phục archive từng lô vào ổ cục bộ để kiểm tra SHA-256 và hợp đồng lưu trữ, đối soát checkpoint S2, hợp nhất metadata hiệu lực trong bộ nhớ qua `src.m1.s2.integration.effective_metadata()`, phân loại `ready_for_m2`, `ready_for_m3`, `source_exceptions` và sinh `evidence_fingerprint`.
4. **Chuẩn hóa tạo bảng làm việc (`run_m1_normalization_member()`, hợp đồng `m1-tables-v3`):** Chiếu dữ liệu sang hai bảng làm việc `papers.parquet`, `references.parquet` cùng `coverage.csv`, `reference_conflicts.json`, `normalization_report.json` và kiểm toán/chuyển đổi ngoại lệ `.bbl` ngoài corpus.
5. **Xuất bản chính thức (`run_m1_official_export_member()`):** Chỉ cho phép xuất `official/data/{papers,references}/part-*.parquet` và `official/manifest.json` khi toàn bộ điều kiện trong `_official_blockers` đều trống (kiểm định hoàn tất, mọi ID sẵn sàng/không tồn tại/ngoại lệ source có ghi chú, không còn lô S2 dở dang, `evidence_fingerprint` giữa kiểm định và chuẩn hóa khớp nhau). Ngoài ra, hàm `run_m1_member()` hỗ trợ chạy tuần tự từ pha 1 đến pha 4 trên cùng phạm vi.

## 2. Phạm vi phân công theo thành viên và nguyên tắc thu thập

Nhóm 10 phụ trách bốn dải số hiệu arXiv liên tục trong năm 2025, cấu hình tập trung tại tệp `config/group10_id_ranges.json` và nạp tất định qua `src.id_ranges` và `build_member_selection()`:

| **Thành viên** | **Dải arXiv ID được giao** | **Số vị trí ID** | **Phân lô (`cohort`)** | **Tháng nộp chính** |
| :--- | :--- | ---: | :--- | :--- |
| Trần Văn Tấn Khôi | `2508.07872` – `2508.12871` | 5.000 | Lô 1 – 50 | Tháng 08/2025 |
| Lê Thành Đạt | `2507.16659` – `2507.21658` | 5.000 | Lô 51 – 100 | Tháng 07/2025 |
| Nguyễn Văn Toàn | `2502.08235` – `2502.13234` | 5.000 | Lô 101 – 150 | Tháng 02/2025 |
| Trương Tuấn Anh | `2501.02642` – `2501.07641` | 5.000 | Lô 151 – 200 | Tháng 01/2025 |

Tổng quy mô khảo sát là **20.000 vị trí ID ứng viên** (200 lô, mỗi lô 100 ID), không phân biệt chuyên ngành. Cả nhóm vận hành thống nhất cùng một pipeline, mã nguồn và hợp đồng xuất bảng; sau đó tách dữ liệu theo phạm vi của từng thành viên khi công bố. Với mỗi bài báo hợp lệ, hệ thống tải toàn bộ các phiên bản hiện có; bài báo chỉ nộp một lần được gán hậu tố `v1`.

### Ngày thu thập

Bảng ngày thu thập theo thành viên và pha nằm ở [chương hiệu năng](07-benchmark.ipynb) (Bảng 3.3, Hình 3.1). Bảng được dựng khi biên dịch sách từ `data/m1_crawl_timeline.csv`, do `scripts/m1_crawl_timeline.py` sinh ra. Đầu vào là bản sao chỉ đọc thư mục Drive của từng thành viên (`03_sessions/`, `04_arxiv_batches/logs/`, `05_checkpoints/`, `06_validation/`, `07_tables/`).

Mốc đầu và cuối giữ theo UTC. Khoảng giữa hai mốc có thể gồm thời gian nghỉ và các phiên bị ngắt. Mốc khám phá lấy từ thời điểm gửi request Atom và lấy lịch sử phiên bản ghi trong attempt log của từng lô. Đây là mốc bằng chứng theo ID, không phải ngày chốt đồng loạt cả dải: phiên bản arXiv công bố sau mốc này không có trong dữ liệu.

:::{note}
**Trạng thái bàn giao.** Cả bốn thành viên có bộ bảng official sinh bằng đúng runtime chốt. `scripts/verify_m1_group_tables.py` kiểm bốn bộ bảng và không phát hiện lỗi: 20.000 dòng `papers`, 360.383 dòng `references`, không có vị trí ID nào vắng mặt. Thống kê ở [chương thống kê](06-statistics.ipynb) có trạng thái `COMPLETE`.

Benchmark ở [chương hiệu năng](07-benchmark.ipynb) có trạng thái `COMPLETE` trên hai pha thu thập (arXiv và Semantic Scholar) của cả 20.000 vị trí ID. Các phiên Colab bị ngắt được dựng lại đến sự kiện bền vững cuối trong nhật ký; kiểm định, chuẩn hóa và xuất bảng là bước sau thu thập, báo riêng.
:::

## 3. Chiến lược tập mẫu thử nghiệm tất định

Trước khi chạy trên toàn bộ 20.000 vị trí ID, module `src.pilots` cung cấp hai tập mẫu tất định (từ `config/pilots/`):

- **Tập mẫu kiểm thử khói (`pilot_10`):** Gồm 10 ID ứng viên (2 ID biên đầu/cuối mỗi dải của 4 thành viên cộng thêm 2 điểm giữa tại `2508.10371` và `2507.19158`) dùng để kiểm tra kết nối, quyền ghi đĩa và cơ chế dừng HTTP.
- **Tập mẫu kiểm chuẩn vận hành (`pilot_500`):** Gồm 125 ID trải đều trên mỗi dải (500 ID toàn nhóm) dùng để kiểm tra trước tài nguyên RAM, đĩa và logic đóng gói lô. Benchmark cuối cùng đo trên trọn bộ 20.000 vị trí ID của cả nhóm.

## 4. Tổ chức dữ liệu làm việc

Dữ liệu thu thập cục bộ tuân thủ hợp đồng lưu trữ phiên bản 2 (`contract_version = 2`). Mỗi bài báo nằm trong một thư mục riêng đặt tên qua hàm `arxiv_id_to_folder_key()` (thay dấu chấm bằng dấu gạch nối):

```text
working_corpus/
└── 2501-02642/
    ├── manifest.json
    ├── metadata.json
    ├── references.json
    ├── v1/
    │   ├── main.tex
    │   └── references.bib
    └── v2/
        ├── main.tex
        └── references.bib
```

Chức năng của từng tệp trong thư mục bài báo:
- `manifest.json`: Lưu trạng thái tổng hợp (`status`, `discovery_status`, `version_status`, `metadata_status`, `references_status`), chi tiết từng phiên bản trong `versions` (`status`, `source_status`, `files`, `file_checksums` SHA-256, `archive_bytes`, `extracted_bytes`, `kept_bytes`, `removed_files`, `bbl_policy`, `extraction_policy`, nhật ký lỗi) và mã phân công thành viên (`mssv`) theo cấu hình nội bộ.
- `metadata.json`: Lưu tiêu đề, danh sách tác giả, ngày nộp bản đầu (`submission_date`), danh sách ngày cập nhật (`revised_dates`), nơi công bố (`venue`), danh sách phiên bản (`versions`) và nguồn gốc dữ liệu (`provenance`).
- `references.json`: Lưu toàn bộ danh mục tài liệu tham khảo thô lấy từ Semantic Scholar (bao gồm cả các mục không có arXiv ID), `provenance` và `coverage` (`complete`, `continuation`, `reported_total`, `retrieved_count`).

Quy tắc lưu trữ phiên bản:
- Mọi phiên bản đã phát hiện đều có bản ghi trạng thái trong `manifest.json`, kể cả khi không có thư mục `vN/` trên đĩa.
- Thư mục `vN/` lưu nguyên vẹn từng byte và đường dẫn tương đối của tệp `.tex`, `.bib`; tệp `.bbl` chỉ giữ lại trong corpus khi thỏa ngoại lệ `bbl-exception-v1` (phiên bản không có `.bib`, không có `\bibitem` ngoài comment và chuyển đổi cục bộ sang `.bib` không an toàn/thất bại).
- Các phiên bản chỉ có PDF, PostScript hoặc HTML nén gzip (`html-submission-v1`) được ghi nhận `status = "no_tex_source"` với danh sách tệp rỗng.

## 5. Lược đồ hai bảng dữ liệu xuất bản (`m1-tables-v3`)

Từ bằng chứng corpus và checkpoint S2, module `src.m1.tables.projection` chiếu dữ liệu sang hai bảng Parquet theo hợp đồng `m1-tables-v3` (khai báo schema Arrow tường minh):

Bảng `papers`: mỗi bài phát hiện tồn tại có metadata hợp lệ đều có một hàng (kể cả khi source một phiên bản gặp lỗi vĩnh viễn đã được ghi nhận).

| **Tên cột** | **Kiểu dữ liệu** | **Ràng buộc** | **Ý nghĩa** |
| :--- | :--- | :--- | :--- |
| `arxiv_id` | String | Non-null (`nullable=False`), khóa chính | Số hiệu gốc của bài báo, ví dụ `2501.02642` |
| `title` | String | Nullable | Tiêu đề đã gộp khoảng trắng và bỏ ký tự điều khiển |
| `authors` | List of Strings | Nullable | Danh sách họ tên tác giả |
| `submission_date` | String | Nullable | Ngày nộp bản đầu tiên dạng `YYYY-MM-DD` (UTC) |
| `revised_dates` | List of Strings | Nullable | Danh sách ngày cập nhật các phiên bản tiếp theo (`YYYY-MM-DD` UTC) |
| `venue` | String | Nullable | Nơi xuất bản (ưu tiên `journal-ref` Kaggle, rồi S2; bỏ `ArXiv`/`arXiv.org`/`CoRR`) |

Bảng `references`: chỉ nhận các mục trích dẫn thuộc bài có `references` S2 `complete` và có `ref_arxiv_id` hợp lệ (sau khi gộp cạnh trùng `(arxiv_id, ref_arxiv_id)`).

| **Tên cột** | **Kiểu dữ liệu** | **Ràng buộc** | **Ý nghĩa** |
| :--- | :--- | :--- | :--- |
| `arxiv_id` | String | Non-null (`nullable=False`) | Số hiệu arXiv của bài báo đi trích dẫn |
| `ref_arxiv_id` | String | Non-null (`nullable=False`) | Số hiệu arXiv của tài liệu được trích dẫn (gồm cả ID kiểu cũ trước 2007) |
| `ref_title` | String | Nullable | Tiêu đề tài liệu được trích dẫn đã làm sạch khoảng trắng |
| `ref_authors` | List of Strings | Nullable | Danh sách tác giả của tài liệu được trích dẫn |
| `ref_submission_date` | String | Nullable | Ngày công bố/nộp dạng `YYYY-MM-DD` UTC (chiếu từ `submission_date` rồi `publication_date` S2) |
| `ref_s2_id` | String | Nullable | Định danh `paperId` trên hệ thống Semantic Scholar |
