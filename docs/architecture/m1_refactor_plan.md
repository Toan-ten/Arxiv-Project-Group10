# Kế hoạch tổ chức lại M1

## Mốc và giới hạn

S0 khảo sát cây `27e79b6` trên `refactor/m1-structure`, có runtime `462c691fa9e593b7a57f3c5a338e6c999e2f0079`. Đây là runtime sau đợt dọn mã, kế thừa chính sách của runtime chốt `54e13ad`; không lấy `54e13ad` làm golden thay cho cây hiện tại. S0 chỉ thêm test, golden và tài liệu; không sửa `src/`, không đổi pin notebook, không gọi mạng, không commit/push.

Mỗi bước S1 trở đi phải giữ nguyên corpus, manifest, checkpoint, checksum, bảng, báo cáo, ngoại lệ, thứ tự ghi và log notebook. Giữ chữ ký và import path của `m1_workflow`, `m1_phases`, kể cả binding dùng để monkeypatch. Giữ `contract_version`, `rules_version`, `source-extract-v2`, `bbl-exception-v1`, `html-submission-v1`, `zip-signature-v1`, các quy tắc `s2_*_record_v1`, `m1-tables-v3` và `m1-validation-v2`.

## Phụ thuộc hiện tại

[Đồ thị đầy đủ](m1_dependencies.json) liệt kê cạnh module → module từ AST, gồm cả import trong hàm và nhánh điều kiện. Bảng ở cuối tài liệu là bản dễ đọc của cùng đồ thị. Sơ đồ dưới đây rút gọn đường chạy notebook:

```mermaid
flowchart TD
    W[m1_workflow] --> P[m1_phases]
    P --> AP[m1_phase_modules.arxiv_phase]
    P --> SP[m1_phase_modules.s2_phase]
    P --> AU[m1_phase_modules.audit_phase]
    AP --> F[fast_production]
    F --> BR[benchmark_runner]
    BR --> B[batch]
    B --> PL[pipeline]
    PL --> AC[arxiv_client / arxiv_discovery]
    PL --> AS[arxiv_source]
    PL --> AH[arxiv_history / kaggle_candidates]
    PL --> ST[storage]
    SP --> SB[s2_batch / semantic_scholar]
    SP --> SE[s2_evidence / s2_integration]
    AU --> SI[storage_integrity]
    AU --> T[m1_tables / export]
    AU --> F
    AS --> BB[bbl_handling]
    F --> SI
    BR --> R[reporting]
    AP --> OBS[session_evidence / benchmark_metrics]
    SP --> OBS
    AU --> OBS
```

AST phát hiện hai thành phần liên thông mạnh:

- `arxiv_history ↔ kaggle_candidates`: phối hợp lịch sử có provenance Kaggle và xác nhận arXiv.
- `arxiv_source`, `bbl_handling`, `storage`, `storage_integrity`: extraction gọi chính sách BBL; BBL dùng storage; storage gọi audit cục bộ; audit cần storage và kiểm source/BBL.

Đây là vòng phụ thuộc tĩnh, không đồng nghĩa import-time đang lỗi: nhiều cạnh nằm trong hàm để trì hoãn import. Không thay toàn bộ import cục bộ thành import đầu module trong một bước. Không đưa phụ thuộc mới từ module miền về wrapper công khai.

## Trách nhiệm và điểm khó đọc

Số dòng tính từ cây S0 bằng `wc -l`; kích thước chỉ giúp chọn ranh giới, không phải lý do tự thân để tách.

| Module | Dòng | Trách nhiệm hiện tại và vấn đề |
|---|---:|---|
| `storage_integrity` | 2.774 | Kiểu kết quả/mã vi phạm, an toàn filesystem, hash, audit version/paper/cohort, Markdown, sửa bằng chứng withdrawn. Kiểm một version chiếm phần lớn module; đọc/kiểm/sửa nằm gần nhau. |
| `fast_production` | 1.946 | Phạm vi cohort, kiểm payload archive, orphan tmp, đếm trạng thái, chọn batch, chạy production, backup, archive BBL, restore có rollback, reconcile và handoff. `FastProductionRunner` giữ quá nhiều trách nhiệm; filesystem và điều phối đan xen. |
| `reporting` | 1.408 | Đối chiếu độc lập, thống kê corpus/source/S2/BBL, tính tỷ lệ, Markdown và JSON. Bộ tính số liệu và trình bày dùng chung module lớn. |
| `storage` | 1.167 | Hợp đồng/trạng thái/ngoại lệ, validate metadata/manifest/reference, ghi atomic, lifecycle và resume. Ràng buộc giữa file khiến việc tách writer khỏi validation dễ đổi thứ tự ghi. |
| `pipeline` | 882 | Điều phối từng bài, discovery/cache/Kaggle, source, history, S2 cũ, checkpoint và progress. Không thay bằng luồng pha notebook khi chưa chứng minh tương đương. |
| `batch` | 410 | Selection, định nghĩa batch, lock, attempt/log, resume và callback quanh pipeline. |
| `benchmark_runner` | 851 | Kiểm lịch sử benchmark, ghi attempt bất biến, đo tài nguyên, gọi batch, tính báo cáo. Tên dễ gây hiểu nhầm: đây còn là đường production mà `FastProductionRunner.run_cohort()` gọi, không phải mã thử nghiệm có thể bỏ. |
| `semantic_scholar` | 994 | Limiter/retry/HTTP, schema response, quyết định identity, metadata và references phân trang. Chính sách identity ảnh hưởng cả batch lẫn resume và kiểm evidence đã lưu. |
| `m1_phase_modules.s2_phase` | 1.043 | Cache corpus/evidence, batch metadata/enrichment, fallback, checkpoint, ngân sách, auto-resume 429, quality và log. Tách transport thuần trước khi tách state machine. |
| `m1_phase_modules.arxiv_phase` | 817 | Kaggle bắt buộc, provenance, phase checkpoint, cohort, budget, 429 và log. |
| `m1_phase_modules.audit_phase` | 644 | Validation, fingerprint, working tables, blockers và official export. Official export tự gọi lại validation và normalization; giữ nguyên số lần gọi và log. |
| `m1_phases` / `m1_workflow` | 276 / 25 | Facade và wrapper tương thích, còn giữ binding để monkeypatch; thêm nhiều lớp chuyển tiếp có thể vô tình làm patch mất hiệu lực. |

## Cấu trúc đích

Chọn gói con `src/m1/` theo miền, di chuyển từng phần lá và giữ module cũ làm shim. Cách này tạo chỗ rõ cho trách nhiệm mới mà không cần đổi import của M2/M3. Không làm một lần chuyển hàng loạt. Không ép gói mới phải được dùng ngay nếu một vòng phụ thuộc chưa tách an toàn.

```text
src/m1/
  arxiv/       # discovery, history, Kaggle; HTTP limiter arXiv dùng chung
  s2/          # transport, identity, metadata, references, quality
  storage/     # contract, safe_io, repository/lifecycle
  archive/     # inventory, payload audit, backup, restore, BBL archive
  validation/  # result models, version/paper/cohort audit, withdrawn reconcile
  tables/      # projection, validation, Parquet/shard export
  reporting/   # reconciliation, statistics, renderers
  runtime/     # batch attempts, đo phiên, cohort runner
```

`src/m1_phase_modules/` giữ vị trí hiện tại trong các bước đầu. Chỉ xem xét chuyển phần điều phối vào `src/m1/runtime/phases/` ở bước cuối, khi mọi ranh giới lá đã ổn định. `__init__.py` mới không import cả cây; tránh tạo vòng import qua re-export tự động.

| Cũ | Đích đề xuất | Cách giữ tương thích |
|---|---|---|
| `id_ranges`, `pilots`, `local_config` | Giữ nguyên ở S1–Sn | Đầu mối dùng chung M1/M2/M3, không có lợi ích đủ rõ để chuyển. |
| `storage` | `m1/storage/{contract,safe_io,repository}.py` | Re-export cùng object ngoại lệ/hằng; giữ `CorpusStorage` và hook ghi tại module cũ tới khi có adapter chứng minh patch còn hiệu lực. |
| `storage_integrity` | `m1/validation/{models,version,paper,cohort,withdrawn}.py`, `m1/storage/safe_io.py` | Re-export cả helper private đang được import; chuyển renderer riêng. |
| `arxiv_source`, `bbl_handling` | `m1/arxiv/source.py`, `m1/archive/bbl.py` | Giữ binding HTTP, giới hạn và hàm chính sách cũ; test patch phải tác động provider thực. |
| `arxiv_client`, `arxiv_discovery`, `arxiv_history`, `arxiv_version_page`, `kaggle_candidates`, `kaggle_discovery` | `m1/arxiv/{http,discovery,history,withdrawal,kaggle,index}.py` | Không nhân đôi limiter/cache; giữ module cũ và hook `_opener`. |
| `semantic_scholar`, `s2_batch`, `s2_integration`, `s2_quality` | `m1/s2/{transport,identity,metadata,references,batch,integration,quality}.py` | Một limiter dùng chung; hàm identity kiểm evidence cũ dùng cùng rules. |
| `fast_production` | `m1/archive/{inventory,backup,restore,bbl}.py`, `m1/runtime/cohort.py` | Giữ `FastProductionRunner` và `verify_cohort_handoff` ở facade cũ; không đổi method signature/rollback. |
| `pipeline`, `batch`, `benchmark_runner` | `m1/runtime/{paper,batch,attempts,measured_run}.py` | Giữ các API cũ và callback; tên nội bộ mới làm rõ đường production. |
| `benchmark`, `benchmark_metrics`, `http_metrics`, `session_evidence` | `m1/runtime/{benchmark,resources,http_metrics,sessions}.py` | Không đổi sampling, mẫu số, ngân sách hay format observation. |
| `m1_tables`, `export` | `m1/tables/{projection,validation,parquet}.py` | Giữ schema, thứ tự dòng, shard, checksum và tên file. |
| `reporting` | `m1/reporting/{reconciliation,statistics,markdown,json}.py` | Không thay phép đối chiếu độc lập bằng số liệu pipeline tự khai. |
| `archive_validation`, `reference_dates`, `withdrawal_classifier`, `withdrawal_evidence` | `m1/archive/validation.py`, `m1/s2/dates.py`, `m1/validation/{withdrawal_classifier,withdrawal_evidence}.py` | Chỉ chuyển khi test chứng minh có caller; không tự đưa reference-date enrichment vào normalization. |
| `m1_phases`, `m1_workflow`, `m1_phase_modules/*` | Giữ facade; nội bộ pha chuyển sau cùng nếu cần | Wrapper phân giải dependency tại lúc gọi; giữ chữ ký, exception và monkeypatch bindings. |

Shim phải bảo toàn identity (`OldError is NewError`), mutable singleton và monkeypatch. Re-export hàm đơn thuần không đủ nếu hàm đã giữ global binding ở module mới. Khi gặp trường hợp này, giữ wrapper nhận dependency ở thời điểm gọi hoặc hoãn di chuyển; không sửa test để bỏ hook cũ.

## Trình tự S1–S9

Mỗi bước là một thay đổi độc lập, không trộn sửa hành vi. Cuối từng bước chạy **full suite + golden hai lần + compileall + diff check**; nếu golden đổi ngoài chính sách môi trường đã nêu thì dừng tìm nguyên nhân, không sinh lại golden để hợp thức hóa diff. Không chuyển tiếp khi bước trước chưa xanh.

| Bước | Phạm vi | Điều kiện bổ sung |
|---|---|---|
| S1 | Tách kiểu kết quả/mã vi phạm integrity và renderer thuần | Giữ object identity/dataclass fields/to_dict; chưa đụng I/O. |
| S2 | Tách safe I/O và hash dùng chung, từng helper | Giữ O_NOFOLLOW, nlink, ngoại lệ, thứ tự kiểm; chạy các ca symlink/hardlink/traversal. |
| S3 | Tách audit version → paper → cohort và withdrawn reconcile | Làm từng commit nhỏ theo hướng lá trước; giữ tên và nội dung vi phạm, phân biệt read-only với sửa evidence. |
| S4 | Tách archive inventory/payload audit, rồi backup/BBL, cuối cùng restore/reconcile | Chạy interruption/kill/rollback, tmp PID, archive conflict; không đổi thời điểm replace/manifest. |
| S5 | Tách S2 identity/schema thuần, rồi transport, metadata/reference collectors | Giữ singleton limiter, retry budget, 429/403, fallback, continuation và rules identity. |
| S6 | Tách reporting reconciliation, statistics, renderer; tách projection/Parquet | Giữ số đếm/tập nền, null khi mẫu số 0, không gộp RAM peak, giữ thứ tự shard. |
| S7 | Tách arXiv/Kaggle/extraction theo ranh giới đã có | Phá vòng bằng contract lá hoặc dependency truyền vào; giữ raw bytes và BBL artifact. |
| S8 | Tách `FastProductionRunner` điều phối khỏi archive; làm rõ measured production run | Giữ thứ tự pipeline → batch → attempt/report, callback, backup và restore. |
| S9 | Gọn điều phối pha và facade cuối cùng | Chạy import-compat M2/M3, signature/monkeypatch tests; giữ log notebook và số lần validation/normalization của official export. |

S1–S9 giữ shim; đợt dọn sau (bảng "Đợt kiểm toán M1, 02–03/12/2026") đã chuyển mọi caller và xóa shim.

## Tiến độ thực hiện

| Bước | Trạng thái | Kết quả |
|---|---|---|
| S1–S3 | Đã làm | `storage_integrity.py` (2.774 dòng) tách thành `src/m1/validation/{models,version,paper,cohort,markdown,withdrawn}.py` và `src/m1/storage/safe_io.py`; module cũ là shim re-export cùng object. Code trong hàm giữ nguyên từng dòng; import tính lại theo AST. |
| S4 | Đã làm | `fast_production.py` (1.946 dòng) tách thành `src/m1/runtime/{cohort,cohort_runner,progress}.py` và `src/m1/archive/{inventory,backup,restore,handoff,errors}.py`. `FastProductionRunner` ghép từ `CohortProgressMixin`, `CohortArchiveMixin`, `CohortRestoreMixin`; method giữ nguyên thân, chữ ký và tên. Vị trí dòng tham số trong `docs/operations/m1_parameters*` được ánh xạ sang tệp mới. |
| S8 | Đã làm | `benchmark_runner.py` chuyển nguyên vẹn sang `src/m1/runtime/measured_run.py` (lượt chạy production có đo đạc). `src/benchmark_runner.py` là bí danh trong `sys.modules` trỏ tới cùng module object, nên import và `patch("src.benchmark_runner.X")` cũ vẫn trúng code thật. Phần tách điều phối khỏi archive của `FastProductionRunner` đã làm ở S4 bằng mixin. |
| S5 | Đã làm | `semantic_scholar`, `s2_batch`, `s2_integration`, `s2_quality`, `reference_dates` → `src/m1/s2/{client,batch,integration,quality,dates}.py`. Không tách nội dung `client.py`: test patch dày vào biến module (limiter, opener, sleep), tách sẽ làm patch trượt khỏi code thật. |
| S6 | Đã làm | `reporting` → `src/m1/reporting/statistics.py`, phần hiển thị Markdown/JSON tách sang `render.py`; `m1_tables`, `export` → `src/m1/tables/{projection,export}.py`. Đối chiếu độc lập và thống kê giữ chung module vì cùng dùng các hàm audit mà test patch. |
| S7 | Đã làm | Nhóm arXiv/Kaggle/source → `src/m1/arxiv/`, `bbl_handling` → `src/m1/archive/bbl.py`, `archive_validation` → `src/m1/archive/sidecars.py`, `withdrawal_*` → `src/m1/validation/`. Phá hai vòng: hằng/ngoại lệ/helper thuần của storage → lá `src/m1/storage/contract.py` (storage chuyển sang `src/m1/storage/corpus.py`); `_calendar_day_utc` → lá `src/m1/arxiv/dates.py`. Kiểm đồ thị import (bí danh quy về module đích): 0 vòng. |
| S8b | Đã làm | `batch`, `pipeline`, `benchmark`, `benchmark_metrics`, `http_metrics`, `session_evidence` → `src/m1/runtime/{batch,paper_pipeline,benchmark,resources,http_metrics,sessions}.py`. |
| S9 | Đã làm | `src/m1_phase_modules/*` → `src/m1/phases/{arxiv,s2,audit,s2_evidence,checkpoint,common,benchmark_summary}.py`; facade `m1_phases`/`m1_workflow` import đường dẫn mới, giữ nguyên chữ ký và binding cho monkeypatch. |

Cách giữ tương thích: module cũ trong `src/` là bí danh `sys.modules` (cùng một object với module mới) hoặc shim re-export (`storage_integrity`, `fast_production`). Import M2/M3 (`src.bbl_handling`, `src.id_ranges`) và mọi `patch("src.<cũ>.X")` vẫn tác động code đang chạy. Golden đầu-cuối khớp từng byte sau mọi bước.

### Đợt kiểm toán M1, 02–03/12/2026

Các mục theo bản kiểm toán M1 (Sửa đổi, Tái cấu trúc T, Loại bỏ, Bổ sung). Mỗi commit chạy full suite và golden; commit đổi output có ghi rõ lý do.

| Mục | Commit | Kết quả |
|---|---|---|
| Sửa đổi 1 | `895c52c` | Xác minh withdrawn qua `export.arxiv.org/abs`, quy tắc `withdrawal-evidence-v2`. |
| Sửa đổi 2 | — | `version_history` chỉ từ Atom; giữ dừng có kiểm soát khi Atom lỗi, không thêm nguồn thay thế. Ngày Kaggle cho phiên bản trung gian (khi Kaggle khớp hai đầu Atom) vẫn được dùng: chờ quyết định, có TODO trong `src/m1/arxiv/kaggle/history.py`. |
| T2, Bổ sung 1–2 | `b2fd884`, `6773ad6` | Bố cục Drive đánh số; runtime SHA, cấu hình, môi trường và thời gian theo stage trong mọi phiên. |
| T3 | `0f6fcdc` | `M1Config` là nguồn tham số duy nhất; kiểm kê `docs/operations/m1_parameters.*` có test vị trí dòng và hash. |
| Loại bỏ 3, 5, 2 | `5f42030`, `43fbd97`, `58f4952` | Bỏ đường S2 trong pha arXiv, mở lại theo chính sách cũ, chuyển đổi dữ liệu cũ và hàm production không gọi. Dữ liệu/batch cũ bị từ chối, phải chạy lại. |
| T1 | `28ef99d` | Bỏ `reporting` và ba script tổng hợp cũ; thống kê/benchmark nhóm còn `scripts/m1_group_statistics.py`, `scripts/m1_group_benchmark.py`. |
| Loại bỏ 1, 6 | `7e5675c`, `7f1fd90` | Xóa shim, import thẳng `src.m1.*`; dọn test cũ. |
| Sửa đổi 4 | `add0916`, `4e176b7` | `audit_version_integrity` 1.307 → 702 dòng, so sánh vi sai trên 650 phiên bản thật + 10.550 bản đột biến; sửa mã vi phạm chưa khai báo `UNEXPECTED_SOURCE_FILES` (lỗi cả trên `main`). Hai hàm khổng lồ còn lại đã bị xóa ở T1. |
| T6 | `9ae64fb` | `src/m1/common.py`: `file_sha256`, `utc_now_iso`; các `_require`/`_read_json` khác ngữ nghĩa được giữ riêng. |
| T5 | `f6f6c5b` | `src/m1/http/`: `parse_retry_after` (tràn số `zero`/`max`), `backoff_delay`; limiter hai dịch vụ giữ riêng vì khác ngữ nghĩa. |
| Sửa đổi 6 | `c87bacd` | Gói `src/m1/arxiv/kaggle/` (snapshot, index, history, discrepancy, dates); thân hàm giữ nguyên. |
| Sửa đổi 3, 5 | `3fdf351` | Đường gọi pha arXiv: pha → `run_cohort` → `run_benchmark` → `run_selected`; `run_batch` là context manager attempt. Thêm 6 test hành vi qua `run_cohort`. |
| Bổ sung 3 | `c3dd92c` | `python -m scripts.m1_readiness` kiểm sẵn sàng bàn giao từng thành viên. |
| Bổ sung 4 | `f7c8782` | Smoke test thực thi các ô notebook ngoại tuyến trong CI. |
| Bổ sung 5 | `7a4ea13` | `docs/guides/m2_bbl_from_hf.md` và `scripts/verify_m1_bbl_download.py`. |
| T7 | `51e645e` | Docstring tiếng Việt; log tiến độ qua `common.log_progress`. |
| T4 | Hoãn | Converter BBL chung với M2: converter đầy đủ (`bbl_pipeline`) nằm trên nhánh M2 `origin/fix/m2-bbl-qa-convert`, phụ thuộc module M2 chưa có trên `main`. Làm sau khi M2 vào `main`; đến lúc đó M1 vẫn dùng `convert_structured_bbl` theo `bbl-exception-v1`. |

Đã sửa lỗi tồn tại từ trước: `_member_benchmark_summary` chuyển `data_signature` sang dùng `evidence_fingerprint.sha256` (khi validation đối chiếu đủ ID và đủ SHA cohort), đổi stage yêu cầu `audit` → `validation`, và xóa `fingerprint_complete_corpus` cũ vốn luôn trả `None` do pha S2 không ghi ngược corpus.

## Import M2/M3 và danh sách shim bắt buộc

[Inventory](../../tests/golden/m1_import_inventory.json) ghi SHA của 35 ref cục bộ, đường dẫn/line của 58 vị trí import, gồm import tuyệt đối và tương đối. Không fetch do S0 cấm mạng. Script [m1_import_inventory.py](../../tests/m1_import_inventory.py) dùng `git grep` rồi AST để đọc import nhiều dòng trong Python và cell notebook. Phạm vi consumer gồm đường dẫn module/script/test/notebook có dấu hiệu `m2`/`m3`; không tính bản sao implementation M1 trên từng nhánh là consumer M2/M3. Đây là kiểm symbol M1, không chạy toàn bộ pipeline M2/M3 hay cài phụ thuộc của hai milestone đó.

| Module phải giữ | Symbol M2/M3 đang dùng |
|---|---|
| `src.bbl_handling` | `BblConversionError`, `apply_bbl_source_policy`, `validate_bbl_source_policy` |
| `src.id_ranges` | `ConfigError`, `arxiv_id_to_folder_key`, `format_arxiv_id`, `iter_assigned_ids`, `load_config` |

Ngoài hai module trên, các shim cũ trong `src/` (bí danh `sys.modules` và re-export `fast_production`, `storage_integrity`, gói `src.m1_phase_modules`) đã bị xóa ở bước dọn cấu trúc: mã, script và test import trực tiếp từ `src.m1.*`. Giữ `src.bbl_handling` (bí danh) và `src.id_ranges` cho M2/M3; `src.m1_workflow`, `src.m1_phases` là API công khai của notebook.

## Lưới golden và giới hạn

Fixture gọi API notebook thật qua `m1_workflow`: arXiv → S2 dừng 429 → S2 resume → validation → normalization → official export (official tự chạy lại hai pha cuối). Dùng hai cohort thật 151–152, 200 ID; 8 bài tồn tại và 192 discovery `not_found`. HTTP được thay ở opener; parser, extraction, storage, archive/restore, evidence/checkpoint, validation, bảng và Parquet đều chạy thật. Snapshot Kaggle cache được tạo hợp lệ, index và checksum chạy thật.

Golden lưu đường dẫn và SHA-256 bytes thật cho mọi tệp còn tồn tại, JSON chuẩn hóa thứ tự key, hàng/schema Parquet, kết quả API, HTTP calls, thứ tự gọi `_atomic_json` và stdout. Đồng hồ/UUID/PID/tên tạm/tar metadata/resource readers và metadata môi trường/Git là đầu vào giả cố định; đường dẫn hiển thị thay bằng `<WORKSPACE>`, không bỏ trạng thái hay checksum. Thứ tự `_atomic_json` không đại diện mọi syscall: tar/Parquet/copy/rename còn được kiểm qua cây output cuối và test interruption sẵn có.

Có các nhánh nhiều version, withdrawn xác nhận bằng trang version chính thức, HTML gzip `no_tex_source`, BBL có BibTeX nên đưa ra artifact, unsafe path, download-size limit qua Content-Length, S2 `not_found`, foreign/other arXiv identity và 429 hết retry rồi phiên sau resume. Sau export, fixture làm hỏng một evidence S2, kiểm `M1PhaseError`/thông báo checksum và việc giữ nguyên bytes hỏng, rồi khôi phục đúng bytes fixture trước khi chụp cây. Không bao phủ mọi dạng ZIP, mọi nhánh chuyển BBL thất bại/thành công, phân trang S2 dở dang, lỗi thiết bị/ENOSPC, crash tại mọi syscall, concurrency production hoặc dịch vụ thật. Các test chuyên biệt hiện có tiếp tục giữ những ràng buộc đó.

Checksum tar/Parquet nhạy với phiên bản Python/pyarrow. Metadata golden ghi môi trường sinh; khi nâng dependency phải đối chiếu phần JSON/hàng bảng và giải thích thay đổi bytes trước khi cập nhật golden. Không tự bỏ checksum khỏi test để làm xanh. Fixture dùng thư mục `/tmp` cố định được tạo độc quyền và khóa `flock`; nếu còn thư mục do kill cứng, phải xác minh không có writer trước khi dọn.

## Danh sách cạnh phụ thuộc

| Module | Import M1 trực tiếp (kể cả import cục bộ) |
|---|---|
| `archive_validation` | Không có |
| `arxiv_client` | `arxiv_discovery`, `http_metrics` |
| `arxiv_discovery` | Không có |
| `arxiv_history` | `arxiv_client`, `arxiv_discovery`, `kaggle_candidates`, `s2_integration`, `storage` |
| `arxiv_source` | `arxiv_client`, `arxiv_discovery`, `bbl_handling` |
| `arxiv_version_page` | `arxiv_client`, `arxiv_discovery` |
| `batch` | `arxiv_client`, `http_metrics`, `pilots`, `pipeline`, `s2_integration`, `storage` |
| `bbl_handling` | `storage` |
| `benchmark` | `benchmark_metrics` |
| `benchmark_metrics` | Không có |
| `benchmark_runner` | `arxiv_client`, `batch`, `bbl_handling`, `benchmark`, `benchmark_metrics`, `http_metrics`, `pipeline`, `s2_integration`, `storage` |
| `export` | `m1_tables`, `reference_dates`, `s2_quality`, `storage` |
| `fast_production` | `archive_validation`, `arxiv_client`, `batch`, `bbl_handling`, `benchmark_runner`, `id_ranges`, `s2_integration`, `storage`, `storage_integrity` |
| `http_metrics` | Không có |
| `id_ranges` | Không có |
| `kaggle_candidates` | `arxiv_history`, `kaggle_discovery`, `storage` |
| `kaggle_discovery` | `storage` |
| `local_config` | Không có |
| `m1_phase_modules.arxiv_phase` | `archive_validation`, `arxiv_client`, `batch`, `benchmark_runner`, `fast_production`, `kaggle_candidates`, `m1_phase_modules.checkpoint`, `m1_phase_modules.common`, `session_evidence`, `storage` |
| `m1_phase_modules.audit_phase` | `bbl_handling`, `export`, `fast_production`, `kaggle_candidates`, `m1_phase_modules.arxiv_phase`, `m1_phase_modules.benchmark_summary`, `m1_phase_modules.checkpoint`, `m1_phase_modules.common`, `m1_phase_modules.s2_evidence`, `m1_tables`, `s2_integration`, `session_evidence`, `storage`, `storage_integrity` |
| `m1_phase_modules.benchmark_summary` | `benchmark_metrics`, `fast_production`, `m1_phase_modules.checkpoint`, `m1_phase_modules.common`, `session_evidence` |
| `m1_phase_modules.checkpoint` | `fast_production`, `m1_phase_modules.common`, `session_evidence`, `storage` |
| `m1_phase_modules.common` | `fast_production` |
| `m1_phase_modules.s2_evidence` | `fast_production`, `m1_phase_modules.checkpoint`, `m1_phase_modules.common`, `s2_integration`, `s2_quality`, `storage` |
| `m1_phase_modules.s2_phase` | `fast_production`, `m1_phase_modules.checkpoint`, `m1_phase_modules.common`, `m1_phase_modules.s2_evidence`, `s2_batch`, `s2_integration`, `s2_quality`, `semantic_scholar`, `session_evidence`, `storage` |
| `m1_phases` | `fast_production`, `m1_phase_modules.arxiv_phase`, `m1_phase_modules.audit_phase`, `m1_phase_modules.benchmark_summary`, `m1_phase_modules.checkpoint`, `m1_phase_modules.common`, `m1_phase_modules.s2_evidence`, `m1_phase_modules.s2_phase`, `session_evidence`, `storage` |
| `m1_tables` | Không có |
| `m1_workflow` | `m1_phases` |
| `pilots` | `id_ranges` |
| `pipeline` | `arxiv_client`, `arxiv_history`, `arxiv_source`, `arxiv_version_page`, `kaggle_candidates`, `s2_integration`, `semantic_scholar`, `storage` |
| `reference_dates` | `arxiv_client`, `arxiv_discovery`, `arxiv_history`, `m1_phase_modules.checkpoint`, `storage` |
| `reporting` | `id_ranges`, `local_config`, `storage`, `storage_integrity` |
| `s2_batch` | `semantic_scholar` |
| `s2_integration` | `s2_batch`, `semantic_scholar`, `storage` |
| `s2_quality` | Không có |
| `semantic_scholar` | `arxiv_discovery`, `http_metrics`, `local_config` |
| `session_evidence` | `benchmark_metrics`, `storage`, `storage_integrity` |
| `storage` | `arxiv_source`, `bbl_handling`, `id_ranges`, `storage_integrity`, `withdrawal_classifier`, `withdrawal_evidence` |
| `storage_integrity` | `id_ranges`, `storage`, `withdrawal_classifier`, `withdrawal_evidence` |
| `withdrawal_classifier` | `withdrawal_evidence` |
| `withdrawal_evidence` | Không có |
