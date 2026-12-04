# Khả năng chịu lỗi và tính kiên cố lưu trữ

## 1. Phân loại lỗi trong quá trình thu thập

Để xử lý từng tình huống lỗi khi thu thập hàng chục nghìn phiên bản và trích dẫn, hệ thống phân tách rõ các mã trạng thái thay vì gộp chung thành một trạng thái thất bại:

| **Nhóm lỗi / trạng thái** | **Phạm vi áp dụng** | **Ý nghĩa và cách xử lý** |
| :--- | :--- | :--- |
| `not_found` | arXiv discovery, S2 | arXiv trả Atom XML HTTP 200 rỗng `<entry>`, hoặc S2 trả `null`/404. Là trạng thái kết thúc hợp lệ, không phải lỗi mạng. |
| `rate_limited` | arXiv, S2 | Máy chủ trả HTTP 429; kích hoạt backoff, tôn trọng `Retry-After`, hết lượt thử thì dừng theo chính sách `http_policy`. |
| `server_error` | arXiv, S2 | Lỗi máy chủ HTTP 5xx (500–599); thuộc diện thử lại hữu hạn. |
| `http_error` / `http_error_404_unverified` | arXiv, S2 | HTTP 4xx khác (403 dừng khẩn cấp không retry; 404 ở `/src/` đi qua `verify_withdrawal`, nếu không xác minh được rút bài thì giữ `http_error_404_unverified`). |
| `timeout`, `dns_error`, `tls_error`, `connection_error` | arXiv, S2 | Lỗi hạ tầng mạng; tất cả trừ `tls_error` được phép thử lại hữu hạn. |
| `invalid_response` | arXiv, S2, Source | Content-Type không phải Atom/XML, HTML/XML không nén ở `/src/`, JSON sai cấu trúc, vượt giới hạn kích thước phản hồi hoặc chứa secret. |
| `arxiv_identity_mismatch` / `identity_conflict` | S2 | Phản hồi S2 không có hoặc sai lệch `externalIds.ArXiv`; tách lô cô lập ID hoặc phân loại `s2_foreign_arxiv_record_v1` / `s2_other_arxiv_record_v1`. |
| `archive_error`, `unsafe_archive`, `size_limit`, `unsupported_source` | Source extraction | Lỗi định dạng nén, vi phạm an toàn đường dẫn/link, vượt 100 MiB tải / 1 GiB giải nén / 10.000 tệp, hoặc định dạng không nhận diện được. |
| `storage_error` / `validation_failed` | Lưu trữ & kiểm định | Lỗi I/O đĩa hoặc sai lệch SHA-256 khi kiểm tra tính toàn vẹn. |

## 2. Kiểm soát tốc độ, thuật toán thử lại, backoff và cooldown

### Bộ điều tiết tốc độ đơn điệu và chặn redirect

Quy định sử dụng tài nguyên của arXiv [@arxiv-api-tou] yêu cầu duy trì khoảng nghỉ tối thiểu 3,0 giây giữa hai yêu cầu liên tiếp và chỉ thiết lập một kết nối tại một thời điểm. Toàn bộ client arXiv (`src.m1.arxiv.client`) và Semantic Scholar (`src.m1.s2.client`) dùng chung kiến trúc an toàn:
- **Đồng hồ đơn điệu (`time.monotonic()`):** Đo khoảng cách thời gian độc lập với thay đổi đồng hồ hệ thống (NTP).
- **Khóa đồng bộ (`threading.Lock()`):** Mọi yêu cầu đi qua vùng khóa tuần tự; mốc `_next_request_at` cập nhật sau khi nhận xong phản hồi.
- **Chặn chuyển hướng tự động (`_NoRedirect`):** Vô hiệu hóa tự động theo HTTP 301/302 để không phát yêu cầu vượt tốc độ quy định và không làm rò rỉ `x-api-key` sang miền khác.

### Chính sách thử lại và backoff ở từng pha

1. **Pha arXiv (`src.m1.arxiv.client` + `FastProductionRunner`):**
   - Giãn cách nền `MIN_INTERVAL = 3,0` giây, thời gian chờ mỗi request `timeout = 30,0` giây.
   - Khi chạy qua `FastProductionRunner` (được `run_m1_arxiv_member()` gọi), hệ thống bật `golden_ratio_backoff_policy(base_seconds=8.0, cap_seconds=60.0, wait_budget_seconds=300.0)` với tối đa `max_attempts = 6` lần thử:
     $$\text{delay}_k = \max\left(\min\left(8{,}0 \times \varphi^{k-1},\; 60{,}0\right) + U(0,\, 1),\; \text{Retry-After},\; 3{,}0\right)$$
     trong đó $\varphi = \frac{1 + \sqrt{5}}{2}$ là tỷ lệ vàng và $U(0, 1)$ là jitter đều tránh xung đột đồng thời. (Ở lớp client nền khi không kích hoạt policy tỷ lệ vàng, công thức mặc định là $\min(3{,}0 \times 2^{\min(k-1,\, 5)}, 60{,}0) + U(0, 1)$).
   - Nếu `Retry-After` (hỗ trợ cả số giây nguyên và HTTP-date RFC 2822) hoặc tổng thời gian chờ vượt quá ngân sách `wait_budget_seconds = 300,0` giây, vòng thử lại dừng ngay và trả về trạng thái lỗi để bảo vệ phiên.

2. **Pha Semantic Scholar (`src.m1.phases.s2` + `RateLimiter`):**
   - Khi chạy có `SEMANTIC_SCHOLAR_API_KEY`, một `RateLimiter` dùng chung cho suốt phiên với `min_interval = 1,0` giây (không giới hạn cửa sổ ẩn danh 100 req/300 s, vẫn giữ cơ chế cooldown từ `Retry-After`).
   - Cấu hình mặc định của pha (`S2_DEFAULTS`): `timeout = 30,0` giây, `max_attempts = 8`, `backoff_base = 3,0` giây, `backoff_cap = 60,0` giây, ngân sách chờ thử lại `max_retry_wait = 600,0` giây:
     $$\text{delay}_k = \max\left(\min\left(3{,}0 \times 2^{k-1} + U(0,\, 1),\; 60{,}0\right),\; \text{Retry-After}\right)$$
   - Nếu vẫn gặp HTTP 429 hoặc 403 sau lần thử cuối, các phần tử chưa gửi trong lô được đánh dấu `not_attempted_after_http_policy` / `not_attempted_after_rate_limit` và pha dừng có kiểm soát.

### Tự tiếp tục có giới hạn sau HTTP 429 (`auto_resume_429`)

Trong cả `run_m1_arxiv_member()` (cho nhánh `discovery`) và `run_m1_s2_member()` (cho `s2_metadata` và `s2_references`), sổ tay Colab kích hoạt `auto_resume_429 = True` với giới hạn chặt chẽ:
- Tối đa **1 lần tự tiếp tục mỗi lô** (`max_per_cohort = 1`) và **2 lần mỗi phiên** (`max_per_session = 2`).
- Thời gian nghỉ cooldown ngẫu nhiên từ **300 đến 600 giây** (5–10 phút), tự động kéo dài nếu máy chủ yêu cầu `Retry-After` lớn hơn, và chỉ thực thi khi ngân sách phiên còn đủ (gồm cooldown + ngân sách thử lại + biên an toàn 30 giây).
- Chỉ được phép tự tiếp tục sau khi đã xác minh checkpoint bền vững trên đĩa; toàn bộ thời gian chờ được ghi vào quan sát `arxiv_retry_wait` / `s2_retry_wait` và **tính đầy đủ vào thời gian chạy**.
- **Tuyệt đối không tự tiếp tục** khi gặp HTTP 403, lỗi xác thực Kaggle, lỗi hỏng checkpoint hay lỗi kiểm định toàn vẹn.

## 3. Thu thập nhiều lượt qua nhiều phiên và ghi tệp an toàn

Hệ thống chạy thu thập qua nhiều phiên Colab nối tiếp (giới hạn 12 giờ/phiên) và giữ nguyên dữ liệu đã ghi:
- **Ghi tệp an toàn chống sự cố:** Mọi tệp JSON (`manifest.json`, `metadata.json`, `references.json`, các tệp checkpoint và báo cáo) đều được ghi qua `_atomic_json()`: ghi vào tệp `.tmp` cùng thư mục, gọi `flush()` và `os.fsync()`, sau đó đổi tên nguyên tử qua `os.replace()`.
- **Khóa ghi theo thành viên (`_member_writer_lock`):** Pha arXiv, S2 và kiểm định tạo khóa `<MSSV>/.locks/phase_writer_<mssv>.lock` bằng `O_CREAT | O_EXCL`, ghi PID, MSSV, fingerprint phạm vi và thời điểm bắt đầu. Khóa bao phủ cả phạm vi đầy đủ lẫn tập con của cùng thành viên, nên hai phiên Colab mở cùng lúc không thể ghi chồng lên một thư mục Drive. Khóa còn sót sau khi kernel bị ngắt không bị xóa tự động; người vận hành phải xác minh writer cũ đã dừng rồi mới gỡ.
- **Mỗi phiên một thư mục bằng chứng:** Mỗi lần chạy một pha tạo thư mục `03_sessions/<YYYYMMDD-HHMMSS>_<pha>_<8 ký tự cuối session_id>/` gồm `session.json` (trạng thái, thời lượng, cấu hình) và `stages/` (đo từng stage). Từ runtime `6773ad6` trở đi, `session.json` và mọi tệp đo stage ghi `commit` runtime, cờ `runtime_dirty` và môi trường lấy từ biến `COLAB_*` của chính Colab (`provider`, `is_colab`, `accelerator`, phiên bản Python, số CPU, RAM tổng). Môi trường không suy từ đường dẫn `/content/drive/...`; máy local không được ghi nhận là Colab.
- **Chạy nhiều phiên Colab nối tiếp:** Bộ dữ liệu cuối được thu thập qua nhiều phiên Colab nối tiếp nhau, mỗi phiên trên một máy ảo mới. Máy ảo mới không có corpus cục bộ: pha kiểm định và (từ `f08804f`) pha S2 khôi phục archive của lô từ `01_archives/` trên Drive vào ổ cục bộ bằng `restore_cohort()`, kiểm SHA-256 với `.sha256`/`.manifest.json` trước khi đọc, và rollback nếu bị ngắt giữa chừng. Số phiên pipeline không chứng minh số máy ảo vật lý; benchmark cộng thời gian của từng phiên và tách riêng khoảng nghỉ giữa các phiên.

## 4. Điểm phục hồi đa tầng, xác minh SHA-256 và chính sách mở lại

### Cơ chế phục hồi và kiểm tra mã băm (Resume + Checksum)

Hệ thống duy trì trạng thái phục hồi ở ba cấp độ gắn với `selection_fingerprint` (SHA-256 của danh sách ID được giao):

1. **Cấp pha và lô (`05_checkpoints/c<lô đầu>-<lô cuối>_<12 ký tự fingerprint>/`):**
   - `selection.json`, `starting_state.json`, `session_index.json` ghi nhận phạm vi ID, trạng thái rỗng/có dữ liệu lúc bắt đầu phiên (để phân biệt `cold` với `resume`) và lịch sử các phiên.
   - `arxiv/cohort_NNNN.json` lưu vết chuẩn bị Kaggle (`kaggle_snapshot_sha256`, `kaggle_index_sha256`, `kaggle_session_id`), số bài hoàn tất và `archive_sha256` của gói `cohort_NNNN_corpus.tar.gz` (kèm tệp `.sha256` và `.manifest.json`).
   - `s2/cohort_NNNN/checkpoint.json` và `papers/<folder_key>/{metadata,references,quality}.json` lưu tiến độ và mã băm đối chiếu S2.
2. **Cấp bài báo (`manifest.json`):** Lưu trạng thái tổng thể và trạng thái từng thành phần (`discovery_status`, `version_status`, `metadata_status`, `references_status`).
3. **Cấp phiên bản và tệp nguồn (`file_checksums`):** Lưu mã băm SHA-256 của từng tệp `.tex`, `.bib` (và `.bbl` giữ lại nếu có) cùng checksum của artifact BBL ngoài corpus.

Khi chạy lại với `resume=True`, `CorpusStorage.resume()` và `restore_cohort()` kiểm tra đồng thời danh tính bài báo, trạng thái kết thúc, sự tồn tại tệp trên đĩa và mã băm SHA-256 trước khi cho phép `skip`. Các tệp không khớp checksum sẽ bị đánh dấu `validation_failed` để kiểm tra, **không tự động xóa hoặc ghi đè**.

### Không mở lại bản ghi theo chính sách cũ

Ở runtime `54e13ad` trở về trước, `CorpusStorage.resume()` mở lại một lần các phiên bản bị chặn dưới chính sách cũ, và pha S2 đối soát lại các bản ghi `arxiv_identity_mismatch` cũ. Đợt tổ chức lại mã ngày 03/12/2026 đã bỏ cơ chế này. Bộ dữ liệu cuối được chạy lại từ đầu vào thư mục Drive mới, nên mọi chính sách áp dụng ngay từ lần xử lý đầu tiên. Batch, log và corpus của bố cục cũ bị từ chối thay vì chuyển đổi. Hai đoạn dưới đây chỉ mô tả cơ chế lịch sử:
- **Ở pha trích xuất nguồn arXiv (`CorpusStorage.resume()`):** Các phiên bản trước đây bị chặn tại `unsupported_source`, `size_limit`, `unsafe_archive` (trước `source-extract-v2`), `invalid_response` do HTML (trước `html-submission-v1`), hoặc `archive_error` *"File is not a zip file"* (trước `zip-signature-v1`) — với điều kiện chưa có thư mục `vN/` và chưa có danh sách `files` — được chuyển về `pending` một lần duy nhất để tải/trích xuất lại theo chính sách mới; toàn bộ lỗi cũ được bảo lưu trong mảng `policy_reopen_history`.
- **Ở pha Semantic Scholar (`s2_phase`):** Các bản ghi từng dừng ở `arxiv_identity_mismatch` được đối soát lại tự động dưới ba quy tắc danh tính mới (`s2_merged_arxiv_record_v1`, `s2_foreign_arxiv_record_v1`, `s2_other_arxiv_record_v1`) và lưu vết lịch sử cũ trong `history`.
