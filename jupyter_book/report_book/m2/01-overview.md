# Tổng quan

Ở giai đoạn 2, nhóm chuyển mã nguồn LaTeX của các bài báo thành dữ liệu có cấu trúc để phục vụ phân tích và đối sánh tài liệu tham khảo. Mỗi bài báo có thể có nhiều phiên bản, nhiều tệp nguồn và cách trình bày khác nhau. Vì vậy, quy trình cần vừa giữ cấu trúc của từng phiên bản, vừa nhận diện nội dung trùng để tái sử dụng giữa các phiên bản.

## Kết quả tổng quan

Nhóm xử lý **20.000 bài báo**, tương ứng **32.257 phiên bản**. **Tỷ lệ trích xuất nội dung đạt 85,15%**. Dữ liệu đầu ra gồm **8.925.857 bản ghi Elements**, **12.776.891 bản ghi Hierarchy** và **869.318 bản ghi BibTeX**. Thời gian xử lý trung bình là **2,99 giây/bài**; RSS đỉnh quan sát được là **917,75 MiB**.

Tỷ lệ trích xuất nội dung của Khôi, Đạt, Toàn và Tuấn Anh lần lượt là **85,86%**, **85,65%**, **84,88%** và **84,27%**. Chỉ số này cho biết mức độ thu được nội dung, không phải độ chính xác ngữ nghĩa của parser. [Trang thống kê](03-statistics.ipynb) trình bày thẻ số liệu, biểu đồ và kết quả chi tiết.

## Quy trình xử lý

![Quy trình phân tích LaTeX, chuẩn hóa, hợp nhất và xuất dữ liệu M2.](pipeline.svg)

Quy trình bắt đầu bằng việc xác định tệp LaTeX gốc và lần theo các tệp được gọi bằng `\input` hoặc `\include`. Sau đó, parser xây dựng cây phân cấp, tách các đơn vị nội dung, chuẩn hóa công thức và trích xuất tài liệu tham khảo. Các bước thống nhất khóa trích dẫn và khử trùng lặp giúp hợp nhất dữ liệu qua nhiều phiên bản. Với tài liệu chưa phân tích đầy đủ, cơ chế phục hồi giữ lại những vùng nội dung có thể sử dụng.

## Ba bảng đầu ra

- **Elements** (`elements`): lưu các phần tử nội dung với `element_id`, `arxiv_id`, `kind` và `content`. Nội dung trùng sau chuẩn hóa có thể dùng chung định danh trong cùng bài báo.
- **Hierarchy** (`hierarchy`): lưu quan hệ cha–con theo từng phiên bản qua `arxiv_id`, `version`, `element_id` và `parent_id`. Một phần tử dùng chung vẫn có vị trí riêng trong cây của mỗi phiên bản.
- **BibTeX** (`bibtex`): lưu các mục tài liệu tham khảo với `citation_key` thống nhất và những trường thư mục thu được. Trường thông tin thiếu được giữ nguyên là thiếu.

Các bảng được xuất dưới dạng Parquet. Xem [phương pháp](02-pipeline.md), [thống kê](03-statistics.ipynb), [hiệu năng](04-benchmark.ipynb), [hạn chế](05-limitations.md) và [nguồn dữ liệu](data-contract.md).
