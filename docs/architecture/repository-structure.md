# Cấu trúc và thành phần của kho mã

Kho mã chứa notebook Colab M1, cấu hình dải ID, mã xử lý, công cụ tổng hợp, kiểm thử ngoại tuyến và tài liệu vận hành. Bảng dưới đây nêu vai trò các thành phần chính; danh sách tệp cụ thể có thể thay đổi theo commit.

```text
Arxiv-Project-Group10/
├── config/
│   ├── group10_id_ranges.json       # Phân công 20.000 vị trí ID
│   └── pilots/                      # Tập ID mẫu
├── docs/
│   ├── architecture/                # Cấu trúc kho mã
│   ├── contracts/                   # Hợp đồng dữ liệu, lưu trữ và thống kê
│   ├── guides/                      # Hướng dẫn các thành phần
│   └── operations/                  # Vận hành và đo lường
├── notebooks/
│   ├── m1_pipeline_thu_thap_va_kiem_toan.ipynb  # Vận hành production
│   └── m1_param_experiments.ipynb               # Thí nghiệm Colab CPU riêng
├── scripts/                         # Kiểm toán, tổng hợp và báo cáo
├── src/
│   ├── m1_workflow.py                # Đường import dùng trong notebook
│   ├── m1_phases.py                  # API công khai và điều phối tuần tự
│   ├── id_ranges.py, pilots.py       # Phân công ID và tập mẫu
│   ├── bbl_handling.py               # Bí danh giữ cho M2/M3 (trỏ tới m1/archive/bbl.py)
│   └── m1/
│       ├── config.py                 # M1Config: mọi tham số chạy
│       ├── phases/                   # arxiv, s2, s2_evidence, audit, checkpoint, common, benchmark_summary
│       ├── arxiv/                    # client Atom, discovery, lịch sử, source, trang version
│       │   └── kaggle/               # snapshot, index ứng viên/venue, history, discrepancy, dates
│       ├── http/                     # Retry-After và lịch backoff dùng chung
│       ├── s2/                       # client, batch, integration, quality
│       ├── runtime/                  # cohort runner, batch, paper_pipeline, đo đạc, phiên, xuất xứ
│       ├── storage/                  # corpus, contract, layout Drive, đọc tệp an toàn
│       ├── archive/                  # đóng gói, kiểm kê, khôi phục, bàn giao, BBL
│       ├── validation/               # kiểm toàn vẹn version/paper/cohort, withdrawn
│       └── tables/                   # chiếu bảng (m1-tables-v3), kiểm và ghi Parquet
└── tests/                           # Kiểm thử ngoại tuyến
```

## Quy tắc tổ chức

- `config/group10_id_ranges.json` là nguồn duy nhất cho phân công ID. Notebook không gán mặc định MSSV hoặc lô.
- Notebook gọi riêng các pha M1 qua `src.m1_workflow`; mã xử lý và kiểm tra toàn vẹn nằm trong `src/`; công cụ kiểm toán và tổng hợp nằm trong `scripts/`.
- Chạy mẫu và tiếp tục từ điểm khôi phục dùng cùng luồng M1.
- Kiểm thử không truy cập dịch vụ bên ngoài; các máy chủ loopback phục vụ kiểm thử I/O có kiểm soát. Tên API, schema, trường dữ liệu và mã trạng thái được giữ nguyên.
- Tài liệu trong kho mã dùng tiếng Việt. Nội dung cần khớp hành vi mã hiện tại và không thay đổi hợp đồng dữ liệu chỉ vì biên tập.

## Các lớp API M1

### Luồng M1 cuối và lớp chạy arXiv

| Nhóm | Thành phần | Vai trò hiện tại |
|---|---|---|
| Luồng M1 cuối | Notebook → `src/m1_workflow.py` → `src/m1_phases.py` | Điểm vào công khai của năm pha arXiv → S2 → validation → normalization → official export |
| Luồng M1 cuối | `src/m1/phases/`, `src/m1/tables/projection.py` | Triển khai pha, kiểm định bằng chứng, chiếu bảng và chặn export khi chưa đủ điều kiện |
| Điều phối cohort | `src/m1/runtime/cohort_runner.py` | Chọn batch ID, scratch/backoff, gọi `run_benchmark` và archive |
| Xử lý bài | `src/m1/runtime/paper_pipeline.py` | `run_selected` duyệt bài; `_run_paper` xử lý discovery, source và history |
| Hỗ trợ điều phối | `src/m1/runtime/batch.py` | `open_attempt` quản lý định nghĩa, cooldown và nhật ký bền vững; `run_batch` ghép context này với xử lý bài |
| Hỗ trợ điều phối | `src/m1/runtime/measured_run.py` | `run_benchmark` dùng chung cho production và thư viện: chuẩn bị intent, đo quanh attempt/xử lý bài, chốt report |
| API cũ trong lịch sử | `run_m1_audit_member()` | Không còn được xuất trong runtime chốt; dùng validation và normalization riêng. `tests/test_m1_golden_equivalence.py` kiểm việc loại API này khỏi wrapper công khai |
| Công cụ ngoại tuyến | `scripts/m1_group_statistics.py` | Thống kê từ official/validation đã đối chiếu |

Đối chiếu bằng `rg -n 'run_m1_(arxiv|s2|validation|normalization|official_export|audit)_member' src/m1_workflow.py src/m1_phases.py tests/test_m1_golden_equivalence.py`
và `rg -n 'pipeline|Batch|benchmark' src/m1/runtime/paper_pipeline.py src/m1/runtime/batch.py src/m1/runtime/measured_run.py`.
Đường production arXiv đi qua cùng mã đo đạc và nhật ký mà API thư viện kiểm thử:

```text
run_m1_arxiv_member (Kaggle, lock writer, checkpoint pha, ngân sách/429)
  → FastProductionRunner.run_cohort (batch ID, scratch/backoff, archive)
    → measured_run.run_benchmark
        prepare_run → intent
        benchmark_pipeline(measured_batch):
          batch.open_attempt → run_selected → _run_paper
        finish_run → sidecar/report
```

`run_cohort` archive trong `finally`. `run_benchmark` là nơi duy nhất lắp ghép
vòng đời lượt chạy có đo. `measured_batch` giữ phạm vi đo và tên crawler trong
bằng chứng. `open_attempt` chỉ mở/chốt nhật ký, không gọi xử lý bài nên batch
không còn là một tầng gọi lồng. API `run_batch` ghép cùng context này với
`run_selected` cho lượt chạy không đo. `prepare_run` và `finish_run` chỉ hỗ trợ
`run_benchmark`; cohort không tự lắp lại các bước này.
Kiểm tra đầu vào của benchmark và batch vẫn giữ riêng khi ngoại lệ hoặc thứ tự
kiểm tra khác nhau; phần dựng định nghĩa dùng chung khi tương đương.

Notebook nhập `build_member_selection`, `run_m1_arxiv_member`, `run_m1_s2_member`, `run_m1_validation_member`, `run_m1_normalization_member` và `run_m1_official_export_member` từ `src.m1_workflow`. Module này xuất lại các điểm vào của `src.m1_phases`. Hàm `run_m1_member` gọi arXiv, S2, kiểm định và chuẩn hóa trên cùng phạm vi ID, dùng `batch_m1` cho S2 và dừng chuỗi khi pha trước báo dừng.

Gói `src.m1.phases` chứa triển khai nội bộ. Bên gọi vận hành tiếp tục sử dụng các đường import công khai; chữ ký của hàm nội bộ không phải hợp đồng dành cho notebook.

| Module nội bộ | Trách nhiệm |
|---|---|
| `common.py` | Ngoại lệ M1, lược đồ lưu trữ, kiểm tra secret và lựa chọn ID/cohort tất định |
| `checkpoint.py` | Đọc/ghi JSON, SHA-256, selection, trạng thái bắt đầu, khóa ghi và ghi nhận phiên |
| `arxiv_phase.py` | Chuẩn bị và kiểm tra xuất xứ Kaggle, điều phối arXiv, điểm khôi phục mã nguồn và tự tiếp tục sau discovery 429 |
| `s2_evidence.py` | Manifest S2, đọc/ghi bằng chứng, đối chiếu trạng thái, định danh và checksum |
| `s2_phase.py` | Dùng lại cache, gom metadata, lấy references, xử lý ngân sách và tiếp tục S2 |
| `audit_phase.py` | Kiểm tra bằng chứng, ghi báo cáo kiểm định, tạo bảng làm việc và kiểm soát điều kiện xuất chính thức |
| `benchmark_summary.py` | Đọc quan sát các phiên và tổng hợp phép đo theo thành viên |

Các pha dùng `common` và `checkpoint`; S2 và kiểm toán dùng chung `s2_evidence`. Pha kiểm toán còn dùng bộ kiểm tra xuất xứ arXiv và bộ tổng hợp benchmark. Các module nội bộ không import ngược về `m1_phases` hoặc `m1_workflow`, nhằm tránh vòng phụ thuộc.

`FastProductionRunner`, lớp lưu trữ, các mô-đun giao tiếp với nhà cung cấp và bộ ghi nhận phép đo nằm trong các module nền. Lớp `m1_phases` truyền phụ thuộc cần thiết tại thời điểm gọi để giữ cơ chế thay thế phụ thuộc trong kiểm thử. `m1_workflow.py` chỉ xuất điểm vào công khai; phần xử lý nằm trong `m1_phase_modules`.

Cấu trúc này mô tả mã trong checkout đang đọc. Runtime Colab do SHA đã ghim trong notebook quyết định; xem [quy tắc ghim runtime](../guides/colab.md).

## Thành phần và kiểm thử liên quan

| Thành phần | Vai trò | Kiểm thử liên quan |
|---|---|---|
| `config/group10_id_ranges.json` | Phân công 20.000 vị trí ID cho bốn thành viên | `tests/test_id_ranges.py` |
| `config/pilots/` | Tập con ID dùng để kiểm tra quy trình | `tests/test_pilot_sets.py` |
| `notebooks/m1_pipeline_thu_thap_va_kiem_toan.ipynb` | Điểm vào Colab vận hành production M1 | `tests/test_colab_release_qualification.py` |
| `notebooks/m1_param_experiments.ipynb` | Thí nghiệm mẫu Colab CPU; không thay notebook production | `tests/test_m1_param_experiments.py` |
| `src/` | Xác minh arXiv, tải source, lấy dữ liệu S2, lưu trữ, kiểm toán và đo lường | Kiểm thử ngoại tuyến theo mô-đun |
| `src/m1_phases.py` | API công khai và điều phối các pha | `tests/test_m1_workflow.py`, `tests/test_m1_golden_equivalence.py` |
| `src/m1/phases/` | Các trách nhiệm nội bộ của M1 | `tests/test_m1_phases.py`, `tests/test_m1_arxiv_phase_policy.py`, `tests/test_m1_phase_cleanup.py` |
| `src/m1/tables/projection.py` | Chuẩn hóa ngày/văn bản/venue, schema Arrow, kiểm bảng, ghi shard | `tests/test_m1_tables.py`, `tests/test_m1_normalization_gates.py` |
| `scripts/verify_m1_group_tables.py` | Kiểm bốn bộ bảng M1 chính thức trước khi tách dữ liệu lên HF | `tests/test_verify_m1_group_tables.py` |
| [scripts/m1_group_benchmark.py](../../scripts/m1_group_benchmark.py) | [Tổng hợp JSON/CSV từ bằng chứng phiên](../operations/m1_group_benchmark.md), giữ rõ số đo thiếu | `tests/test_m1_group_benchmark.py` |
| [scripts/m1_group_statistics.py](../../scripts/m1_group_statistics.py) | [Thống kê official/validation nhóm](../operations/m1_production.md#thống-kê-dữ-liệu-nhóm-ngoại-tuyến) | `tests/test_m1_group_statistics.py` |
| [scripts/m1_safety_limits_report.py](../../scripts/m1_safety_limits_report.py) | [E5 và kiểm kê tham số đầy đủ/key dùng cho Book](../operations/m1_parameters.md) | `tests/test_m1_safety_limits_report.py`, `tests/test_m1_parameters_inventory.py` |
| [scripts/m1_param_experiments.py](../../scripts/m1_param_experiments.py) | [Thí nghiệm E2 và E4](../operations/m1_param_experiments.md) | `tests/test_m1_param_experiments.py` |
| `docs/contracts/` | Định nghĩa dữ liệu, lưu trữ và thống kê | Mã lưu trữ và kiểm thử hợp đồng |
| `docs/guides/`, `docs/operations/` | Hướng dẫn thành phần và vận hành | README và kiểm thử tương ứng |
| `tests/` | Kiểm thử ngoại tuyến, không gọi dịch vụ thật | `pytest` |

## Bảo trì

- Chỉ gỡ thành phần sau khi kiểm tra tham chiếu trong mã, notebook, tài liệu và kiểm thử.
- Không xóa dữ liệu, archive, log hoặc bằng chứng kiểm toán để dọn mã.
- Giữ nguyên schema và cách tính chỉ số khi chỉ biên tập tài liệu. Nếu định nghĩa chỉ số thay đổi, cập nhật hợp đồng và kiểm thử tương ứng.

Gói `src/m1/http/` dùng chung parser Retry-After và phép tính backoff có cấu hình.
Các module dịch vụ truyền hàm thời gian/random để giữ hook monkeypatch.
Limiter vẫn nằm tại dịch vụ: arXiv giữ khóa toàn cục suốt request; S2 có cửa sổ,
cooldown và ngân sách chờ riêng. Các vòng retry giữ nguyên thứ tự log, metric và sự kiện.

Gói `src/m1/arxiv/kaggle/` giữ snapshot, chỉ mục ứng viên và provenance Kaggle.
Kaggle không tự chứng minh bài hoặc phiên bản tồn tại; discovery arXiv xác nhận
định danh trước khi đối chiếu. Chỉ chính sách `m1-kaggle-reconcile-v2` được nhận.

| Module Kaggle | Trách nhiệm |
|---|---|
| `snapshot.py` | Chuẩn bị snapshot, hash/copy có tiến độ và cache checksum dùng chung |
| `index.py` | Dựng hoặc dùng lại chỉ mục ứng viên và venue đúng snapshot/tập ID |
| `history.py` | Áp dụng lịch sử sau khi đối chiếu discovery arXiv; giữ nguyên chính sách ngày hiện hành |
| `discrepancy.py` | So sánh, ghi bằng chứng bất biến và kiểm tra/khôi phục checkpoint |
| `dates.py` | Đọc ngày ISO hoặc email trong snapshot |

Các bên gọi nhập trực tiếp từ module phụ trách; package không xuất lại API qua shim.
