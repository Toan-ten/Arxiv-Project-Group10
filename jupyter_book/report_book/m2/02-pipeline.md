# Phương pháp xử lý

## Xác định tệp gốc và xử lý nhiều tệp

Parser tìm tệp có `\documentclass`, kết hợp vai trò của tài liệu và đồ thị include để lựa chọn tệp gốc. Cách này phù hợp hơn việc chọn tệp `.tex` đầu tiên khi một bộ nguồn có cả tài liệu chính, phụ lục và các bản nháp. Trường hợp có nhiều tệp gốc độc lập hoặc đường dẫn không an toàn được ghi nhận riêng.

Từ tệp gốc, bộ phân giải lần theo `\input` và `\include` theo thứ tự xuất hiện, kể cả phụ thuộc bắc cầu và các khai báo đường dẫn tìm kiếm được hỗ trợ. Lệnh nằm trong chú thích hoặc vùng literal/verbatim không được coi là phụ thuộc cần đọc. Các tệp không thuộc đường đi này không được đưa vào nội dung phân tích; nguồn ban đầu vẫn được bảo toàn.

## Xây dựng hierarchy và tách nội dung

Mỗi phiên bản có một nút gốc tài liệu. Các lệnh chia mục tạo các tầng tiêu đề; đoạn văn, danh sách và những khối nội dung được đặt dưới nút tương ứng. Danh sách gạch đầu dòng, đánh số và mô tả giữ cấu trúc danh sách–mục. Phần cảm ơn và phụ lục được giữ lại, còn vùng tài liệu tham khảo được tách khỏi hierarchy của nội dung chính.

Parser tách câu văn, công thức toán dạng khối và khối hình/bảng. Khi tách câu, chương trình xét các ngữ cảnh toán, trích dẫn, viết tắt và literal được hỗ trợ. Hình/bảng giữ chú thích và các lệnh khoa học có ý nghĩa; bước này không tái tạo tệp ảnh đã được loại khỏi nguồn ở M1.

Ví dụ dưới đây minh họa cấu trúc đầu ra, không phải số liệu thực nghiệm:

```text
Tài liệu (một phiên bản)
├── Giới thiệu
│   ├── Câu văn
│   └── Công thức dạng khối
├── Phương pháp
│   ├── Danh sách
│   │   ├── Mục 1
│   │   └── Mục 2
│   └── Hình/bảng và chú thích
└── Phụ lục
```

## Chuẩn hóa văn bản và công thức toán

Các lệnh định dạng và bố cục được hỗ trợ được loại bỏ hoặc chuẩn hóa, trong khi nội dung văn bản, công thức và trích dẫn vẫn được giữ. Công thức trong dòng được đưa về dấu phân cách nhất quán; môi trường toán dạng khối được chuyển thành phần tử block-formula. Các vùng literal/verbatim được bảo vệ khỏi những phép thay thế không phù hợp.

Việc mở rộng macro có giới hạn để tránh diễn giải sai những macro có chu trình, phụ thuộc ngữ cảnh hoặc hành vi động. Phần nguồn chưa diễn giải được có thể được giữ riêng để phục hồi, thay vì bị coi là văn bản đã chuẩn hóa.

## Trích xuất BibTeX và thống nhất khóa trích dẫn

Chương trình đọc tài nguyên `.bib`, nội dung `thebibliography`/`\bibitem` và các dạng `.bbl` được hỗ trợ. Các trường hiện có được trích xuất, không suy đoán tiêu đề, tác giả, năm hoặc định danh còn thiếu. Nhánh phục hồi tài liệu tham khảo có thể thu được dữ liệu ngay cả khi nội dung chính chưa phân tích đầy đủ.

Trong cùng bài báo, các mục trùng qua nhiều phiên bản được hợp nhất theo quy tắc định danh. Những trường bổ sung cho nhau được gộp, còn giá trị xung đột được ghi nhận. Khóa chuẩn được chọn xác định theo thứ tự phiên bản, ưu tiên bằng chứng strict khi áp dụng.

Mỗi phiên bản có ánh xạ từ khóa cũ sang khóa chuẩn. Lệnh `\cite` chỉ được viết lại khi khóa có bằng chứng trong chính phiên bản đó và trỏ đến mục đã tồn tại. Khóa chưa biết không được giải quyết bằng cách mượn tài liệu tham khảo không liên quan từ phiên bản khác. `\nocite{*}` được giữ theo chính sách riêng.

## Cơ chế phục hồi nội dung

Nhánh phân tích gốc áp dụng điều kiện strict để chấp nhận tài liệu. Nhánh coverage-first sử dụng cặp bằng chứng từ phân tích gốc và phục hồi, kiểm tra nguồn và các đoạn nội dung liên quan trước khi tiếp nhận kết quả một phần. Nhánh này không nâng kết quả phục hồi thành strict success.

Các mảnh văn bản, trích dẫn và toán trong dòng được ghép lại thành câu ứng viên. Tiêu đề, danh sách, hình và công thức được biểu diễn bằng các loại phần tử đã hỗ trợ. Vùng không diễn giải được có thể được giữ trong tệp phụ. Để được tiếp nhận, nội dung chính ngoài tài liệu tham khảo cần có ít nhất 20 từ văn xuôi, hoặc ít nhất 5 từ kèm một vùng công thức/hình có nội dung đáng kể.

**Tỷ lệ trích xuất nội dung** được tính bằng số phiên bản có kết quả `strict_success` hoặc `partial_success`, chia cho toàn bộ phiên bản xử lý. `strict_success` là kết quả đạt điều kiện nghiêm ngặt; `partial_success` là kết quả có nội dung hữu ích được phục hồi. Các trạng thái `failed` và `diagnostic_only` vẫn được giữ trong [bảng đánh giá chi tiết](03-statistics.ipynb). Chỉ số này đo khả năng thu được nội dung, không đo độ chính xác ngữ nghĩa.

## Khử trùng lặp và xuất Parquet

Deduplication được thực hiện sau khi làm sạch và chuẩn hóa. Nội dung không đổi có thể dùng chung `element_id` trong cùng bài báo, còn các cạnh hierarchy vẫn lưu vị trí của phần tử theo từng phiên bản.

Ví dụ minh họa: một câu xuất hiện giống nhau sau chuẩn hóa ở cả v1 và v2 chỉ cần một bản ghi trong Elements; hai cây phiên bản vẫn giữ các liên kết riêng đến bản ghi đó. Ngược lại, câu đã thay đổi nội dung không được coi là trùng chỉ vì nằm ở cùng vị trí.

Trước khi xuất ba bảng Elements, Hierarchy và BibTeX, chương trình kiểm tra các cột, khóa duy nhất, quan hệ sở hữu, tham chiếu cha–con, chu trình và nút gốc. Dữ liệu được ghi thành Parquet phẳng rồi đọc lại để kiểm tra. Hiện chưa có số đếm trước deduplication đủ căn cứ để báo cáo tỷ lệ giảm.
