# Tích hợp Semantic Scholar trong M1

## Luồng vận hành

Notebook gọi `run_m1_s2_member()` từ `src.m1_workflow`. Module này xuất API của `src.m1_phases`. `src.m1_phase_modules.s2_phase` điều phối pha S2; `src.m1_phase_modules.s2_evidence` quản lý manifest và bằng chứng. `src.s2_integration` xác minh và chuyển đổi dữ liệu S2 theo hợp đồng lưu trữ. Xem [kiến trúc M1](../architecture/repository-structure.md).

Theo trình tự vận hành M1, pha S2 chạy sau arXiv trên cùng danh sách ID xác định theo MSSV. Pha này lưu bằng chứng trong điểm khôi phục riêng; việc lấy S2 không phụ thuộc trạng thái hoàn tất mã nguồn từng bài. Pha kiểm định xác minh điểm khôi phục S2 nhưng không nhập dữ liệu S2 vào corpus. Pha chuẩn hóa đọc riêng corpus arXiv và bằng chứng S2 để tạo bảng làm việc. Runtime notebook được quyết định bởi SHA đã ghim, theo [hướng dẫn Colab](colab.md).

Trạng thái S2 `not_found` chỉ mô tả kết quả tra cứu của Semantic Scholar. Trạng thái này không kết luận ID arXiv không tồn tại và không thay đổi kết quả arXiv.

## Truy vấn và cấu hình M1

S2 dùng Semantic Scholar Graph API: truy vấn batch tại `POST /graph/v1/paper/batch` lấy metadata và references; endpoint `/paper/{paper_id}/references` xử lý những bài cần phân trang. Xem [tài liệu API chính thức](https://api.semanticscholar.org/api-docs) để biết trường dữ liệu và giới hạn dịch vụ.

Notebook và hàm tuần tự `run_m1_member()` dùng mặc định `M1Config().s2.reference_strategy == "batch_m1"` để truy vấn metadata cùng references. Khi metadata cần thử lại nhưng references đã hoàn tất trong checkpoint, pha chỉ truy vấn metadata và giữ nguyên references đã lưu. Notebook dùng SHA trong `M1_RUNTIME_COMMIT`; [hướng dẫn Colab](colab.md) nêu cách kiểm tra mã thực thi.

| Tham số | Giá trị trong pha S2 | Phạm vi |
|---|---:|---|
| `timeout` | 30 giây | Mỗi request |
| `max_attempts` | 8 | Gồm request đầu tiên |
| `min_interval` | 1 giây | Giữa các request trong cùng tiến trình |
| Số ID trong request batch M1 | Tối đa 100 ID | Metadata và references trong cùng phản hồi |
| `reference_limit` | 100 | Mỗi trang references |
| `max_pages` | 1.000 | Mỗi bài báo |
| `max_retry_wait` | 600 giây | Ngân sách chờ thử lại |
| `backoff_base` / `backoff_cap` | 3 / 60 giây | Thời gian chờ thử lại |

Pha M1 xác minh số phần tử, thứ tự và ID arXiv của phản hồi batch trước khi ghi bằng chứng. Các bài không đủ bằng chứng references được phân trang riêng. Điểm khôi phục lưu trạng thái từng ID; cấu hình và số request được ghi trong quan sát phiên.

Notebook yêu cầu Colab Secret `SEMANTIC_SCHOLAR_API_KEY` trước khi bắt đầu M1 và gửi khóa qua header `x-api-key`. Nếu thiếu khóa hoặc không đọc được Secret, pha S2 dừng trước khi tạo checkpoint hay gửi request. M1 không gửi request ẩn danh. Không ghi khóa vào mã nguồn notebook, điểm khôi phục hoặc báo cáo.

Trong mã hiện hành, một limiter được dùng suốt phiên S2, xuyên cohort và các lượt tự tiếp tục. M1 có key nên áp dụng tối thiểu một giây sau phản hồi và giữ cooldown của nhà cung cấp; không áp thêm cửa sổ dành cho request không xác thực. Client cấp thấp cũng mặc định không bật cửa sổ giới hạn (`max_requests_per_window=None`); bên gọi có thể đặt giới hạn cửa sổ cụ thể khi cần. Limiter nằm trong bộ nhớ tiến trình; các runtime dùng chung key cần được vận hành tuần tự.

## Batch references phục vụ M1

Luồng notebook là batch → kiểm tra → lưu khi hợp lệ và khớp count; riêng bài chưa xác minh được references chuyển sang endpoint phân trang đến hết trang. Không có lượt gọi xác minh thứ ba sau phân trang. Lỗi định danh và HTTP 403/429 vẫn tuân theo chính sách lỗi, không được biến thành kết quả đủ dữ liệu.

Sau phân trang, `complete` mô tả việc kết thúc thu thập qua API. Tệp `quality.json` cạnh bằng chứng ghi riêng `collection_complete`, `pagination_complete`, `metadata_reference_count`, `retrieved_count`, `count_match` và cảnh báo. Tệp này liên kết SHA-256 của siêu dữ liệu và tài liệu tham khảo trong điểm khôi phục. Batch thành công không có khái niệm trang, nên `pagination_complete` là `null`. Số lượng khớp không chứng minh đã thu thập đủ danh mục tài liệu trong LaTeX.

Batch bị từ chối lưu `batch_fallback` trong envelope metadata: lý do, sự hiện diện của trường references và phần references gốc liên quan. Đánh giá chất lượng dựa trên bằng chứng đã xác minh, không suy diễn lý do chuyển sang phân trang khi điểm khôi phục không ghi nhận lý do đó. Đã hết trang mà count vẫn lệch thì giữ dữ liệu và cảnh báo, không tải lại khi tiếp tục chỉ vì count lệch.

Lựa chọn `batch_m1` gom tối đa 100 ID chưa có metadata hợp lệ vào một request. Các trường references gồm paperId, corpusId, title, authors, year, venue, publicationVenue, publicationDate, externalIds và url. Batch không thu thập contexts, intents, isInfluential. Bằng chứng ghi `retrieval_strategy="paper_batch"`, `fields_profile="m1"` và `relation_fields_collected=false`; không tạo giá trị thay cho các trường chưa thu thập.

Client xác minh ID arXiv của toàn bộ lô trước khi trả kết quả. References chỉ được công nhận hoàn tất khi trường references là danh sách, mọi mục chuẩn hóa được và số mục bằng referenceCount nguyên không âm. Thiếu danh sách hoặc thiếu/sai số lượng sẽ chuyển sang phân trang. Số lượng khớp chỉ xác nhận độ đầy đủ theo dữ liệu S2 trong phản hồi; không chứng minh đã thu thập mọi tài liệu trong LaTeX.

Lỗi kích thước và lỗi định danh arXiv trong batch làm lô metadata–references tách đôi để cô lập ID lỗi. Mỗi phần vẫn phải qua kiểm tra định danh; một ID còn sai sau truy vấn riêng được giữ ở trạng thái lỗi. HTTP 403/429 không làm tách lô hoặc chuyển sang request phân trang; pha ghi bằng chứng và dừng theo chính sách hiện có. References đang thu thập dở được tiếp tục qua phân trang, bảo toàn raw và kiểm tra phần đầu đã lưu; batch không ghi đè phần đã lưu. Dữ liệu hoàn tất hợp lệ được tái sử dụng.

`metadata_batch_wall_seconds` gồm thời gian nhận metadata và references trong cùng phản hồi batch. `references_wall_seconds` đo đường phân trang. `metadata_fetch_calls` đếm các request batch con, kể cả lần chia lô, nhưng không cộng các lượt HTTP retry bên trong request. `metadata_identity_splits` đếm số lần chia lô do lỗi định danh. Thời gian toàn pha và số lượt HTTP thực tế là các chỉ số vận hành chính.

## Kiểm tra metadata và references

Chỉ gắn metadata với ID yêu cầu khi `externalIds.ArXiv` khớp ID đó, hoặc khi bản ghi S2 gộp hai arXiv ID của cùng công trình và đạt quy tắc `s2_merged_arxiv_record_v1` (tiêu đề và họ tác giả khớp metadata arXiv của chính ID trong corpus; xem `docs/guides/semantic_scholar.md`). Khi `ARXIV:<id>` trỏ sang bản ghi mang arXiv ID khác mà không đạt alias (tiêu đề khác hẳn: `s2_foreign_arxiv_record_v1`; tiêu đề gần giống hoặc quá ngắn để so: `s2_other_arxiv_record_v1`), metadata là `not_found` kèm `identity_conflict` và references là `not_found` (`error.type="identity_conflict"`), không lấy references của bài kia; validation từ chối khi hai bằng chứng này không đi cùng nhau. Pha S2 chạy lại sẽ thử lại các bài đang `arxiv_identity_mismatch`; bằng chứng lỗi cũ được giữ trong `history`. Phần tử `null` trong response hợp lệ được ghi là `not_found`. Timeout, lỗi HTTP, response sai cấu trúc hoặc thiếu bằng chứng định danh vẫn là lỗi hay trạng thái chưa xác định.

Đường phân trang lấy references đến khi máy chủ xác nhận không còn trang; đường batch M1 xác minh danh sách với `referenceCount`. Corpus giữ nguyên thứ tự và dữ liệu `raw` của mọi mục quan sát được, kể cả mục thiếu `citedPaper` hoặc arXiv ID. Bảng xuất chỉ nhận mục đáp ứng lược đồ. Trường title, authors, ngày hoặc S2 paperId còn thiếu được ghi trong `missing_fields`; không tự tạo dữ liệu.

`publicationDate` của S2 là ngày xuất bản theo nguồn đó. Khi chuẩn hóa, trường này được chiếu vào `ref_submission_date` nếu `submission_date` không có giá trị. Ngày này không chứng minh ngày nộp arXiv; có thể truy nguyên về bằng chứng S2 trong điểm khôi phục.

## Tiếp tục và dừng

Điểm khôi phục lưu metadata, bản chụp references, vị trí tiếp tục, lịch sử lỗi và checksum. Nếu references còn một phần, client đọc lại phần đầu đã lưu trước khi tiếp tục để tránh ghép các trang khác nhau. Điểm khôi phục không hợp lệ hoặc sai checksum được giữ nguyên để kiểm tra.

Khi các lượt thử nội bộ đã hết và gặp HTTP 429 ở metadata hoặc references, notebook có thể tự tiếp tục tối đa một lần mỗi lô và hai lần mỗi phiên. Cơ chế chờ ngẫu nhiên 5–10 phút, tôn trọng `Retry-After` nếu lâu hơn, và chỉ chạy khi điểm khôi phục đã được xác minh, giới hạn lượt chưa hết và còn đủ ngân sách. HTTP 403, lỗi điểm khôi phục hoặc hết ngân sách vẫn làm pha dừng. Nếu môi trường bị ngắt trong lúc chờ, người vận hành cần chạy lại ô S2 bằng cùng MSSV, phạm vi, dấu vân tay và thư mục gốc. Không chạy đồng thời hai tiến trình ghi cho cùng thành viên.

Kiểm toán bị chặn nếu bằng chứng phân trang, định danh hoặc xuất xứ chưa đầy đủ. Xem [mô tả client cấp thấp](semantic_scholar.md), [hợp đồng dữ liệu](../contracts/source_data_contracts.md) và [hướng dẫn Colab](../M1_COLAB_MEMBER_GUIDE.md).

## Ngày trong bảng references

Kiểm định không gọi API và chuẩn hóa không truy vấn arXiv. Trong bảng làm việc, `ref_submission_date` lấy từ `submission_date` của mục S2 nếu có; nếu không có thì lấy `publication_date`. Nếu cả hai trường đều thiếu, giá trị là `null`. Mã chuẩn hóa không tự suy ngày từ ID, năm xuất bản hoặc trường `updated` của arXiv.

Bảng references có sáu cột theo [hợp đồng dữ liệu nguồn](../contracts/source_data_contracts.md). Cột `ref_submission_date` là phép chiếu từ bằng chứng đã lưu; nó không mang trường provenance riêng. Có thể truy nguyên giá trị về checkpoint S2 gắn với `selection_fingerprint` và ID của bài trích dẫn.
