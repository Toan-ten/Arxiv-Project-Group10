# Chuyển tài liệu tham khảo BBL sang BibTeX

Pipeline này đọc tệp `.bbl` trong các archive `source_bbl` của M1, ghi BibTeX theo từng tệp và hợp nhất theo bài báo khi nguồn không mơ hồ. Bộ đọc không thực thi TeX và không tra cứu siêu dữ liệu bên ngoài.

## Chạy pipeline

Tạo môi trường Python 3.10 trở lên và cài `requirements-m2.txt`. Từ thư mục gốc repo mã nguồn, chạy:

```bash
python -m scripts.run_m2_bbl \
  --input /duong/dan/cohort_0017_bbl_artifacts.tar.gz \
  --input /duong/dan/cohort_0031_bbl_artifacts.tar.gz \
  --inventory /duong/dan/inventory.csv \
  --output /duong/dan/ket-qua-m2-bbl
```

Có thể thay archive bằng thư mục đã giải nén. `--inventory` là tệp CSV gồm `archive,path,sha256`; khi có tham số này, pipeline đối chiếu danh sách và SHA-256 của toàn bộ tệp `.bbl` trước khi xử lý. Thư mục đầu ra phải nằm ngoài thư mục đầu vào.

Pipeline nhận các cấu trúc `bibitem`, trường có nhãn `bibinfo`, macro trường của nhà xuất bản, BibLaTeX, Harvard và AMSRefs. Mỗi trường trích xuất có phương pháp và giá trị nguồn trong `field_evidence`. Trường không có bằng chứng được để trống. BibTeX được đọc lại sau khi ghi để phát hiện lỗi cú pháp hoặc mất khóa trích dẫn.

Pipeline giải mã BBL bằng UTF-8. Nếu dữ liệu có byte UTF-8 không hợp lệ, pipeline ghi cảnh báo giải mã và chỉ tiếp tục khi ký tự thay thế không xuất hiện trong tiêu đề, tác giả, năm, DOI, tạp chí hoặc URL đã trích xuất. Byte gốc tiếp tục được xác định bằng SHA-256; lỗi giải mã chạm trường xuất ra khiến tệp mang trạng thái `parse_error`.

## Kết quả

Mỗi lượt xử lý có thư mục `run-<mã kiểm tra>` xác định từ danh sách tệp đầu vào và mã parser:

```text
run-<mã kiểm tra>/
  definition.json
  files/<bài>/v<n>/source_bbl/<tên>.bib
  files/<bài>/v<n>/source_bbl/<tên>.refsection-<n>.bib
  files/<bài>/v<n>/source_bbl/<tên>.json
  papers/<arxiv_id>/bibliography.bib
  papers/<arxiv_id>/evidence.json
  report.json
  attempts/<mã lượt>.json
```

Tệp JSON theo nguồn giữ trạng thái, SHA-256, khóa, trường đã chuẩn hóa, văn bản gốc, phương pháp trích xuất và dấu hiệu danh sách tác giả bị rút gọn. Với BibLaTeX, bằng chứng còn ghi phạm vi `refsection`, tên datalist, số lần xuất hiện và khối nguồn của từng lần xuất hiện. `evidence.json` theo bài chứa các hàng đúng schema bảng `bibtex` của M2, ánh xạ khóa trích dẫn giữa các phiên bản và xung đột trường. `report.json` tổng hợp số tệp, entry và bài cần rà soát. Đầu ra theo bài chỉ được ghi khi tất cả tệp của bài đã đọc được và mỗi phiên bản chỉ có một nội dung BBL xác định.

Nếu một BBL BibLaTeX có nhiều `refsection`, pipeline ghi một tệp BibTeX cho mỗi phạm vi và giữ nguyên citation key. Pipeline không hợp nhất các phạm vi này vào một bibliography chung vì cùng khóa có thể trỏ tới các tài liệu khác nhau. Bài tương ứng mang trạng thái `requires_review`; các BibTeX theo phạm vi vẫn được giữ để đối chiếu.

Trong cùng một `refsection`, một mục BibLaTeX có thể xuất hiện trong nhiều datalist phục vụ các ngữ cảnh sắp xếp. Pipeline chỉ gộp các lần xuất hiện khi khóa, loại mục và các trường công khai (tiêu đề, tác giả, năm, DOI, tạp chí và URL) trùng khớp hoàn toàn. Bằng chứng giữ nguyên từng khối nguồn và SHA-256; bộ đếm đối chiếu số marker trong BBL với tổng số lần xuất hiện nguồn, không chỉ với số mục sau khi khử trùng lặp. Mục cùng khóa nhưng khác trường công khai, hoặc lặp trong cùng datalist, bị từ chối.

Một số kiểu BBL dùng bí danh tĩnh `mcitethebibliography` cho môi trường `thebibliography`. Pipeline chỉ chuẩn hóa khi khai báo bắt đầu/kết thúc khớp mẫu đã xác định và giữ nguyên cấu trúc một danh sách. Các cấu hình TeX điều kiện hoặc định nghĩa ngoài tập hỗ trợ vẫn bị từ chối; parser không thực thi TeX.

Tệp BBL hợp lệ không có entry tạo một tệp BibTeX rỗng và có `entry_count` bằng 0. Trường hợp này không bị ghi nhận là lỗi phân tích.

Chạy lại cùng đầu vào và cùng mã parser dùng lại checkpoint theo tệp sau khi kiểm tra SHA-256 và đọc lại BibTeX. Pipeline không thêm dòng trùng. Đầu vào hoặc mã parser thay đổi sẽ tạo thư mục kết quả khác.

Mỗi lượt chạy ghi thời gian toàn trình, số tệp dùng lại, dung lượng đầu ra và mức RAM đỉnh của tiến trình trên Linux trong `attempts/`. Lượt dùng lại checkpoint được đo riêng với lượt phân tích đầu vào. Khi chạy trên Colab CPU, giữ tệp này cùng cấu hình máy để báo cáo phép đo.

Mã thoát `0` nghĩa là mọi tệp và bài đã xử lý, `1` nghĩa là kết quả theo tệp có thể đã ghi nhưng còn bài cần rà soát, `2` nghĩa là lỗi đầu vào hoặc đầu ra cấp lượt chạy. Mã `0` không thay thế đánh giá độ chính xác từng trường.

## Trường hợp cần rà soát

Nếu một bài có nhiều `.bbl` khác nội dung trong cùng phiên bản, archive BBL đơn lẻ không chứng minh tệp nào thuộc đường biên dịch chính. Pipeline giữ kết quả theo từng tệp và chưa tạo BibTeX hợp nhất cho bài đó. Hãy đối chiếu `.tex`, `.bib`, manifest và đường `\input`/`\include` bằng runner M2 trước khi xác nhận bibliography của bài.

Nếu một tệp có nhiều `refsection`, đối chiếu từng phạm vi với cấu trúc trích dẫn của tài liệu trước khi tạo bibliography hợp nhất. Không gộp các entry chỉ vì citation key giống nhau.

Một mục thiếu tiêu đề hoặc tác giả trong nguồn vẫn được xuất với trường tương ứng để trống. Trường lấy từ khối văn bản hiển thị được ghi phương pháp `rendered_newblock`, `rendered_list`, `rendered_comma_pattern` hoặc `rendered_year_regex`; trường đọc theo nhãn có phương pháp riêng. `authors_truncated` đánh dấu danh sách tác giả có dấu hiệu `et al.` trong nguồn. Mục cần kiểm tra thủ công được xác định bằng nguồn gốc và phương pháp này, không điền nội dung theo phỏng đoán.

Title có dấu nháy và venue kiểu IEEE được ghi `rendered_quote`; tác giả lấy từ tiền tố được ghi `rendered_quote_prefix`. Năm hiển thị dùng `rendered_publication_year`: loại ứng viên nằm trong span định danh, số trang và volume/number; khi có nhiều giá trị thì ưu tiên năm trong ngoặc hoặc cuối entry, còn mơ hồ thì để trống. Title BBL bỏ lệnh định dạng đã hỗ trợ, giữ nhóm và lệnh toán mang nội dung trong `$...$`; `raw`, trường nguồn và `field_evidence` vẫn giữ bằng chứng gốc. Liên kết chỉ chứa DOI không được nhận làm title. Đường chuẩn hóa `.bib` gốc giữ hành vi cũ.

Kiểm thử ngoại tuyến:

```bash
pytest -q tests/test_m2.py tests/test_m2_bbl_pipeline.py
python -m compileall src/m2 scripts/run_m2_bbl.py tests/test_m2_bbl_pipeline.py
```


## Connection to the normal M2 runner

The normal command is python -m scripts.run_m2. Its call path is runner.run ->
parse_versions -> bibliography -> parse_bbl(enriched=True) for a BBL associated
with the selected document and version by Gatherer. Verified .bib/inline entries
take precedence for an existing key; .bbl supplies otherwise missing keys.
The regular runner writes the official elements/hierarchy/bibtex tables.

Runner thường giữ bibliography đã đọc và kiểm tra hợp lệ khi phần thân TeX
không dựng được cây: phiên bản mang trạng thái `bibliography_only`, chỉ góp
`bibtex`, không tạo `elements`/`hierarchy`. Working outcome giữ lỗi phần thân
gốc trong `body_parse_error`, loại nguồn và đường dẫn trong
`bibliography_sources`, cùng raw evidence và alias theo phiên bản. Các phiên
bản `success` được hợp nhất trước để bibliography được cứu không đổi key
hay alias của chúng. Lỗi xác minh nguồn/gathering hoặc lỗi bibliography vẫn
là `parse_error`; không dùng BBL của phiên bản khác. Xem hợp đồng trạng thái,
`nocite` và resume trong [docs M2](m2.md).

python -m scripts.run_m2_bbl is a separate artifact conversion command. The normal
runner does not invoke run_bbl_pipeline, search downloaded archive packages, or
automatically ingest its generated .bib outputs. Missing external artifacts must
be supplied through a separately verified input association; never copy another
version's bibliography into raw M1 data.

The standalone converter retains separate BibLaTeX refsections for review.
The regular M2 parser rejects non-global refsections until source-scoped citation
mapping is implemented; it must not flatten them into one publication bibliography.

## Integration safety checks

- A conversion failure is parse_error, including a BibTeX rendering failure after
  entry extraction. It cannot produce success with an empty publication.
- Harvard item markers are read at top level; conditional/dynamic item creation
  is rejected. Nested quoted markers do not create references.
- AMSRefs wrappers are read with balanced environment handling. Unverified text
  or commands after biblist/bibdiv are rejected.
- Unsafe Windows/POSIX artifact paths and output-path collisions across archives
  are rejected before a run directory is created. Cached output paths are checked.
- Missing author metadata has complete=false in field_evidence.
- Use one writer per output. The artifact reader currently retains all selected
  BBL bytes in memory; large artifact campaigns need a memory/scale qualification.

Bộ đọc chấp nhận các setup tĩnh đã kiểm tra: khoảng cách danh sách literal (kể
cả `plus`/`minus`, tên length không ngoặc), màu RGB, hyphenation, helper dấu
`cfudot`/`cprime`/`polhk`, fallback liên kết và ký hiệu toán. `bibitemdeclare`
phải khớp key của bibitem liền sau. Khai báo boolean không chọn nhánh; điều kiện
bao mục vẫn bị từ chối. `ifmmode` cục bộ chỉ được đi qua khi cả hai nhánh không
chứa cấu trúc bibliography hay lệnh đọc tệp. AMSRefs giữ nhiều editor trong
bằng chứng; BibLaTeX nhận preamble tĩnh và marker missing, không tạo entry cho
key mà nguồn báo thiếu. Các định nghĩa chưa nhận diện vẫn báo lỗi.

Title có `ifmmode` cục bộ chọn nhánh theo ngữ cảnh toán/văn bản của chính
trường; giữ cả hai nhánh trong raw và field_evidence. Nhãn title rỗng vẫn là
null. Mục Harvard đã hiển thị được giữ kể cả không cite, như bibitem thủ công.
Audit nhận tùy chọn `--alias-checkpoint <result.json>` (có thể lặp) để đọc
alias theo phiên bản từ checkpoint khi coverage cũ đã lược mapping. Công cụ
kiểm checksum, trạng thái, key nguồn và toàn bộ dòng bảng đích trước khi
nhận alias; schema ba bảng M2 không đổi.

Tên tác giả có nhãn REVTeX được giải mã dấu TeX đã biết và cặp marker họ tên tĩnh; raw và trường nguồn vẫn được giữ. Nhãn rỗng hoặc macro chưa hiểu làm bằng chứng tác giả không đầy đủ. Điều kiện trong tên không được diễn giải. Tên tác giả `.bib` gốc giữ nguyên.

Title BBL bỏ wrapper ngôn ngữ/font/trích dẫn và màu literal đã biết, giữ display của liên kết, chuyển chỉ số và ký hiệu hóa học sang vùng toán. Chỉ tính `raisebox` literal và mẫu số La Mã literal có giới hạn; cấu trúc động chưa hiểu vẫn giữ bằng chứng để rà soát.

Bộ đọc năm che thêm volume/page sau macro journal AAS và ngày truy cập; năm học dạng `2023/2024` để trống vì không phải một năm xuất bản xác định. Không dùng số trang hoặc năm truy cập thay năm xuất bản.

Audit giữ số đo tất cả control word để đối chiếu baseline, đồng thời ghi riêng `formatting_outside_math_*` theo quy ước sau MS1. Nhãn rỗng/n.d. không chứng minh LOST; năm dạng khoảng cần REVIEW. Năm AMSRefs/Harvard lấy từ nhãn tường minh; year context loại title, định danh, ISSN và số trang độc lập với parser. Nhận diện inline dùng cùng chế độ enriched của runner; test logic audit dùng đầu vào cố định.

Ngoại lệ chuẩn hóa title `.bib`: chỉ giá trị legacy có lệnh định dạng ngoài math hoặc control word font dính chữ mới dùng cùng bộ đọc title BBL trên trường nguồn còn nguyên ngoặc. Các title khác và các trường `.bib` khác giữ chuẩn hóa hiện hành. Không tách token lạ trong nguồn để đoán chữ; raw/fields luôn giữ nguyên.

Bộ đọc APA giữ vùng APACrefauthors, atitle/btitle và year tường minh; danh sách có ellipsis vẫn không đầy đủ. Tên REVTeX chỉ giải cặp ifmmode check/v khi hai nhánh biểu diễn cùng chữ; các nhánh khác giữ null. Với marker tác giả lặp `---`, bộ đọc chỉ lấy title sau năm có ngoặc, không suy lại tên từ entry trước.

## Nhóm A theo Q&A

Phiên bản thuộc **Nhóm A** khi có tệp `.bbl` (ở layout `corpus` trong `<paper>/vN/` hoặc layout `artifact` qua `bbl_policy` / `--bbl-artifacts` gồm `cohort_XXXX_bbl_artifacts.tar.gz`, `.manifest.json`, `.tar.gz.sha256` hoặc `<paper>/bbl/`), không có tệp `.bib` và không có `\bibitem` hay `\begin{thebibliography}` đang hoạt động trong `.tex`. Cả hai layout dùng chung một bộ đọc `parse_bbl(..., enriched=True)` của nhánh nền và không xóa hay di chuyển tệp `.bbl`.

- **Thân TeX parse được**: giữ hành vi `success`, dựng đủ `elements`/`hierarchy` và lấy bibliography từ `.bbl`.
- **Thân TeX lỗi đường biên dịch hoặc không dựng được cây**: nếu có đúng 1 `.bbl` hoặc đúng 1 `.bbl` khớp stem của `document_root` đã xác định duy nhất, runner vẫn chuyển đổi bibliography (không tạo `elements`/`hierarchy`), giữ key/alias của các phiên bản `success` trước rồi mới hợp nhất phần cứu. Khi thân TeX/đường biên dịch lỗi ở bước chuẩn bị, `versions_detail` và `version_outcomes` mang trạng thái `bbl_fallback` cùng `bbl_provenance` (`bbl_path`, `bbl_sha256`, `entries`, `source_layout`, `tex_error`); khi cây lỗi sau khi đường biên dịch và bibliography đã xác minh, trạng thái `bibliography_only` giữ nguyên và vẫn ghi nhận `bbl_provenance`.
- **Không đủ điều kiện / mơ hồ / lỗi**: nhiều `.bbl` không khớp duy nhất stem root, thiếu bằng chứng artifact, lỗi toàn vẹn hoặc `parse_bbl` từ chối đều giữ `parse_error` / `input_error` và ghi `not_converted`, không phỏng đoán.

Mỗi lượt `runner.run` ghi nguyên tử tệp `bbl_conversion_notes.csv` (mỗi phiên bản Nhóm A đúng một dòng, không nhân đôi khi resume) với các cột `arxiv_id, version, bbl_path, bbl_sha256, source_layout, status, entries, reason`, trong đó `source_layout` là `corpus|artifact` và `status` là `converted|bbl_fallback|not_converted`.

### Điều phối Nhóm A theo cohort cho cả 4 thành viên

Module `src/m2/bbl_qa.py` và CLI `scripts/run_m2_bbl_qa.py` (cùng notebook Colab mỏng `notebooks/m2/m2_bbl_qa_convert.ipynb`) điều phối quy trình cho cả 200 cohort theo `config/group10_id_ranges.json`:

```bash
python -m scripts.run_m2_bbl_qa \
  --source 24120010=/duong/dan/24120010/archives \
  --source 24120035=/duong/dan/24120035/archives \
  --source 24120232=/duong/dan/24120232/archives \
  --source 24120260=/duong/dan/24120260/input \
  --output /duong/dan/ket-qua-bbl-qa \
  --scratch /duong/dan/scratch
```

- Có thể lọc phạm vi bằng `--cohorts` (ví dụ `1,51,101-102`) và `--limit-cohorts`.
- Với mỗi cohort, pipeline bỏ qua tệp `.lock`, kiểm tra triplet và SHA-256 trước khi giải nén vào `scratch`, xóa sạch `scratch` của cohort ngay sau khi xong, xác định các phiên bản Nhóm A bằng quét nguồn nhẹ rồi chỉ chạy `runner.run(..., selected_versions=...)` trên nhóm này. Cohort lỗi hoặc thiếu tệp/SHA bị đánh dấu `blocked` và chạy tiếp cohort khác.
- Checkpoint `qa_checkpoint.json` theo `(MSSV, cohort)` lưu fingerprint đầu vào, mã `src/m2/*.py` và checksum đầu ra để lượt chạy lại bỏ qua cohort đã xong.
- Tổng hợp nhóm được ghi nguyên tử tại `<output>/<MSSV>/summary.json`, `<output>/group/bbl_conversion_notes.csv` (bổ sung cột `mssv`), `<output>/group/group_summary.json` và `<output>/group/jupyter_book_note_vi.md`.

### Chọn `.bbl` khi nhiều tệp, nhãn `source_layout` và gộp nhanh từ checkpoint

- **Quy tắc chọn `.bbl` theo thứ tự bằng chứng**: khi một phiên bản Nhóm A có nhiều tệp `.bbl`, bộ chọn chỉ chấp nhận bước đầu tiên có bằng chứng duy nhất:
  1. Trùng stem với root `\documentclass` đang biên dịch (kể cả khi thư mục mirror giống hệt từng byte hoặc có bản sao `.bbl` cùng stem, cùng SHA-256).
  2. Khớp duy nhất tên tệp trong `\bibliography{...}` / `\addbibresource{...}` của root.
  3. Có `>= 2` root `\documentclass` độc lập (bài chính + supplement) với ít nhất một root mang trích dẫn/yêu cầu thư mục và mỗi `.bbl` khớp stem đúng một root (hoặc khớp tiền tố duy nhất thành song ánh 1-1 khi số `.bbl` bằng số root, ví dụ `main.bbl`↔`main_arXiv.tex`, `supplementary.bbl`↔`supplementary_arXiv.tex`): chuyển đổi tất cả và hợp nhất bằng cơ chế union/alias của `unify` (khóa trùng khác nội dung được alias theo SHA-256 như quy tắc liên phiên bản), giữ `source_file` từng entry, không làm hỏng `elements`/`hierarchy` của root chính; `bbl_conversion_notes.csv` ghi `bbl_path` dạng `a.bbl; b.bbl` và `bbl_sha256` tương ứng.
  4. Gói `bibunits`: khi toàn bộ `.bbl` sau khử bản sao trùng khớp dãy `bu1.bbl`..`buN.bbl` và nguồn TeX (hoặc quét rẻ nguồn khi thân TeX lỗi) có `\usepackage{bibunits}` cùng số lần `\putbib`/`\begin{bibunit}` khớp đúng `N`, chuyển đổi và hợp nhất tất cả như quy tắc 3 (`rule_s4_bibunits_union`).
  5. Còn lại giữ `not_converted` kèm danh sách ứng viên và lý do cụ thể.
  Ngoài ra, phiên bản có `\bibliography`/`\addbibresource` trỏ tới tệp BibTeX mang đuôi khác (như `bib.tex`) không bị gắn nhầm nhãn `not_converted` Nhóm A.
- **Tích hợp bộ đọc `.bbl` (S5)**: `Gatherer` và `_read_bbl_entries` dùng `decode_bbl` trên bytes gốc của `.bbl` (UTF-8, cp1252, Latin-1 sạch) và giữ `source_provenance` (`encoding`, `sha256`); giải mã `key_aliases` từ BibLaTeX để nhận diện và chuẩn hóa citation về khóa chính mà không sinh entry giả và giữ nguyên khóa hợp lệ của `citation_aliases`; cho phép `allow_missing_global=True` và hợp nhất nội tệp khi TeX có bằng chứng `biblatex` dùng `\begin{refsection}`/`\newrefsection`/`refsection=...`, đồng thời từ chối khi thiếu bằng chứng hoặc khi cùng khóa trỏ tới công trình khác nhau trên đường chính.
- **Nhãn `source_layout`**: phản ánh nơi tệp `.bbl` thực sự được đọc (`corpus` trong `<paper>/vN/` hoặc `artifact` từ bằng chứng ngoài), kể cả khi một phiên bản chứa hỗn hợp `.bbl` ở cả hai vị trí hoặc chuyển đổi thất bại ở bước fallback.
- **Gộp nhanh `--aggregate-only` và thống kê chất lượng trường BibTeX**: `scripts/run_m2_bbl_qa.py --aggregate-only --output <dir>` (hỗ trợ tùy chọn `--aggregate-output <out>` để đọc chỉ-đọc từ `<dir>`) dựng lại `<MSSV>/summary.json` và `group/*` hoàn toàn từ `qa_checkpoint.json`, `bbl_conversion_notes.csv`, Parquet và `papers/*/result.json` cục bộ sau khi xác minh SHA-256, không chạm nguồn gốc hay chạy lại parser. Cả `summary.json` và `group_summary.json` đều ghi `bibtex_quality` gồm số entry, tỷ lệ thiếu `title`/`authors`/`year`, `entry_type=misc`, phân tách theo định dạng (`bibitem`/`biblatex`) và theo `field_evidence.method`.

## Đánh giá trường và chế độ đọc bằng chứng

`scripts/eval_m2_bbl_fields.py` dựng tập đối chiếu ngoại tuyến từ `.bib` và
`.bbl` có cùng bài, phiên bản và citation key. Công cụ quét tar trực tiếp,
không giải nén hoặc chạy TeX. Có thể truyền nhiều `--archive`; corpus và
artifact cùng cohort, cùng thư mục được ghép trước khi lập chỉ mục. Mỗi BBL
phải có toàn bộ khóa trong BibTeX; khóa nguồn có trường xung đột bị loại.
Việc cùng tồn tại và khớp khóa không tự chứng minh BBL còn đồng bộ với lần
chạy BibTeX cuối; cần giữ giới hạn này khi diễn giải precision.

```bash
PYTHONPATH="$PWD" .venv/bin/python scripts/eval_m2_bbl_fields.py \
  --freeze --corpus-dir /duong/dan/corpus-archives \
  --gold-dir /duong/dan/gold --output /duong/dan/eval_baseline.json
# Nếu BBL đã chuyển ra artifact, truyền cả hai archive tương ứng:
PYTHONPATH="$PWD" .venv/bin/python scripts/eval_m2_bbl_fields.py \
  --freeze --archive /duong/dan/cohort_0001_corpus.tar.gz \
  --archive /duong/dan/cohort_0001_bbl_artifacts.tar.gz \
  --gold-dir /duong/dan/gold-artifact
PYTHONPATH="$PWD" .venv/bin/python scripts/eval_m2_bbl_fields.py \
  --gold-dir /duong/dan/gold-artifact --output /duong/dan/eval_after.json
```

`manifest.json` giữ hash archive, seed và hash hai JSONL. `identities.jsonl`
giữ bài/phiên bản/key và SHA-256 của BibTeX/BBL; `entries.jsonl` giữ bytes BBL,
trường đối chiếu và partition. Tập vàng đã có manifest không được ghi đè.
Partition theo bài với seed `20261201`, khoảng 70% dev và 30% holdout; mọi
phiên bản của cùng bài cùng partition. Cả lỗi đọc BBL cũng góp vào mẫu số
recall/coverage. Precision = số trường đúng / số trường được điền; recall =
số trường đúng / số trường nguồn có giá trị; coverage = số trường được điền /
tổng số entry. Với `entry_type`, `misc` là abstention. Chuẩn hóa bỏ định dạng
TeX/ngoặc, gộp khoảng trắng, casefold và dấu câu cuối; tác giả so theo thứ tự
BibTeX, họ và chữ đầu tên. Công cụ ghi số đếm, kết quả theo style/phương pháp,
lỗi parse và các trường không khớp để kiểm tra giới hạn phép đo.

Các quy tắc mới đã qua cổng precision được ghi `title_ams_emph`,
`authors_ams_prefix` và `type_bibinfo_journal`. Title `emph` chỉ được nhận sau
một vùng tên có initials khớp toàn bộ và trước dấu phẩy; `et al.` trong emphasis
không phải title. Dấu hiệu journal có nhãn cho `article`; loại khác thiếu
bằng chứng vẫn là `misc`. Quy tắc `enquote` và tách tên surname/initials mới
chưa đạt ngưỡng nên không bật. Kết quả từng đợt và số mẫu kiểm định được lưu
ngoài repo; đặc biệt cần đọc số mẫu trước khi suy rộng kết quả holdout nhỏ.

`parse_bbl` nhận thêm bytes. Bộ giải mã thử UTF-8, cp1252 rồi Latin-1 theo
thứ tự, chỉ nhận toàn văn không có ký tự điều khiển ngoài tab/xuống dòng.
Không dùng ký tự thay thế; provenance từng entry giữ encoding và SHA-256
bytes gốc. Đây là API của bộ đọc: `Gatherer` và converter standalone hiện
vẫn có lớp giải mã riêng, cần tích hợp ở các lớp gọi trước khi coi lỗi
encoding trong runner đã được sửa. Bản ghi BibLaTeX thiếu family giữ nguyên
auxiliary nhưng để toàn danh sách authors null. `annotation` và `keyalias`
được giữ làm bằng chứng; alias phải có đích trong cùng refsection, không
xung đột hoặc tạo vòng. Lớp gọi cần dùng `key_aliases` trong metadata để giải
citation bằng alias; bộ đọc không sinh thêm entry giả.

`parse_bbl(..., allow_missing_global=True)` đọc BBL chỉ có refsection khác 0
và giữ số phạm vi gốc. Mặc định vẫn từ chối; tùy chọn này phục vụ kiểm định
và xuất bằng chứng có phạm vi, không cho phép hợp nhất citation qua section.
Setup chỉ được bỏ qua với mẫu layout/link đã kiểm tra hoặc helper không được
tham chiếu ở phần còn lại. `bysame` ở đầu bibitem chỉ tái dùng danh sách tác
giả hoàn chỉnh của entry ngay trước trong cùng BBL; thiếu bằng chứng để null.
Không áp dụng suy đoán tác giả cho các nguồn khác hoặc phiên bản khác.

Có thể chạy lại các ca lỗi với snapshot bytes đã đối chiếu từ tar:

```bash
PYTHONPATH="$PWD" .venv/bin/python scripts/eval_m2_bbl_fields.py \
  --recheck-csv /duong/dan/not_converted.csv \
  --r4-sources /duong/dan/r4_sources.json \
  --recheck-output /duong/dan/r4_recheck.csv
```

Snapshot là danh sách các dòng CSV gốc, thêm `files` gồm `path`, `sha256`,
`base64` và nguồn archive/member. Script kiểm lại hash bytes và hash trong
CSV trước khi đọc. `reader_ok` chỉ xác nhận API đọc được; cột
`integration_required` chỉ phần việc còn ở lớp gọi. Các ca chọn nhiều BBL
hoặc thiếu bibliography request luôn giữ `out_of_scope`, kể cả khi từng tệp
đọc được riêng lẻ.

BBL chỉ chứa các record BibTeX hoặc các record AMSRefs `\bib` không có wrapper
được chuyển sang bộ đọc dữ liệu có nhãn tương ứng. Toàn văn phải khớp grammar;
văn bản/lệnh thừa sau record vẫn bị từ chối. Wrapper mcite chỉ được chuẩn hóa
khi có alias tĩnh hợp lệ (target có hoặc không có ngoặc); guard hay conditional
chưa hiểu tiếp tục là lỗi, không tự bỏ chúng để tăng tỷ lệ đọc.

Các trường title/authors mới giữ riêng giá trị trước khi bổ sung trong metadata
nội bộ để đối chiếu identity. `unify` tiếp tục dùng bằng chứng cũ khi quyết định
ghép khóa, đồng thời union trường mới vào kết quả. Nhờ vậy việc tăng độ phủ
trường không tự làm gộp key/đổi alias hoặc thay cách chọn `nocite` của bản success;
metadata nội bộ này không thêm cột vào bảng `bibtex`.

## Đánh giá trường và gate chất lượng R5/R6

`scripts/eval_m2_bbl_fields.py` đóng băng cặp `.bib`/`.bbl` theo citation key,
đọc trực tiếp tar và không thực thi TeX. `--retain-gold <bộ-cũ>` giữ các cặp cũ
khi mở rộng; bộ mới có manifest và SHA-256 riêng. Chia dev/holdout theo bài,
seed `20261201`, để các phiên bản của cùng bài luôn ở cùng một tập.
Trường title và author chuẩn lấy từ `fields` gốc của `.bib`, trước phép
chuẩn hóa legacy có thể làm mất dấu TeX hoặc nhóm toán.

Phép so title giải mã accent, bỏ wrapper định dạng và dấu câu cuối, gộp
khoảng trắng, casefold; giữ lệnh và nhóm mang nghĩa trong math. Tác giả được
so theo thứ tự họ và chữ đầu tên riêng; danh sách có `et al.`/`others` hoặc
cờ rút gọn được so tiền tố đúng hướng và đếm riêng trong `prefix_match`.
Không coi danh sách thiếu người, không có dấu rút gọn, là khớp hoàn chỉnh.

`stale_bbl` chỉ được loại khỏi mẫu số khi ít nhất hai trường tường minh
trong chính BBL mâu thuẫn với `.bib`, độc lập với kết quả parser. JSON vẫn
báo số đo `unfiltered`, số entry bị loại và mọi thống kê theo field/method.
Sai khác còn lại được ghi `extraction_error` hoặc `normalization`; CSV lấy
mẫu phân tầng có seed, tối đa 300 dòng, còn thống kê dùng toàn bộ tập.

Dùng `--implementation-root <snapshot>` để nạp parser lịch sử dưới namespace
riêng, cùng một evaluator và tập vàng. `--candidates` chỉ đo các ứng viên
R6; có thể kết hợp snapshot trước R6 để các gate hiện hành không ảnh hưởng
phép thử. Tham số `--mismatch-csv <file>` ghi mẫu phục vụ rà soát.

`R6_SUPPRESSED_METHODS` ngừng xuất các cặp field/method có precision holdout
dưới 0,95. Giá trị bị loại còn trong `field_evidence.rejected_value`, nguồn
và raw được giữ; `complete=false`. `R6_ENABLED_METHODS` chỉ nhận quy tắc mới
khi precision dev và holdout cùng đạt 0,97 và có ít nhất 30 dự đoán holdout.
Các ứng viên chưa đạt gate vẫn tắt. Snapshot `_identity_fields` giữ hành vi
định danh trước thay đổi để không đổi key/alias giữa các phiên bản.

DOI resolver (`https://doi.org/`, `http://dx.doi.org/`) và DOI thuần được so
như cùng một định danh. Nhóm `extraction_error` trong thống kê sai khác còn
bao gồm trường chưa trích so với `.bib`; precision chỉ tính trường có dự đoán.
Một trường có trong `.bib` nhưng không được BBL in ra vẫn phải để trống.
Nhánh bibitem inline dùng cùng gate và giữ identity trước enrichment.
