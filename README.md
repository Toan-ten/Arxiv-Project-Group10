# Thu thập dữ liệu arXiv — Nhóm 10

[![Kiểm thử tự động](https://github.com/Toan-ten/Arxiv-Project-Group10/actions/workflows/tests.yml/badge.svg)](https://github.com/Toan-ten/Arxiv-Project-Group10/actions/workflows/tests.yml)
[![Python 3.11 và 3.12](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue.svg)](https://www.python.org/)
[![Mở sổ tay Colab](https://colab.research.google.com/assets/colab-badge.svg)](https://colab.research.google.com/github/Toan-ten/Arxiv-Project-Group10/blob/refactor%2Fm1-audit-normalization/notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb)

Kho mã này chứa một quy trình thu thập và kiểm toán dữ liệu arXiv của Nhóm 10. Mỗi thành viên xử lý dải ID đã cấu hình; tổng phạm vi gồm 20.000 vị trí. Số vị trí được giao, số bài báo tồn tại và số lần nộp là các đại lượng riêng.

## Bắt đầu

### M1 cuối — môi trường và thứ tự chạy

M1 hỗ trợ Python **3.11/3.12**. Từ gốc repo, cài môi trường chạy:

```bash
python -m pip install -r requirements.txt -r requirements-colab.txt
```

`requirements.txt` ở gốc là danh sách phụ thuộc chung; `requirements-colab.txt`
ghim phụ thuộc bổ sung cho Colab. Repo đã có [`src/requirements.txt`](src/requirements.txt)
chỉ dẫn lại bằng `-r ../requirements.txt`, đáp ứng cấu trúc `src/` +
`src/requirements.txt` + `README.md` trong đề mà không duy trì hai danh sách gói.

Mở [`notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb`](notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb),
thêm hai Colab Secrets `KAGGLE_API_TOKEN`, `SEMANTIC_SCHOLAR_API_KEY` và nhập MSSV.
Chạy lần lượt `run_m1_arxiv_member()` → `run_m1_s2_member()` →
`run_m1_validation_member()` → `run_m1_normalization_member()` →
`run_m1_official_export_member()` (bật `RUN_OFFICIAL_EXPORT` khi đủ điều kiện).
Bảng chính thức và manifest nằm ở `<drive_root>/07_tables/<phạm vi>/official/` (bố cục Drive: `docs/operations/m1_production.md`);
bảng làm việc ở `working/` chưa chứng nhận bàn giao. Notebook ghim runtime `f08804f`; bộ official cuối của nhóm
chạy ở `1fb4f6f`/`f08804f` theo `config/m1_final_runtimes.json`; xem [bảng chính sách](docs/operations/m1_production.md#runtime-chốt-m1).

Quy trình Colab nằm trong [sổ tay M1](notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb). Mỗi thành viên dùng danh sách ID xác định theo MSSV và thực hiện theo thứ tự: thu thập arXiv, thu thập Semantic Scholar, kiểm định bằng chứng rồi tạo bảng làm việc. Hai pha thu thập lưu điểm khôi phục riêng; kiểm định lưu báo cáo tiến độ; chuẩn hóa tạo lại bảng từ bằng chứng đã lưu.

Notebook vận hành tải mã theo SHA trong `M1_RUNTIME_COMMIT`. Ô cấu hình xác minh commit thực thi trước khi nhập mã M1. Xem [quy tắc ghim và phát hành runtime](docs/guides/colab.md).

1. Mở sổ tay bằng Colab và chọn CPU.
2. Thêm `KAGGLE_API_TOKEN` và `SEMANTIC_SCHOLAR_API_KEY` vào Colab Secrets, rồi cấp quyền truy cập cho notebook.
3. Nhập MSSV theo [`config/group10_id_ranges.json`](config/group10_id_ranges.json), giữ `COHORT_LIMIT = None` để xử lý đủ 5.000 ID, rồi chạy ô cấu hình.
4. Chạy ô arXiv để xác minh ID, các lần nộp và tải mã nguồn; sau đó chạy ô S2.
5. Sau hai bước thu thập, chạy ô kiểm định. Notebook chỉ chuẩn hóa khi kiểm định hoàn tất; nếu bị dừng, chạy lại ô đó với cùng MSSV và Drive root.

Notebook gọi riêng `run_m1_validation_member()` và `run_m1_normalization_member()` sau hai pha thu thập. Kiểm định đọc điểm khôi phục arXiv/S2, khôi phục archive vào ổ cục bộ và ghi báo cáo cùng tiến độ lên Drive; không sửa corpus, archive nguồn hay điểm khôi phục arXiv/S2. Khi kiểm định hoàn tất, chuẩn hóa tạo bảng làm việc. `run_m1_official_export_member()` chỉ tạo bảng chính thức khi bằng chứng đáp ứng điều kiện trên toàn bộ phạm vi được giao.

Khi tạo bảng làm việc thành công, ô 4 đọc `papers.parquet` qua `WORKING_RESULT["output_dir"]`, in kích thước, tên cột và số giá trị thiếu, rồi hiển thị 20 dòng đầu. Ô này chỉ đọc bảng làm việc.

## Công cụ chốt M1

Chạy các công cụ từ gốc repo; dùng thư mục kết quả riêng để giữ bằng chứng nguồn.

| Công cụ | Hướng dẫn | Đầu ra |
|---|---|---|
| [Thống kê nhóm](scripts/m1_group_statistics.py) | [Official, validation và cách tính](docs/operations/m1_production.md#thống-kê-dữ-liệu-nhóm-ngoại-tuyến) | `m1_summary.json`, `m1_member_table.csv`, `m1_distributions.csv` |
| [Benchmark nhóm](scripts/m1_group_benchmark.py) | [Tổng hợp bằng chứng phiên](docs/operations/m1_group_benchmark.md) | `m1_benchmark.json`, `m1_benchmark_sessions.csv` |
| [Giới hạn an toàn E5](scripts/m1_safety_limits_report.py) | [Kiểm kê tham số và CSV dùng cho Book](docs/operations/m1_parameters.md) | `<out-prefix>.json`, `<out-prefix>.csv` |
| [Thí nghiệm tham số](scripts/m1_param_experiments.py) | [Giao thức E1–E4/E6 và Colab CPU](docs/operations/m1_param_experiments.md) | Thư mục từng lượt và `summary.json`; [notebook thí nghiệm](notebooks/m1_param_experiments.ipynb) |

Ba công cụ đầu đọc dữ liệu ngoại tuyến. Thí nghiệm online mặc định chỉ in kế
hoạch; `--execute` mới gọi dịch vụ. E4 đọc log ngoại tuyến. E5 nằm trong công cụ
giới hạn an toàn riêng. Notebook thí nghiệm cần cấu hình nhánh và SHA `PIN` đã
chứa mã thí nghiệm trên remote; xem hướng dẫn trước khi chạy.

Thống kê thiếu official/validation hợp lệ của thành viên phải giữ `INCOMPLETE`.
Benchmark còn cần bằng chứng phiên và môi trường Colab CPU; đủ bảng dữ liệu
chưa chứng minh đủ phép đo. Thí nghiệm mẫu không thay benchmark toàn nhóm và
không tự đổi default production.

## Phạm vi ID

| MSSV | Thành viên | Dải ID | Số vị trí | Lô |
|---|---|---|---:|---:|
| `24120010` | Trần Văn Tấn Khôi | `2508.07872`–`2508.12871` | 5.000 | 1–50 |
| `24120035` | Lê Thành Đạt | `2507.16659`–`2507.21658` | 5.000 | 51–100 |
| `24120232` | Nguyễn Văn Toàn | `2502.08235`–`2502.13234` | 5.000 | 101–150 |
| `24120260` | Trương Tuấn Anh | `2501.02642`–`2501.07641` | 5.000 | 151–200 |

Cấu hình JSON là nguồn duy nhất để tạo các cặp thành viên–ID. `COHORT_LIMIT` chỉ thu hẹp số lô trong một lượt; mọi giai đoạn M1 vẫn chạy.

## Dữ liệu và trạng thái

- arXiv xác nhận bài báo và các lần nộp. Quy trình tải mã nguồn riêng cho từng lần nộp, giữ các tệp `.tex`, `.bib`, `.bbl` và loại tệp nhị phân khỏi kho dữ liệu.
- Pha arXiv yêu cầu `KAGGLE_API_TOKEN` và snapshot/index Kaggle hợp lệ trước khi discovery bắt đầu. Atom xác nhận ID và các lần nộp theo lô tối đa 20 ID; mã nguồn của từng lần nộp vẫn được tải riêng theo hậu tố `vN`. Snapshot hoặc index không sẵn sàng sẽ dừng pha.
- Semantic Scholar cung cấp siêu dữ liệu và tài liệu tham khảo trong pha riêng. Notebook dùng `batch_m1`, gom tối đa 100 ID và phân trang khi references chưa được xác minh. Trạng thái S2 `not_found` không kết luận arXiv không tồn tại; lỗi API không được xem là danh sách tài liệu tham khảo rỗng.
- Pha S2 yêu cầu `SEMANTIC_SCHOLAR_API_KEY`; M1 không gửi request S2 ẩn danh.
- Điểm khôi phục, manifest và mã kiểm tra giúp tiếp tục sau khi phiên dừng. Lỗi toàn vẹn hoặc dữ liệu M1 còn thiếu sẽ chặn bàn giao.

Kết thúc thu thập S2 và khớp `referenceCount` là hai kết quả riêng. Nếu đã hết trang nhưng số mục vẫn lệch, chương trình giữ dữ liệu thực nhận, ghi cảnh báo chất lượng và không tự gọi lại chỉ vì chênh lệch đó. Bảng làm việc lấy ngày của tài liệu tham khảo từ bằng chứng S2; nếu nguồn không cung cấp ngày thì để trống. Chi tiết nằm trong [hướng dẫn tích hợp S2](docs/guides/s2_integration.md).

### Bảng `papers` và `references`

Hai bảng được chiếu theo hợp đồng `m1-tables-v3` (`src/m1/tables/projection.py`): ngày dạng `YYYY-MM-DD` (UTC), văn bản đã gộp khoảng trắng, khóa `NOT NULL`, `venue` lấy từ `journal-ref` Kaggle rồi tới Semantic Scholar (giải mã HTML và bỏ tên máy chủ preprint). Kiểm định và chuẩn hóa hợp nhất metadata S2 trong bộ nhớ, không sửa corpus.

1. `run_m1_validation_member()` ghi báo cáo `m1-validation-v2` gồm trạng thái từng bài, `ready_for_m3`, `source_exceptions` và `evidence_fingerprint`.
2. `run_m1_normalization_member()` tạo bảng làm việc, `coverage.csv` và `normalization_report.json`. Lô S2 chưa hoàn tất được liệt kê, không bị bỏ qua.
3. `run_m1_official_export_member()` chỉ ghi `official/data/*/part-*.parquet` và `official/manifest.json` khi không còn lý do chặn nào.
4. `python scripts/verify_m1_group_tables.py --member MSSV=DIR ...` kiểm bốn bộ `official/` trước khi tách dữ liệu theo thành viên lên Hugging Face.

Chi tiết và lý do từng quy tắc nằm trong [hợp đồng dữ liệu nguồn](docs/contracts/source_data_contracts.md).

Kho dữ liệu dùng lược đồ lưu trữ 2. Cấu trúc, xuất xứ và ý nghĩa các trường được mô tả trong [hợp đồng lưu trữ](docs/contracts/corpus_storage_contract.md) và [hợp đồng dữ liệu nguồn](docs/contracts/source_data_contracts.md).

## Môi trường và kiểm tra

CI chạy trên Python 3.11 và 3.12. Các lệnh dưới đây giả định `python3` trỏ tới Python 3.11 hoặc 3.12:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
```

Chạy kiểm thử và kiểm tra cú pháp:

```bash
pytest
python -m compileall src scripts tests
```

Các kiểm thử không gọi dịch vụ bên ngoài và không cần khóa API. Phản hồi HTTP được giả lập; một số kiểm thử gián đoạn dùng máy chủ loopback do chính kiểm thử khởi tạo. Có thể dùng cấu hình chặn kết nối ngoài và cô lập thư mục tạm trong [hướng dẫn đóng góp](CONTRIBUTING.md).

## Cấu trúc kho mã

```text
config/      Dải ID và tập mẫu
docs/        Hướng dẫn, hợp đồng dữ liệu và kiến trúc
notebooks/   Sổ tay Colab M1
scripts/     Công cụ báo cáo và tổng hợp dữ liệu nhóm
src/         API công khai, các pha M1 và mô-đun xử lý nền
tests/       Kiểm thử ngoại tuyến
```

Notebook nhập các API từ `src.m1_workflow`. Module này xuất lại các điểm vào của `src.m1_phases`; phần xử lý nằm trong `src/m1/phases/`. Hàm tuần tự `run_m1_member()` dùng cùng chiến lược S2 và chính sách tiếp tục 429 như notebook.

Xem [hướng dẫn vận hành Colab](docs/guides/colab.md), [quy trình M1](docs/operations/m1_production.md), [kiến trúc các pha M1](docs/architecture/repository-structure.md) và [hướng dẫn M2 lấy BBL artifact từ Hugging Face](docs/guides/m2_bbl_from_hf.md).

## Xử lý M2

M2 đọc mã nguồn từ kho M1, xác định đường biên dịch, dựng cấu trúc nội dung và hợp nhất tài liệu tham khảo theo bài. Chạy bằng notebook `notebooks/m2/M2_Colab.ipynb` (một pipeline duy nhất); xem [hướng dẫn M2](docs/m2.md) và [chạy trên Colab](docs/m2_final_colab.md).

Trên Colab, cả bốn thành viên dùng một notebook `notebooks/m2/M2_Colab.ipynb` (helper `scripts/m2_final_export.py`), đọc gói bàn giao trong `01_archives/` của M1; xem [hướng dẫn Colab M2](docs/m2_final_colab.md). `.bbl` được đọc ngay trong parser, kiến trúc ở [docs/m2_bbl.md](docs/m2_bbl.md).

## Đóng góp và giấy phép

Quy trình phát triển nằm trong [`CONTRIBUTING.md`](CONTRIBUTING.md). Kho mã được phân phối theo [Giấy phép MIT](LICENSE).

## M3: so khớp tham chiếu có giám sát

M3 gộp dữ liệu các thành viên, chia tập theo bài và huấn luyện một mô hình chung, rồi tách predictions về từng dải ID. Xem [hướng dẫn M3](docs/m3.md) để tạo pool, gán nhãn, chạy pipeline, phân tích đặc trưng và đóng gói sáu bảng cho từng thành viên. Lệnh: `python -m scripts.m3 --help`. Lượt chạy dev chưa đủ quota nhãn thủ công được ghi là tạm thời; kết quả cuối phải qua kiểm nhãn và kiểm dữ liệu.

## Mã nguồn Jupyter Book

Thư mục [`jupyter_book/`](jupyter_book/README.md) chứa bản sao mã nguồn báo cáo, notebooks, dữ liệu thống kê, cấu hình và scripts build từ repository Report. Revision nguồn và checksums được ghi trong [`SOURCE_REVISION.json`](jupyter_book/SOURCE_REVISION.json). Để tái lập, chạy các lệnh trong [hướng dẫn build](jupyter_book/docs/huong_dan_bien_dich_bao_cao.md) từ thư mục `jupyter_book/`.

Website Jupyter Book giữ nguyên: [Báo cáo Nhóm 10](https://toan-ten.github.io/Arxiv-Project-Group10-Report/).
