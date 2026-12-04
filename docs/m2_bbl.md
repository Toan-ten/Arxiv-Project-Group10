# Kiến trúc xử lý BBL → BibTeX trong M2 (`src/m2/bbl_*.py`)

Nhóm module phẳng `src/m2/bbl_*.py` hợp nhất toàn bộ đường giải mã, đọc nguồn BBL, trích xuất và cổng hóa trường BibTeX, chọn tệp `.bbl` cho Nhóm A, điều phối theo cohort và đánh giá ngoại tuyến. Các module được giữ phẳng trực tiếp dưới `src/m2/` (không tạo package con) để `runner.parser_fingerprint()` và `LEGACY_HELPERS` trong `scripts/m2_colab_export.py` (băm `src/m2/*.py` không đệ quy) luôn bao trùm mọi thay đổi BBL. Hệ thống không thực thi TeX, không tra cứu mạng, không sửa dữ liệu M1 và không thay đổi schema ba bảng `elements`, `hierarchy`, `bibtex`.

## Sơ đồ luồng và phụ thuộc một chiều

```text
bytes .bbl
   │
   ▼
bbl_decode.py (UTF-8 / cp1252 / latin-1, kiểm control char, provenance sha256)
   │
   ▼
bbl_static.py ──▶ bbl_thebibliography.py ◀── bbl_biblatex.py
   │                     │
   ▼                     ▼
bbl_projection.py     bbl_fields.py (chuẩn hóa trường, field_evidence, PRECISION_GATE_TABLE)
   │                     │
   └────────┬────────────┘
            ▼
       bbl_selection.py (nhận diện Nhóm A, quy tắc chọn .bbl 1–4, bibunits, mirror)
            │
            ▼
       bbl_group_a.py (convert Nhóm A, bbl_fallback, prepare_version, notes CSV)
            │
      ┌─────┴──────┐
      ▼            ▼
  runner.py    bbl_cohort.py ◀── scripts/run_m2_bbl.py & notebooks/m2/m2_bbl_convert.ipynb
  (run_m2)     (200 cohort, checkpoint, --aggregate-only, group summary)

Đánh giá ngoại tuyến:
  bbl_evaluate.py ◀── scripts/eval_m2_bbl_fields.py (đóng băng tập vàng, đo precision/recall/coverage)
```

## Bảng thành phần → trách nhiệm

| Thành phần | Trách nhiệm chính |
| --- | --- |
| `src/m2/bbl_decode.py` | Giải mã bytes `.bbl` theo thứ tự `utf-8-sig` → `cp1252` → `latin-1`, từ chối byte lỗi/ký tự điều khiển và trả về encoding gốc. |
| `src/m2/bbl_static.py` | Nhận diện định dạng (`_bbl_format`), xử lý comment/nhóm/setup tĩnh (`thebibliography`, `mcitethebibliography`, macro liên kết/trình bày đã kiểm chứng). |
| `src/m2/bbl_thebibliography.py` | Đọc `bibitem`, `natbib`, REVTeX, Harvard, `mcitethebibliography`, AMSRefs và điều phối `parse_bbl` / `parse_bibitems`. |
| `src/m2/bbl_biblatex.py` | Đọc dữ liệu Biber có cấu trúc (`\refsection`, `\datalist`, `\entry`, `\name`, `\field`, `\verb`, `\keyalias`, `\annotation`), giữ `refsection_id` và metadata phụ. |
| `src/m2/bbl_fields.py` | Chuẩn hóa `title`/`authors`/`year`/`entry_type`, `title_plain`, xây `field_evidence` và áp dụng `PRECISION_GATE_TABLE` (`_apply_r6_gate`). |
| `src/m2/bbl_projection.py` | Chiếu nhóm định dạng bảo toàn nội dung (`bibliography_groups`, `bbl_item_group_projection`) và `bibliography_citation_probe` cho `parser.py`. |
| `src/m2/bbl_selection.py` | Nhận diện phiên bản Nhóm A (`inspect_group_a`) và chọn `.bbl` theo bằng chứng khi có nhiều ứng viên. |
| `src/m2/bbl_group_a.py` | Chuẩn bị phiên bản (`prepare_version`), chuyển Nhóm A, `bbl_fallback`, dựng `bbl_conversion_notes.csv` (`NOTE_COLUMNS`, `NOTES_COLUMNS`). |
| `src/m2/bbl_cohort.py` | Điều phối theo cohort cho cả 4 thành viên (`run_bbl_qa`, `aggregate_bbl_qa`), kiểm tra triplet/SHA-256, checkpoint dùng chung `runner.parser_fingerprint()`, tổng hợp nhóm. |
| `src/m2/bbl_evaluate.py` | Logic đóng băng tập vàng `.bib`/`.bbl` từ tar và đo precision/recall/coverage/normalization theo trường và method. |
| `scripts/run_m2_bbl.py` | CLI duy nhất chạy cohort Nhóm A và gộp `--aggregate-only`. |
| `scripts/eval_m2_bbl_fields.py` | CLI mỏng gọi `src.m2.bbl_evaluate.main`. |
| `notebooks/m2/m2_bbl_convert.ipynb` | Notebook Colab mỏng gọi trực tiếp `src.m2.bbl_cohort.run_bbl_qa`. |

`src/m2/parser.py` chỉ gọi vào `prepare_version` (`bbl_group_a.py`); `src/m2/bibliography.py` giữ phần đọc `.bib`, `unify`, alias và chuẩn hóa danh tính; `src/m2/runner.py` ghi `bbl_conversion_notes.csv` theo `NOTE_COLUMNS` dùng chung và cung cấp `parser_fingerprint()`.

## Bộ đọc nguồn và chuẩn hóa trường

- **Định dạng hỗ trợ**: `thebibliography`/`\bibitem` (cơ bản, `natbib`, `\newblock`, cặp trích dẫn IEEE, REVTeX `\bibinfo`/`\bibfield`, macro nhà xuất bản), Harvard (`\harvarditem`), `mcitethebibliography`, AMSRefs (`bibdiv`/`biblist`/`\bib`), và Biber/BibLaTeX (`\refsection`/`\datalist`/`\entry`).
- **Bảo toàn dữ liệu & encoding**: Không dùng ký tự thay thế `\ufffd`; `source_provenance` giữ `encoding` và `sha256` bytes gốc. Trường không đủ bằng chứng giữ `None` (hoặc `entry_type="misc"`).
- **Title & `.bib` legacy**: `title_plain` bỏ wrapper trình bày trongWhitelist, giữ nội dung và lệnh trong `$...$`; liên kết chỉ chứa DOI/URL không tạo title. Trong `.bib` gốc, chỉ các title còn lệnh trình bày ngoài math hoặc control word dính chữ mới dùng `title_plain` trên trường nguồn.
- **BibLaTeX nâng cao**: `keyalias` hợp lệ ánh xạ về khóa chính trong cùng `refsection` mà không sinh entry giả; `refsection` khác `0` chỉ hợp nhất nội tệp khi có bằng chứng `\begin{refsection}`/`\newrefsection`/`refsection=...` trong `.tex` (hoặc `allow_missing_global=True` khi đo/kiểm thử) và vẫn từ chối nếu khóa xung đột qua scope.

## Bảng cổng precision (`PRECISION_GATE_TABLE` trong `src/m2/bbl_fields.py`)

Ngưỡng cố định trên tập vàng `gold_r5` (dev/holdout chia theo bài với seed `20261201`):
- **Tắt xuất (`suppressed`)**: method nền có holdout precision `< 0.95` — ngừng xuất giá trị công khai (giữ `None` / `misc`), lưu giá trị gốc ở `field_evidence[field]["rejected_value"]` với `suppressed="holdout_precision_below_0.95"` và `complete=False`.
- **Bật mới (`enabled`)**: method mới đạt đồng thời dev precision `>= 0.97`, holdout precision `>= 0.97` và holdout support `>= 30`. Trước khi ghi đè giá trị, `_identity_fields` giữ snapshot trường cũ để `unify` không đổi cách gộp khóa/alias giữa các phiên bản.

| Field | Method | Trạng thái | Holdout precision (support) | Lý do |
| --- | --- | --- | --- | --- |
| `authors` | `authors_astro_year` | `enabled` | `1.0000` (`341/341`) | Dev `0.9925` & holdout `>= 0.97`, `n >= 30` |
| `authors` | `authors_lncs_colon` | `enabled` | `1.0000` (`72/72`) | Dev `0.9912` & holdout `>= 0.97`, `n >= 30` |
| `authors` | `authors_scoped_bibinfo` | `enabled` | `0.9932` (`870/876`) | Dev `0.9988` & holdout `>= 0.97`, `n >= 30` |
| `authors` | `authors_verified_newblock` | `enabled` | `0.9940` (`3639/3661`) | Dev `0.9945` & holdout `>= 0.97`, `n >= 30` |
| `authors` | `authors_verified_quote` | `enabled` | `0.9967` (`1203/1207`) | Dev `0.9939` & holdout `>= 0.97`, `n >= 30` |
| `authors` | `apa_author_environment` | `suppressed` | `0.8932` (`92/103`) | Holdout precision `< 0.95` |
| `authors` | `rendered_list` | `suppressed` | `0.9179` (`2931/3193`) | Holdout precision `< 0.95` |
| `authors` | `rendered_newblock` | `suppressed` | `0.5126` (`875/1707`) | Holdout precision `< 0.95` |
| `authors` | `rendered_quote_prefix` | `suppressed` | `0.9092` (`1321/1453`) | Holdout precision `< 0.95` |
| `authors` | `rendered_truncated_list` | `suppressed` | `0.9323` (`496/532`) | Holdout precision `< 0.95` |
| `authors` | `authors_elsarticle_comma` | `disabled` | `0.9615` (`175/182`) | Dev `0.6462` & holdout `< 0.97` |
| `authors` | `authors_enquote_prefix` | `disabled` | `—` (`0/0`) | Holdout support `< 30` |
| `entry_type` | `type_booktitle_publisher` | `disabled` | `0.9583` (`23/24`) | Holdout `< 0.97` & support `< 30` |
| `entry_type` | `type_eprint_only` | `disabled` | `0.0000` (`0/31`) | Precision `< 0.97` |
| `entry_type` | `type_school_thesis` | `disabled` | `1.0000` (`14/14`) | Holdout support `< 30` |
| `title` | `title_acm_book` | `disabled` | `1.0000` (`18/18`) | Dev `0.7419` & support `< 30` |
| `title` | `title_astro_year` | `disabled` | `0.0000` (`0/13`) | Precision `< 0.97` |
| `title` | `title_elsarticle_comma` | `disabled` | `0.9396` (`171/182`) | Dev `0.6615` & holdout `< 0.97` |
| `title` | `title_enquote` | `disabled` | `—` (`0/0`) | Holdout support `< 30` |
| `title` | `title_lncs_colon` | `disabled` | `0.9583` (`69/72`) | Dev `0.9676` & holdout `< 0.97` |
| `title` | `title_verified_newblock` | `disabled` | `0.9979` (`3351/3358`) | Trùng lặp với `rendered_newblock` đang giữ (`0.9862`) |

Các method nền còn lại (`labelled_macro`, `publisher_macro`, `title_ams_emph`, `rendered_newblock` cho `title`, `rendered_quote`, `rendered_comma_pattern`, `rendered_author_year`, `rendered_publication_year`, `doi_regex`, `type_bibinfo_journal`, `biblatex_label`) đều đạt holdout precision `>= 0.973` và được giữ nguyên.

## Nhận diện Nhóm A và quy tắc chọn `.bbl`

Một phiên bản thuộc **Nhóm A** khi có ít nhất một tệp `.bbl` (ở `corpus` trong `<paper>/vN/` hoặc `artifact` qua `bbl_policy`/`<paper>/bbl/`), không có tệp `.bib`, không có `\bibitem`/`\begin{thebibliography}` đang hoạt động trong `.tex`, và không trỏ `\bibliography`/`\addbibresource` tới nguồn BibTeX mang đuôi khác (như `bib.tex`).

Khi có nhiều tệp `.bbl`, `bbl_selection.py` chọn theo bước đầu tiên có bằng chứng duy nhất:
1. **Khớp stem root / mirror**: bỏ bản sao trùng SHA-256 ở các thư mục mirror; chọn `.bbl` khớp stem với `document_root` đang biên dịch.
2. **Khớp yêu cầu thư mục**: khớp duy nhất tên tệp khai báo trong `\bibliography{...}` hoặc `\addbibresource{...}` của root.
3. **Đa root + ghép tiền tố 1-1**: khi có `>= 2` root `\documentclass` độc lập (chính + supplement) có trích dẫn/yêu cầu thư mục và mỗi `.bbl` ghép 1-1 duy nhất theo stem hoặc tiền tố (ví dụ `main.bbl` ↔ `main_arXiv.tex`), chuyển đổi tất cả và hợp nhất bằng `unify`.
4. **Gói `bibunits`**: khi các `.bbl` duy nhất khớp dãy `bu1.bbl`..`buN.bbl` và `.tex` có `\usepackage{bibunits}` với số `\putbib`/`\begin{bibunit}` khớp đúng `N`, chuyển đổi và hợp nhất tất cả.
5. **Mơ hồ (`not_converted`)**: mọi trường hợp còn lại giữ nguyên `parse_error`/`input_error` và ghi đủ đường dẫn ứng viên vào lý do.

## `bbl_conversion_notes.csv` và trạng thái đầu ra

- **Cột `runner.run` (`NOTE_COLUMNS`)**: `arxiv_id, version, bbl_path, bbl_sha256, source_layout, status, entries, reason`.
- **Cột tổng hợp nhóm (`NOTES_COLUMNS`)**: thêm `mssv` ở cột đầu (`mssv, arxiv_id, ...`).
- **`source_layout`**: `corpus` hoặc `artifact` phản ánh vị trí đọc `.bbl` thực tế.
- **`status`**: `converted` (thân TeX parse được), `bbl_fallback` (thân TeX lỗi ở bước chuẩn bị hoặc cây nhưng cứu được bibliography Nhóm A mà không tạo `elements`/`hierarchy`), `not_converted` (lỗi toàn vẹn, mơ hồ nhiều `.bbl`, hoặc `parse_bbl` từ chối). Khi một bài có cả phiên bản `success` và `bbl_fallback`/`bibliography_only`, các phiên bản `success` được hợp nhất trước để không đổi key/alias của chúng.

## Cách chạy CLI, Notebook và liên kết với `run_m2`

- **Runner chính thức toàn bộ M2**: `python -m scripts.run_m2 --corpus <dir> --output <out>` — gọi `runner.run` → `parse_versions` → `prepare_version` (`src/m2/bbl_group_a.py`) và xuất `elements`/`hierarchy`/`bibtex` cùng `bbl_conversion_notes.csv`. Xem thêm [docs/m2.md](m2.md).
- **CLI chuyển đổi Nhóm A theo cohort**:

```bash
PYTHONPATH="$PWD" .venv/bin/python -m scripts.run_m2_bbl \
  --source 24120010=/duong/dan/24120010/archives \
  --source 24120035=/duong/dan/24120035/archives \
  --source 24120232=/duong/dan/24120232/archives \
  --source 24120260=/duong/dan/24120260/input \
  --output /duong/dan/ket-qua-bbl \
  --scratch /duong/dan/scratch \
  --cohorts 151,175,200
```

- **Gộp lại chỉ-đọc từ checkpoint cục bộ**:

```bash
PYTHONPATH="$PWD" .venv/bin/python -m scripts.run_m2_bbl \
  --aggregate-only --output /duong/dan/ket-qua-bbl \
  --aggregate-output /duong/dan/tong-hop-moi
```

  Cả `<MSSV>/summary.json` và `group/group_summary.json` đều kiểm SHA-256 đầu ra trước khi tổng hợp `bibtex_quality` (tỷ lệ thiếu trường, phân tách `bibitem`/`biblatex` và theo `field_evidence.method`).
- **Notebook Colab**: [notebooks/m2/m2_bbl_convert.ipynb](../notebooks/m2/m2_bbl_convert.ipynb) cấu hình `--source`/`--output` và gọi trực tiếp `src.m2.bbl_cohort.run_bbl_qa`.
  Notebook ghim `BBL_RUNTIME_COMMIT`: nếu `REPO_DIR` chưa có thì clone đúng commit đó, rồi từ chối chạy khi `HEAD` khác commit ghim hoặc `src/m2` bị sửa. Khi đổi `src/m2`, cập nhật pin sau khi commit mới đã có trên remote (test `tests/m2_bbl/test_notebook_pin.py` chặn pin lệch).

## Đánh giá trường và kiểm chứng

- **Đo trên tập vàng (`scripts/eval_m2_bbl_fields.py`)**:

```bash
# Đóng băng tập vàng từ tar (không ghi đè nếu đã có manifest.json)
PYTHONPATH="$PWD" .venv/bin/python scripts/eval_m2_bbl_fields.py \
  --freeze --corpus-dir /duong/dan/corpus-archives --gold-dir /duong/dan/gold

# Đánh giá bộ đọc hiện hành
PYTHONPATH="$PWD" .venv/bin/python scripts/eval_m2_bbl_fields.py \
  --gold-dir /duong/dan/gold --output /duong/dan/eval.json \
  --mismatch-csv /duong/dan/mismatch.csv
```

  Tùy chọn `--implementation-root <snapshot>` nạp code lịch sử dưới namespace riêng để so đối chứng; `--candidates` đo thêm các rule ứng viên chưa bật; `--recheck-csv` + `--r4-sources` kiểm tra lại snapshot ca `not_converted`.
- **Kiểm định nguồn & phân loại lỗi trường**: xem [docs/m2_bibliography_audit.md](m2_bibliography_audit.md) (`scripts/audit_m2_bibliography.py`).
- **Kiểm thử tự động gói BBL**:

```bash
PYTHONPATH="$PWD/tests/offline_runtime:$PWD" .venv/bin/python -m pytest tests/m2_bbl -q -p no:cacheprovider
```
