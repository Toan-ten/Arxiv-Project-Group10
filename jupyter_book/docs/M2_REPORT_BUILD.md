# Final M2 report: evidence, build and delivery

## Scope

The M2 report is written in Vietnamese, consistent with M1, and extends the existing report repository. M1 source/data, the landing page, appendix, M1 tests and poster are preserved from main. The report branch incorporates main through a normal merge; no published history is rewritten. After the team merged foundation PR #7, the actual-data update continues on `docs/m2-final-data-20261204` with a separate PR. The source/parser repository is read-only.

The previous M2 placeholders are superseded by `report_book/data/m2_final/`, a small curated source-data bundle. Raw Drive metadata, error messages, large Parquet and download-confirmation pages remain in ignored `.report-build/`. No parser/crawler, M3 matching, predictions or MRR evaluation runs during report preparation or compilation.

## Sources and reconciliation

The authoritative final merge is `merged-m2-group10-full-cohorts-0001-0200/` in the user-supplied final Drive folder. Actual timing/RSS/storage comes from the separate benchmark Drive folder. Public provenance links and SHA-256 values are retained in the bundle receipt and the Book reproducibility page.

Preparation verifies:

- `GROUP_MERGE_COMPLETE.json` against the full SHA-256 of `manifest.json`;
- source CSV/JSON and metadata files against the manifest;
- 200 unique cohorts, non-overlapping four-member ranges and member ownership;
- 20,000 publications and 32,257 unique version identities; CSV/JSON agreement;
- four outcome counts across versions, member summaries and cohort measurements;
- all final table totals across marker, manifest, source members and benchmark;
- wall/active sums, publication-weighted mean time, maximum RSS and member storage across cohort/member/group records;
- available local Parquet file sizes, SHA-256, row counts and projected kind counts.

For this update only `elements.parquet` was downloaded, streamed to ignored storage, fully SHA-256 checked and profiled with `kind` projection in 65,536-row batches. It has 20,000 row groups and 8,925,857 rows. The other full Parquet files and underlying ZIP evidence were not independently rehashed here. Their declared rows are cross-checked in metadata; the Book states that boundary.

The merge marker is verified while `dataset_ready=false` remains visible. The report does not convert structural validation, partial export or a quality label into semantic accuracy. Missing before-dedup counts remain not measured. CPU-only Colab remains independently unverified.

## Reproduction

Install the report environment from `requirements-dev.txt`; this includes `report_book/requirements.txt` with PyArrow 26.0.1 for preparation. Use a separate environment from any poster-specific root pins. Node 22.17.0/npm and Python 3.14.1 were used locally; Jupyter Book remains 2.1.7.

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.venv\Scripts\python.exe scripts/prepare_m2_final.py --merged-dir <completed-merge> --benchmark-dir <actual-benchmark>
.venv\Scripts\python.exe scripts/validate_report.py
.venv\Scripts\python.exe -m pytest tests -q
.venv\Scripts\python.exe scripts/build_report.py --fresh
.venv\Scripts\python.exe scripts/preview_report.py --port 8000
```

`M2_MERGED_DIR` / `M2_BENCHMARK_DIR` are alternatives to CLI source paths. `M2_REPORT_INPUTS` selects a prepared compact bundle during compilation. A normal clone already contains the compact input bundle; CI does not download external scientific data. Preparation backs up prior bundles in `.report-build/final-input-backups/`. Generated CSV uses canonical LF and bundle-local Git attributes preserve exact bytes on Windows/Linux, because receipt hashes must survive checkout.

Full source filenames, commands and checksum checks are retained in the operational appendix below; the public `report_book/m2/data-contract.md` keeps source links and metric definitions. Raw data is not required for ordinary Book builds from the checked-in compact bundle.

## Verification performed

- Report tests: `python -m pytest tests -q --basetemp=.report-build/pytest-final-m2-portable`: **23 passed**.
- Source evidence checks: three selected synthetic tests from `test_m2_coverage_first.py`, covering native-kind/schema conformance, prose/math reconstruction and own-version citation diagnostics: **3 passed, 17 deselected**. Bytecode/cache writes were disabled and temp files placed under report `.report-build`; source worktree remains unchanged. No corpus parsing was rerun.
- Validator: **17 TOC pages, 35 notebook code cells, 19 local links**, final bundle receipt valid.
- `pip check`: no broken requirements.
- Clean HTML build `.report-build/20261204T160902577532Z`: **exit 0**, six executed notebooks/35 cells, six Plotly outputs and twelve M2 tables generated from data during compilation. Whole Book: 40 tables, eight Matplotlib PNGs; **543 HTML links/assets passed**.
- Theme metadata warning `extra key ignored: multiple` remains non-fatal; strict build returns 0. Theme choice is unchanged from main; custom CSS is scoped to M2.
- Browser check `.report-build/browser_final_m2.py`: English pages, loaded architecture SVG, all six charts, real-number tables, hover/zoom, mobile navigation and dark mode passed. Viewport/document width is 390/390 px; no page errors. Screenshots/results stay in ignored `.report-build/final-m2-screenshots/` and `browser-final-m2-results.json`. A wide benchmark table was split into workload/time/resource tables after visual review.

## Remaining evidence limits

Before-union element/BibTeX counts were not measured, so no dedup savings are invented. Independent CPU-only setup evidence, average RSS, peak disk and a real elapsed clock across parallel member sessions remain unavailable. Member-output storage and consolidated-group storage are separate quantities. Source/runtime releases may vary by campaign; the inspected code commit is not substituted for provenance of every produced record.

The actual-data work was merged through PR #12. The final presentation update starts from main at 5551228 on a new branch. After a green PR build and a conflict check, the user authorizes merging and the normal main-only Pages deployment. Verify the public M2 pages after deployment.


## Phụ lục vận hành và kiểm định M2

# Dữ liệu nguồn và hướng dẫn biên dịch tái lập

## Nguồn đầu vào chính thức của nhóm

Bộ dữ liệu cuối nằm trong [thư mục kết quả cuối của Nhóm 10](https://drive.google.com/drive/folders/1vVUHn52LH-GTjs_nr-P5vyKgGnDXkEsZ), tại `merged-m2-group10-full-cohorts-0001-0200/`:

- `GROUP_MERGE_COMPLETE.json`, `manifest.json`, `source_members.json`;
- `version_results.csv`, `version_results.json`;
- `benchmark_summary.json`, `benchmark_by_member.json`;
- `elements.parquet` phục vụ phân bố loại phần tử; có thể bổ sung `bibtex.parquet` và `hierarchy.parquet` cục bộ để kiểm tra checksum toàn tệp và số dòng;
- `member_manifests/` vẫn là bằng chứng nguồn gốc của bước hợp nhất; báo cáo không thay thế hoặc sửa đổi thư mục này.

[Thư mục benchmark thực tế](https://drive.google.com/drive/folders/1Aon9BATTTOSKaKxECLxxwyzPiZXMp9Tq) cung cấp `benchmark_group10_m2.json`, `per_member_benchmark.csv`, `per_cohort_benchmark.csv` và `benchmark_limitations.md`. Đây là nguồn đo chính cho thời gian/RSS/dung lượng, thay vì bản tổng hợp của bước hợp nhất vốn tập trung vào số đếm.

## Chuẩn bị đường dẫn cục bộ

Tải hoặc sao chép các tệp nguồn đã hoàn tất vào hai thư mục cục bộ không được Git theo dõi. Không trỏ script đến thư mục đang được một đợt chạy ghi dữ liệu. Không commit Parquet lớn, tệp nén và đường dẫn thô/riêng tư.

Khi đã có môi trường ảo của báo cáo và Node/npm, chạy từ thư mục gốc của kho báo cáo:

```powershell
$env:M2_MERGED_DIR = 'C:\path\to\merged-m2-group10-full-cohorts-0001-0200'
$env:M2_BENCHMARK_DIR = 'C:\path\to\actual-benchmark'
.venv\Scripts\python.exe scripts/prepare_m2_final.py
.venv\Scripts\python.exe scripts/validate_report.py
.venv\Scripts\python.exe -m pytest tests -q
.venv\Scripts\python.exe scripts/build_report.py --fresh
.venv\Scripts\python.exe scripts/preview_report.py --port 8000
```

Cũng có thể truyền trực tiếp `--merged-dir`, `--benchmark-dir` và `--output`. Đường dẫn nguồn là cấu hình, không gắn cứng thư mục cá nhân. Bước chuẩn bị dùng Python/PyArrow khai báo trong `report_book/requirements.txt`, kiểm tra SHA-256 theo luồng và chỉ đọc cột `kind` từ `elements.parquet` hiện có theo batch 65,536 dòng. Bước này không gọi crawler/parser hoặc tải dữ liệu.

## Gói đầu vào trích gọn có thể công khai

Bước chuẩn bị tạo `report_book/data/m2_final/` gồm:

- `merge.json`: phạm vi xác minh giới hạn, tổng số dòng các bảng, khoảng cohort, dung lượng và kết quả kiểm tra Parquet hiện có;
- `benchmark.json`, `members.csv`, `cohorts.csv`: số đo thực tế đã loại đường dẫn riêng tư;
- `versions.csv.gz`: dữ liệu trích về định danh/kết quả/chất lượng của từng phiên bản, không chứa đường dẫn;
- `element_kinds.csv`: số lượng từng loại phần tử tính theo batch;
- `receipt.json`: SHA-256 nguồn gốc, liên kết thư mục nguồn, mô tả phép biến đổi và checksum của gói trích gọn.

Biên nhận được kiểm tra trước khi biên dịch. Khi tạo lại, gói trích gọn hiện có được sao lưu tại `.report-build/final-input-backups/`, là thư mục bị Git bỏ qua. Thông báo lỗi thô, trường mã số sinh viên, đường dẫn Drive và dữ liệu khoa học dung lượng lớn không được chép vào gói báo cáo. Để build từ gói đã chuẩn bị khác, đặt `M2_REPORT_INPUTS` đến thư mục tương ứng; gói phải có biên nhận hợp lệ.

## Các phép kiểm tra và ý nghĩa

Bước chuẩn bị từ chối phiên bản trùng, khoảng cohort thiếu/chồng lấn, checksum giữa tệp đánh dấu và manifest không khớp, CSV/JSON không khớp, số đếm thành viên/cohort/nhóm không nhất quán, mẫu số tỷ lệ thành công sai và cách tổng hợp wall time/RSS/dung lượng không nhất quán. Parquet hiện có cục bộ được đối chiếu với dung lượng khai báo, SHA-256 toàn tệp và số dòng.

Quá trình biên dịch đọc gói trích gọn, tính tỷ lệ/độ bao phủ bài báo và sinh bảng cùng biểu đồ tương tác. Lỗi thực thi notebook không bị bỏ qua. Notebook M2 tắt cache thực thi; CI build từ thư mục đầu ra mới. Các hình thống kê không lấy từ output đã lưu hoặc ảnh chụp dán vào.

Script `import_m2_snapshot.py` trước đây hỗ trợ một snapshot benchmark lịch sử gồm bảy tệp với định dạng khác. Script này không được dùng để diễn giải lại định dạng kết quả cuối của nhóm. Số đếm trước deduplication và bằng chứng xác minh điều kiện chỉ dùng CPU vẫn chưa có; dữ liệu thiếu không bao giờ được đổi thành 0.

Xem thử: `http://127.0.0.1:8000/Arxiv-Project-Group10-Report/overview-1/`. Đầu ra build là `report_book/_build/html`; CI chỉ tải lên thư mục này. Mã nguồn báo cáo, bằng chứng chuẩn bị dữ liệu và đầu vào lớn bên ngoài có vai trò riêng.


### Mốc rà soát triển khai



Phần rà soát triển khai bao gồm `src/m2/{latex,parser,bibliography,runner}.py`, các module root/include, `scripts/m2_coverage_first.py` và các kiểm thử liên quan trong kho mã nguồn. Snapshot mã nguồn cục bộ được kiểm tra cho lần cập nhật này là `f8b1574`; đây là mốc tham chiếu khi rà soát, **không phải** SHA chạy thực tế được suy ra cho mọi đợt xử lý của thành viên. Bộ dữ liệu cuối kết hợp bằng chứng strict và đầu ra phục hồi, kể cả các lần hợp nhất dữ liệu của một thành viên qua nhiều đợt chạy. Phạm vi bảo đảm của những bước xác minh này không đồng nghĩa mọi bản ghi đều xuất phát từ một lần chạy parser duy nhất không có lỗi.

Quá trình biên dịch báo cáo không gọi parser hoặc pipeline phục hồi.

## Kiểm tra bản trình bày cuối

Bản biên tập chỉ sửa M2 và CSS có phạm vi `.m2-*`; dữ liệu benchmark không đổi. 23 tests pass; validate pass 17 trang, 35 code cells, 23 liên kết nội bộ. Build sạch sinh 8 biểu đồ Plotly và 13 bảng M2, kiểm tra 547 liên kết/assets HTML. Trình duyệt kiểm tra sáu trang M2, tám biểu đồ, hover/zoom, mobile 390 px và dark mode; không có page error. Các tỷ lệ trích xuất được tính từ phiên bản có nội dung trên toàn bộ phiên bản của từng thành viên; bảng chi tiết vẫn giữ cả bốn trạng thái.
