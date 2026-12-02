# Kiểm kê tham số M1 và kiểm chứng giới hạn an toàn E5

Đối chiếu ngày 02/12/2026, worktree `Arxiv-Project-Group10-m1-structure`, nhánh
`refactor/m1-structure`, HEAD `0eef626`. Notebook ghim runtime
`54e13ad6ef806546e8c720341c5d502f3f306f35` (pin `014ea31`). JOB R đồng bộ kiểm kê theo `src/` hiện tại;
không sửa runtime hoặc pin, không gọi mạng.
Đây là bằng chứng local, không phải phép đo Colab hay CI từ xa.

## Cách đọc bảng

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
| `src/m1/phases/s2.py:486` | In trước mỗi nhóm 10 ID |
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
| notebook.M1_RUNTIME_COMMIT | [notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb:47](../../notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb#L47) | '0eef62656fdbccebff57e34c6df67fbc070859a3' | '0eef62656fdbccebff57e34c6df67fbc070859a3' | SHA | B | notebook và runtime chốt | Đã đối chiếu tĩnh; không thay cấu hình |  | cell 3, dòng code 8. |
| config.S2Settings.reference_strategy | [src/m1/config.py:46](../../src/m1/config.py#L46) | "batch_m1" | "batch_m1" (M1Config mặc định) | chiến lược | C | notebook gọi API pha; src/m1_phases.py:110–180 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E2 | cell 7, dòng code 11; đối chiếu cả override cùng tên trong API. Notebook ghi đè default paginated thành batch_m1; hồ sơ so sánh batch_m1/paginated phải giữ identity, complete, tập ID và pacing có key. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| config.AutoResume429.enabled | [src/m1/config.py:82](../../src/m1/config.py#L82) | True | True (M1Config mặc định; dùng chung pha arXiv và S2) | bool | C | notebook gọi API pha; src/m1_phases.py:110–180 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E4 | cell 7, dòng code 12; đối chiếu cả override cùng tên trong API. Hồ sơ auto-resume S2: True; tối đa 1 lần/cohort, 2 lần/phiên; cooldown U(300,600) s, max với Retry-After; admission cần cooldown+600+30 s. Đếm riêng theo pha/phiên; các dòng con và wrapper ở P thuộc cùng hồ sơ. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| arxiv.MIN_INTERVAL | [src/m1/arxiv/client.py:27](../../src/m1/arxiv/client.py#L27) | 3.0 | 3.0 | giây sau response | A | request/crawling.md:36; Q&A chung câu cuối | Quy tắc bên ngoài được nêu trong đề/brief; đối chiếu code, không đo tối ưu |  | Một khóa dùng chung cho Atom/source/history/Range trong process. |
| arxiv.concurrent_connections | [src/m1/arxiv/client.py:40](../../src/m1/arxiv/client.py#L40) | 1 | 1 | kết nối/process | A | request/crawling.md:36; Q&A 22 | Quy tắc bên ngoài được nêu trong đề/brief; đối chiếu code, không đo tối ưu |  | Lock bao quanh cả read_response; không tạo 10 worker mạng. |
| arxiv_client.golden_ratio_backoff_policy.base_seconds | [src/m1/arxiv/client.py:125](../../src/m1/arxiv/client.py#L125) | 8.0 | 8.0 | giây | C | src/m1/arxiv/client.py: định nghĩa và chuỗi gọi notebook | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E4 | Hồ sơ backoff arXiv: base 8 s, cap 60 s, budget 300 s/lượt run_cohort, attempts 6; min(8*PHI**(k-1),60)+U(0,1), max với Retry-After. Cap/budget/PHI/jitter và các tầng truyền tiếp ghi riêng ở P; không tính thành nhiều thí nghiệm độc lập. fast_production.py:816,837–841. |
| source.MAX_DOWNLOAD_BYTES | [src/m1/arxiv/source.py:18](../../src/m1/arxiv/source.py#L18) | 104857600 (100 MiB) | 104857600 | byte/version | B | src/m1/arxiv/source.py:323; E5 archive_bytes | Đã có E5 trên 24259 số đo archive; max97956212 <104857600; chưa chứng minh tối ưu | E5 | Kiểm Content-Length và streaming; > mới từ chối, = vẫn được nhận. |
| source.MAX_UNPACKED_BYTES | [src/m1/arxiv/source.py:21](../../src/m1/arxiv/source.py#L21) | 1073741824 (1 GiB) | 1073741824 | byte/version | B | src/m1/arxiv/source.py:78; E5 extracted_bytes | Đã có E5 trên 24258 số đo extracted; max374295210 <1073741824; thiếu header/padding gzip-tar | E5 | Cả gzip unpacked stream lẫn tổng member; header/padding tar không nằm trong extracted_bytes. |
| source.MAX_MEMBERS | [src/m1/arxiv/source.py:22](../../src/m1/arxiv/source.py#L22) | 10000 | 10000 | member/archive | B | src/m1/arxiv/source.py:78; E5 source_files_lower_bound | E5 chỉ có cận dưới số file; chưa có bằng chứng số member gồm directory | E5 | TAR/ZIP tính directory; validation chưa có archive_members. |
| source.KEPT_SUFFIXES | [src/m1/arxiv/source.py:23](../../src/m1/arxiv/source.py#L23) | .tex .bib .bbl | .tex .bib .bbl rồi chính sách BBL | đuôi tệp | B | request/crawling.md; src/m1/archive/bbl.py:331 | E5 có kept_bytes và số file; chưa chứng minh danh sách suffix là tối ưu |  | BBL đủ bằng chứng được tách artifact, không mất nguồn. |
| source.path_length | [src/m1/arxiv/source.py:52](../../src/m1/arxiv/source.py#L52) | 4096 | 4096 | ký tự/path | B | src/m1/arxiv/source.py:52 | Guard có trong code; E5 chưa chứng minh ngưỡng này |  | Chưa có phân phối tên trong E5. |
| batch.run_batch.discovery_batch_size | [src/m1/runtime/batch.py:218](../../src/m1/runtime/batch.py#L218) | 1 | 20 | ID/request | C | src/m1/runtime/batch.py: định nghĩa và chuỗi gọi notebook | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E |  | Đại diện lô Atom 20 ID; arxiv_phase.py:541–551 → runner → benchmark_runner → batch → pipeline. API nền mặc định 1 bị ghi đè; cap 20 ở arxiv.batch_ids_cap. Fallback single vẫn chạy khi cần. |
| bbl.MAX_CONVERSION_BYTES | [src/m1/archive/bbl.py:23](../../src/m1/archive/bbl.py#L23) | 20971520 | 20971520 | byte/BBL | B | src/m1/archive/bbl.py:23 | Guard có trong code; E5 chưa chứng minh ngưỡng này |  | E5 chưa ghi size BBL riêng; quá cap giữ nguồn và lý do. |
| fast.COHORT_SIZE | [src/m1/runtime/cohort.py:10](../../src/m1/runtime/cohort.py#L10) | 100 | 100 | vị trí ID/cohort | C | src/m1/phases/arxiv.py:546 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E |  | 50 cohort/thành viên theo dải 5000 vị trí; không phải 100 request. Cohort 100 vị trí ID theo phân công; 50 cohort/thành viên khi COHORT_LIMIT=None. |
| fast_production.FastProductionRunner.__init__.timeout | [src/m1/runtime/cohort_runner.py:38](../../src/m1/runtime/cohort_runner.py#L38) | 30.0 | 30.0 | giây | C | src/fast_production.py: định nghĩa và chuỗi gọi notebook | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E4 | Timeout arXiv 30 s/request được truyền xuyên runner → benchmark → batch → pipeline → client/source/history/Range. S2_DEFAULTS.timeout cũng 30 s/request, áp cho enrichment/metadata/fallback; các dòng ở P giữ vị trí thực thi. Không phải deadline toàn bài/phiên. |
| config.S2Settings.min_interval_seconds | [src/m1/config.py:51](../../src/m1/config.py#L51) | 1.0 | 1.0 | giây | A | request/crawling.md:217; 1 req/s có key | Quy tắc bên ngoài được nêu trong đề/brief; đối chiếu code, không đo tối ưu |  | Luật S2 có key 1 req/s, tính sau response hoàn tất; _s2_request_scope truyền max_requests_per_window=None. Bắt buộc SEMANTIC_SCHOLAR_API_KEY; không áp cửa sổ không key 100/300. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| config.S2Settings.reference_page_limit | [src/m1/config.py:52](../../src/m1/config.py#L52) | 100 | 100 | item/trang | C | src/m1/config.py:52 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E2 | Lô phân trang fallback 100 item/trang, cap endpoint 1000 item/trang; không cắt danh sách để khớp referenceCount. max_pages=1000 là guard B riêng. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| config.S2Settings.max_pages | [src/m1/config.py:53](../../src/m1/config.py#L53) | 1000 | 1000 | trang/collection | B | src/m1/config.py:53 | Guard có trong code; E5 chưa chứng minh ngưỡng này | E2 |  Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| config.S2Settings.backoff_base_seconds | [src/m1/config.py:56](../../src/m1/config.py#L56) | 3.0 | 3.0 | giây | C | src/m1/config.py:56 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E4 | Hồ sơ backoff S2: base 3 s, cap 60 s, max_retry_wait 600 s/lời gọi _request_json, attempts 8; jitter trước cap, max với Retry-After. Pacing/cooldown cũng tiêu wait budget. Cap/budget/attempts ở P thuộc cùng hồ sơ, không phải cấu hình độc lập trong Book. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| config.S2Settings.metadata_batch_size | [src/m1/config.py:47](../../src/m1/config.py#L47) | 50 | 50 (nhánh chỉ thiếu metadata trong batch_m1) | ID/request | C | src/m1/config.py:47 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E2 | M1Config mặc định reference_strategy batch_m1. Metadata batch50 không phải cấu hình chính. Đại diện lô metadata 50 ID: batch_m1 vẫn gọi _fetch_s2_metadata_batch khi references đã complete/not_found nhưng metadata còn thiếu; s2_phase.py:572–601 → dòng 304. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| config.S2Settings.enrichment_batch_size | [src/m1/config.py:48](../../src/m1/config.py#L48) | 100 | 100 | ID/request | C | src/m1/config.py:48 | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E | E2 | M1Config mặc định reference_strategy batch_m1. Metadata batch50 không phải cấu hình chính. Đại diện lô metadata+references 100 ID trong batch_m1; s2_phase.py:94 → s2_batch.fetch_enrichment. Split vẫn tuân cap 500 ID/10 MB. Từ commit M1Config: giá trị nằm trong src/m1/config.py; notebook tạo M1_CONFIG = M1Config() và truyền config=M1_CONFIG cho mọi pha; session.json ghi bản ghi cấu hình. |
| s2_phase._s2_request_scope.max_requests_per_window | [src/m1/phases/s2.py:62](../../src/m1/phases/s2.py#L62) | RateLimiter mặc định None; pha có key truyền None | None | request/cửa sổ (tắt cửa sổ không key) | A | request/crawling.md:217; s2_phase.py:68–70,766,805; notebook bắt buộc SEMANTIC_SCHOLAR_API_KEY | Cấu hình bắt buộc có key đã đối chiếu code; không phải tham số tối ưu | Luật S2 có key là 1 req/s; không thử bỏ key hoặc hạ dưới luật. | Một limiter có key dùng xuyên cohort/auto-resume; min_interval=1.0 s sau response. _process_s2_cohort bắt buộc request scope đã xác thực; không còn fallback tạo limiter tại cohort. RateLimiter và DEFAULT_LIMITER mặc định không bật cửa sổ. |
| s2.MAX_RESPONSE_BYTES | [src/m1/s2/client.py:33](../../src/m1/s2/client.py#L33) | 10000000 (10 MB) | 10000000 | byte/response | A | BRIEF_D.md mục 3; docs/guides/semantic_scholar.md:138 | Quy tắc bên ngoài được nêu trong đề/brief; đối chiếu code, không đo tối ưu | E2 | E5: chưa có bằng chứng; 10 MB khác 10 MiB. |
| semantic_scholar.RateLimiter.__init__.window_seconds | [src/m1/s2/client.py:76](../../src/m1/s2/client.py#L76) | 300.0 | 300.0 được lưu; không áp cửa sổ vì max_requests_per_window=None | giây/cửa sổ | A | request/crawling.md:217: 100 req/300 s không key | Default đã đối chiếu src hiện tại; cửa sổ không bật trong luồng notebook có key | Notebook bắt buộc API key; cấu hình pacing tuân theo luật S2. | RateLimiter mặc định max_requests_per_window=None; chỉ bật cửa sổ khi bên gọi đặt giới hạn cụ thể. window_seconds=300.0 vẫn được lưu nhưng không ràng buộc request khi cửa sổ tắt. Pha có key truyền None tường minh và dùng pacing 1 req/s; cờ no mô tả default cửa sổ không được áp dụng. |
| semantic_scholar.RateLimiter.__init__.max_requests_per_window | [src/m1/s2/client.py:77](../../src/m1/s2/client.py#L77) | None | None (pha có key truyền tường minh; trùng default) | request/cửa sổ | A | request/crawling.md:217: 100 req/300 s không key | Default đã đối chiếu src hiện tại; cửa sổ không bật trong luồng notebook có key | Notebook bắt buộc API key; cấu hình pacing tuân theo luật S2. | RateLimiter mặc định max_requests_per_window=None; chỉ bật cửa sổ khi bên gọi đặt giới hạn cụ thể. window_seconds=300.0 vẫn được lưu nhưng không ràng buộc request khi cửa sổ tắt. Pha có key truyền None tường minh và dùng pacing 1 req/s; cờ no mô tả default cửa sổ không được áp dụng. |
| s2.identity_title_min_length | [src/m1/s2/client.py:326](../../src/m1/s2/client.py#L326) | 10 | 10 | ký tự khóa tiêu đề | B | src/m1/s2/client.py:326,384 | Guard có trong code; E5 chưa chứng minh ngưỡng này |  | Alias cần tiêu đề chuẩn hóa bằng nhau và ít nhất 1 họ chung; chưa hiệu chuẩn ngưỡng bằng E5. |
| s2.IDENTITY_CONFLICT_MAX_SIMILARITY | [src/m1/s2/client.py:346](../../src/m1/s2/client.py#L346) | 0.5 | 0.5 | SequenceMatcher ratio | B | src/m1/s2/client.py:383–385 | Guard có trong code; E5 chưa chứng minh ngưỡng này |  | So ratio đã round 4 chữ số; <0.5 là foreign; các ID khác còn lại vẫn other/not_found. |
| s2.batch_maximum | [src/m1/s2/client.py:626](../../src/m1/s2/client.py#L626) | 500 | batch 100 nằm dưới cap 500 | ID/request | A | BRIEF_D.md mục 3; docs/guides/semantic_scholar.md:82 | Quy tắc bên ngoài được nêu trong đề/brief; đối chiếu code, không đo tối ưu | E2 | s2_batch.py:82 có cùng cap, không bắt buộc dùng 500. |
| session_evidence.SessionBudget.__init__.seconds | [src/m1/runtime/sessions.py:25](../../src/m1/runtime/sessions.py#L25) | 10 * 60 * 60 | 10 * 60 * 60 | giây | C | src/m1/runtime/sessions.py: định nghĩa và chuỗi gọi notebook | Giá trị có hiệu lực đã đối chiếu code/notebook; chưa chứng minh tối ưu, chờ JOB E |  | 10 giờ = 36000 s; ngân sách mềm, kiểm giữa bài/cohort; tính cả retry/delay theo Q&A 13. Ngân sách mềm 36.000 s cho từng pha arXiv/S2/validation; kiểm giữa bài/cohort, tính cả retry/delay. Không thử giảm scope để báo runtime tốt hơn; Normalization không có budget riêng 10 giờ. |

## Phụ lục — kiểm kê đầy đủ

Bảng 230 dòng được giữ trong [m1_parameters.csv](m1_parameters.csv);
không lặp lại trong phần chính của báo cáo. Phân bố sau khi đối chiếu:

| Nhóm | Số dòng | Số key |
| --- | ---: | ---: |
| A | 17 | 8 |
| B | 37 | 10 |
| C | 11 | 11 |
| P | 145 | 0 |
| N | 20 | 0 |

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
| `src/archive_validation.py` | `df724d659330771c9739316f6c3d41d49922c8261ca220974cd603c1d7b7f559` |
| `src/arxiv_client.py` | `589b2fa0ff4d0ae579bd5c7836678aaaf0b0264ed2aa6051d269fba4ddc1ec2d` |
| `src/arxiv_discovery.py` | `7c9a6cdbdd0e03495d790c809803fae44c50a6c57bc7ad69ec677b16b787c851` |
| `src/arxiv_history.py` | `eed8cce64054605810da68077e07c612d5badebb6842b8f2861f2433d8a9fcba` |
| `src/arxiv_source.py` | `73e968a51658e196d3a2aca739373a751febc64fa5b41daa93f9ad93d2911c2e` |
| `src/arxiv_version_page.py` | `002dda29212c02fabd6b7d49e5a60f566f55459617e142b39cb077e612cd75b9` |
| `src/batch.py` | `12da9ad1092f0eb4183fffd232a622ee727144044b887f36e6268eacdb4d68da` |
| `src/bbl_handling.py` | `176858067328a619e91d589937197e42d4fb2d65c57b07c2aeca4dbbdc63068d` |
| `src/benchmark.py` | `33ed38538a0404ed8d7f1713effcae26bb449e4ab0bb83a16d0f7732f82e1b6d` |
| `src/benchmark_metrics.py` | `5a0780ac127e2b42cda65bf1dedd15bddc477f2b565de4b2f2bd9049b1ee25e5` |
| `src/benchmark_runner.py` | `5440ab781905ebf220f8aa0d6345c82cf132dff2b9be82aff6b0302aa4dd22bf` |
| `src/export.py` | `1c35914656096f0d0e9a43b97544a367be3c9e56a803e8d643ffa6b267179c8e` |
| `src/fast_production.py` | `d68c96059389261988f73a277cfbbf61edc01d4842a1e08a5e1d89cf34b5c79b` |
| `src/http_metrics.py` | `d1350936fa2020210f35c6113b2e402e383ae2985332398dfeb96eabdf51c922` |
| `src/id_ranges.py` | `15735bfda15da9c04d20085b5adc651cc214ea3b9f452737c4192a3c411104e6` |
| `src/kaggle_candidates.py` | `39a6b620887c0a5cf337b7addb9d6491166c82e847ea2b4501d70cb2dbac0088` |
| `src/kaggle_discovery.py` | `2f3628146e6115bed1efcf7bb904eb4e78142b5e2d1353fc2eb1f5eec7523deb` |
| `src/local_config.py` | `207f382e9beef221c48016a28a48d4a2e865d2a49c1492a8d5f69e0f6b11ad23` |
| `src/m1/__init__.py` | `df2fd6189f42962f01b08a0ac81ed30461f42ea3f5dfa0a882f8620bca0efac8` |
| `src/m1/archive/__init__.py` | `7a2e500e3c7e365e535bfbf568718c109a84941141868ce296f24063acc1a96e` |
| `src/m1/archive/backup.py` | `552fa257f8f8f5ca2bbc01599f20e62adde9cbb0d998fc7f0c70b61746442ee8` |
| `src/m1/archive/bbl.py` | `e5e43e54f9a20d486fd30467ef9a6c64961383de952520877725db7d1f7d0e2c` |
| `src/m1/archive/errors.py` | `cccb8131bcc9f8adefd8eedb0dc156405e1908a7667c6557d70ad851578a9c2b` |
| `src/m1/archive/handoff.py` | `e4169213dfd1f9e8eb35ad701bf3452be386703d8aac17fa1ce79a744b65f590` |
| `src/m1/archive/inventory.py` | `02136dfd70d93e48a4142fc42072e5360827c40bee6d67f0fd249e1075d67273` |
| `src/m1/archive/restore.py` | `0ccd09e8ff402328d347d8de15001590595fbaa794ce2721f68a62c184c1fca9` |
| `src/m1/archive/sidecars.py` | `1f722b53ae251a4de2d375e7ce947c50a1850969061e59f00a929d1219cf5a5c` |
| `src/m1/arxiv/__init__.py` | `ea10a8709b87d3b31204e426590fea08b492822d852c4c56e178ba221bfd79e8` |
| `src/m1/arxiv/client.py` | `6ea0fe123d9b3b6842cbd69dd9559950135ea4f8dfc0365cf618a1f87b4f9fea` |
| `src/m1/arxiv/dates.py` | `ce592fa5f57bb03618026b1d0b22a1edc75c507eb71c822dff7ed184faa50fdc` |
| `src/m1/arxiv/discovery.py` | `248e2467adb11aae58994350c41092d2105c8ce57df2e0cecb198ce332c7dcc0` |
| `src/m1/arxiv/history.py` | `4fa07206b33f1b1aaceb03c1a8b592f1294f5f52014a378366b6ef78503c5aee` |
| `src/m1/arxiv/kaggle_candidates.py` | `be812d3138ad6d1762ef08539768120e5db23748b693d3980d035802a5faf18a` |
| `src/m1/arxiv/kaggle_discovery.py` | `dd34e2cd9dcf8b612eff1a863b4444ea6cc54cfb2f8c4c294329c678e039c9dd` |
| `src/m1/arxiv/source.py` | `af1a0d07e4f7ccd7309b18dbc0e87a203e7839fb24e106cb7767cd9001e41224` |
| `src/m1/arxiv/version_page.py` | `16527b519a7e2073afdff05e319901ccaef3031cc6544b5db8b3ce0d0bedaf73` |
| `src/m1/config.py` | `862b7d38c6a9667d2f607446c19fe893d945f9c004272a534ea30ad16087130b` |
| `src/m1/phases/__init__.py` | `8fb645882d059a7101a7538240cdc26d45591fb3c42cc18f548ecebcc0236078` |
| `src/m1/phases/arxiv.py` | `1ca53ab96c74b67b1ab05d3904aa94166c9463e94e09b45b55cd1525f926ab9a` |
| `src/m1/phases/audit.py` | `c88643f66c0c45bc5daa67020b5842f29ab728901ed0c09aed436d0f497a458c` |
| `src/m1/phases/benchmark_summary.py` | `2779b63882cc39f319676bfcdbee08bc32b2857ed1fde7255e79f25b5cc7a02e` |
| `src/m1/phases/checkpoint.py` | `9db92fe1caf2e7a007ac61bbb37d78ae8a277cd6f81b793b9d64addc24be4629` |
| `src/m1/phases/common.py` | `eb041f27d4501aaf948f002a3ed9931082942db79df36e9ec014b888690aa6b7` |
| `src/m1/phases/s2.py` | `13522579049ca795775ce3ef1355d82297cc9f475ccccb618fd1e00130cb49d4` |
| `src/m1/phases/s2_evidence.py` | `9054cdfcb9768714bee469aaec666bf22a9695cf4af249bc2f6fb422c9678497` |
| `src/m1/reporting/__init__.py` | `e8b2bd1751b4da26a9949b113270380272f77036e27970f3ac72efe0061cce71` |
| `src/m1/reporting/render.py` | `5c35df4f7cd0f3b08f12a17176fa9aacd0aeb220efbbf1b396f48025eb21ce1b` |
| `src/m1/reporting/statistics.py` | `5c3f0faecf06c21df2cbf168148911018a733c01e828b76fa28b427fd57c0e9f` |
| `src/m1/runtime/__init__.py` | `7bdb5dd486122aef20e812de18b6adbdc42b51f1c6b234b52ddb346ffa412033` |
| `src/m1/runtime/batch.py` | `91f76795e1ca1c7af51a6ec6dcdbd9922262856324823d609b930ecfa589713d` |
| `src/m1/runtime/benchmark.py` | `2972f28ccb25fa4796910a07995988ddb1d12e1630a4d05c7888e5353579c34e` |
| `src/m1/runtime/cohort.py` | `458add7b4dbb7cf1c2947c392d7c3b6cbe98d815c6d52c0692b15cedd5b90a5f` |
| `src/m1/runtime/cohort_runner.py` | `5508c0289159a38eb8e538c0680541e5825d2f0ad15db9bc775ae939ee20a773` |
| `src/m1/runtime/http_metrics.py` | `0abcfbcdd390d015066a9a057e7b833957b38d1d8ac264a39eb59b28001625cb` |
| `src/m1/runtime/measured_run.py` | `80f82989ca59346b5209dffab277a0f0035fb6db648b5f2f61a8d1f7aa2705ad` |
| `src/m1/runtime/paper_pipeline.py` | `264969a1d1ed856bc315eb8646fe1c81a7cbbd35dd05a5405d1900fd5941eb0a` |
| `src/m1/runtime/progress.py` | `4d088bcd62e275004b73e862a47bddb44f7154c7f1fac34331c5f0209728a545` |
| `src/m1/runtime/provenance.py` | `322d5aa69dfd033ba79010edfb1e256790585957fa114d578cf854c831c5c6e7` |
| `src/m1/runtime/resources.py` | `021c258f9d0370a760801d4417f752ab69d0dd433e6d8acbc6e9e5eece44e3df` |
| `src/m1/runtime/sessions.py` | `7d6b28d87df51dd0c19be526f4293e16a57ae853474c84050e2238ff8469485a` |
| `src/m1/s2/__init__.py` | `76f860ae03c2b9fca97f1704e2415aa92d46255282adf0cfcb845d04c26ec104` |
| `src/m1/s2/batch.py` | `8bb57f47d3ea3c45de535ec982a3c578c3adb546bcdc9b79efdc50768c9196b4` |
| `src/m1/s2/client.py` | `edf3862fd3994a577c51d04db91df946d34847da5dcf25d61f5c3d1bd48c029b` |
| `src/m1/s2/dates.py` | `c400cfa912aabc62a57195075a3670989f5f989ee5a86c5a459c8cca763696bc` |
| `src/m1/s2/integration.py` | `c25d6bb9a78be606a2b031d873fdb0e30e5b3b1ac1e467cb8ccdd586e6d8da56` |
| `src/m1/s2/quality.py` | `040e049bdcb247e32dd6b617925fe616bbfa15a2d780a5373424d886013b5390` |
| `src/m1/storage/__init__.py` | `92183004e11e60254a7285ccf6f20993205b2d310e715158681c093393c8ee5e` |
| `src/m1/storage/contract.py` | `a4ec88a19ec6b0daa8c80f72b7d40d3790dd9a5a84a010b147ca471e571f3887` |
| `src/m1/storage/corpus.py` | `a41e2e44da9d89529460e886c081e711e6ab2d72564dd164d82a6790cf27bdfe` |
| `src/m1/storage/layout.py` | `e6a20c057a712b2d2d9ee5b809c6c1f6ec06290231f935a5987150a1ac4ece5e` |
| `src/m1/storage/safe_io.py` | `b391f6bd061ff145bed0c7b6fef2c704fdc8e41709cd726257e47a78c5c74fee` |
| `src/m1/tables/__init__.py` | `582a4805b15852eadf149084104d31094efa2fe8a7cf65b9f33355b97d6f6fd7` |
| `src/m1/tables/export.py` | `a4e2cf556e88703acf6973f9648657acd69baf5aa7881bc9bc04ee2adc7a9d53` |
| `src/m1/tables/projection.py` | `505b65c428d5c8c6747ce879c68dd3de0eab45219b2c8454780e1a38e5335e14` |
| `src/m1/validation/__init__.py` | `ffd1e278dfed0ca6e15528f6a1ad46f31a580995c1f63e45ee40797bd7a51c99` |
| `src/m1/validation/cohort.py` | `d6d9bc3057aed9916a23e4634324dd6a08f193b819f6f29dea4c5e2eeac298e6` |
| `src/m1/validation/markdown.py` | `72fa182837c5e5ce930ca61e7606492a856b9997be183bd8e7adc1e52c147797` |
| `src/m1/validation/models.py` | `fef0196704c67a61d215fdf57e627bf01de45e950da3817be4dd8055bbdcd634` |
| `src/m1/validation/paper.py` | `62f27c6676947d81750adf1a1d72343a3f05a5a85e3d771e65a7133fd3ae0bc3` |
| `src/m1/validation/version.py` | `82911d6a1ddb825d980f9c4deba380e2268afae6492ac3d71ce66e91504476ff` |
| `src/m1/validation/withdrawal_classifier.py` | `53d69804b4e936d21b0ef0730fe5ab2c0ea56319143c1e68a7a35eb46b029d65` |
| `src/m1/validation/withdrawal_evidence.py` | `907701489251e7bc53084655148a9047e3d15cbcbf7b80fe10fe3614511b417e` |
| `src/m1/validation/withdrawn.py` | `251d1033a4a72e8570f9b77099405f35d90404003f307deafcabb3268c1efe58` |
| `src/m1_phase_modules/__init__.py` | `0403e90223d78ee191693dddbe79d71cbc05979b0339e0b4969e1e491011e43a` |
| `src/m1_phase_modules/arxiv_phase.py` | `53c901bd8d354401220cc23aaf4c90a81e10d643716c6b5b508250e91686c357` |
| `src/m1_phase_modules/audit_phase.py` | `73be3cc6cb3cce5b58e873382ef688d6ee943b6a150d3c2f2c1c4b382c7a517b` |
| `src/m1_phase_modules/benchmark_summary.py` | `ffb8e32eb0919a99f4d3d112980bd88337089997f4f9b6e2067a20f3ce5b0234` |
| `src/m1_phase_modules/checkpoint.py` | `edd5644077aeb3b3facff12d5b08e6ec0c7e0fbcae07df296b30bccbc6e9df52` |
| `src/m1_phase_modules/common.py` | `c7db35945302d602654890a46b9e64560b42d9e25fb7d77f43fb355bef3f00cb` |
| `src/m1_phase_modules/s2_evidence.py` | `2e44d966d9b082e20b119ffcd0281d00b80a10430bf20bbfda31499dcc9a2d6c` |
| `src/m1_phase_modules/s2_phase.py` | `f29605d99e9ee88a8252aa7216ba6ac064ce6c9f41896bcc9252cb5e77450e4c` |
| `src/m1_phases.py` | `4aeff111272abce01c7df55f95a7720bd5a5a0b16ea369a1bae94f26fa8021b6` |
| `src/m1_tables.py` | `e30b0d549d4dfd1a06c61ca9ce227f3008f2a999fcda660061c4f3ee7acc7fc9` |
| `src/m1_workflow.py` | `232054107524123c510120360f12fbdd13dfc9531b9fc875177c886e7dbbdf54` |
| `src/pilots.py` | `343459df194c2785ee6b24b56969b5a43bbae0a5bd49fc5029822ebdc97acdbb` |
| `src/pipeline.py` | `5120a514e8959680269407167b7086c565d717d12c805bf9ef83c13267a349a5` |
| `src/reference_dates.py` | `f30e838a6d2c719317604a39c6fa2c068bba86122d3ea8f5e9b74561fdc8af79` |
| `src/reporting.py` | `68fbdb5270ffdcef3d8c4a2d319039db713228b0054ffe80b84544288402466f` |
| `src/s2_batch.py` | `4c61c97ef3cd827f892bfed6d1e8e4aa1d1940a65fb91373fb27601aa6165e38` |
| `src/s2_integration.py` | `ed981fc07508f1ee9e0675904632a144de2a8b86f613e454f44ab855820256e6` |
| `src/s2_quality.py` | `ae9e6c111a81dc3983d9da5b7132bb0edd9e611286c85db6095256cf94d4f030` |
| `src/semantic_scholar.py` | `70745a81750645af5f127ea1f3b3bc28b739bbc1f0606ab46c879cd7b1798622` |
| `src/session_evidence.py` | `1456a6ff84bf54db25a790b052aa1e0813b9fda8201039df440e9a4e95d08f5b` |
| `src/storage.py` | `953aa8cb0e651c241c2d4c11193d834f8e8e30853892692b247a02afc2c2a9c1` |
| `src/storage_integrity.py` | `26bea98489f35827836185fb513c14a5d9b13f282a6da9011b1de49c233a54d2` |
| `src/withdrawal_classifier.py` | `1525f41b9dc79ffe0d09eaaef9a8d6b321ae91a95249add72d3db008b7d46ad7` |
| `src/withdrawal_evidence.py` | `a4c7daceebbc824fcf56e203b05e7ec9b70efcb2d1007c10d93272e20bad20f0` |
| `notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb` | `98dcd8a8a65c0b314af8779b56c92e7f4b62c0e8ce82cbcce9b053f6d0cfadf8` |
