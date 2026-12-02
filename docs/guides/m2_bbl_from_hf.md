# Hướng dẫn M2 đọc BBL artifact của M1 từ Hugging Face theo tag

Tài liệu này hướng dẫn M2 tải, kiểm toàn vẹn và giải nén các gói artifact `.bbl` của M1 từ kho dataset làm việc private trên Hugging Face (`anhtuan200806/Arxiv-PJ-Group-10`, `--repo-type dataset`).

## 1. Vì sao M2 nên lấy BBL artifact từ Hugging Face theo tag thay vì Drive

- **Cố định bản chụp theo tag**: Ghim `--revision <tag>` đảm bảo M2 đọc đúng một mốc dữ liệu bất biến thay vì nhánh `main` hoặc thư mục Google Drive có thể thay đổi giữa chừng.
- **Chỉ gồm archive hiện hành đã lọc**: Bản dựng trên Hugging Face chỉ đưa lên các archive đang dùng, loại bỏ tệp sao lưu `.bak_*` và tệp khóa `.lock` vốn nằm cùng thư mục trên Drive.
- **Có danh mục toàn vẹn tập trung**: Tệp `MANIFEST.json` ở gốc dataset liệt kê từng tệp kèm kích thước (`bytes`) và mã băm (`sha256`), cho phép kiểm đồng loạt ngoại tuyến sau khi tải.
- **Tải có chọn lọc, không cần mount Drive**: Có thể tải riêng `bbl_artifacts` của một thành viên (`<MSSV>`) hoặc cả nhóm bằng `hf download --include`.

## 2. Tag hiện hành và lưu ý về `24120010`

| Tag | Phạm vi thành viên | Trạng thái |
|---|---|---|
| `m1-3members-2026-12-02` | `24120035`, `24120232`, `24120260` | Chính thức |
| `m1-provisional-4members-2026-12-02` | Thêm `24120010` | `24120010` **tạm** |

> **Lưu ý về `24120010` (tạm):** Ở tag `m1-provisional-4members-2026-12-02`, dữ liệu `24120010` là bản làm việc tạm (bảng working, đã bỏ 3 ID chưa xuất chính thức được là `2508.08121`, `2508.11805`, `2508.12308` do arXiv Atom API trả HTTP 403 ngày 02/12/2026; xem `m1/members/24120010/PROVISIONAL.md` trong kho dataset). Dữ liệu này sẽ được thay bằng bản chính thức sau khi chạy lại được pha arXiv. Khi cần tập đã chốt hoàn toàn, dùng tag `m1-3members-2026-12-02`.

## 3. Tải từ Hugging Face theo tag

Trước khi tải, đăng nhập Hugging Face CLI (hoặc thiết lập biến môi trường xác thực theo tài liệu của Hugging Face) bằng tài khoản có quyền đọc repo private `anhtuan200806/Arxiv-PJ-Group-10`. Không lưu token vào kho mã, sổ tay hay nhật ký lệnh.

Tải `MANIFEST.json` và BBL artifact của một thành viên (thay `<tag>` và `<MSSV>` tương ứng):

```bash
hf download anhtuan200806/Arxiv-PJ-Group-10 \
  --repo-type dataset \
  --revision <tag> \
  --include "MANIFEST.json" \
  --include "m1/members/<MSSV>/archives/bbl_artifacts/*" \
  --local-dir m1data
```

Ví dụ tải cho `24120260` ở tag chính thức:

```bash
hf download anhtuan200806/Arxiv-PJ-Group-10 \
  --repo-type dataset \
  --revision m1-3members-2026-12-02 \
  --include "MANIFEST.json" \
  --include "m1/members/24120260/archives/bbl_artifacts/*" \
  --local-dir m1data
```

Để tải BBL artifact của mọi thành viên có trong tag, đổi `<MSSV>` thành `*` (`--include "m1/members/*/archives/bbl_artifacts/*"`).

Bố cục tệp sau khi tải về:

```text
m1data/
├── MANIFEST.json
└── m1/members/<MSSV>/archives/bbl_artifacts/
    ├── cohort_NNNN_bbl_artifacts.tar.gz
    ├── cohort_NNNN_bbl_artifacts.manifest.json
    └── cohort_NNNN_bbl_artifacts.tar.gz.sha256
```

## 4. Kiểm toàn vẹn ngoại tuyến sau khi tải

### Cách 1 — Dùng script kiểm tra của repo (khuyên dùng)

`scripts/verify_m1_bbl_download.py` chạy hoàn toàn ngoại tuyến và chỉ đọc: kiểm từng tệp dưới `m1/members/<MSSV>/archives/bbl_artifacts/` có trong `MANIFEST.json`, khớp `bytes` và `sha256`, báo tệp thiếu/thừa, kiểm sidecar `.tar.gz.sha256` khớp `.tar.gz`, và kiểm `cohort_NNNN_bbl_artifacts.manifest.json` đọc được và khớp danh sách tệp trong `.tar.gz`.

Kiểm toàn bộ các thành viên có trong `MANIFEST.json`:

```bash
python scripts/verify_m1_bbl_download.py \
  --root m1data \
  --manifest m1data/MANIFEST.json
```

Kiểm riêng một thành viên đã tải bằng `--include`:

```bash
python scripts/verify_m1_bbl_download.py \
  --root m1data \
  --manifest m1data/MANIFEST.json \
  --member 24120260
```

Script chỉ trả mã thoát `0` khi `status == "PASS"` và không có lỗi nào.

### Cách 2 — Kiểm thủ công bằng `sha256sum` và `MANIFEST.json`

1. Kiểm sidecar của từng cohort ngay trong thư mục `bbl_artifacts/`:

   ```bash
   (cd m1data/m1/members/24120260/archives/bbl_artifacts && sha256sum -c cohort_0151_bbl_artifacts.tar.gz.sha256)
   ```

2. Đối chiếu `bytes` và `sha256` của từng tệp `.tar.gz`, `.manifest.json`, `.tar.gz.sha256` với mục tương ứng trong `m1data/MANIFEST.json` (`files`).

## 5. Cấu trúc bên trong `cohort_NNNN_bbl_artifacts.tar.gz`

Cấu trúc gói được xác định trực tiếp từ mã đóng gói và chính sách `bbl-exception-v1` (các hàm đã đối chiếu: `CohortArchiveMixin._archive_bbl_artifacts()` và `CohortArchiveMixin._validate_bbl_artifact_archive()` trong `src/m1/archive/backup.py`; `apply_bbl_source_policy()` và `validate_bbl_source_policy()` trong `src/m1/archive/bbl.py`, được M2/M3 nhập qua bí danh `src/bbl_handling.py`):

- Mỗi phần tử trong `.tar.gz` là tệp thường với đường dẫn POSIX tương đối tính từ gốc thư mục BBL artifact (`02_bbl_artifacts/bbl-exception-v1` trên Drive), không có symlink hay đường dẫn tuyệt đối:

  ```text
  <folder_key>/<vN>/index.json
  <folder_key>/<vN>/source_bbl/<bbl_path>
  <folder_key>/<vN>/derived_bib/<bbl_path>.bib
  ```

- `<folder_key>` là khóa thư mục của bài báo tạo bởi `arxiv_id_to_folder_key(arxiv_id)` (ví dụ `2501.02643` → `2501-02643`).
- `index.json` (`schema_version: 1`, `policy_version: "bbl-exception-v1"`) lưu `mssv`, `arxiv_id`, `version` và danh sách `items`. Mỗi phần tử trong `items` gồm `bbl_path`, `bbl_sha256`, `status`, `reason`, `source_evidence_path`, `derived_bib_path`, `derived_bib_sha256`, `entry_count`.
- `source_bbl/<bbl_path>` xuất hiện khi `.bbl` đã bị loại khỏi corpus với trạng thái `removed_bib_present`, `removed_bibitem_in_tex` hoặc `converted_and_removed`. Với `retained_conversion_failed`, tệp `.bbl` gốc vẫn nằm trong archive corpus (`cohort_NNNN_corpus.tar.gz`) nên không sao chép vào `source_bbl/`.
- `derived_bib/<bbl_path>.bib` chỉ xuất hiện khi trạng thái là `converted_and_removed` (chuyển đổi ngoại tuyến thành công các trường `\field` có cấu trúc sang BibTeX).
- Tệp đi kèm `cohort_NNNN_bbl_artifacts.manifest.json` ghi `cohort_number`, `archive_filename`, `archive_sha256`, bản đồ `files` (`{đường_dẫn_tương_đối: sha256}`) và `file_count`.

Xem thêm chi tiết chính sách `.bbl` tại [hướng dẫn mã nguồn arXiv](arxiv_source.md#chính-sách-bbl-trong-quy-trình-tải-mã-nguồn) và [quy trình vận hành M1](../operations/m1_production.md#chính-sách-bbl).

## 6. Giải nén và trỏ M2 tới thư mục BBL artifact

1. Sau khi `verify_m1_bbl_download.py` trả mã thoát `0`, giải nén các gói `.tar.gz` vào một thư mục gốc riêng **nằm ngoài** thư mục corpus (ví dụ `m1_bbl_root/`):

   ```bash
   mkdir -p m1_bbl_root
   for archive in m1data/m1/members/24120260/archives/bbl_artifacts/cohort_*_bbl_artifacts.tar.gz; do
     tar -xzf "$archive" -C m1_bbl_root
   done
   ```

2. Sau khi giải nén, `m1_bbl_root/` chứa trực tiếp các thư mục `<folder_key>/<vN>/...` khớp chính xác với các đường dẫn tương đối (`index_path`, `source_evidence_path`, `derived_bib_path`) ghi trong trường `bbl_policy` của `manifest.json` từng bài trong corpus.
3. Khi chạy M2 (hoặc gọi `validate_bbl_source_policy(..., artifact_root=...)` qua `src.bbl_handling`), trỏ tham số thư mục gốc BBL artifact tới `m1_bbl_root/`. Không giải nén đè vào thư mục corpus và giữ `m1_bbl_root/` ở chế độ chỉ đọc trong quá trình M2 xử lý.
