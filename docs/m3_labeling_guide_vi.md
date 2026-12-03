# Gán nhãn thủ công M3

Với mỗi BibTeX entry, người gán xác định reference có arXiv ID **của chính bài đó** là cùng tài liệu. Mỗi thành viên cần ít nhất 5 bài có ≥20 cặp match mỗi bài và tổng ≥100 cặp match; `NO_MATCH` không được tính vào quota. Bài thủ công ít match vẫn giữ nhãn để học, không đưa sang gán tự động. Xem [pipeline M3](m3.md) để tạo pool và chạy kiểm quota.

## Cách quyết định

1. Chọn một arXiv ID khi tiêu đề chỉ cùng công trình và có bằng chứng phụ như tác giả, năm, DOI hoặc URL. Preprint và bản hội nghị/tạp chí của cùng công trình có thể cùng đáp án.
2. Chọn `NO_MATCH` sau khi xem hết references, kể cả danh sách bị ẩn. Nếu tài liệu đúng không có trong tập ứng viên thì entry không có match hợp lệ trong bài toán này.
3. Chọn `UNRESOLVED` khi chưa đủ bằng chứng. Không điền `NO_MATCH` hàng loạt để hoàn thành phiếu.
4. Ghi bằng chứng ngắn, cụ thể: “tiêu đề + tác giả đầu + năm khớp”, “DOI khớp”, “không có ứng viên cùng công trình”. Hai entry khác nhau có thể trỏ cùng reference.
5. Tự kiểm tra gợi ý luật và độ giống tiêu đề. Trang không chọn sẵn đáp án; gợi ý không phải nhãn thủ công.

## Thao tác

Tạo gói bằng `python -m scripts.m3 review --config cfg.json --publications ID... --output review_DIR`, rồi mở `review_DIR/review.html`. Nhập tên người gán, làm từng entry và xuất CSV thường xuyên. Tiến độ lưu trong trình duyệt; dùng “Nạp CSV” khi đổi máy. Tên CSV tải xuống có mã riêng của gói; đặt lại tên theo cấu hình `manual_labels` sau khi lưu. Không sửa `input_fingerprint` để bỏ qua thay đổi dữ liệu; khi dữ liệu mới về, dùng `label-drift` để biết dòng nào cần xem lại (xem [pipeline M3](m3.md)).

Người rà chéo kiểm ít nhất một bài và ghi lại các trường hợp bất đồng cùng quyết định cuối. Hợp nhất các phiếu thành một CSV cho mỗi thành viên, không trùng `(arxiv_id, citation_key)`. CSV phải chứa đủ mọi entry của các bài trong pool thủ công, kể cả entry unresolved.

## Kiểm nhãn

Chạy `python -m scripts.m3 check-labels --config cfg.json`. Loader kiểm đủ cột, đủ entry, khóa duy nhất, reviewer trên nhãn đã quyết, đáp án thuộc references cùng bài và fingerprint khớp. Nhóm nên rà bằng chứng vì loader hiện chưa bắt buộc evidence khác rỗng. Báo cáo quota đếm riêng matched, no_match và unresolved; mã thoát 1 nghĩa là chưa đủ quota hoặc phiếu không hợp lệ.
