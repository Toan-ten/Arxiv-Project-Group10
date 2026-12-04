# Nguồn dữ liệu và phương pháp tính

## Nguồn kết quả

Thống kê sử dụng [bộ dữ liệu M2 cuối của Nhóm 10](https://drive.google.com/drive/folders/1vVUHn52LH-GTjs_nr-P5vyKgGnDXkEsZ), trong `merged-m2-group10-full-cohorts-0001-0200/`. Các tệp `version_results.csv` và `version_results.json` ghi kết quả từng phiên bản; ba bảng đầu ra Elements, Hierarchy và BibTeX lần lượt nằm trong `elements.parquet`, `hierarchy.parquet` và `bibtex.parquet`. `GROUP_MERGE_COMPLETE.json`, `manifest.json` và `source_members.json` cung cấp thông tin đối chiếu phạm vi và số lượng.

Số đo hiệu năng lấy từ [thư mục benchmark thực tế](https://drive.google.com/drive/folders/1Aon9BATTTOSKaKxECLxxwyzPiZXMp9Tq): `benchmark_group10_m2.json`, `per_member_benchmark.csv`, `per_cohort_benchmark.csv` và `benchmark_limitations.md`.

## Đơn vị và mẫu số

- **Bài báo:** đếm `arxiv_id` phân biệt; **phiên bản:** đếm cặp `(arxiv_id, version)` duy nhất.
- **Tỷ lệ trích xuất nội dung:** số phiên bản có nội dung được trích xuất chia cho tổng số phiên bản xử lý. Phân loại kết quả được giải thích trong [phương pháp](02-pipeline.md).
- **Thời gian trung bình:** tổng wall time các cohort chia cho tổng số bài báo; đơn vị giây/bài. Thời gian phân tích chủ động được báo cáo riêng.
- **RSS đỉnh:** lấy giá trị lớn nhất quan sát được trên cây tiến trình giữa các cohort; không cộng các đỉnh của bốn thành viên. MiB = 2²⁰ bytes.
- **Dung lượng:** phân biệt tổng đầu ra của bốn thành viên và ba tệp hợp nhất toàn nhóm. Số dòng không đồng nghĩa với dung lượng lưu trữ.

Các bảng và biểu đồ dùng cùng tập dữ liệu nguồn. Việc kiểm tra schema, số dòng và tính nhất quán chỉ xác nhận cấu trúc dữ liệu, không chứng nhận độ đúng ngữ nghĩa. Chi tiết vận hành, kiểm định checksum và lệnh tái lập được trình bày trong [hướng dẫn kỹ thuật](https://github.com/Toan-ten/Arxiv-Project-Group10-Report/blob/main/docs/M2_REPORT_BUILD.md).
