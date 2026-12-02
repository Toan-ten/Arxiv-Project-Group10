# Chọn tham số M1 trên Colab CPU

Bộ thí nghiệm phục vụ Task 5b, chỉ giữ **E2 (Semantic Scholar batch)** và
**E4 (phân tích log lịch sử ngoại tuyến)**. Benchmark cuối M1 vẫn phải bao phủ
toàn bộ phạm vi nhóm. Script không đổi `src/`, default hoặc pin production;
không dùng kiểm thử local làm kết quả Colab.

## Giao thức E2

Mẫu cố định gồm **200 ID** `2501.02642`–`2501.02841`, thuộc cohort 151–152
của MSSV `24120260`. E2 dùng client thật `fetch_metadata()` và
`fetch_enrichment()` với cỡ lô **20, 50, 100, 250, 500**, chạy tăng dần rồi giảm
dần: hai lượt/cỡ, 72 request chính trước split/fallback. Mỗi lượt dùng thư mục
mới, không dùng cache/checkpoint của lượt trước. Cache provider vẫn có thể ảnh
hưởng. Cỡ 250/500 đều chỉ gửi 200 ID, không chứng minh hiệu quả lô đầy 250/500.

Quy tắc đăng ký trước: chọn trung vị wall time nhỏ nhất, ít nhất hai lượt
confirmation đủ dữ liệu, checksum và đa tập nội dung khớp mọi lượt baseline,
không tăng trung bình hoặc cực đại số 429/lỗi HTTP/lỗi dữ liệu trên mỗi lượt.
Cải thiện dưới 5% giữ giá trị hiện tại; đúng 5% được xét đổi. Baseline thiếu
hoặc lệch nội dung trả `INCOMPLETE`; không loại riêng lượt lỗi để chọn.
Chọn toàn lượt với baseline 100; `e2_metadata` có baseline 50 và
`e2_enrichment` có baseline 100. Split/fallback tính vào enrichment và toàn lượt.
Wall time gồm chờ, HTTP, parse, ghi bằng chứng và checksum; việc ghi
`result.json`/tổng hợp sau lượt nằm ngoài phép đo.

## Retry, cooldown và budget

S2 bắt buộc có `SEMANTIC_SCHOLAR_API_KEY`, tối thiểu 1 giây sau khi đóng
response. Dùng chung một `RateLimiter` xuyên metadata, enrichment, fallback và
mọi lượt; không dùng cửa sổ request ẩn danh. Gate ngoài đo đến hết body.

Script lấy mặc định production từ `M1Config().s2.client_defaults()`: 8 attempts, backoff base 3 giây, cap
60 giây, `max_retry_wait=600` giây. Budget chờ là **cho từng request** do
`semantic_scholar._request_json()` quản lý; tổng chờ trial có thể vượt 600 giây.
HTTP 429 được ghi rồi chuyển cho client retry; phục hồi đủ dữ liệu vẫn có thể
`COMPLETE`, giữ nguyên quy tắc không tăng 429/lỗi. HTTP 403 dừng ngay.

Khi client trả terminal 429, script chờ rồi gọi lại **đúng URL, method, body
và bộ kiểm dữ liệu** của request đó; không phát lại batch/trang đã thành công.
Lần gọi lại có budget mới theo client. Giới hạn lấy từ default của
`run_m1_s2_member()`: **1 lần/trial**, **2 lần/campaign**; cooldown ngẫu nhiên
đều **[300, 600] giây**, lấy lớn hơn với Retry-After còn lại của limiter.
Limiter và gate được giữ xuyên resume và các trial. Seed dùng RNG riêng,
không thay jitter retry của client. Mọi delay dương đều chuyển tiếp cho clock,
kể cả phần rất nhỏ do sai số số thực, để tránh vòng lặp chờ của JOB O2.

`result.json` giữ `auto_resume_seed`, `auto_resume_policy`, `auto_resume_count`,
`cooldown_seconds`; `campaign.json` giữ seed, policy và tổng resume.
`retry_wait_seconds` ghi sleep thực khi retry, gồm pacing chồng backoff, không
cộng hai lần. Cooldown tách riêng; cả hai nằm trong wall time theo Q&A 13.
Deadline ngắt cooldown vẫn ghi số giây đã chờ. Hết resume trả
`auto_resume_429_trial_limit` hoặc `auto_resume_429_campaign_limit`; lỗi terminal
khác trả `terminal_request_error`. `--max-seconds` tính cả chờ/parse/ghi và
chặn request mới; request đang bay có timeout 30 giây nên có thể kết thúc muộn.

## Bằng chứng và chỉ số

`requests.jsonl` ghi từng HTTP: service, endpoint không query/header, method,
timestamp UTC/monotonic, status, bytes thực đọc, Retry-After dạng giây, attempt,
số ID thực trong batch và SHA-256 body đã đọc. Không ghi key, header, body lỗi
403/429 hoặc chuỗi exception provider. Bytes lỗi 403/429 bằng 0, không phải
kích thước toàn phản hồi trên đường truyền. Log ghi khi đóng response; cuối
trial cập nhật retry wait. Lỗi ghi bằng chứng dừng gửi request tiếp theo.

`result.json` giữ wall time, thời gian từng pha, requests/429/lỗi/bytes, S2
found/not_found/resolved, references complete/items, fallback/truncated/splits.
Chỉ đếm truncated khi danh sách nested ngắn hơn `referenceCount`; thiếu bằng
chứng vẫn fallback. Fallback chỉ complete khi hết trang **và** số item khớp
count metadata. Giữ dữ liệu thật khi count thiếu/sai, đánh dấu lượt chưa đủ.
`not_found` được đếm riêng, không coi là references complete.

`content.json` giữ metadata S2 đã kiểm identity và references theo **đa tập**
tám trường M1: `arxiv_id`, `title`, `authors`, `submission_date`,
`publication_date`, `year`, `venue`, `s2_paper_id`. Giữ bội số references trùng
và thứ tự tác giả; bỏ thứ tự references. So riêng từng ID, kể cả references
không có arXiv ID hoặc ID kiểu cũ; không so provenance/raw annotations ngoài M1.
Mỗi artifact có SHA-256; `summarize` đọc lại checksum/content trước khi chọn.

Mỗi tỷ lệ có tử số, mẫu số, đơn vị; mẫu số 0 trả null. Không lấy trung bình
phần trăm thay số đếm hoặc cộng RAM peak. `env.json` ghi CPU/core/RAM máy,
Python, commit, dirty flag, hash script/mẫu; RAM máy không phải peak RSS.
`summary.status=COMPLETE` mô tả các lượt đã ghi; vẫn cần kiểm `selections`
để biết đã đủ hai lượt baseline/candidate hay chưa. Bộ này không tự đổi default.

## Chạy trên Colab CPU

1. Mở `notebooks/m1_param_experiments.ipynb`, chọn CPU.
2. Điền `PIN` đầy đủ của commit đã chứa bộ thí nghiệm trên remote nhánh
   `feat/m1-closeout`. Notebook kiểm PIN thuộc nhánh và checkout detached;
   không dùng `09ef066` vì commit nền chưa chứa script mới. Bản bàn giao chưa
   commit/push nên PIN cố ý để trống. Bản Colab bundle kiểm SHA-256 trước khi
   giải nén thay cho clone; điều phối viên tự upload bundle lên Drive.
3. Cấp Colab Secret `SEMANTIC_SCHOLAR_API_KEY` và mount Drive.
4. Chạy các cell; mỗi lần chạy tạo `campaign-<uuid>` mới dưới
   `/content/drive/MyDrive/M1-param-experiments/<run_id>/`. Runner chỉ chạy E2,
   lưu `run_status.json`, summary, artifacts và in cuối stdout/stderr của process.

E2 ước lượng 2–12 phút khi dịch vụ ổn định, cộng setup khoảng 5 phút;
split/fallback và cooldown có thể kéo dài hơn. Budget chung giữ 90 phút.
Không chạy cùng crawler dùng chung key/runtime. Chạy lại cell giữ bằng chứng cũ.

CLI (bỏ `--execute` để chỉ in kế hoạch, không tạo output):

```bash
.venv/bin/python scripts/m1_param_experiments.py e2 --output /tmp/m1-exp-e2
.venv/bin/python scripts/m1_param_experiments.py e2 --output /tmp/m1-exp-e2 --execute
.venv/bin/python scripts/m1_param_experiments.py e4 --input /path/to/http.jsonl --output /tmp/m1-exp-e4
.venv/bin/python scripts/m1_param_experiments.py summarize --input /path/to/run --output /path/to/run/summary.json
```

`--batch-sizes` chỉ nhận các cỡ E2 đã đăng ký, không trùng và phải có cả 50,
100. Kiểm thử chỉ chạy mock/dry-run/ngoại tuyến; chưa chạy Colab hoặc API thật.

## E4 — chỉ phân tích log lịch sử

E4 không dùng client arXiv và không gọi mạng; nhãn provider trong log chỉ để
tách chuỗi lịch sử. Nhận JSONL HTTP hoặc JSON lồng sự kiện có timestamp request.
Tổng cấp session không đủ tái dựng request; đếm riêng file lỗi/không có sự kiện,
giữ hash/path, khử file/event trùng, chỉ xuất trường thuộc danh sách cho phép.
Không có log phù hợp trả `INCOMPLETE`, không nội suy.

Lịch giả định golden ratio tính cục bộ bằng `(1 + sqrt(5)) / 2`, base 8 giây,
cap 60 giây, budget 300 giây, jitter [0,1] giây, cooldown 300/600 giây.
Báo cáo lịch không jitter, Retry-After lớn hơn, budget tích lũy chuỗi 429 và
khoảng cách sau 429 trong cùng file/provider. Chỉ `t_end` sau khi đóng body
được dùng xác nhận cooldown. Legacy `response_received_at_utc` là lúc nhận
header: giữ khoảng quan sát với `timing_basis=headers_received`, loại khỏi
xác nhận cooldown. Không nối giữa phiên, suy thời điểm kết thúc còn thiếu hoặc
ước lượng wall time phản thực. Lịch này là mô hình quan sát, không thay policy
retry production của E2. Ghi đúng xuất xứ log ngoài runtime chốt.

E5 dùng [công cụ giới hạn an toàn và bảng tham số](m1_parameters.md) riêng.
[Thống kê nhóm](m1_group_statistics.md) và [benchmark phiên](m1_group_benchmark.md)
phục vụ báo cáo cuối; thiếu export thành viên vẫn phải ghi `INCOMPLETE`.
