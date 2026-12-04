# Thu thập tài liệu tham khảo và siêu dữ liệu Semantic Scholar

## 1. Mục tiêu và kiến trúc thu thập Semantic Scholar trong M1

Bên cạnh mã nguồn LaTeX từ arXiv, đề tài yêu cầu thu thập danh mục tài liệu tham khảo có cấu trúc và bổ sung siêu dữ liệu học thuật (như nơi công bố `venue`) cho từng bài báo thông qua Semantic Scholar Graph API [@semantic-scholar-api; @semantic-scholar-platform]. Dữ liệu này tạo nền cho bảng `references` — tập ứng viên đầu vào của bài toán đối sánh trích dẫn ở Giai đoạn 3.

Trong mã vận hành M1 (`src.m1.phases.s2` kết hợp `src.m1.s2.batch`, `src.m1.s2.client` và `src.m1.s2.integration`), pha S2 chạy độc lập với trạng thái mã nguồn arXiv và bắt buộc dùng `SEMANTIC_SCHOLAR_API_KEY` (qua header `x-api-key`, không gửi request ẩn danh). Sổ tay M1 và `run_m1_member()` vận hành với chiến lược **`reference_strategy="batch_m1"`**:

1. **Truy vấn kết hợp theo lô (`s2_batch.fetch_enrichment`, lô tối đa 100 ID):** Gửi `POST /graph/v1/paper/batch` lấy đồng thời siêu dữ liệu bài báo và mảng `references` phẳng (`fields_profile="m1"` gồm `paperId`, `corpusId`, `title`, `authors`, `year`, `venue`, `publicationVenue`, `publicationDate`, `externalIds`, `url`; không thu thập `contexts`, `intents`, `isInfluential`).
2. **Fallback phân trang có kiểm soát (`semantic_scholar.fetch_references`):** Chỉ áp dụng cho các bài mà phản hồi batch thiếu danh sách `references`, có phần tử không chuẩn hóa được, hoặc số mục trả về không bằng `referenceCount` nguyên không âm. Client gọi `GET /graph/v1/paper/ARXIV:{arxiv_id}/references` theo từng trang (`limit = 100`, `max_pages = 1000`). Đối với bài đã có sẵn references hoàn tất trong checkpoint nhưng còn thiếu metadata, pha S2 chỉ gọi lại batch metadata (`fetch_metadata`, lô tối đa 50 ID) mà không tải lại references.

## 2. Xác minh danh tính và các trường hợp ngoại lệ (`not_found` / `foreign` / `other`)

Mọi phản hồi batch đều phải qua bước kiểm tra độ dài mảng trả về, khớp thứ tự danh sách ID yêu cầu và xác minh định danh `externalIds.ArXiv` (`require_arxiv_identity = True`) trước khi ghi bất kỳ bằng chứng nào xuống đĩa. Khi lô gặp lỗi kích thước (`response_too_large`, HTTP 413/400) hoặc lỗi định danh (`arxiv_identity_mismatch`, `arxiv_identity_unverified`), `s2_batch.fetch_enrichment()` tự động **chia đôi lô đệ quy** để cô lập từng ID lỗi (còn HTTP 403/429 dừng ngay lập tức, không chia lô).

Các quy tắc xử lý bản ghi S2 trong mã nguồn chốt `1fb4f6f`/`f08804f`:

- **Trường hợp `not_found`:** Khi S2 trả phần tử `null` trong phản hồi HTTP 200 hợp lệ hoặc trả HTTP 404 (thường gặp với bài mới công bố chưa kịp lập chỉ mục trong 1–7 ngày), hệ thống ghi nhận trạng thái `not_found`. Trạng thái `not_found` ở S2 **không** kết luận bài báo không tồn tại trên arXiv và nhóm **không** tự trích xuất `.bib`/`\bibitem` để thay thế cho `references` S2 trong M1 (tránh thiếu `ref_s2_id` và trùng lặp vai trò Giai đoạn 2).
- **Bản ghi gộp hợp lệ (`s2_merged_arxiv_record_v1`):** Nếu `ARXIV:<id>` trỏ tới bản ghi S2 mang một `externalIds.ArXiv` khác do S2 gộp hai ID của cùng một bài báo, quy tắc `identity_alias_evidence()` chỉ chấp nhận khi khóa tiêu đề chuẩn hóa (dài $\ge 10$ ký tự) khớp hoàn toàn với tiêu đề arXiv trong corpus **và** có ít nhất một họ tác giả chung.
- **Xung đột danh tính ngoại lai hoặc khác công trình (`s2_foreign_arxiv_record_v1` & `s2_other_arxiv_record_v1`):** Khi bản ghi S2 mang arXiv ID khác nhưng không đạt điều kiện alias:
  - `s2_foreign_arxiv_record_v1`: Hai tiêu đề dài $\ge 10$ ký tự nhưng độ tương đồng `SequenceMatcher` $< 0{,}5$ (S2 trỏ nhầm sang bài báo khác hẳn).
  - `s2_other_arxiv_record_v1`: Tiêu đề gần giống hoặc quá ngắn để kết luận (ví dụ S2 gộp bản nộp lại dưới một arXiv ID mới).
  Trong cả hai trường hợp, hệ thống ghi nhận `identity_conflict`, đặt cả `metadata` và `references` thành `not_found` (tuyệt đối không mượn danh sách trích dẫn của bài kia), lưu bằng chứng vào `history` khi chạy đối soát lại các bản ghi `arxiv_identity_mismatch` cũ.

## 3. Phân trang fallback, chuẩn hóa Snapshot v2 và arXiv ID kiểu cũ

Khi phải fallback về `GET /graph/v1/paper/ARXIV:{arxiv_id}/references`:
- **Kiểm soát phân trang chặt chẽ:** Bắt đầu từ `offset = 0`, kiểm tra `next == offset + len(data)` tăng đơn điệu không trùng lặp. Độ phủ thu thập (`coverage.complete = True`) chỉ được xác nhận khi tới trang cuối (`next` vắng mặt hoặc `null`). Hết trang mà số phần tử vẫn lệch `referenceCount` thì giữ nguyên dữ liệu thực nhận, ghi cảnh báo vào `quality.json` (`count_match = False`), không tự thêm/bớt item hay ép tải lại vô hạn.
- **Lưu toàn bộ thô — chỉ lọc arXiv ID khi chiếu bảng:** Trong `references.json`, mọi mục trích dẫn đều được lưu giữ (bao gồm cả trích dẫn tới tạp chí, sách không có arXiv ID — nhận `arxiv_id = null`), chuẩn hóa đủ 10 trường của `contract_version = 2` kèm nguyên bản `raw`. Khi chiếu sang bảng `references` công bố, chỉ những mục có `ref_arxiv_id` khác rỗng mới được đưa vào bảng.
- **Hỗ trợ arXiv ID kiểu cũ trước năm 2007:** Biểu thức chính quy `ID_PATTERN` chấp nhận cả định dạng mới (`YYMM.NNNNN`) lẫn định dạng lịch sử có dấu gạch chéo như `hep-th/9901001`, giữ nguyên vẹn trong `ref_arxiv_id` mà **không** áp bộ lọc dải ID được giao của nhóm lên `ref_arxiv_id` (vì tài liệu được trích dẫn có thể thuộc bất kỳ năm và chuyên ngành nào).
- **Phân biệt `paperId` và `corpusId`:** Cột `ref_s2_id` lấy từ `citedPaper.paperId` của Semantic Scholar, không dùng `corpusId` thay thế.

## 4. Quy ước ngày `ref_submission_date`

Semantic Scholar API chỉ cung cấp trường ngày xuất bản `publicationDate`, không có trường ngày nộp arXiv `submissionDate`:
- Trong tệp trung gian `references.json`, hệ thống tách bạch `submission_date` (luôn là `null` do API S2 không cung cấp) và `publication_date` (chỉ nhận chuỗi ngày ISO hợp lệ từ `publicationDate`, không tự biến số năm `year` thành ngày 01/01).
- Khi chiếu sang bảng `references` theo hợp đồng `m1-tables-v3`, `src.m1.tables.projection.reference_rows()` lấy `ref_submission_date` theo thứ tự ưu tiên: `submission_date` của mục S2 (nếu có) $\rightarrow$ `publication_date` của mục S2 $\rightarrow$ `null` nếu thiếu cả hai. Luồng chuẩn hóa M1 **không** gọi API arXiv để tra ngược ngày cho tài liệu tham khảo và không suy diễn ngày từ ID hoặc trường `updated`; mọi giá trị chiếu đều truy nguyên trực tiếp về checkpoint S2.

## 5. Điều tiết tần suất, bảo mật khóa API và phục hồi dữ liệu

- **Bộ điều tiết dùng chung (`RateLimiter`):** Toàn bộ `fetch_enrichment()`, `fetch_metadata()` và `fetch_references()` đi qua một thực thể `RateLimiter` duy nhất gắn với phiên S2 (giãn cách tối thiểu `min_interval = 1,0` giây sau khi nhận phản hồi, không áp cửa sổ ẩn danh khi chạy với khóa API).
- **Bảo mật khóa và giới hạn phản hồi:** Khóa từ `SEMANTIC_SCHOLAR_API_KEY` chỉ truyền qua header `x-api-key`, chặn mọi chuyển hướng HTTP (`_NoRedirect`) để tránh rò rỉ khóa sang tên miền khác, từ chối phản hồi nếu phát hiện chuỗi khóa bị lặp trong nội dung (`response_contains_secret`) và giới hạn kích thước phản hồi tối đa `10_000_000` byte (`10 MB`).
- **Phục hồi có đối chiếu đầu trang (`resume_from`):** Với các snapshot `partial` hoặc `failed`, khi truyền `resume_from` vào `fetch_references()`, client đọc lại từ `offset = 0` và đối chiếu khớp tiền tố đã lưu trước khi chấp nhận phần dữ liệu mới mở rộng; nếu phát hiện máy chủ thay đổi thứ tự hoặc rút ngắn danh sách, dữ liệu cũ được bảo toàn kèm mã chẩn đoán.

## 6. Định nghĩa chỉ số references và mẫu số

Các chỉ số references phải phân biệt rạch ròi tập dữ liệu thô (`references.json` / báo cáo kiểm định) với số dòng bảng đã lọc (`references.parquet`):

| **Chỉ số** | **Tử số / giá trị** | **Mẫu số** | **Diễn giải** |
| :--- | :--- | :--- | :--- |
| References thô TB mỗi bài (`average_s2_items`) | Tổng item thô trong các danh sách references hoàn tất | Số bài có danh sách references hoàn tất | Bao gồm cả item không có arXiv ID; không lấy số lượng dòng bảng đã lọc hay `referenceCount` khai báo thay cho số đếm item thực. |
| Số dòng `references` TB mỗi bài (`average_reference_rows`) | Tổng số dòng trong bảng `references` công bố | Tổng số dòng trong bảng `papers` | Chỉ tính các cạnh có `ref_arxiv_id` hợp lệ sau khi gộp cạnh trùng `(arxiv_id, ref_arxiv_id)`, bao gồm bài có 0 dòng. |
| Tỷ lệ metadata references đầy đủ | Item có đủ `title`, `authors`, ngày (`submission_date`/`publication_date`) và `s2_paper_id` | Tổng item thô trong các danh sách hoàn tất (hoặc trên các dòng công bố khi xét `ref_submission_date_coverage`) | `arxiv_id` không phải điều kiện của chỉ số đầy đủ metadata thô; báo cáo phải nêu rõ mẫu số sử dụng. |

## 7. Chiếu sang bảng công bố (`m1-tables-v3`) và cổng xuất chính thức

Pha Semantic Scholar lưu bằng chứng vào checkpoint riêng và không ghi ngược vào corpus arXiv. Do đó, kiểm định (`m1-validation-v2`) và chuẩn hóa (`m1-tables-v3`) thực hiện hợp nhất metadata hiệu lực **trong bộ nhớ** qua `s2_integration.effective_metadata()`, giữ `corpus_metadata_status` là trạng thái gốc để đối chiếu.

Quy tắc chiếu bảng `m1-tables-v3` (`src.m1.tables.projection`):

| **Quyết định** | **Quy tắc áp dụng** | **Lý do kỹ thuật** |
| :--- | :--- | :--- |
| Định dạng ngày | `YYYY-MM-DD` theo múi giờ UTC cho `submission_date`, `revised_dates`, `ref_submission_date` | Lịch sử phiên bản từ Kaggle chỉ ghi ngày; chuẩn hóa một dạng thống nhất toàn bảng. |
| `ref_submission_date` | `submission_date` S2, fallback `publication_date` S2; thiếu cả hai thì `null` | Truy nguyên được về bằng chứng S2 trong checkpoint. |
| `venue` | Ưu tiên `journal-ref` Kaggle, rồi S2 `journal.name`, `venue`, `publicationVenue.name`; giải mã thực thể HTML (`&amp;` $\rightarrow$ `&`); loại bỏ tên máy chủ preprint (`ArXiv`, `arXiv.org`, `CoRR`) | Khắc phục trường hợp S2 điền tên máy chủ preprint hoặc ký tự HTML thô vào cột `venue` (`m1-tables-v3`). |
| Chuẩn hóa văn bản | Gộp mọi khoảng trắng và ký tự xuống dòng/tab thành một dấu cách, loại bỏ ký tự điều khiển, giữ nguyên công thức LaTeX | Tránh gãy định dạng CSV/Parquet do ký tự xuống dòng trong `title` / `ref_title` từ S2. |
| Ràng buộc khóa & gộp cạnh | `arxiv_id`, `ref_arxiv_id` khai báo `nullable=False`; gộp cạnh trùng `(arxiv_id, ref_arxiv_id)` và ghi sai khác vào `reference_conflicts.json` | Bảo đảm toàn vẹn khóa trong hai bảng công bố. |

Bản xuất chính thức (`run_m1_official_export_member()`) chỉ được phép sinh khi vượt qua toàn bộ kiểm tra trong `_official_blockers`:
- Kiểm định `m1-validation-v2` đạt `status == "completed"`;
- Mọi ID được giao đạt `ready_for_m3`, `not_found`, hoặc là `source_exceptions` hợp lệ có ghi chú;
- Không còn lô S2 chưa hoàn tất (`s2_incomplete_cohorts == []`);
- `evidence_fingerprint` (SHA-256 của checkpoint S2 và archive manifest từng lô) của kiểm định và chuẩn hóa trùng khớp nhau;
- `validate_tables()` đạt và không có bài báo tồn tại nào bị loại khỏi `papers`.
