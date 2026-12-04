# Kiểm kê tham số M1 và kiểm chứng giới hạn an toàn E5

Đối chiếu ngày 03/12/2026, nhánh `refactor/m1-structure`. Notebook ghim runtime
`f08804fbcfeb2850c0306eb8cff173930ed47fe5` (sau đợt tổ chức lại M1). Vị trí dòng và hash nguồn
được kiểm bằng `tests/test_m1_parameters_inventory.py`; giá trị tham số không đổi so với runtime
`54e13ad` đã chạy ngày 02/12.
Đây là bằng chứng local, không phải phép đo Colab hay CI từ xa.

## Cách đọc bảng

FIN-C4b giữ mã kiểm kê mang tên `batch.run_batch.*` và
`benchmark_runner.run_benchmark.*` để truy vết hồ sơ tham số. Vị trí nguồn trỏ
tới `open_attempt` cho nhật ký và `run_benchmark` cho lượt chạy có đo.
Production và API thư viện dùng chung các phần này; cohort gọi `run_benchmark`.
Các kiểm tra riêng vẫn giữ nguyên ngoại lệ và thứ tự.

[CSV dùng cho Book](m1_parameters_key.csv) có **30 dòng key**, giữ đúng 10 cột:
`name,location,default,notebook_value,unit,group,basis,evidence_status,experiment,note`.
Bảng chính bên dưới chỉ có các dòng này. [CSV đầy đủ](m1_parameters.csv) có
**259 dòng**, sau khi bỏ sáu dòng thuộc mã đã xóa;
các tầng API còn tồn tại vẫn được giữ. Hai cột mới dùng giá trị `yes/no`:

- `in_final_flow=yes`: giá trị có hiệu lực trong chuỗi notebook → arXiv → S2
  `batch_m1` → validation → normalization → export có điều kiện. Bao gồm nhánh
  fallback/resume/restore có thể chạy; không khẳng định mỗi lần chạy đều đi qua.
  `RUN_OFFICIAL_EXPORT=False` vẫn có hiệu lực vì quyết định bỏ qua xuất official;
  các tham số shard chỉ có hiệu lực nếu bật nhánh xuất. Default bị ghi đè phải
  đọc cùng `notebook_value`, không coi default là giá trị đã chạy.
- `key_parameter=yes`: chọn làm dòng đại diện cho Book. Hai dòng A về default cửa sổ S2
  vẫn được chọn dù `in_final_flow=no`,
  để phân biệt default của API với cấu hình pha có key.

Các nhóm được tách theo ý nghĩa, không theo số lần xuất hiện trong API:

- **A — luật bên ngoài:** pacing arXiv 3 s, một kết nối, S2 có key 1 req/s,
  cap S2 500 ID/10 MB; cửa sổ 100 req/300 s chỉ thuộc S2 không key.
- **B — giới hạn an toàn và tính toàn vẹn:** cap byte/member/path, identity,
  chính sách source và guard kiểm định. E5 đo được một phần kích thước source;
  không coi test chức năng là bằng chứng hiệu chuẩn.
- **C — lựa chọn ảnh hưởng đáng kể đến runtime:** **12 dòng đại diện** có hiệu
  lực; từng dòng trỏ tới hồ sơ tham số liên quan. Hồ sơ backoff và
  auto-resume ghi đủ base/cap/budget/attempts, cooldown/số lần trong `note`;
  các thành phần không bị bỏ khỏi báo cáo khi gom vào cùng một hồ sơ.
- **P — dòng phụ hoặc truyền tiếp:** giá trị vẫn có hiệu lực nhưng thuộc cùng
  hồ sơ C, hoặc là chi tiết log/hash/buffer/sampling/vận hành chưa có căn cứ gây
  thay đổi runtime đáng kể. P không phải default không được gọi; không đưa P
  riêng vào Book. Nhóm phụ này giữ chính xác cờ hiệu lực mà không xếp mọi tầng
  truyền tham số thành một lựa chọn C độc lập.
- **N — không hiệu lực trong luồng cuối:** API phụ không được gọi hoặc lịch/cache
  bị thay thế; không cần thực nghiệm. Hai default cửa sổ giữ nhóm A, cờ `no`,
  vì không áp cửa sổ trong pha có key.

Các dòng notebook dùng số dòng vật lý của JSON `.ipynb`; tên kỹ thuật giữ để tìm
bằng `rg`. JOB R chỉ đổi tài liệu/CSV và test ngoại tuyến, không đổi runtime.

## Nguồn quy định và ý nghĩa thực tế

Đề crawling (`request/crawling.md` trong workspace nhóm), dòng 36, yêu cầu ít nhất 3 giây giữa
hai lần gọi arXiv và một kết nối tại một thời điểm. Dòng 217 nêu 1 request/giây,
100 request/5 phút cho pool không key và 1 request/giây bảo đảm khi có key.
Q&A chung (`request/qa_sheet_general.csv` trong workspace nhóm) câu 13 yêu cầu tính cả retry/delay
vào runtime; câu 17 gợi ý xử lý dữ liệu trong lúc chờ và chỉ đưa 7–8 giờ/5.000 ID
làm mốc tham khảo; câu 22 cho phép batch/xử lý song song trong giới hạn Colab nhưng
cảnh báo nhiều request cùng lúc. Câu cuối khuyến nghị tính 3 giây **từ lúc tải
xong**. Câu trả lời cuối có cụm “3 request/s”, khác câu hỏi và dòng 36 của đề;
không dùng cụm đó để hạ mức nghỉ xuống 1/3 giây.

Brief JOB D mục 3 nêu S2 batch tối đa 500 ID/10 MB. Bản ghi cục bộ trong
[guide S2](../guides/semantic_scholar.md) và guard
[`fetch_metadata`](../../src/m1/s2/client.py#L626),
[`fetch_enrichment`](../../src/m1/s2/batch.py#L82) đối chiếu được giới hạn này.
Không tra dịch vụ trực tuyến trong JOB D. Batch **100** là lựa chọn nhóm C nằm
trong cap 500; 10 MB là **10.000.000 byte**, khác 10 MiB.

### Pacing arXiv tính sau khi tải xong

[`_request_arxiv`](../../src/m1/arxiv/client.py#L307) giữ `_request_lock` trong cả vòng
request. Dòng 351 mở response, dòng 364 gọi `read_response(response)` trong context
response. Khi callback đọc body xong và context đã đóng, khối `finally` dòng
385–388 lại đặt:

```python
_next_request_at = max(
    _next_request_at, time.monotonic() + max(MIN_INTERVAL, retry_after)
)
```

Dòng 358–360 còn đặt mốc sớm khi nhận header, nhưng mốc ở `finally` mới bảo đảm
request tiếp theo phải nghỉ sau body. Vòng chờ dòng 310 kiểm mốc này trước khi mở
kết nối mới. HTTP Range dùng cùng khóa đang được giữ và đặt lại mốc ở dòng 530–533
sau khi đọc/đóng từng Range response; không có 10 kết nối song song. Nếu một source
cần Range thì response ban đầu được đóng trước khi gửi Range. Callback có xử lý
cục bộ cũng có thể kéo dài khoảng nghỉ, phù hợp cách giãn thận trọng trong Q&A.
Khóa và mốc dùng chung **trong một process**; không phải limiter phân tán nhiều máy.

S2 cũng có `request_slot()` đặt lại mốc trong `finally` sau response
([dòng 184–188](../../src/m1/s2/client.py#L184)). `RateLimiter` hiện mặc định
`window_seconds=300.0`, `max_requests_per_window=None`: cửa sổ chỉ bật khi bên gọi
đặt giới hạn cụ thể. Quy tắc 100 request/300 s cho pool không key vẫn là luật
bên ngoài, không phải default đang áp dụng trong code.
Notebook và pha S2 bắt buộc `SEMANTIC_SCHOLAR_API_KEY`
([s2_phase.py:766](../../src/m1/phases/s2.py#L766));
[`_s2_request_scope`](../../src/m1/phases/s2.py#L68) truyền
`max_requests_per_window=None`, giữ `min_interval=1.0` s và dùng một limiter
xuyên cohort/auto-resume. `_process_s2_cohort` yêu cầu scope đã xác thực;
thiếu scope thì báo `M1PhaseError`, không tạo limiter dự phòng.
`DEFAULT_LIMITER` và limiter do `pipeline` tạo cũng dùng default không bật cửa sổ.

## Cấu hình thực sự của notebook

Mọi tham số chỉnh được của bốn pha nằm trong một đối tượng `M1Config` ([src/m1/config.py](../../src/m1/config.py)): `session_budget_seconds`, `arxiv` (`ArxivSettings`), `s2` (`S2Settings`) và `auto_resume_429` (`AutoResume429`). Notebook tạo `M1_CONFIG = M1Config()` một lần và truyền `config=M1_CONFIG` cho arXiv, S2 và validation; mỗi phiên ghi `config.to_record()` (schema `m1-config-v1`) vào `session.json`. Giá trị mặc định của `M1Config` chính là cấu hình production, nên không còn default API khác giá trị notebook.

| Phần | Default dễ bị đọc nhầm | Giá trị có hiệu lực và chuỗi gọi |
| --- | --- | --- |
| Scope | `cohort_limit=None` | 50 cohort × 100 vị trí ID/thành viên; không khẳng định mọi vị trí đều tồn tại |
| arXiv batch | default nền `discovery_batch_size=1` | Pha arXiv truyền `ArxivSettings.discovery_batch_size=20`, `max_ids=100`, `revision_history=True`, `force_discovery_refresh=True` vào `run_cohort` |
| arXiv retry | client thường 3, history/Range 1 | `FastProductionRunner.run_cohort`, dòng 816, chọn **6** khi `retry_429=True` và budget 300 >0; truyền qua benchmark → batch → pipeline → client/source/history/withdrawal |
| arXiv backoff | default low-level exponential base 3 | Runner dòng 837–841 bật Golden Ratio: `min(8*PHI**(k-1),60)+U(0,1)`, max với `Retry-After`; budget 300 s dùng chung trong một lượt `run_cohort` |
| S2 strategy | `S2Settings.reference_strategy` | Mặc định **`batch_m1`**; lô metadata+references chính tối đa 100 ID; nhóm chỉ thiếu metadata dùng 50; thiếu bằng chứng references complete thì fallback phân trang |
| S2 retry | client 3, integration 1, wait 60/base 1 | `S2Settings` (`client_defaults()`): attempts 8, timeout 30 s, wait 600 s, base 3/cap 60 s, page 100/max_pages 1000, response 10 MB |
| S2 backoff | exponential | `max(Retry-After,min(3*2**min(k-1,30)+U(0,1),60))`; jitter trước cap, khác Golden Ratio jitter sau cap |
| Auto-resume 429 | `AutoResume429.enabled` | Mặc định `True`, dùng chung hai pha; 1 lần/cohort, 2 lần/phiên, cooldown random 300–600 s; `Retry-After` có thể dài hơn 600 |
| Admission auto-resume | Không chỉ đủ thời gian cooldown | arXiv cần còn cooldown+300+30 s; S2 cần cooldown+600+30 s. Từng pha/phiên có ngân sách riêng, không suy một tổng retry cap cho toàn notebook |
| Budget | `10*60*60` | **36.000 s/pha** arXiv, S2, validation; `SessionBudget` mềm, kiểm giữa bài/cohort; request đang chạy có thể vượt mốc. Normalization không có tham số budget 10 giờ riêng |
| Độ bền | default restore/backup khác theo API | Pha arXiv gọi backup với `require_sidecars=True`; validation restore với `require_manifest=True`, `verify_bbl_artifacts=False` vì kiểm artifact ở bước riêng; writer lock và checksum vẫn bắt buộc theo luồng |
| Quan sát | RAM 0,1 s; disk 30 s | Cận dưới 0,01 s/1 s; shutdown sampler 2 s. Không phải worker mạng, không cộng RAM peak giữa phiên |
| Official export | `RUN_OFFICIAL_EXPORT=False` | Mặc định chỉ tạo bảng làm việc; xuất official là nhánh có điều kiện, shard 50.000 dòng |

`max_retry_wait=600` của S2 được tạo thành `_WaitBudget` mới trong mỗi
`_request_json` ([semantic_scholar.py:501](../../src/m1/s2/client.py#L501)); cả
pacing và cooldown trong request slot đều tiêu budget này, không chỉ sleep backoff.
Một batch split hoặc trang mới tạo lời gọi khác. Ngược lại Golden Ratio budget 300
của arXiv bao một lượt cohort. Số attempts không phải số request của toàn bài:
source nhiều version, fallback Atom, Range và S2 split/phân trang có thể thêm request.
Range có vòng bổ sung 8 nhưng retry nội bộ có thể làm tổng HTTP lớn hơn 8; không suy
ra “tối đa 8 request/source” hoặc “10 request” từ các tham số này.

Alias S2 cần khóa tiêu đề chuẩn hóa dài ít nhất 10 ký tự, bằng nhau và có ít nhất
một họ tác giả chung. Với arXiv ID khác không đạt alias, ratio `SequenceMatcher`
được làm tròn 4 chữ số rồi so `<0.5`: `foreign` nếu đủ độ dài, còn lại là `other`.
Cả hai đều `not_found`, không mượn references. E5 kích thước archive không thể
hiệu chuẩn ngưỡng 0,5 hoặc 10 ký tự. Không đánh đồng các số 10 này với request.

## Kết luận về “10 request”

**Luồng M1 cuối không đặt giới hạn 10 request, batch 10 ID, attempts 10 hay 10 worker
mạng.** Số 10 trong log chỉ nhịp hiển thị; một nhóm 10 ID có thể không phát request
khi dùng cache, hoặc phát nhiều request khi có version/retry/fallback.

| Vị trí/bằng chứng | Số 10 có nghĩa gì? |
| --- | --- |
| `src/m1/phases/arxiv.py:508` | In tiến độ mỗi 10 bài |
| `src/m1/phases/s2.py:508` | In trước mỗi nhóm 10 ID |
| `src/m1/phases/audit.py:305` | In tiến độ validation mỗi 10 bài, hoàn toàn ngoại tuyến |
| `src/m1/phases/audit.py:38` | Timeout 10 s cho subprocess Git lấy SHA |
| `src/m1_phases.py:116,152,185,220`; `session_evidence.py:25` | Budget 10 giờ, không phải request count |
| `src/m1/s2/client.py:326,384` | Ngưỡng 10 ký tự khóa tiêu đề |
| `docs/guides/semantic_scholar.md:296,449` | Ví dụ `max_pages=10`; người gọi ví dụ đặt số trang, không được notebook cuối dùng |
| `MAX_RESPONSE_BYTES=10_000_000` | 10 MB/response; không phải 10 request |

Đã quét `rg -n '\b10\b|10_000_000' src docs notebooks/...ipynb`, các từ
request/batch/workers/attempts/pages, rồi dùng lịch sử đầy đủ local:

```bash
git log --all --oneline -S '10 request' -- src docs notebooks
git log --all --oneline -S 'batch_size=10' -- src docs notebooks
git log --all --oneline -S 'max_attempts=10' -- src docs notebooks
git log --all --oneline -S 'max_workers=10' -- src docs notebooks
git log --all --oneline -S 'max_pages=10' -- src docs notebooks
# Kiểm số nguyên 10, tránh match nhầm 100/1000:
git log --all --oneline -G 'batch_size[[:space:]]*=[[:space:]]*10([^0-9]|$)|max_attempts[[:space:]]*=[[:space:]]*10([^0-9]|$)|max_workers[[:space:]]*=[[:space:]]*10([^0-9]|$)|max_pages[[:space:]]*=[[:space:]]*10([^0-9]|$)' -- src docs notebooks
```

`-S '10 request'`, `max_attempts=10`, `max_workers=10` không có kết quả.
`-S 'batch_size=10'` trả `5f39cf2`, `63f80da`, `27127d2`, `0a05252`, `fce6abe`,
nhưng `git show` cho thấy đây là substring của **`batch_size=100`**.
Tương tự `max_pages=10` còn match default **1000** (`760ebe9`, `a5d6840`);
`-G` có biên số tìm thấy ví dụ trang 10 trong tài liệu/lịch sử tài liệu
(`760ebe9`, `e95ec03`, `0a05252`), không tìm thấy cấu hình runtime 10 như trên.
`git show c0f5b2b -- src/m1_phases.py` cho thấy thay đổi `%10` là log tiến độ;
`4c22751` thêm Atom 20 và metadata 50; pha cuối dùng enrichment 100. Kết luận chỉ
áp dụng code/notebook/docs và refs lịch sử đã có local; không suy động cơ lựa chọn
tham số của tác giả từ một dòng log.

## E5 — dữ liệu, cách tính và giới hạn bằng chứng

Lệnh tái lập (không cần phụ thuộc ngoài thư viện chuẩn):

```bash
.venv/bin/python scripts/m1_safety_limits_report.py \
  --root /duong/dan/m1_group_final \
  --out-prefix /duong/dan/output/e5_safety_limits
```

Output: `e5_safety_limits.json`,
`e5_safety_limits.csv` (ngoài repo, sinh bằng lệnh trên).
CSV dạng dài có scope nhóm và từng thành viên; không cộng lại các scope vì số đo nhóm đã gộp thành viên.
CLI trả **1** có chủ đích khi `INCOMPLETE`; 0 khi đủ validation hợp lệ của mọi
thành viên, 2 khi input/schema hoặc thao tác tạo báo cáo lỗi. `COMPLETE` của E5
chỉ nói đủ validation đầu vào, không chứng nhận mọi giới hạn đã được chứng minh.

Script lấy danh sách thành viên từ `config/group10_id_ranges.json`, chọn một
validation mới nhất theo `updated_at` (tie-break bằng tên), không cộng các snapshot
của cùng thành viên. Sai runtime/scope/status bị ghi `INVALID`, không dùng bản cũ
che bản mới; sai identity hoặc phiên bản trùng bị từ chối. JSON ghi đường dẫn,
SHA-256 từng input, runtime, fingerprint và SHA-256 script; không sửa input.
Nguồn số đo là `cohorts[*].integrity.papers[*].versions[*]`. Tất cả validation hiện
có ở `m1-validation-v2`, runtime `54e13ad`. Một số `run_id`/`completed_at` chứng tỏ
source được thu thập từ phiên trước; SHA validation không chứng minh mọi archive
đã được tải lại dưới cap/runtime mới.

Phân vị dùng nội suy tuyến tính tại `(n-1)*p`, trên **phiên bản có phép đo**.
Số đo 0 đã ghi được giữ 0; thiếu giữ `null`, không gán 0 và không nội suy thành viên.
Nhóm gộp số đo gốc rồi tính lại; không lấy trung bình phân vị hoặc cộng phần trăm.
Mỗi metric ghi `n`, `population`, `missing`, `unit`; mỗi tỷ lệ có tử số, mẫu số,
đơn vị và `null` khi mẫu số 0. “Sum” là tổng phần có số đo, không tự đại diện phần thiếu.

| MSSV | Trạng thái E5 | Phiên bản quan sát | Archive có số đo | Extracted có số đo | Kept có số đo |
| --- | --- | ---: | ---: | ---: | ---: |
| 24120010 | MISSING | 0 | 0 | 0 | 0 |
| 24120035 | OBSERVED | 7622 | 7596 | 7596 | 7622 |
| 24120232 | OBSERVED | 8637 | 8598 | 8597 | 8636 |
| 24120260 | OBSERVED | 8092 | 8065 | 8065 | 8092 |

Nhóm: **INCOMPLETE**, thiếu `24120010` (Khôi). Phần hiện có gồm 24.351 phiên bản:
22.581 `success`, 1.677 `no_tex_source`, 92 `withdrawn_version`, 1 `unsafe_archive`.
Không dùng evidence đang copy của Khôi thay validation runtime chốt.

Bảng dưới dùng byte/phiên bản cho ba dòng đầu, tệp/phiên bản cho ba dòng tiếp và
member/phiên bản cho dòng cuối. Phân vị hiển thị tối đa 3 chữ số thập phân; JSON/CSV
giữ giá trị tính gốc. `n /24351` là số phiên bản có phép đo trên tập đã quan sát,
không phải tỷ lệ thành công toàn phân công nhóm.

| Phép đo | n /24351 | Thiếu | p 50 | p 90 | p 99 | p 99.9 | max |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| archive_bytes | 24259 /24351 | 92 | 1219193 | 11418520 | 39644258.58 | 51151953.126 | 97956212 |
| extracted_bytes | 24258 /24351 | 93 | 1638740 | 14083357.8 | 47528175.04 | 66929232.316 | 374295210 |
| kept_bytes | 24350 /24351 | 1 | 103365 | 258584 | 1581398.46 | 49103910.047 | 96161218 |
| kept_files | 24351 /24351 | 0 | 2 | 12 | 33 | 62.65 | 319 |
| removed_files | 24258 /24351 | 93 | 9 | 33 | 131 | 500.458 | 1047 |
| source_files_lower_bound | 24258 /24351 | 93 | 13 | 43 | 144 | 510.201 | 1049 |
| archive_members | 0 /24351 | 24351 | null | null | null | null | null |

`kept_files=len(files)` là số tệp còn trong manifest sau chính sách BBL, kể cả 0
được ghi ở bản withdrawn/lỗi. `removed_files` đếm tệp phụ bị lọc lúc extraction,
không gồm BBL được đưa ra artifact sau đó. Script tính
`source_files_lower_bound=len(files)+removed_files+số BBL đã tách` để không đánh
đồng 2 tệp giữ lại với 2 member nguồn. Số này vẫn **không có directory**. Với PDF-only,
1 tệp payload bị lọc vẫn là số đo file, không chứng minh đầu vào là TAR/ZIP.
`archive_members` chính xác chưa có ở cả 24.351 bản ghi.

| Guard | So sánh trên số đo quan sát | Chạm (=) / mẫu có số đo | Vượt (>) / mẫu có số đo | Kết luận |
| --- | --- | --- | --- | --- |
| Download 100 MiB =104857600 byte | max 97956212, `2502.09867v2` | 0 /24259 phiên bản | 0 /24259 phiên bản | Đã có E5; giữ được archive lớn nhất quan sát |
| Unpacked 1 GiB =1073741824 byte | max 374295210, `2501.05596v2` | 0 /24258 phiên bản | 0 /24258 phiên bản | Đã có E5 payload; chưa có size stream gzip-tar gồm header/padding |
| Members 10000 | max cận dưới file 1049, `2501.03457v1` | 0 /24258 cận dưới file | 0 /24258 cận dưới file | Chưa chứng minh số member thực; directory và 93 bản thiếu còn chưa biết |
| Members 10000, số member chính xác | `max=null` | 0 /0 phép đo → tỷ lệ `null` | 0 /0 phép đo → tỷ lệ `null` | Chưa có bằng chứng |
| S2 response 10000000 byte | Không có trường đo phản hồi trong checkpoint S2 đã copy | Mẫu 0 → tỷ lệ `null` | Mẫu 0 → tỷ lệ `null` | **chưa có bằng chứng**; size JSON file trên đĩa không thay được HTTP response |

Archive lớn nhất /cap =97956212 /104857600 byte =0,9341832352 (93,41832352%).
Extracted lớn nhất /cap =374295210 /1073741824 byte =0,3485895786 (34,85895786%).
Cận dưới file lớn nhất /cap member =1049 /10000 =0,1049; đây chỉ là phép so cận
dưới, không phải phần trăm member thực. Kept lớn nhất 96161218 byte thuộc
`2501.04473v1`; không có cap `kept_bytes` riêng trong runtime.

Có **0 /24351** phiên bản ghi trạng thái `size_limit`; **1 /24351** phiên bản ghi
`unsafe_archive`: `24120232`, cohort 135, **`2502.11724v1`**, content type
`application/gzip`, archive 3037686 byte, lỗi `Conflicting path: 'Main.bbl'`.
Extracted/kept/removed của bản này đều `null`; danh sách ngoại lệ trong JSON/CSV
được giữ đầy đủ. Tử số size_limit 0 không có nghĩa toàn bộ phiên bản chưa đo nằm
dưới cap: extraction thất bại có thể không trả metrics.

Guard byte/member chỉ từ chối khi **vượt**, bằng ngưỡng vẫn được nhận
([arxiv_source.py:78–80](../../src/m1/arxiv/source.py#L78)). E5 không đo RSS cực đại
khi giải nén, không thử archive độc hại và không chứng minh 1 GiB/10000 là ngưỡng
tối ưu. Hướng dẫn `docs/guides/arxiv_source.md` đã ghi cap 1 GiB,
khớp runtime tại `arxiv_source.py:21`.
Max extracted 374295210 byte cho thấy cap 200 MiB cũ có thể loại nguồn lớn hợp lệ,
nhưng không dùng một max để khẳng định cấu hình mới tối ưu cho mọi corpus.

## Phần chuyển cho JOB E

Bộ [thí nghiệm E2 và E4](m1_param_experiments.md) đã được tích hợp cùng
[notebook Colab CPU](../../notebooks/m1_param_experiments.ipynb).
Chưa có phép đo online để chọn tham số. Bảng dưới nêu phạm vi cần bằng chứng;
giao thức và mẫu thực chạy được mô tả trong hướng dẫn thí nghiệm.

| Thí nghiệm | Tham số cần đo | Phạm vi kết luận còn chờ |
| --- | --- | --- |
| E2 S2 batch | 50/100/500 trong cap, batch_m1/paginated, split, page 100/max_pages 1000 | Runtime, HTTP bytes, fallback/complete; không lấy referenceCount làm số item thực |
| E4 backoff | Golden Ratio 8/60/300, S2 exponential 3/60/600, attempts 6/8, cooldown 300–600, cap resume 1/2 | Runtime gồm retry/delay, tỷ lệ phục hồi, số request và thời gian dừng |
| E5 safety | 100 MiB/1 GiB/10000 và response 10 MB | Đã đo source có sẵn; còn thiếu thành viên, member gồm directory, kích thước HTTP S2/Atom, BBL/path và hiệu chuẩn identity |

## Bảng tham số chính dùng cho Book

Các dòng dưới khớp từng trường với [CSV key](m1_parameters_key.csv).
Cờ hiệu lực và toàn bộ vị trí phụ nằm trong [CSV đầy đủ](m1_parameters.csv).

| name | location | default | notebook_value | unit | group | basis | evidence_status | experiment | note |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| notebook.M1_RUNTIME_COMMIT | [notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb:47](../../notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb#L47) | 'f08804fbcfeb2850c0306eb8cff173930ed47fe5' | '11f6f995109628823f5eadd959c0cd17499f3522' | SHA | B | notebook và runtime chốt | Đã đối chiếu tĩnh; không thay cấu hình |  | cell 3, dòng code 8. |
| config.S2Settings.reference_strategy | [src/m1/config.py:46](../../src/m1/config.py#L46) | "batch_m1" | "batch_m1" (M1Config mặc định) | chiến lược | C | notebook gọi API pha; src/m1_phases.py:110–180 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E2 | cell 7, dòng code 11; đối chiếu cả override cùng tên trong API. Notebook ghi đè default paginated thành batch_m1; hồ sơ so sánh batch_m1/paginated phải giữ identity, complete, tập ID và pacing có key. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| config.AutoResume429.enabled | [src/m1/config.py:82](../../src/m1/config.py#L82) | True | True (M1Config mặc định; dùng chung pha arXiv và S2) | bool | C | notebook gọi API pha; src/m1_phases.py:110–180 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E4 | cell 7, dòng code 12; đối chiếu cả override cùng tên trong API. Hồ sơ auto-resume S2: True; tối đa 1 lần/cohort, 2 lần/phiên; cooldown U(300,600) s, max với Retry-After; admission cần cooldown+600+30 s. Đếm riêng theo pha/phiên; các dòng con và wrapper ở P thuộc cùng hồ sơ. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| arxiv.MIN_INTERVAL | [src/m1/arxiv/client.py:30](../../src/m1/arxiv/client.py#L30) | 3.0 | 3.0 | giây sau response | A | request/crawling.md:36; Q&A chung câu cuối | Quy tắc bên ngoài được nêu trong đề/brief; đối chiếu code, không đo tối ưu |  | Một khóa dùng chung cho Atom/source/history/Range trong process. |
| arxiv.concurrent_connections | [src/m1/arxiv/client.py:42](../../src/m1/arxiv/client.py#L42) | 1 | 1 | kết nối/process | A | request/crawling.md:36; Q&A 22 | Quy tắc bên ngoài được nêu trong đề/brief; đối chiếu code, không đo tối ưu |  | Lock bao quanh cả read_response; không tạo 10 worker mạng. |
| arxiv_client.golden_ratio_backoff_policy.base_seconds | [src/m1/arxiv/client.py:94](../../src/m1/arxiv/client.py#L94) | 8.0 | 8.0 | giây | C | src/m1/arxiv/client.py: định nghĩa và chuỗi gọi notebook | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E4 | Hồ sơ backoff arXiv: base 8 s, cap 60 s, budget 300 s/lượt run_cohort, attempts 6; min(8*PHI**(k-1),60)+U(0,1), max với Retry-After. Cap/budget/PHI/jitter và các tầng truyền tiếp ghi riêng ở P; không tính thành nhiều thí nghiệm độc lập. fast_production.py:816,837–841. |
| source.MAX_DOWNLOAD_BYTES | [src/m1/arxiv/source.py:18](../../src/m1/arxiv/source.py#L18) | 104857600 (100 MiB) | 104857600 | byte/version | B | src/m1/arxiv/source.py:323; E5 archive_bytes | Đã có E5 trên 24259 số đo archive; max97956212 <104857600; chưa chứng minh tối ưu | E5 | Kiểm Content-Length và streaming; > mới từ chối, = vẫn được nhận. |
| source.MAX_UNPACKED_BYTES | [src/m1/arxiv/source.py:21](../../src/m1/arxiv/source.py#L21) | 1073741824 (1 GiB) | 1073741824 | byte/version | B | src/m1/arxiv/source.py:78; E5 extracted_bytes | Đã có E5 trên 24258 số đo extracted; max374295210 <1073741824; thiếu header/padding gzip-tar | E5 | Cả gzip unpacked stream lẫn tổng member; header/padding tar không nằm trong extracted_bytes. |
| source.MAX_MEMBERS | [src/m1/arxiv/source.py:22](../../src/m1/arxiv/source.py#L22) | 10000 | 10000 | member/archive | B | src/m1/arxiv/source.py:78; E5 source_files_lower_bound | E5 chỉ có cận dưới số file; chưa có bằng chứng số member gồm directory | E5 | TAR/ZIP tính directory; validation chưa có archive_members. |
| source.KEPT_SUFFIXES | [src/m1/arxiv/source.py:23](../../src/m1/arxiv/source.py#L23) | .tex .bib .bbl | .tex .bib .bbl rồi chính sách BBL | đuôi tệp | B | request/crawling.md; src/m1/archive/bbl.py:331 | E5 có kept_bytes và số file; chưa chứng minh danh sách suffix là tối ưu |  | BBL đủ bằng chứng được tách artifact, không mất nguồn. |
| source.path_length | [src/m1/arxiv/source.py:52](../../src/m1/arxiv/source.py#L52) | 4096 | 4096 | ký tự/path | B | src/m1/arxiv/source.py:52 | Guard có trong code; E5 chưa chứng minh ngưỡng này |  | Chưa có phân phối tên trong E5. |
| batch.run_batch.discovery_batch_size | [src/m1/runtime/batch.py:272](../../src/m1/runtime/batch.py#L272) | 1 | 20 | ID/request | C | src/m1/runtime/batch.py: định nghĩa và chuỗi gọi notebook | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E |  | Đại diện lô Atom 20 ID; arxiv_phase.py:541–551 → run_cohort → run_benchmark → run_selected (open_attempt giữ nhật ký). API nền mặc định 1 bị ghi đè; cap 20 ở arxiv.batch_ids_cap. Fallback single vẫn chạy khi cần. FIN-C4: mã kiểm kê giữ tên API thư viện; khai báo production tại open_attempt. |
| bbl.MAX_CONVERSION_BYTES | [src/m1/archive/bbl.py:24](../../src/m1/archive/bbl.py#L24) | 20971520 | 20971520 | byte/BBL | B | src/m1/archive/bbl.py:23 | Guard có trong code; E5 chưa chứng minh ngưỡng này |  | E5 chưa ghi size BBL riêng; quá cap giữ nguồn và lý do. |
| fast.COHORT_SIZE | [src/m1/runtime/cohort.py:10](../../src/m1/runtime/cohort.py#L10) | 100 | 100 | vị trí ID/cohort | C | src/m1/phases/arxiv.py:543 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E |  | 50 cohort/thành viên theo dải 5000 vị trí; không phải 100 request. Cohort 100 vị trí ID theo phân công; 50 cohort/thành viên khi COHORT_LIMIT=None. |
| fast_production.FastProductionRunner.__init__.timeout | [src/m1/runtime/cohort_runner.py:41](../../src/m1/runtime/cohort_runner.py#L41) | 30.0 | 30.0 | giây | C | src/m1/runtime/cohort_runner.py: định nghĩa và chuỗi gọi notebook | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E4 | Timeout arXiv 30 s/request được truyền xuyên runner → benchmark → batch → pipeline → client/source/history/Range. S2_DEFAULTS.timeout cũng 30 s/request, áp cho enrichment/metadata/fallback; các dòng ở P giữ vị trí thực thi. Không phải deadline toàn bài/phiên. |
| config.S2Settings.min_interval_seconds | [src/m1/config.py:51](../../src/m1/config.py#L51) | 1.0 | 1.0 | giây | A | request/crawling.md:217; 1 req/s có key | Quy tắc bên ngoài được nêu trong đề/brief; đối chiếu code, không đo tối ưu |  | Luật S2 có key 1 req/s, tính sau response hoàn tất; _s2_request_scope truyền max_requests_per_window=None. Bắt buộc SEMANTIC_SCHOLAR_API_KEY; không áp cửa sổ không key 100/300. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| config.S2Settings.reference_page_limit | [src/m1/config.py:52](../../src/m1/config.py#L52) | 100 | 100 | item/trang | C | src/m1/config.py:52 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E2 | Lô phân trang fallback 100 item/trang, cap endpoint 1000 item/trang; không cắt danh sách để khớp referenceCount. max_pages=1000 là guard B riêng. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| config.S2Settings.max_pages | [src/m1/config.py:53](../../src/m1/config.py#L53) | 1000 | 1000 | trang/collection | B | src/m1/config.py:53 | Guard có trong code; E5 chưa chứng minh ngưỡng này | E2 |  Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| config.S2Settings.backoff_base_seconds | [src/m1/config.py:56](../../src/m1/config.py#L56) | 3.0 | 3.0 | giây | C | src/m1/config.py:56 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E4 | Hồ sơ backoff S2: base 3 s, cap 60 s, max_retry_wait 600 s/lời gọi _request_json, attempts 8; jitter trước cap, max với Retry-After. Pacing/cooldown cũng tiêu wait budget. Cap/budget/attempts ở P thuộc cùng hồ sơ, không phải cấu hình độc lập trong Book. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| config.S2Settings.metadata_batch_size | [src/m1/config.py:47](../../src/m1/config.py#L47) | 50 | 50 (nhánh chỉ thiếu metadata trong batch_m1) | ID/request | C | src/m1/config.py:47 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E2 | M1Config mặc định reference_strategy batch_m1. Metadata batch50 không phải cấu hình chính. Đại diện lô metadata 50 ID: batch_m1 vẫn gọi _fetch_s2_metadata_batch khi references đã complete/not_found nhưng metadata còn thiếu; s2_phase.py:572–601 → dòng 304. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| config.S2Settings.enrichment_batch_size | [src/m1/config.py:48](../../src/m1/config.py#L48) | 100 | 100 | ID/request | C | src/m1/config.py:48 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E2 | M1Config mặc định reference_strategy batch_m1. Metadata batch50 không phải cấu hình chính. Đại diện lô metadata+references 100 ID trong batch_m1; s2_phase.py:94 → s2_batch.fetch_enrichment. Split vẫn tuân cap 500 ID/10 MB. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| s2_phase._s2_request_scope.max_requests_per_window | [src/m1/phases/s2.py:65](../../src/m1/phases/s2.py#L65) | RateLimiter mặc định None; pha có key truyền None | None | request/cửa sổ (tắt cửa sổ không key) | A | request/crawling.md:217; s2_phase.py:68–70,766,805; notebook bắt buộc SEMANTIC_SCHOLAR_API_KEY | Cấu hình bắt buộc có key đã đối chiếu code; không phải tham số tối ưu | Luật S2 có key là 1 req/s; không thử bỏ key hoặc hạ dưới luật. | Một limiter có key dùng xuyên cohort/auto-resume; min_interval=1.0 s sau response. _process_s2_cohort bắt buộc request scope đã xác thực; không còn fallback tạo limiter tại cohort. RateLimiter và DEFAULT_LIMITER mặc định không bật cửa sổ. |
| s2.MAX_RESPONSE_BYTES | [src/m1/s2/client.py:34](../../src/m1/s2/client.py#L34) | 10000000 (10 MB) | 10000000 | byte/response | A | BRIEF_D.md mục 3; docs/guides/semantic_scholar.md:138 | Quy tắc bên ngoài được nêu trong đề/brief; đối chiếu code, không đo tối ưu | E2 | E5: chưa có bằng chứng; 10 MB khác 10 MiB. |
| semantic_scholar.RateLimiter.__init__.window_seconds | [src/m1/s2/client.py:77](../../src/m1/s2/client.py#L77) | 300.0 | 300.0 được lưu; không áp cửa sổ vì max_requests_per_window=None | giây/cửa sổ | A | request/crawling.md:217: 100 req/300 s không key | Default đã đối chiếu src hiện tại; cửa sổ không bật trong luồng notebook có key | Notebook bắt buộc API key; cấu hình pacing tuân theo luật S2. | RateLimiter mặc định max_requests_per_window=None; chỉ bật cửa sổ khi bên gọi đặt giới hạn cụ thể. window_seconds=300.0 vẫn được lưu nhưng không ràng buộc request khi cửa sổ tắt. Pha có key truyền None tường minh và dùng pacing 1 req/s; cờ no mô tả default cửa sổ không được áp dụng. |
| semantic_scholar.RateLimiter.__init__.max_requests_per_window | [src/m1/s2/client.py:78](../../src/m1/s2/client.py#L78) | None | None (pha có key truyền tường minh; trùng default) | request/cửa sổ | A | request/crawling.md:217: 100 req/300 s không key | Default đã đối chiếu src hiện tại; cửa sổ không bật trong luồng notebook có key | Notebook bắt buộc API key; cấu hình pacing tuân theo luật S2. | RateLimiter mặc định max_requests_per_window=None; chỉ bật cửa sổ khi bên gọi đặt giới hạn cụ thể. window_seconds=300.0 vẫn được lưu nhưng không ràng buộc request khi cửa sổ tắt. Pha có key truyền None tường minh và dùng pacing 1 req/s; cờ no mô tả default cửa sổ không được áp dụng. |
| s2.identity_title_min_length | [src/m1/s2/client.py:312](../../src/m1/s2/client.py#L312) | 10 | 10 | ký tự khóa tiêu đề | B | src/m1/s2/client.py:326,384 | Guard có trong code; E5 chưa chứng minh ngưỡng này |  | Alias cần tiêu đề chuẩn hóa bằng nhau và ít nhất 1 họ chung; chưa hiệu chuẩn ngưỡng bằng E5. |
| s2.IDENTITY_CONFLICT_MAX_SIMILARITY | [src/m1/s2/client.py:332](../../src/m1/s2/client.py#L332) | 0.5 | 0.5 | SequenceMatcher ratio | B | src/m1/s2/client.py:383–385 | Guard có trong code; E5 chưa chứng minh ngưỡng này |  | So ratio đã round 4 chữ số; <0.5 là foreign; các ID khác còn lại vẫn other/not_found. |
| s2.batch_maximum | [src/m1/s2/client.py:614](../../src/m1/s2/client.py#L614) | 500 | batch 100 nằm dưới cap 500 | ID/request | A | BRIEF_D.md mục 3; docs/guides/semantic_scholar.md:82 | Quy tắc bên ngoài được nêu trong đề/brief; đối chiếu code, không đo tối ưu | E2 | s2_batch.py:82 có cùng cap, không bắt buộc dùng 500. |
| session_evidence.SessionBudget.__init__.seconds | [src/m1/runtime/sessions.py:25](../../src/m1/runtime/sessions.py#L25) | 10 * 60 * 60 | 10 * 60 * 60 | giây | C | src/m1/runtime/sessions.py: định nghĩa và chuỗi gọi notebook | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E |  | 10 giờ = 36000 s; ngân sách mềm, kiểm giữa bài/cohort; tính cả retry/delay theo Q&A 13. Ngân sách mềm 36.000 s cho từng pha arXiv/S2/validation; kiểm giữa bài/cohort, tính cả retry/delay. Không thử giảm scope để báo runtime tốt hơn; Normalization không có budget riêng 10 giờ. |

## Phụ lục — kiểm kê đầy đủ

Bảng 215 dòng được giữ trong [m1_parameters.csv](m1_parameters.csv);
không lặp lại trong phần chính của báo cáo. Phân bố sau khi đối chiếu:

| Nhóm | Số dòng | Số key |
| --- | ---: | ---: |
| A | 17 | 8 |
| B | 36 | 10 |
| C | 11 | 11 |
| P | 145 | 0 |
| N | 6 | 0 |

Rà lại chuỗi gọi cũng sửa hai dòng `benchmark.benchmark_pipeline.sample_interval`
và `.disk_interval`: hàm này **có được gọi** tại `benchmark_runner.py:762–766`,
sau đó tạo `ResourceSampler`. `_RssMonitor` cũ đã bị xóa cùng sáu dòng kiểm kê thuộc mã chết.
Mỗi dòng N có lý do không hiệu lực; mỗi dòng P liên quan retry/batch trỏ về
hồ sơ C đại diện. P còn lại giữ ghi chú về giá trị truyền tiếp và lý do không thử riêng; không coi đó là kết quả đã tối ưu.

## Dấu vết quét nguồn

Danh sách SHA-256 dưới đây khóa toàn bộ `src/` đã quét, kể cả mô-đun không có tham số thuộc phạm vi. Các mô-đun parser/metric chỉ chứa schema, trạng thái hoặc công thức số học không có dòng tham số riêng.

| Tệp | SHA-256 |
| --- | --- |
| `src/__init__.py` | `923b1d682f7156e7c758ff9837ea0e156014f24ddbc069004016c73bcdffda16` |
| `src/bbl_handling.py` | `176858067328a619e91d589937197e42d4fb2d65c57b07c2aeca4dbbdc63068d` |
| `src/id_ranges.py` | `4d067098e333cf6f108acf8d2ffc06ba50e24dc7df98713b3d56def48df60683` |
| `src/local_config.py` | `3050b1fcfa2a4f9d3fb3d9c50adb44885a8b4d985a271ed456a3764c0c614c71` |
| `src/m1/__init__.py` | `df2fd6189f42962f01b08a0ac81ed30461f42ea3f5dfa0a882f8620bca0efac8` |
| `src/m1/archive/__init__.py` | `7a2e500e3c7e365e535bfbf568718c109a84941141868ce296f24063acc1a96e` |
| `src/m1/archive/backup.py` | `26dbcce58472da7f1f3e3a1a1e6721df99721f713efe4adc92cd290d17c1298a` |
| `src/m1/archive/bbl.py` | `ba5c2dbcd690fabac34549dc828a07c08b8dde78eead61534ead5e9436d70522` |
| `src/m1/archive/errors.py` | `31fb6159dd39d54306e99ba161152815c0787d94ce1ffe85f478ccd62f149b96` |
| `src/m1/archive/handoff.py` | `6a99dfae545098f456fb7477246986f07b45b7e6c7449c5da8e68616529eb1ca` |
| `src/m1/archive/inventory.py` | `a4cea1fa3d7fb80b14f8c0d91f330e2be15673258455e6e665a57fe275fc78d9` |
| `src/m1/archive/restore.py` | `233d0038326f8cc5ce1a9e5890619fead76985344b80968477a4b367d5e10721` |
| `src/m1/archive/sidecars.py` | `ff99b8b392cd098b26211296e065ffa0552ebc4dff62239a6b42d5d3cf13a814` |
| `src/m1/arxiv/__init__.py` | `ea10a8709b87d3b31204e426590fea08b492822d852c4c56e178ba221bfd79e8` |
| `src/m1/arxiv/client.py` | `c218a1b6f48e50c6e2c7c42c4b626bd06709971d744b638d1ada88bb6f025eb5` |
| `src/m1/arxiv/dates.py` | `8ff43fa16f5682367c8e5543aa6f811909445d1625a296749aa7284ce0a512d2` |
| `src/m1/arxiv/discovery.py` | `96126e8cd7706b80cc1d6e31283b2ed3232bd4810ff25f40e2f38ac7347428af` |
| `src/m1/arxiv/history.py` | `4be17a2303feae760169c1b191ee37ed29ad27f078e139086b351c6fbeec5f5c` |
| `src/m1/arxiv/kaggle/__init__.py` | `e1acde7be63a01537222793ddbb3af6183aac221377751b72e6fb78c8590af29` |
| `src/m1/arxiv/kaggle/dates.py` | `0df81d0c0e8cb6bf02eb15948dcd263d42fc49fb192ae2fddf8bd5802c9c95aa` |
| `src/m1/arxiv/kaggle/discrepancy.py` | `5f76643029d1a3ea72690936c9d811037abfcecf25af47c543209c34c511dd43` |
| `src/m1/arxiv/kaggle/history.py` | `e0475a709685ff8d4579c9e589dff1a720b6a516a6b24f6fa427ada9fed612e1` |
| `src/m1/arxiv/kaggle/index.py` | `98a3fa23bee7712796e14427f1dd2e1b6fc43363fdd1fdf51db05bfeb188c22b` |
| `src/m1/arxiv/kaggle/snapshot.py` | `f67f5d60654977d75f5b3e26d584ef766c66ecef520b817bf27d8d4756ffa76b` |
| `src/m1/arxiv/source.py` | `c828632010fbfd6b9b0feb7bee66df522f544899bf302777b89083e061947b07` |
| `src/m1/arxiv/version_page.py` | `21a2bfa5237c76318780207b58d9fe5840adedabfe234e078d9476e5df2a0425` |
| `src/m1/common.py` | `27ba43427873fbe0a1b31332a1c4df93e3926f9d0e482f85d279e2b9fc410a2d` |
| `src/m1/config.py` | `862b7d38c6a9667d2f607446c19fe893d945f9c004272a534ea30ad16087130b` |
| `src/m1/http/__init__.py` | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| `src/m1/http/backoff.py` | `642ee04a8d4fd71034eee1be0f25193a37b9eb2a5e61736483192644e0b26061` |
| `src/m1/http/retry_after.py` | `f11d4dc3a60eaf6c14bbd2f9ea0801196e299ab8dd12a2588df21dfb74dcd377` |
| `src/m1/phases/__init__.py` | `8fb645882d059a7101a7538240cdc26d45591fb3c42cc18f548ecebcc0236078` |
| `src/m1/phases/arxiv.py` | `3d3d937d48881f382e87bf4fb9220dd9df0b90ecc48cf1098c4a4da20df19313` |
| `src/m1/phases/audit.py` | `aabf57d2fd5703f416f9169ac2e7ea1c93d9bd400cbc85eb6245ea796a88920f` |
| `src/m1/phases/benchmark_summary.py` | `c1e227b9af5ecdd7c1a497c3d5d64f09ccf7567722b3f740e58b8c3584e8cdfb` |
| `src/m1/phases/checkpoint.py` | `92647570714dd67cd300a2ffe538885f274e8c155c6f041e5353572901e88833` |
| `src/m1/phases/common.py` | `f24976b40bb514edbc0ca8fa8626aa01964ce2055a7e7ed6fbf9a0528aeaf337` |
| `src/m1/phases/s2.py` | `276afd9f812b587d2b6d930eb91fb08d956df678819874680e48cbbcaa174fc6` |
| `src/m1/phases/s2_evidence.py` | `0235937a75da3e4bb3740f4acc8ef9ed9bbfe00bbfef787ec3bb86fc5c139a94` |
| `src/m1/runtime/__init__.py` | `7bdb5dd486122aef20e812de18b6adbdc42b51f1c6b234b52ddb346ffa412033` |
| `src/m1/runtime/batch.py` | `d35b1d618721e4d7cb353d503ba382d08cd746211c7ff1fd7c8c8313447a6b53` |
| `src/m1/runtime/benchmark.py` | `e55475e7467f8681928d52abe00234949273406a9b7c11a08e2fff6169bd5711` |
| `src/m1/runtime/cohort.py` | `5cc8ee893e17a3d51f5102be98ad8e4272a25e62e8cfad592f3aacf9cd17a87f` |
| `src/m1/runtime/cohort_runner.py` | `f19c182430d1943587e4b6fadba7b01643277a48ccf1be2c110229cf56caa38a` |
| `src/m1/runtime/http_metrics.py` | `c30ed5faf5d71c1df8058a1bc107ec8f59e262776b93af4b74ded9e90be3bd74` |
| `src/m1/runtime/measured_run.py` | `10bce51379fd73942b567a0cfb1529674016fe322798eeae45de393a37f43a70` |
| `src/m1/runtime/paper_pipeline.py` | `35c827e947b500edc157bcd4cdc428a821e87baf3ed087a5eda0c03dd49343be` |
| `src/m1/runtime/progress.py` | `ccf3a3c3739d57f2d1ce90b97ec6f162855cf49e0f8204b64d87011cd7ecce9f` |
| `src/m1/runtime/provenance.py` | `322d5aa69dfd033ba79010edfb1e256790585957fa114d578cf854c831c5c6e7` |
| `src/m1/runtime/resources.py` | `9474cdf8188ad329e550515838c5aa8294e32821c966b9414710df912a06e036` |
| `src/m1/runtime/sessions.py` | `9220f8942eb314f506e667d97fb6263f570c5162be6aa28afc38b53f9817d1ec` |
| `src/m1/s2/__init__.py` | `76f860ae03c2b9fca97f1704e2415aa92d46255282adf0cfcb845d04c26ec104` |
| `src/m1/s2/batch.py` | `3d45068b99661f8684aa91b69f0afad2b31deb94cd8969040760d0fbd10a9796` |
| `src/m1/s2/client.py` | `8003303b83d0ba7c3ef17aa669573fd63b34c084888da92176b78a0b74a4d8e8` |
| `src/m1/s2/integration.py` | `eda3b208f754f6f2016634490f62b3a913e01eb1cac40cf8399d745711b63b35` |
| `src/m1/s2/quality.py` | `9f36a3a2da4b18d3b4c9d21df044e83c51b56dd92f2d292e3675786498113cf8` |
| `src/m1/storage/__init__.py` | `92183004e11e60254a7285ccf6f20993205b2d310e715158681c093393c8ee5e` |
| `src/m1/storage/contract.py` | `67d8e775cd3783e6561169f3b848faeb705617921d2ec1d1f534c6c882e25a61` |
| `src/m1/storage/corpus.py` | `9ddbaf0dae5210bb889dba02f1997220e3591c17aa5355329a696bf44d35ab2b` |
| `src/m1/storage/layout.py` | `e6a20c057a712b2d2d9ee5b809c6c1f6ec06290231f935a5987150a1ac4ece5e` |
| `src/m1/storage/safe_io.py` | `8b7021728f156d5347d146994d48548475675f36b5569016d03fb79bf668a014` |
| `src/m1/tables/__init__.py` | `582a4805b15852eadf149084104d31094efa2fe8a7cf65b9f33355b97d6f6fd7` |
| `src/m1/tables/export.py` | `49c0e189e7c00c1b578b7dd5847ca25c048b260026f4c23f0adf2a2a846bf93d` |
| `src/m1/tables/projection.py` | `e2fff90b22c78769643e7c81a4ece55eb5df97d808230b14978cbef5c188f7ee` |
| `src/m1/validation/__init__.py` | `ffd1e278dfed0ca6e15528f6a1ad46f31a580995c1f63e45ee40797bd7a51c99` |
| `src/m1/validation/cohort.py` | `6636495ec8ccb0bb01a540fe7c1a01b27eff3c9a795e21a0764119fda190833d` |
| `src/m1/validation/markdown.py` | `b0088bfc598ef66df611d9790d34239ff369945c07ce081c45a2f74af9868209` |
| `src/m1/validation/models.py` | `0a84f86e6161fa6b1913fe08b6c0c922c8aa2366a79161341b0ecd8bfacfbd3e` |
| `src/m1/validation/paper.py` | `6c833157b767dca15ecc9e920791ee87b88bf57d1ee65da24a315a78d0306356` |
| `src/m1/validation/version.py` | `784f23d8a74bb48b418a1d430923384f31d51b6edeadcc5b7298da4a8ff7751d` |
| `src/m1/validation/withdrawal_classifier.py` | `61cb86c82c6819177bf5fc479e4bfb354f0d5a7c85d63720a73664d9002a82a9` |
| `src/m1/validation/withdrawal_evidence.py` | `a16d47637f021e71cedd37783ce80f52240a006ca2282dd88078f4040511394b` |
| `src/m1_phases.py` | `5a8ce72dae86446f1ed870a33f2c90e5d58585e1c42b2bffc9279f6207900814` |
| `src/m1_workflow.py` | `232054107524123c510120360f12fbdd13dfc9531b9fc875177c886e7dbbdf54` |
| `src/m2/__init__.py` | `d397a3a7aafa914d11941d3ce7533afd825d012ec3b1d9143c3828291f74df9b` |
| `src/m2/_latex_acronyms.py` | `501b3d08caeafe1e15440f30846cddbabfeadf808cf64c69aa338f95dd62cab0` |
| `src/m2/_latex_bibliography.py` | `58bcb11cc69b00c3964a8687db3dbc055377c2849cd5ff68433cc997537709d9` |
| `src/m2/_latex_citations.py` | `9b043297686f3a6fdb9b298e21fe3e31f8f634d3eb1f3fb35c5b06948207babe` |
| `src/m2/_latex_conditionals.py` | `bdf4b60ede0d914a809b4137547635c21ebcacf37934ce33c398073db4748dbd` |
| `src/m2/_latex_declarations.py` | `a0b1314dd37d30e1e0dfffef1439487f6f7a27987fcb6b4a48830713ef59b9a8` |
| `src/m2/_latex_errors.py` | `4d632e30a42ec4600bcf24f5d4f282c966149f07c242af41d99c55fe3e6c7016` |
| `src/m2/_latex_expansion.py` | `ebed7a85f98e39079da43cf4721e47ef1fc3abb3c133d49fcebc9d68b102650e` |
| `src/m2/_latex_includes.py` | `be619d0050b02a4e50747fa80bc5b28f81f99a9edf3e792e94552f214813f9d4` |
| `src/m2/_latex_macros.py` | `b0b93a33d300034ae4c221889f7d33619e14a6f95507a9c3142e36aed7ed5960` |
| `src/m2/_latex_normalization.py` | `cd887255b7b5a80a5d4c720fcdbd203a42284e6c42e5a293fc4e59ad2b3aabc8` |
| `src/m2/_latex_options.py` | `a005b1f24895dec469479d68ec2564acb809c521c4afd23a6b006eb4026fa7a0` |
| `src/m2/_latex_roots.py` | `e57238d293c85dc976d7c96c48d524ecd9bde58be0b78e006dca67872e5ccf7f` |
| `src/m2/_latex_scanner.py` | `b2acac441bd50238e2773218ec97450f9ab09e27be264a4cfc8cb3a687a739bc` |
| `src/m2/_parser_algorithms.py` | `f3f1d34477d1ec812f6f45928e9ec8c5e284fe48a0165e63c7c8edaedfc1ace6` |
| `src/m2/_parser_commands.py` | `4c98e521973a6d9d5f1b54dc6fa84b391f229de782135b925e7b4097da24fc60` |
| `src/m2/_parser_environments.py` | `ec928f1c7f96c132a4e2f957a1d13bf55890129e94ba8bb98f361a2f313a1f20` |
| `src/m2/_parser_formatting.py` | `f03f91982e310eb9998dd2f7394aacc292d9f29aa2f020d5a230fc743f39179b` |
| `src/m2/_parser_frontmatter.py` | `6ebd13cabc9cd69f273638e8c9bc8f14097381345277808a2bc6efcee0a3a2f1` |
| `src/m2/_parser_hierarchy.py` | `1084c73581ea46986a0efe73a4da3c934a0e832ffcf86a3298aea1e26f0a06d6` |
| `src/m2/_parser_inline.py` | `895598a2f9d225928ff8b0e125228b09392a500cddcdb8682f4f60dc3e6b74c5` |
| `src/m2/_parser_layout.py` | `2788af6f957e29d2a2f3645d1893d2634e9c1f24b1ffdafb646f8e64d2f009e6` |
| `src/m2/_parser_lists.py` | `a413e113ebd99ac78accd0f61cde3515ee60c6f83a66675d631584d5e3655279` |
| `src/m2/_parser_specs.py` | `a4a7cbdf4d71f635830920e78b9d3186e091be8449c03debd40f6d49bd63d688` |
| `src/m2/_parser_state.py` | `22b7cae53899a17f30aa7887cabdb137a52099350e8c19437f555d5d0f8bf75b` |
| `src/m2/acronyms.py` | `6b58e1385b2cfca8e8681fbd93806d718c7be343f27ca45dd0883c2e2ca84ff4` |
| `src/m2/artifacts.py` | `837853e866d2ee01661362ca4f1c7eddf2750f663fb47ca280e3ec51d9405be4` |
| `src/m2/bbl_biblatex.py` | `4aadc46f669b3eab7de5e5c9d2ee1dccb61df2cb965c66c57af839d84457199b` |
| `src/m2/bbl_decode.py` | `6fd07ec339851ca7864163a6ca11074a75ca23efb832979324f5c802919575e7` |
| `src/m2/bbl_fields.py` | `bda9486efbdf98921649de87ae3928f5eb667105c156b8e3020c9e2420355e4c` |
| `src/m2/bbl_group_a.py` | `8e2397089b23673532164e445789eef5d20d982bea58dd08182cee9a935563a7` |
| `src/m2/bbl_projection.py` | `6a5108fb2bf4f0b5bcee4e005e14894ba654eb106dbed736ef7bbb0b2ef53b47` |
| `src/m2/bbl_selection.py` | `e24f45d66d24b8eb8bf69cf04fa945b0617993df5c8582bf31d55318be5d7eaf` |
| `src/m2/bbl_static.py` | `e55d4ca6f2960024b75bab6a45c5194729eeb766396a61addfa0b9e2413357c6` |
| `src/m2/bbl_thebibliography.py` | `a37e2783fe874317fabafbb6006758f0523955540f545d82f387aec95afce96a` |
| `src/m2/bibliography.py` | `486852c8f08b2bca673c4012da520f0ecbb64ff9510e61e28cef3f5e87b91cc9` |
| `src/m2/execution.py` | `733697f94626eb871dec7fca4d47508a9d23f9d4d80bae2c84eed079aa3fb738` |
| `src/m2/latex.py` | `eabaa61cb44881de035720b3be5b4d6b2138502d39d8cc5b4c0d036187b418f0` |
| `src/m2/parser.py` | `1a52852d0dfd023dbcdfca7dfb3bc187990d421c651d8ccd1f7540da6d267e08` |
| `src/m2/runner.py` | `1816362eb526f5c215234b5c8bd55d07888a71cfd349691b49d09d5b91be36e5` |
| `src/m3/__init__.py` | `4406cf337d18f949f74f1a047f2af52d146fc98fdf211e8b707265a7e736ac65` |
| `src/m3/analysis.py` | `5314d0faf16995e5865dd2d7da4f7afcbf7dad9766e9a2e1d327114b70df2185` |
| `src/m3/artifacts.py` | `a32042b6b3577ed6787ad7706b367c8181fc59ebb6eff71bb68cc7e4e0021bd2` |
| `src/m3/config.py` | `ea83f9ee66e0c3a83d02979228a141811e93ff125f5bfec369554aba25d6ac6b` |
| `src/m3/data.py` | `abf161d8b6ff06bb9daf6dd4268e288ca0c32b265c7e1066c149a4806db12804` |
| `src/m3/evaluate.py` | `c7b4de3eaaeadf7e4971248c66ae42c16f14f0074ea9f929b73110fe178a0b04` |
| `src/m3/export.py` | `c701745ada3aaa43419ecc8f1e61e75f599df59a721b47c89b5a17e6359e5560` |
| `src/m3/features.py` | `861e8444a6dd5365bc6be6d8e47f36b415c8f3f4a6228d022c2f22caaffdb86b` |
| `src/m3/labels.py` | `8f918da9beae0f54604e08b5a7d44e35c55efd25845f8c863fad8efcb3e5fa7f` |
| `src/m3/model.py` | `f67e4d8f20296187371bb4c1772bab18a2af0598ec2dc5cf07a297e8d85afb35` |
| `src/m3/pipeline.py` | `86addca61766bc8eaea9964d9022ee6f62443719f41948c11f683a554cf059ca` |
| `src/m3/pools.py` | `529ea3f6ebb52f5100df1963837c72f31395176037537f0f052c46569183c195` |
| `src/m3/quality.py` | `467d0b4da7a4ce8e945f517472f3a24cc5eaec599389235cbbb55cbe726d0d9b` |
| `src/m3/release.py` | `d4e16a096c12e1c3bbe0dc5d22caffdc4260c5076f6ae0a92f31678d052142c5` |
| `src/m3/review.py` | `7729cf42157c772f7ae351d43b0a6b02d3271fe6d0b28e9cf89e134aa42ee85c` |
| `src/m3/robustness.py` | `812da543d5e17b87550c9550ed83952f9c0c7307105a044826963da44d4b3ddd` |
| `src/m3/rules.py` | `d55df18286985ef7c15ee02a3fa86a487c8d7cd917ef71e4efab76797b16caec` |
| `src/m3/schemas.py` | `79f01ba02f318cac0c4c6514a213adcc16a51e58e2793fba918823a69d478d53` |
| `src/m3/split.py` | `3c89d5f2f888234db376cfeeb275cd43b726c04c4b5fb83b6576ca158866dd76` |
| `src/m3/text.py` | `ab2fe83b4c8c036f54a070ee1b62e5aaa4184d154eb66557a3d494c9aca06ede` |
| `src/m3/types.py` | `313b902ec9da0051afd26747dba251c587ab101571117ab0df2ea2104a32960d` |
| `src/pilots.py` | `95890fe43e7046706a7291222065d091b12c353bd24f2e98db8bc6b6a79649b6` |
| `notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb` | `28c679a417ac7a7f18f8b0e5bd67040110f39cd5c6271e76a365bb554ade2edc` |
