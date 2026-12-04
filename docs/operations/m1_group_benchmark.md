# Tổng hợp bằng chứng benchmark M1 đã tải về

`scripts/m1_group_benchmark.py` đọc dữ liệu ngoại tuyến theo cấu trúc
`<base>/<MSSV>/evidence/<MSSV>/{reports,logs}`. Danh sách thành viên và ID lấy
từ `config/group10_id_ranges.json`. Công cụ không gọi mạng hoặc chạy lại crawler.

```bash
.venv/bin/python scripts/m1_group_benchmark.py \
  --base-dir /duong/dan/local_validations/m1_group_final_2026-12 \
  --output-dir /duong/dan/local_runs/m1_final_2026-12-02/benchmark \
  --archive-listing-dir /duong/dan/archive_sizes
```

`--archive-listing-dir` chứa `<MSSV>.json` là kết quả `rclone lsjson` (chỉ đọc)
của thư mục `01_archives` từng thành viên; dùng khi manifest official chưa ghi
`source_archives`.

## Phạm vi benchmark

Đề đo hiệu năng **bộ thu thập** (scraper). Schema `m1-group-benchmark-v2` vì vậy
chỉ cộng hai pha thu thập vào tổng và trạng thái: `arxiv` (Kaggle, discovery,
lịch sử phiên bản, tải source) và `s2`. Ba pha sau thu thập nằm ngoài phạm vi
(`out_of_scope_phases`), không cộng vào tổng, không làm benchmark thiếu:

- `validation`: kiểm định ngoại tuyến bằng chứng đã có, không gọi arXiv/S2. Có
  phép đo, báo riêng trong `out_of_scope` của từng thành viên và nhóm.
- `normalization`, `export`: chiếu và xuất bảng từ corpus. Runtime không ghi
  envelope/observation cho hai pha này, nên trạng thái pha là `NOT_MEASURED`.

Thư mục kết quả phải nằm ngoài dữ liệu đầu vào. CLI chỉ chạy khi
`<base>/evidence_copy.log` có dòng `24120260 done` hoặc
`24120260 done <số-tệp> files` (định dạng log copy thật). Hai tệp đầu ra là
`m1_benchmark_sessions.csv` (mỗi MSSV/session ID một dòng) và
`m1_benchmark.json` (từng phiên, từng pha, từng thành viên và nhóm).
Mã thoát `2` báo `INCOMPLETE`, kể cả khi công cụ đã xuất được tổng phụ;
mã thoát `0` yêu cầu đầy đủ bằng chứng. JSON ghi đường dẫn, kích thước và
SHA-256 các JSON đầu vào đã đọc để truy nguyên kết quả.

## Thời gian và tập ID

- `wall_seconds` cộng session envelope đã chốt. Observation nằm trong envelope
  không được cộng thêm. Retry, delay, cooldown và cleanup trong phiên vẫn thuộc wall.
- Bản sao cùng observation ID được bỏ qua; nội dung khác nhau bị gắn cờ.
  Các khoảng envelope chồng nhau của cùng session ID chỉ được tính một lần;
  công cụ giữ wall monotonic và phân bổ phần chồng theo khoảng UTC, đồng thời
  gắn cờ khi có nhiều khoảng envelope hoặc lệch đồng hồ quá hai giây.
- Phiên bị dừng trước khi đóng envelope (VM Colab ngắt) được dựng lại:
  `wall_seconds` = sự kiện bền vững cuối − `started_at`, `wall_source =
  recovered_last_durable_event`, cờ ghi chú `recovered_from_logs`. Sự kiện bền
  vững gồm `started_at`/`finished_at` của observation, attempt log của batch
  (ghép theo batch, hoặc theo cohort khi observation source còn `running`;
  `ended_at`, hoặc `started_at + wall_seconds` đã checkpoint khi attempt còn
  chạy), `ended_at` từng bài và mốc HTTP request. Đuôi phiên sau mốc này không
  có bằng chứng; phần việc dở được làm lại và đo ở phiên kế tiếp. Không có mốc
  nào thì `wall_seconds=null` với cờ chặn `unrecoverable_envelope`. Khoảng nghỉ theo thành viên nằm riêng trong
  `session_gaps_seconds`. Không cộng khoảng nghỉ của nhiều thành viên thành
  thời gian lịch của nhóm.
- `processed_papers` đếm ID duy nhất có bằng chứng từng bài. Source lưu lịch sử
  lũy kế nên số theo phiên chỉ có khi ghép được attempt log cho mọi source batch
  của phiên. Thiếu log thì để `null`; `observed_history_unique_papers` ghi riêng
  số ID trong các attempt xuất hiện lần đầu trong bằng chứng đã tải, có thể
  chứa công việc trước phiên. `paper_count_scope` ghi cách đếm. Pha không có
  kết quả từng bài để `null`, không lấy số ID mục tiêu trong cấu hình thay cho
  số bài đã xử lý.
- `paper_timings.papers` giữ thời gian từng ID, khử attempt source lặp giữa
  observation/phiên; cộng S2 và phân bổ cooldown theo helper của runtime.
  `observed_average` có tử số, mẫu số và đơn vị, chỉ là trung bình trên tập đã
  có cả source và S2. Trung bình đầu-cuối trên toàn bộ ID được giao chỉ có giá
  trị khi benchmark đầy đủ. Mẫu số 0 luôn cho `null`.
- `discovery_timings.components` tách arXiv/lịch sử version, chuẩn bị Kaggle
  và tổng hai phần. Các trường `known_*` là tổng phụ; không nhận là tổng nhóm
  đầy đủ khi còn ID hoặc thành viên thiếu bằng chứng.

## RAM, disk và kích thước cuối

RSS cây tiến trình và RAM `used` toàn host được ghi riêng. Theo phiên,
`sample_average_*` bằng tổng byte mẫu chia số mẫu. Theo nhóm/pha/thành viên,
`time_weighted_average_*` dùng trung bình mẫu của mỗi observation nhân khoảng
từ mẫu đầu tới mẫu cuối rồi chia tổng khoảng đã đo. Đây là phép gộp có trọng số
thời gian giữa các observation; dữ liệu không có chuỗi mẫu thô để tính tích
phân chính xác. Công cụ không nội suy RAM vào setup, cleanup hoặc khoảng nghỉ.
Nếu observation chồng thời gian, trung bình của phiên để `null` vì không thể
khử mẫu trùng. JSON giữ tử số byte-giây, mẫu số giây, số phiên có phép đo và
phạm vi tài nguyên. Peak RAM/disk luôn là **max mẫu**, không cộng qua phiên;
peak lấy mẫu có thể bỏ sót biến động ngắn.

`official_export_bytes` đo byte logic trong thư mục official, gồm cả shard
và bản Parquet tương thích thực sự được lưu. `manifest_shard_bytes` ghi riêng
tổng byte shard khai báo trong manifest. `source_archives_bytes` chỉ có khi
manifest ghi danh sách archive cohort cuối (`source_archives`, mỗi mục có
`path` duy nhất và `bytes`) hoặc khi danh sách tệp Drive có đủ bộ ba corpus
của mọi cohort trong `selection.json` (cộng cả bộ ba BBL artifact, bỏ
`*.bak_*`). Thiếu cả hai thì tổng archive và `final_output_storage_bytes` để
`null`. Không lấy
`archive_bytes` của từng version trong validation làm kích thước archive cohort.
Nhóm chỉ có tổng chính thức khi đủ cả bốn thành viên; `known_*` giữ tổng phụ.

## Cờ và giới hạn

`status` của phiên chỉ là `INCOMPLETE` khi có cờ thuộc `blocking_flags`:
pha không xác định, runtime không xác định, testbed không phải Colab CPU,
envelope không dựng lại được, không gán được bài source vào phiên, bản sao mâu
thuẫn, observation thiếu ID, phiên trong index nhưng mất bằng chứng,
observation nằm ngoài envelope, hoặc phiên có làm việc nhưng không có mẫu RAM
nào (`missing_rss_evidence`, `missing_system_ram_evidence`). Các cờ còn lại là
ghi chú và vẫn được liệt kê: mẫu đĩa một phần/thiếu ở observation ngắn, một
observation dở chưa kịp ghi mẫu RAM, chế độ cold/resume chưa xác định,
`runtime_mismatch` cho phiên chạy runtime trước bản chốt (dữ liệu của phiên đó
đã được validation ở runtime chốt kiểm lại), `no_work_session` cho phiên mở rồi
đóng ngay (thời gian có thật, 0 bài).

Thời gian từng ID (`paper_timings`, `discovery_timings`) đọc bản sao observation
đã điều chỉnh, số dòng ghi ở `timing_cleanup`: bỏ observation source `running`
chưa có kết quả, bỏ dòng `in_progress` chưa có `wall_seconds` (bài dở khi VM
dừng, đo lại ở attempt sau), tính 0 giây cho `revision_action = blocked` không
gửi request. Wall của phiên không đổi.

Runtime chốt khai báo ở `config/m1_final_runtimes.json`: bộ official của mỗi
thành viên phải đúng `member_runtimes[MSSV]`, mỗi phiên phải có commit thuộc
`accepted_session_runtimes` (24120035 có phiên ở cả `1fb4f6f` và `f08804f`).
Runtime ngoài tập này hoặc không xác định đều có cờ theo phiên. Bằng chứng
Colab và chế độ CPU phải được ghi tường minh trong `environment`; Linux,
`cpu_count=2` và đường dẫn `/content` chưa chứng minh Colab CPU. Log được ghép
theo session ID hoặc khoảng attempt nằm trọn trong observation của đúng batch;
log không ghép được vẫn được liệt kê, không suy từ mtime. HTTP wait từ log
và retry/cooldown từ observation chỉ là số chẩn đoán đã nằm trong wall,
có thể chồng nhau nên không cộng các trường này vào runtime.

Cold cần starting state rỗng và phiên đầu trong session index; resume cần
`effective_resume` hoặc bằng chứng starting state có dữ liệu. Cờ cấu hình
`resume=True` chỉ bật khả năng tiếp tục, không đủ xác định chế độ thực tế.

Runtime M1 hiện tại chưa ghi envelope/observation cho normalization và export.
Công cụ vẫn tạo mục cho hai pha với trạng thái `NOT_MEASURED`; timestamp
manifest không được biến thành thời gian thực thi. Thành viên chưa có dữ liệu
hoặc official export cũng giữ `INCOMPLETE`.

## Ngày crawl và checkpoint (Q&A câu 23.3)

Sau khi sinh benchmark, chạy trên cùng thư mục bằng chứng:

```bash
.venv/bin/python scripts/m1_crawl_timeline.py \
  --base-dir /duong/dan/local_validations/m1_group_final_2026-12 \
  --benchmark-json /duong/dan/benchmark/m1_benchmark.json \
  --output-dir /duong/dan/benchmark
```

`crawl_timeline.csv` giữ MSSV nội bộ, pha, biên thời gian UTC, số session_id
pipeline và commit runtime đã biết. Khi hiển thị trong Book, đổi MSSV sang tên
thành viên. Biên thời gian lấy từ envelope/observation; phiên chưa đóng chỉ có
biên quan sát, không được xem là đã hoàn tất. Pha thiếu phép đo giữ ngày trống
và số phiên 0, kể cả khi có manifest xuất bảng.

Dòng `discovery` đọc timestamp truy vấn/xác minh lại trong attempt log và
`revision_history.retrieved_at`; cache giữ ngày truy xuất gốc. Đây là khoảng
các mốc đã ghi theo từng ID, không phải một cutoff đồng loạt hoặc chứng nhận
mọi phiên bản hiện tại. Nếu còn attempt chưa ghép được với phiên, số phiên
discovery để trống; danh sách commit chỉ thuộc các phiên đã ghép.

`crawl_timeline_evidence.json` giữ mốc cuối từng ID, checkpoint arXiv/S2,
`created_at` và commit của manifest official, cùng đường dẫn/SHA-256 nguồn.
`updated_at` checkpoint và `created_at` official không thay thế ngày discovery
hoặc thời gian thực thi. Số session_id pipeline không chứng minh số kernel
Colab vật lý; thiếu bằng chứng môi trường phải công bố là chưa xác minh.
