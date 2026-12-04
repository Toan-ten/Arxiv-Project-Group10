# Phụ lục kỹ thuật và hướng dẫn tái lập

## 1. Hướng dẫn chạy quy trình thu thập M1 trên Google Colab

Quy trình thu thập dữ liệu Giai đoạn 1 vận hành trên máy ảo Google Colab ở chế độ **CPU-only**, sử dụng sổ tay chính thức `notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb` trên nhánh `refactor/m1-structure`. Bộ dữ liệu cuối chạy ở runtime `1fb4f6f` (Khôi, Toàn, Anh) và `f08804f` (Đạt); bản sổ tay hiện hành ghim `f08804f`, runtime mới nhất, chứa đủ chính sách của `1fb4f6f`.

Các bước thực hiện trên Colab:

1. **Chọn runtime CPU:** Vào trình đơn *Thời gian chạy* $\rightarrow$ *Đổi loại thời gian chạy* $\rightarrow$ chọn **CPU**. Ô cấu hình từ chối chạy nếu phát hiện `COLAB_GPU=1` hoặc `COLAB_TPU_ADDR`, hoặc nếu kernel đã nạp `src` trước khi checkout.
2. **Khai báo Colab Secrets bắt buộc:** Thêm hai khóa `KAGGLE_API_TOKEN` và `SEMANTIC_SCHOLAR_API_KEY` trong mục *Secrets* của Colab và cấp quyền truy cập cho sổ tay (tuyệt đối không in hoặc ghi khóa ra mã nguồn, log hay điểm khôi phục).
3. **Ô 1 — Cấu hình Colab, gắn Drive và ghim SHA runtime:**
   Nhập `MSSV`, gắn Google Drive tại `/content/drive`, nhân bản kho mã nguồn, chuyển tới đúng SHA `M1_RUNTIME_COMMIT = "f08804fbcfeb2850c0306eb8cff173930ed47fe5"`, cài `requirements.txt`, tạo cấu hình mặc định `M1Config()` và nạp dải ID tất định qua `build_member_selection()` từ `config/group10_id_ranges.json`. `COHORT_LIMIT = None` chạy đủ 50 lô (5.000 vị trí ID) vào `MyDrive/M1-pipeline-optimization-full/<MSSV>/`; giá trị 1..50 chạy thử số lô đầu tiên vào thư mục pilot riêng:
   ```python
   from src.m1_workflow import M1Config, build_member_selection

   M1_CONFIG = M1Config()
   SELECTION = build_member_selection(MSSV, COHORT_LIMIT)
   ```
4. **Ô 2 — Pha thu thập arXiv (`run_m1_arxiv_member`):**
   Chuẩn bị/xác minh snapshot & index Kaggle, xác nhận danh sách bài và phiên bản qua Atom API (lô $\le 20$ ID) và tải mã nguồn từng phiên bản `/src/{id}vN`. `M1Config()` bật sẵn tự tiếp tục sau HTTP 429 (tối đa 1 lần mỗi lô, 2 lần mỗi phiên, nghỉ 300–600 giây):
   ```python
   from src.m1_workflow import run_m1_arxiv_member

   ARXIV_RESULT = run_m1_arxiv_member(
       MSSV,
       drive_root=DRIVE_ROOT,
       local_root=LOCAL_ROOT,
       cohort_limit=COHORT_LIMIT,
       kaggle_token=KAGGLE_API_TOKEN,
       config=M1_CONFIG,
   )
   ```
5. **Ô 3 — Pha thu thập Semantic Scholar (`run_m1_s2_member`):**
   `M1_CONFIG.s2.reference_strategy` mặc định là `"batch_m1"` (lô tối đa 100 ID kết hợp fallback phân trang):
   ```python
   from src.m1_workflow import run_m1_s2_member

   S2_RESULT = run_m1_s2_member(
       MSSV,
       drive_root=DRIVE_ROOT,
       local_root=LOCAL_ROOT,
       semantic_scholar_api_key=S2_API_KEY,
       cohort_limit=COHORT_LIMIT,
       config=M1_CONFIG,
   )
   ```
6. **Ô 4 — Kiểm định, chuẩn hóa bảng làm việc và xuất chính thức:**
   Sau hai pha thu thập, gọi `run_m1_validation_member()` (`m1-validation-v2`). Khi `VALIDATION_RESULT["status"] == "completed"`, gọi `run_m1_normalization_member()` (`m1-tables-v3`) để tạo bảng làm việc trong `07_tables/<phạm vi>/working/`. Chỉ đặt `RUN_OFFICIAL_EXPORT = True` để gọi `run_m1_official_export_member()` khi toàn bộ kiểm tra chặn (`_official_blockers`) đã sạch; bảng chính thức nằm trong `07_tables/<phạm vi>/official/`:
   ```python
   from src.m1_workflow import run_m1_validation_member, run_m1_normalization_member

   VALIDATION_RESULT = run_m1_validation_member(
       MSSV, drive_root=DRIVE_ROOT, local_root=LOCAL_ROOT,
       cohort_limit=COHORT_LIMIT, config=M1_CONFIG,
   )
   if VALIDATION_RESULT.get("status") == "completed":
       WORKING_RESULT = run_m1_normalization_member(
           MSSV, drive_root=DRIVE_ROOT, local_root=LOCAL_ROOT, cohort_limit=COHORT_LIMIT,
       )
   ```
   Khi phiên Colab bị ngắt, mở phiên mới (máy ảo mới), xác nhận không còn tiến trình nào khác giữ khóa `.locks/phase_writer_<MSSV>.lock` trên cùng thư mục, rồi chạy lại các ô với cùng `MSSV`, `COHORT_LIMIT` và thư mục Drive. Pha cần corpus sẽ tự khôi phục archive lô từ `01_archives/`.

## 2. Tổng hợp ngoại tuyến và nạp dữ liệu vào kho báo cáo

Báo cáo Jupyter Book không tự thực hiện crawl qua mạng. Nhóm sao chép chỉ đọc thư mục Drive của từng thành viên (`03_sessions/`, `04_arxiv_batches/logs/`, `05_checkpoints/`, `06_validation/`, `07_tables/`) về máy cục bộ, rồi dùng bộ công cụ ngoại tuyến trong kho mã để kiểm chứng và kết xuất dữ liệu cho báo cáo. Runtime chốt của từng thành viên được khai báo một lần trong `config/m1_final_runtimes.json` và các script dưới đây đều đọc từ đó:
- `scripts/verify_m1_group_tables.py`: Kiểm tra mỗi bộ `official/` đúng runtime chốt của chính thành viên đó, cùng hợp đồng `m1-tables-v3`, cùng schema Arrow, đúng checksum shard và không chồng ID giữa 4 bộ bảng.
- `scripts/m1_group_statistics.py`: Tính toán thống kê nhóm và từng thành viên từ `official/` và báo cáo validation, xuất ra `m1_summary.json`, `m1_member_table.csv` và `m1_distributions.csv` (sách lưu bản nén `.gz`).
- `scripts/m1_group_benchmark.py`: Tổng hợp bằng chứng phiên, thời gian chờ, RAM và dung lượng đĩa từ `03_sessions/`, `04_arxiv_batches/logs/` và `05_checkpoints/`, xuất ra `m1_benchmark.json` (sách lưu bản nén `.gz`) và `m1_benchmark_sessions.csv`. Phiên có commit ngoài tập runtime chấp nhận bị gắn cờ `runtime_mismatch`.
- `scripts/m1_crawl_timeline.py`: Dựng `m1_crawl_timeline.csv` (ngày crawl, số phiên theo pha) từ bằng chứng trên.
- `scripts/m1_safety_limits_report.py`: Phân phối kích thước archive/giải nén so với giới hạn an toàn, đọc `06_validation/`, xuất ra `m1_safety_limits.csv` và `m1_safety_limits.json`.
- `rclone lsjson` trên thư mục `01_archives/` của từng thành viên (chỉ đọc): danh sách tệp archive cohort và số byte, lưu thành `m1_archive_listing.csv`.

Các tệp số liệu trong thư mục `report_book/data/`:
- `m1_summary.json`, `m1_member_table.csv`, `m1_distributions.csv.gz`: Số liệu thống kê M1 theo từng thành viên và tổng hợp nhóm.
- `m1_group_tables_check.json`: Kết quả kiểm tra liên thành viên của `verify_m1_group_tables.py`.
- `m1_benchmark.json.gz`, `m1_benchmark_sessions.csv`, `m1_crawl_timeline.csv`, `m1_archive_listing.csv`: Số liệu đo hiệu năng theo từng phiên, pha, thành viên và nhóm, cùng dung lượng archive trên Drive.
- `m1_safety_limits.csv`, `m1_safety_limits.json`: Phân phối kích thước so với giới hạn an toàn.
- `m1_s2_batch_experiment.csv`, `m1_s2_batch_experiment.json`: Thí nghiệm cỡ lô Semantic Scholar.
- `m1_discovery_probe.csv`: Dữ liệu thăm dò nguồn khám phá trên 100 ID.
- `m1_parameters.csv`: Bản sao `docs/operations/m1_parameters_key.csv` của repo code: tham số vận hành M1 ở runtime chốt.
- `m2_summary.json`, `m2_benchmark.json`: Số liệu thống kê và hiệu năng của Giai đoạn 2.

Sau khi cập nhật dữ liệu trong `report_book/data/`, thực thi lại các sổ tay phân tích để lưu output và biên dịch sách:
```bash
cd Arxiv-Project-Group10-Report/report_book
JB_ALLOW_NODEENV=no python -m jupyter_book build --html --strict --ci
```

## 3. Cấu hình môi trường chuẩn

Bảng dưới đây phân tách môi trường thực thi mã nguồn M1 (Colab / CI mã nguồn) và môi trường biên dịch Jupyter Book (GitHub Actions CI):

| **Công cụ hoặc thư viện** | **Phiên bản / Cấu hình** | **Ghi chú** |
| :--- | :--- | :--- |
| Máy ảo Google Colab (M1) | Ubuntu 22.04 LTS, CPU-only | 2 vCPU, 12,67 GB RAM, 107,72 GB đĩa |
| Python (Mã nguồn M1 & CI) | 3.11 / 3.12 | Theo cấu hình CI của kho mã nguồn M1 |
| Python (Biên dịch báo cáo CI) | 3.14.1 | Theo `.github/workflows/deploy-book.yml` |
| Jupyter Book (`mystmd`) | 2.1.7 | Kèm Node.js 22.17.0 để dựng trang HTML tĩnh |
| `pandas` | >= 2.0.0 | Xử lý bảng và tính toán phân phối |
| `pyarrow` | >= 14.0 | Đọc/ghi Parquet với schema Arrow tường minh (`m1-tables-v3`) |
| `matplotlib` / `seaborn` | >= 3.8.0 / >= 0.13.0 | Sinh biểu đồ phân phối và hiệu năng trong notebook |
| `psutil` | >= 5.9 | Lấy mẫu RSS tiến trình crawler và RAM toàn hệ thống |

## 4. Danh mục tài liệu tham khảo

```{bibliography}
:filter: docname in docnames
```
