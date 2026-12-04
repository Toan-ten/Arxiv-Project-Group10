# Điều phối lô trong thư viện

`src.m1.runtime.batch` là API thư viện xử lý tuần tự danh sách ID và lưu nhật ký bền vững. Quy trình M1 của thành viên dùng notebook để gọi `run_m1_arxiv_member()`, `run_m1_s2_member()`, `run_m1_validation_member()` và `run_m1_normalization_member()`. `run_m1_member()` lần lượt gọi các pha trên cùng phạm vi và dùng `batch_m1` cho S2. Các tham số của API thư viện dưới đây không tạo thêm chế độ vận hành M1.

## Giao diện gọi và dữ liệu đầu vào

```python
run_batch(
    pairs, corpus_root, *,
    batch_id, max_ids, log_root, resume=False,
    versions=None, timeout=30.0, max_attempts=1,
    user_agent=arxiv_client.USER_AGENT, revision_history=None,
)
```

`pairs` là list/tuple các cặp `(MSSV, base_arxiv_id)`. Toàn bộ danh sách,
kể cả phần vượt giới hạn, được kiểm tra ownership, định dạng và trùng ID trước
HTTP hoặc ghi output. Chỉ N ID đầu được chọn khi `max_ids=N`; không bổ sung ID
thay thế cho not_found. Giới hạn này là số ID, không phải request budget tổng quát.

`versions`, timeout và attempts được chuyển vào Pipeline. Bộ giới hạn tốc độ
dùng chung, số lượt thử hữu hạn, lựa chọn lần nộp và chính sách 403/429 được áp dụng.
Batch Runner dùng mặc định `max_attempts=1`; lời gọi Pipeline trực tiếp có cấu hình riêng.

Batch chỉ chạy pha arXiv; Semantic Scholar chạy ở pha S2 độc lập. Khi đổi cấu hình
cần tạo `batch_id` riêng. Định nghĩa cũ có khóa `s2`/`s2_config` không được tiếp tục.
Xem [hướng dẫn S2](s2_integration.md).

## Nhật ký bền vững

`log_root` và `corpus_root` phải là hai thư mục tách biệt, không lồng nhau.
Batch ID chỉ chứa chữ/số, gạch nối hoặc gạch dưới; không được dùng tên thiết bị
Windows. Ví dụ cấu trúc, không phải kết quả crawl:

```text
logs/batches/<batch_id>/
  batch.json
  attempts/
    <attempt_id>.json
data/<corpus>/
  <paper-folder>/
    metadata.json
    references.json
    manifest.json
    v1/...
```

`batch.json` giữ cố định toàn bộ input, selection theo thứ tự, corpus root đã
chuẩn hóa, max_ids, lựa chọn lần nộp, timeout, attempts và User-Agent.

Mỗi invocation có UUID attempt riêng, số thứ tự và run ID riêng. JSON attempt gồm:

- Batch ID, attempt ID, run ID, thời điểm bắt đầu/kết thúc và wall_seconds.
- status: running, finished, stopped, interrupted hoặc failed.
- Danh sách papers theo đúng selection; mỗi paper có state, thời điểm, wall_seconds
  và result nguyên cấu trúc summary của Pipeline.
- Result giữ rõ queried/cached, downloaded/skipped/failed/blocked, not_found,
  trạng thái source thực tế, các lần nộp đang chờ, references và errors.
- stopped, stop_reason và HTTP status khi Pipeline dừng theo chính sách.
- previous_incomplete_attempts: những attempt cũ còn running, có thể đã bị ngắt.
  Không sửa lại lịch sử cũ hoặc gọi chúng là finished.
- Stats đếm số paper đã đi qua Pipeline, thao tác discovery/source và các trạng
  thái quan sát được. Không coi source action downloaded là publication complete;
  trạng thái no_tex_source vẫn được giữ riêng trong result.

Log intent được ghi trước HTTP. Callback `on_progress(event, summary_copy)`
của Pipeline ghi snapshot trước/sau mỗi paper, trước khi paper tiếp theo bắt đầu.
Trong một paper, Storage tiếp tục checkpoint từng lần nộp theo contract v2.

JSON dùng writer atomic hiện có của Storage: file tạm cùng thư mục, flush/fsync,
rồi replace. Không ghi logs vào source. Lỗi ghi bắt buộc phát sinh
`BatchLogError` và dừng ngay; không retry crawler hoặc âm thầm bỏ log.
Exception tổng quát chỉ lưu loại lỗi ở cấp attempt, không lưu traceback/credentials.

## Tiếp tục sau gián đoạn

Chạy lại cùng batch cần `resume=True`, cùng input, thứ tự, giới hạn, cấu hình
và corpus root. Thay đổi các giá trị này bị từ chối trước HTTP và ghi log;
hãy tạo batch ID mới cho một phép chạy khác.

Mỗi attempt vẫn chuyển toàn bộ selection tới Pipeline. Pipeline/Storage kiểm tra
checkpoint và checksum, dùng discovery cache hợp lệ, bỏ qua source tốt, tiếp tục
phần pending và chặn dữ liệu hỏng/orphan. Không dùng log success để bỏ qua kiểm tra.
Lịch sử attempt cũ giữ nguyên bytes khi resume.

KeyboardInterrupt/SystemExit được ghi interrupted rồi truyền lại; lỗi nghiêm trọng
được ghi failed và truyền lại. Nếu process bị kill trước khi ghi trạng thái cuối,
snapshot còn running; lần resume ghi nhận nó trong previous_incomplete_attempts.
Không có kết luận rằng thao tác chưa được checkpoint đã thành công.

403/429 trả về từ Pipeline được ghi stopped, giữ nguyên stop_reason, không chuyển
bài hoặc lần nộp kế tiếp và không tự gọi lại. Chỉ lượt gọi với `resume=True`
thể hiện quyết định chạy lại của người vận hành. Với max_attempts > 1, 429 trung gian
có thể bị Client retry rồi thành công; Pipeline không quan sát được attempt đó.

**Chỉ một process/writer tại một thời điểm**, kể cả giữa các batch dùng chung
corpus. Trước resume phải bảo đảm process cũ đã dừng. V1 chưa có khóa liên process.

## Số liệu và giới hạn

wall_seconds đo bằng perf_counter thực tế: attempt tính từ khởi tạo attempt đến
trước lần ghi snapshot gần nhất; paper tính giữa hai callback. Chưa bao gồm toàn bộ
setup/ghi snapshot cuối, nên không thay thế benchmark M1 end-to-end.

HTTP requests và HTTP errors có giá trị null với http_metrics_status=not_collected.
Không cộng attempts của cache hoặc source skipped thành requests mới. Chưa thu
RAM/disk peak, số bytes/files hoặc toàn bộ metrics M1 trong module này.
Các lần thử giả lập trong tests không phải benchmark crawler thật.

finished chỉ nghĩa Pipeline đã xử lý hết danh sách, có thể gồm failed/blocked
hoặc not_found. Không đồng nghĩa corpus/publication complete; khi S2 tắt,
references mới vẫn not_attempted. Benchmark foundation được adapter dùng lại; xem
[Benchmark Adapter v1](../operations/benchmark_runner.md) để phân biệt execution, batch và độ phủ dữ liệu.

## Kiểm thử ngoại tuyến trên PowerShell

```powershell
.\venv\Scripts\python.exe -B -m unittest discover -s tests -p test_batch.py -v
.\venv\Scripts\python.exe -B -m unittest discover -s tests -p test_pipeline.py -v
.\venv\Scripts\python.exe -B -m unittest discover -s tests -v
```

Tests chạy parser, extraction, Storage và atomic writer thật trên fixtures TEMP,
fake HTTP/clock; mô phỏng exception, interruption và lỗi replace. Trạng thái còn
running sau kill được mô phỏng bằng fixture; chưa kiểm chứng mất điện hoặc mọi
filesystem, không tự chạy integration có mạng.

## Số liệu HTTP và cấu hình thử lại S2

Mỗi run_batch() tạo một HttpMetrics collector riêng cho attempt mới. Client ghi
số lần thực sự gọi HTTP opener, không suy từ source_downloaded/cached/skipped.
Các request arXiv và S2 được ghi riêng, không đổi pacing/retry arXiv.

Attempt JSON thêm trường tùy chọn http_metrics (schema_version=1):

- providers.arxiv và providers.semantic_scholar: attempts, completed_attempts,
  retry_attempts, http_errors, without_http_response, status_counts, wait_seconds.
- total: tổng hai providers.
- status: collected khi attempt đã kết thúc và mọi transport call đã đóng;
  partial khi running hoặc bị ngắt trong transport.

http_errors đếm response >=400; timeout/network không có HTTP status được tách
vào without_http_response. HTTP 200 với JSON lỗi không phải HTTP error.
Đếm transport attempts không chứng minh server đã nhận request.
wait_seconds là sleep thực đo bằng monotonic; phần pacing/backoff chồng nhau chỉ
đếm một lần. Không gồm thời gian I/O, lock contention, khoảng nghỉ giữa sessions.
Không ghi URL/body/headers/key hoặc exception text.

Metrics được flush cùng các log progress/final hiện có; không thêm stage event
vào on_progress. Hard kill có thể làm mất phần chưa flush, vì vậy log running
không được coi là metrics đầy đủ. Không khôi phục số request từ checkpoint.

Các khóa chính sách `max_retry_wait`, `backoff_base` và `backoff_cap` chỉ được
thêm vào dấu vân tay khi bên gọi chỉ định. Tiếp tục một lô đòi hỏi đúng cấu hình
đã lưu; số liệu HTTP chỉ ghi cho lượt thực thi đã được quan sát.

Khi đổi `max_attempts` của API thư viện, không sửa `batch.json` hoặc bỏ qua dấu
vân tay: dùng `batch_id` riêng với cùng `corpus_root`, danh sách ID và `log_root`.
Đặt `resume=False` cho lần đầu, sau đó dùng `resume=True` với cấu hình đã lưu.
Các source/metadata/references hợp lệ được đọc lại và skip qua Storage; không copy,
xóa hoặc tải đè source. Manifest run_id có thể cập nhật theo lần chạy mới.

Chỉ một process/writer được dùng corpus. Kiểm tra process cũ đã dừng và review
cooldown trước khi tiếp tục sau 403/429. Batch API không tự lặp lại attempt.


## Lịch sử lần nộp và tiếp tục lô

`revision_history=None` bật truy vấn lịch sử khi tạo lô. Khi tiếp tục, `None` kế thừa
cấu hình đã lưu; định nghĩa thiếu trường này được hiểu là tắt truy vấn lịch sử.
`False` không ghi trường, `True` lưu `definition.revision_history=true`.
Đổi chế độ trên cùng batch ID bị từ chối trước HTTP/ghi log. Muốn bổ sung history
cho corpus đã có, dùng batch ID riêng trên cùng corpus với `revision_history=True`;
source/discovery hợp lệ được bỏ qua và nhật ký đã lưu được giữ nguyên.

Bước history nằm trong hai callback paper hiện có nên attempt wall time,
paper wall time và bộ đếm HTTP chung bao gồm cả request/pacing/retry history.
Không có hệ thống logging mới. Lỗi 403/429 tại history ghi stopped; lỗi timeout
thông thường giữ partial, cho phép resume sau khi được duyệt. Đừng tự lặp batch
sau policy stop. Xem [Pipeline](pipeline.md) về số request và cache.

## Đường gọi production và API thư viện

`FastProductionRunner.run_cohort` gọi `measured_run.run_benchmark`; hàm này
chuẩn bị intent, đo tài nguyên quanh `open_attempt` và `run_selected`, rồi chốt
báo cáo. Context manager `batch.open_attempt` ghi intent attempt trước HTTP,
cập nhật sau mỗi ranh giới bài và chốt trạng thái khi thoát. `run_batch` chỉ
ghép cùng context manager với `run_selected` cho lượt chạy không đo và trả bản
ghi attempt. Production không gọi lồng `run_benchmark` rồi `run_batch`.

Định nghĩa batch, thứ tự ghi, lịch sử attempt bất biến, kiểm cooldown và quy tắc
resume giữ nguyên. Lock writer của pha thành viên nằm ở `run_m1_arxiv_member`;
API batch riêng vẫn yêu cầu một writer như mô tả ở trên.
