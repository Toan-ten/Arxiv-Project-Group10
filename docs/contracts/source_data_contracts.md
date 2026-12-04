# Hợp đồng dữ liệu nguồn và bảng xuất

Tài liệu này quy định định danh, xuất xứ và ý nghĩa các trường trong corpus M1. Phản hồi nguồn có thể thiếu trường hoặc thay đổi theo thời điểm truy vấn. Giá trị `null` biểu thị dữ liệu chưa có bằng chứng; không tự điền từ nguồn khác nếu chưa có quy tắc đối chiếu.

## 1. Định danh

| Trường | Kiểu | Ý nghĩa |
|---|---|---|
| `arxiv_id` | Chuỗi | ID arXiv gốc, không có hậu tố lần nộp. |
| ID lần nộp | Chuỗi | ID gốc kèm hậu tố `vN`. |
| `paperId` của S2 | Chuỗi hoặc `null` | Định danh Semantic Scholar; khác với `arxiv_id` và `corpusId`. |

Khi ghép dữ liệu từ nhiều nguồn, dùng ID arXiv gốc. Chỉ gán metadata S2 cho một ID khi có bằng chứng định danh phù hợp.

## 2. arXiv

Pha arXiv của notebook M1 làm mới danh sách ID bằng Atom API theo lô tối đa 20 ID. Parser chỉ nhận entry khớp chính xác ID được yêu cầu. ID bị thiếu hoặc phản hồi chưa xác định được sẽ được truy vấn riêng để cô lập lỗi.

Trong luồng M1, `KAGGLE_API_TOKEN` là thông tin xác thực bắt buộc. Snapshot Kaggle hợp lệ và index tương ứng phải sẵn sàng trước khi discovery bắt đầu; nếu không, pha dừng. Snapshot lập chỉ mục ứng viên và hỗ trợ lịch sử lần nộp; Atom xác nhận kết quả hiện hành. Nếu bản ghi Kaggle thiếu hoặc lệch danh sách lần nộp/ngày so với arXiv, pipeline dùng kết quả arXiv và lưu bằng chứng sai khác. Mã nguồn của mỗi lần nộp được tải riêng từ endpoint có hậu tố tương ứng.

Feed rỗng hợp lệ tạo trạng thái `not_found`. Lỗi HTTP, mạng, XML hoặc phản hồi không khớp được ghi thành trạng thái lỗi riêng. Metadata arXiv lưu tiêu đề, tác giả, ngày nộp ban đầu, ngày cập nhật và danh sách lần nộp khi nguồn cung cấp; không suy ra ngày hoặc lần nộp còn thiếu từ nguồn khác.

## 3. Semantic Scholar

Metadata bài báo và tài liệu tham khảo được truy vấn trong pha S2 độc lập với arXiv. M1 yêu cầu `SEMANTIC_SCHOLAR_API_KEY` và không gửi request ẩn danh; client Semantic Scholar dùng riêng ngoài M1 vẫn hỗ trợ chế độ không khóa. Lỗi S2 hoặc trạng thái S2 `not_found` không làm thay đổi kết luận arXiv. Quy trình M1 lấy references bằng batch; bài chưa xác minh được chuyển sang phân trang đến khi có bằng chứng trang cuối. Trạng thái một phần hoặc lỗi không được xem là danh sách đầy đủ.

Corpus giữ mọi mục tài liệu tham khảo quan sát được, kể cả mục thiếu arXiv ID hoặc thông tin bài báo. Bảng xuất `references` chỉ gồm mục có arXiv ID theo lược đồ. `paperId` lấy từ Semantic Scholar; không dùng `corpusId` thay thế.

Notebook dùng batch làm đường chính và chỉ phân trang bài có references chưa xác minh được. Đối với batch, cần danh sách hợp lệ và khớp count. Đối với tuyến phân trang, hoàn tất thu thập cần kết thúc chuỗi trang hợp lệ; việc khớp count metadata được đánh giá riêng. Bất nhất sau khi hết trang được giữ thành cảnh báo, không tạo mục giả, không bỏ mục thật và không biến snapshot partial thành complete.

`publicationDate` là ngày xuất bản theo Semantic Scholar. Khi chuẩn hóa bảng M1, `ref_submission_date` lấy từ `submission_date` của mục S2 nếu có, nếu không thì từ `publication_date`. Nếu cả hai trường đều thiếu, giá trị là `null`. Kiểm định và chuẩn hóa không truy vấn arXiv để bổ sung ngày, không suy ngày từ ID hoặc `updated`. Bằng chứng S2 gốc được giữ trong điểm khôi phục và là căn cứ truy nguyên giá trị đã chiếu.

## 4. Bảng xuất (hợp đồng `m1-tables-v3`)

Bảng xuất được chiếu từ bằng chứng corpus và checkpoint S2 bởi `src/m1/tables/projection.py`. Bằng chứng gốc (datetime arXiv, chuỗi S2 thô) không bị sửa; quy tắc chiếu áp dụng như nhau cho mọi thành viên:

- **Ngày:** mọi cột ngày là `YYYY-MM-DD` theo UTC. Datetime có múi giờ được đổi về UTC rồi lấy ngày. Chuỗi không phải ISO bị từ chối, không cắt bừa. Lý do: lịch sử phiên bản Kaggle chỉ có ngày, nên không thể có giờ cho mọi phiên bản; một định dạng thống nhất tốt hơn trộn hai dạng.
- **Văn bản:** `title`, `ref_title`, tên tác giả, `venue` được gộp khoảng trắng (kể cả xuống dòng/tab) thành một dấu cách, bỏ ký tự điều khiển và strip. LaTeX và ký hiệu toán được giữ nguyên.
- **Metadata hiệu lực:** pha S2 ghi vào checkpoint riêng, không ghi ngược corpus. Kiểm định và chuẩn hóa dùng `s2_integration.effective_metadata()` để hợp nhất trong bộ nhớ theo đúng quy tắc của `metadata_snapshot()`. `metadata_status` trong báo cáo kiểm định là trạng thái sau hợp nhất; `corpus_metadata_status` giữ trạng thái gốc.
- **Schema:** Parquet ghi bằng schema Arrow tường minh; `arxiv_id` và `ref_arxiv_id` khai báo `nullable=False` và bị từ chối nếu có null.

### `papers`

| Cột | Kiểu | Ý nghĩa |
|---|---|---|
| `arxiv_id` | Chuỗi, không null | ID arXiv gốc. |
| `title` | Chuỗi hoặc null | Tiêu đề theo metadata đã đối soát. |
| `authors` | Danh sách chuỗi hoặc null | Tác giả. |
| `submission_date` | `YYYY-MM-DD` hoặc null | Ngày nộp ban đầu theo arXiv. |
| `revised_dates` | Danh sách `YYYY-MM-DD` hoặc null | Ngày của các lần nộp tiếp theo, theo thứ tự nộp. |
| `venue` | Chuỗi hoặc null | Ưu tiên `journal-ref` của arXiv (đọc offline từ snapshot Kaggle), rồi S2 `journal.name`, `venue`, `publicationVenue.name`. Giá trị S2 được giải mã thực thể HTML (`&amp;` → `&`). Tên máy chủ preprint mà S2 ghi vào ô venue (`ArXiv`, `arXiv.org`, `CoRR`, so không phân biệt hoa thường và ký hiệu) không phải nơi công bố: bị bỏ qua và chuyển sang nguồn kế tiếp. Không có nguồn thì null. Kiểm bảng báo `paper_preprint_placeholder_venue` và `paper_html_entity_venue`. Hai quy tắc này là điểm khác của v3 so với v2. Nguồn được đếm trong `normalization_report.json` (`venue_sources`) và ghi theo bài trong `coverage.csv`. |

Mọi bài đã phát hiện tồn tại và có metadata hợp lệ đều có một hàng, kể cả khi source của một phiên bản lỗi (Q&A 23.2). Trạng thái source nằm trong `coverage.csv`; ID không tồn tại hoặc không đọc được bị loại kèm lý do.

### `references`

| Cột | Kiểu | Ý nghĩa |
|---|---|---|
| `arxiv_id` | Chuỗi, không null | ID bài báo chứa mục trích dẫn. |
| `ref_arxiv_id` | Chuỗi, không null | ID arXiv của mục được trích dẫn (kiểu mới hoặc kiểu cũ như `hep-th/9901001`). |
| `ref_title` | Chuỗi hoặc null | Tiêu đề mục được trích dẫn. |
| `ref_authors` | Danh sách chuỗi hoặc null | Tác giả mục được trích dẫn. |
| `ref_submission_date` | `YYYY-MM-DD` hoặc null | Giá trị chiếu từ bằng chứng S2 theo quy ước ở mục 3 (Q&A 19). Đây là ngày xuất bản S2, có thể muộn hơn ngày nộp arXiv. |
| `ref_s2_id` | Chuỗi hoặc null | `paperId` S2 của mục được trích dẫn. |

Chỉ bài có references S2 `complete` mới có hàng. Cạnh trùng `(arxiv_id, ref_arxiv_id)` được gộp; xung đột giá trị ghi vào `reference_conflicts.json`.

### Đầu ra và cổng công bố

`run_m1_normalization_member()` ghi bảng làm việc `papers.parquet`, `references.parquet`, `coverage.csv`, `reference_conflicts.json` và `normalization_report.json`. Báo cáo có `evidence_fingerprint` (SHA-256 checkpoint S2 và manifest archive từng cohort), `code_commit`, trạng thái từng cohort S2 (`s2_cohorts`), kết quả `validate_tables()` và số dòng đã làm sạch. Cohort S2 chưa hoàn tất vẫn được đọc từng bài cho bảng làm việc nhưng được liệt kê trong `s2_incomplete_cohorts`, không bị bỏ qua im lặng.

`run_m1_official_export_member()` chỉ công bố khi không còn lý do chặn nào (`_official_blockers`):

- Kiểm định `completed` theo `m1-validation-v2`.
- Mọi ID được giao là `ready_for_m3`, `not_found`, hoặc ngoại lệ source có ghi chú (`source_exceptions`): phiên bản chỉ còn lỗi vĩnh viễn (HTTP 404, hoặc `unsupported_source`/`size_limit`/`unsafe_archive` đã thử lại dưới `source-extract-v2`) trong khi metadata và references đã đủ.
- Không còn cohort S2 chưa hoàn tất.
- `evidence_fingerprint` của kiểm định và chuẩn hóa trùng nhau.
- Bảng đạt `validate_tables()`, và không bài tồn tại nào bị loại.

Bản công bố nằm trong `official/data/{papers,references}/part-XXXXX.parquet` kèm `official/manifest.json` (số dòng, byte, SHA-256 từng shard, commit, fingerprint, ngoại lệ). Thư mục `official/` cũ được đổi tên thành `official_superseded_<UTC>` thay vì bị ghi đè. `scripts/verify_m1_group_tables.py` kiểm bốn bộ `official/` đúng runtime chốt của từng thành viên (`config/m1_final_runtimes.json`), cùng hợp đồng, cùng schema, đúng checksum và không chồng ID trước khi tách dữ liệu lên Hugging Face.

## 5. Mã nguồn và tệp `.bbl`

Corpus giữ các tệp `.tex` và `.bib` gốc. Chỉ giữ `.bbl` trong corpus nếu cùng lần nộp không có `.bib`, không có lệnh `bibitem` đang hoạt động trong `.tex` và bộ chuyển đổi cục bộ không khôi phục được BibTeX an toàn.

Nếu cùng lần nộp có `.bib` hoặc lệnh `bibitem`, loại `.bbl` khỏi corpus và giữ bằng chứng bên ngoài corpus. Nếu thiếu cả `.bib` lẫn `bibitem`, thử chuyển đổi cục bộ. Khi chuyển đổi thành công, lưu `.bib` dẫn xuất và `.bbl` gốc ngoài corpus; khi thất bại, giữ nguyên `.bbl` trong corpus và ghi lý do.

Thao tác chuyển đổi không sửa manifest hay checksum nguồn. Pipeline ghi riêng quyết định chính sách vào manifest; checksum các tệp nguồn gốc được giữ nguyên. Chỉ mục ngoài corpus lưu đường dẫn tương đối và checksum để M2 có thể truy xuất artifact.

## 6. Bản chụp Kaggle bắt buộc trong M1 và dữ liệu lịch sử

Quy trình M1 cần Colab Secret `KAGGLE_API_TOKEN`. Pipeline tải hoặc tái sử dụng bản chụp Kaggle, xác minh SHA-256 và dựng chỉ mục theo danh sách ID được chọn. Bản chụp và chỉ mục có xuất xứ riêng; chúng hỗ trợ đối chiếu danh sách ID và lịch sử lần nộp. Atom xác nhận ID và mã nguồn của mỗi lần nộp được tải riêng. Việc tái sử dụng cache không miễn yêu cầu cấu hình khóa.

Khi Kaggle không sẵn có hoặc index không hợp lệ, pha M1 dừng trước khi gọi Atom discovery và giữ nguyên checkpoint đã có. Kiểm toán chỉ chấp nhận source checkpoint có trạng thái Kaggle `ready`, SHA snapshot/index hợp lệ và bằng chứng index khớp checksum. Nếu điểm khôi phục thiếu bằng chứng xuất xứ Kaggle, cần chạy lại pha arXiv để ghi đủ bằng chứng. Dữ liệu đã lưu được giữ để kiểm tra.
