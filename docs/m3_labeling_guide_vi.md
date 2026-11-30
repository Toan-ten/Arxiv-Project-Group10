# Hướng dẫn gán nhãn thủ công M3 (M3-V2-04)

Mục tiêu: với mỗi BibTeX entry của 5 bài thủ công, xác định reference có arXiv ID nào **của chính bài đó** là cùng tài liệu, hoặc ghi rõ là không có. Nhãn này là ground truth của tập thủ công và của bài thủ công trong valid/test, nên phải do người quyết định từng entry.

## Quy tắc

1. Chỉ chọn trong danh sách ứng viên của cùng bài. Tài liệu đúng mà không có trong danh sách (ví dụ S2 không trả arXiv ID) thì là `NO_MATCH`.
2. Chọn một arXiv ID khi tiêu đề chỉ cùng một công trình và ít nhất một bằng chứng phụ khớp: tác giả, năm (lệch ±1 do bản preprint/hội nghị), DOI/URL/arXiv ID trong entry. Bản preprint và bản hội nghị/tạp chí của cùng công trình được coi là cùng tài liệu.
3. `NO_MATCH` chỉ sau khi đã xem hết danh sách (kể cả ứng viên bị ẩn). Không điền `NO_MATCH` hàng loạt.
4. `UNRESOLVED` khi chưa đủ bằng chứng (tiêu đề cụt, entry thiếu trường, hai ứng viên đều có thể đúng). Tra thêm arXiv/DOI rồi quyết; phiếu còn `UNRESOLVED` không được dùng để huấn luyện.
5. Hai entry khác nhau có thể cùng trỏ tới một reference; mỗi entry quyết độc lập.
6. Cột "giống" trên trang chỉ là độ giống tiêu đề để sắp xếp, không phải đáp án. Không dùng đầu ra của matcher tự động hay mô hình ngôn ngữ để điền nhãn.
7. Bằng chứng ghi ngắn, cụ thể: "tiêu đề + tác giả đầu + năm khớp", "DOI khớp", "arXiv ID trong url", "không có ứng viên cùng chủ đề", "workshop paper khác bản journal 1907.xxxxx".

## Quy trình

1. Mở `runs_dev/<MSSV>/<experiment>/manual_review/review.html` bằng trình duyệt (chạy ngoại tuyến; tiến độ tự lưu trong trình duyệt đó).
2. Nhập tên người gán, làm lần lượt; nút "Entry chưa xong tiếp theo" nhảy tới entry còn thiếu quyết định hoặc bằng chứng.
3. Xuất `labels_<MSSV>.csv` thường xuyên làm bản lưu; "Nạp CSV" để làm tiếp trên máy khác.
4. Gửi tệp lên thẻ M3-V2-04 trên Trello. Người còn lại rà chéo ít nhất 1 bài; khác ý kiến thì ghi vào biên bản bất đồng trên thẻ (entry, hai đáp án, quyết định cuối, lý do) và sửa CSV theo quyết định cuối.

## Phân công (thẻ M3-V2-04)

| Phạm vi | Người gán | Rà chéo |
|---|---|---|
| 24120260, 24120232 | Trương Tuấn Anh | Lê Thành Đạt (≥1 bài) |
| 24120035, 24120010 | Lê Thành Đạt | Trương Tuấn Anh (≥1 bài) |

## Nghiệm thu

`scripts/check_m3_manual_quota.py` báo theo từng thành viên: số bài đạt (đủ quyết định và ≥20 entry), entry có nhãn trên tổng entry, tỷ lệ `NO_MATCH`, entry `UNRESOLVED` hoặc thiếu reviewer/evidence. Đạt khi mỗi thành viên có ≥5 bài và ≥100 entry, nhóm ≥20 bài và ≥400 entry. Loader `read_manual_labels()` kiểm thêm: đáp án thuộc references cùng bài, đủ mọi entry, fingerprint của bài khớp snapshot.
