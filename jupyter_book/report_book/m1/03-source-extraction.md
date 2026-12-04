# Thu thập và trích xuất mã nguồn LaTeX

## 1. Đối sánh các phương thức tải nguồn và lựa chọn điểm cuối

Sau khi xác định danh sách các phiên bản từ `v1` đến `vN`, hệ thống tải gói mã nguồn của từng phiên bản riêng lẻ. Có ba phương thức tiếp cận nguồn tệp trên arXiv:

| **Phương thức** | **Giao diện truy cập** | **Công cụ / Điểm cuối** | **Đánh giá mức độ phù hợp với đồ án** |
| :--- | :--- | :--- | :--- |
| **Tải trực tiếp qua HTTP REST** [@arxiv-mimetypes] | Máy chủ phân phối chuyên dụng `export.arxiv.org` | `https://export.arxiv.org/src/{arxiv_id}v{N}` qua `urllib.request` | **Lựa chọn chính:** Hỗ trợ truy xuất chính xác từng phiên bản `v1..vN`, kiểm soát trực tiếp luồng byte, mã trạng thái HTTP và bộ điều tiết giãn cách 3,0 giây. |
| **Công cụ dòng lệnh** [@arxiv-downloader] | Tiện ích CLI đóng gói sẵn | `arxiv-downloader <id> -s -d ./downloads` | **Không sử dụng:** Khó tích hợp kiểm soát lỗi chi tiết, không lọc tệp ảnh trong luồng giải nén tạm và không đồng bộ bộ điều tiết tốc độ với `CorpusStorage`. |
| **Kho lưu trữ đám mây hàng loạt** [@arxiv-s3-bulk; @arxiv-bulk-access] | Amazon S3 (`s3://arxiv/src/`, `requester-pays`) hoặc Google Cloud Storage (`gs://arxiv-dataset`) | `aws s3 cp` hoặc `s3cmd` theo gói tháng `arXiv_src_YYMM_NNN.tar` | **Không phù hợp:** Gói `.tar` hàng TB chứa toàn bộ bài báo kèm tệp ảnh, vượt quá giới hạn ổ đĩa 107,72 GB của máy ảo Google Colab và không bảo đảm trạng thái từng `vN` tức thời. |

Do đó, module `src.m1.arxiv.source` tải trực tiếp từng phiên bản qua điểm cuối chuyên dụng:
$$\text{https://export.arxiv.org/src/}\{arxiv\_id\}\text{v}\{N\}$$

Hệ thống chỉ gửi yêu cầu tới `export.arxiv.org` kèm tiêu đề `User-Agent` định danh nhóm, tuyệt đối không gọi vào tên miền giao diện người dùng `arxiv.org` để tránh kích hoạt chặn tự động (HTTP 403) [@arxiv-mimetypes].

## 2. Nhận diện đa định dạng và trích xuất từng phiên bản (`source-extract-v2`)

Mặc dù phần lớn bài báo trên arXiv được nộp dưới dạng `.tar.gz`, dữ liệu thực tế bao gồm nhiều định dạng khác nhau. Thay vì suy đoán theo phần mở rộng tên tệp, hàm `extract_source()` kiểm tra trực tiếp chữ ký byte và khối 64 KiB đầu/cuối của luồng dữ liệu sau khi giải nén gzip (nếu có):

1. **Định dạng ZIP (`zip-signature-v1`):** Kiểm tra chữ ký đầu tệp ZIP đầy đủ gồm `PK\x03\x04` (local file header), `PK\x05\x06` (end of central directory rỗng) hoặc `PK\x07\x08` (spanned archive), sau đó giải nén có chọn lọc qua `zipfile.ZipFile`. Trước quy tắc `zip-signature-v1`, việc chỉ kiểm tra hai byte `PK` khiến các gói `.tar` có tệp đầu tiên tên bắt đầu bằng `PK` (như tệp `PKS0605-085.bbl` trong `2502.11434v1`) bị nhận nhầm thành ZIP lỗi (`archive_error`: *"File is not a zip file"*).
2. **Định dạng tar hoặc tar nén gzip (`.tar`, `.tar.gz`):** Mở qua `tarfile.open(..., mode="r:")` sau lớp kiểm tra gzip ở bước ngoài.
3. **Bản ghi chỉ có PDF hoặc PostScript:** Nhận diện qua chữ ký `%PDF-` hoặc `%!PS-Adobe-` (khoảng 3% bài nộp trực tiếp bằng PDF [@arxiv-html-paper; @arxiv-whytex]). Hệ thống trả về danh sách tệp rỗng (`files = []`), ghi `removed_files = 1` và gắn trạng thái `no_tex_source`.
4. **Bài nộp dạng HTML nén gzip (`html-submission-v1`):** Một số kỷ yếu hội nghị (ví dụ trang mục lục EPTCS `2507.18567v1`) được arXiv lưu dưới dạng `arXiv-<id>.html.gz` (`Content-Type: application/gzip`). Nếu payload đã giải nén gzip bắt đầu bằng `<!doctype html` hoặc `<html`, hệ thống xếp vào `no_tex_source` (không giữ tệp, `removed_files = 1`). Ngược lại, HTML/XML **không nén** (thường là trang lỗi của máy chủ) vẫn bị đánh dấu `invalid_response` (`"Received HTML/XML instead of source"`).
5. **Mã nguồn TeX đơn lẻ (nén gzip hoặc không nén):** Nhận diện khi khối 64 KiB đầu không chứa byte null (`\x00`) và xuất hiện lệnh đặc trưng (`\documentclass`, `\documentstyle`, `\begin{document}`, `\bye`), **hoặc** khi khối 64 KiB cuối có dấu kết thúc Plain TeX (`\bye` hoặc `\end` đứng riêng trên dòng). Cơ chế kiểm tra phần cuối giúp không bỏ sót các bài Plain TeX dài mà phần đầu chỉ khai báo macro (như `2501.04189v1` và `2501.06045v1`). Tệp đơn được lưu thành `main.tex`.

Các định dạng nhị phân hoặc văn bản không khớp 5 trường hợp trên nhận trạng thái `unsupported_source` thay vì tự suy diễn thành `no_tex_source`.

## 3. Lọc tệp hình ảnh và chính sách tệp `.bbl` (`bbl-exception-v1`)

### Lọc ảnh trong quá trình trích xuất

Để giảm dung lượng lưu trữ, `extract_source()` giải nén có chọn lọc từng thành viên vào thư mục tạm (`TemporaryDirectory`) thay vì gọi `extractall()`:
- Chỉ giữ lại các tệp có phần mở rộng thuộc tập `KEPT_SUFFIXES = {".tex", ".bib", ".bbl"}` (sau đó xét tiếp chính sách `.bbl`).
- Toàn bộ tệp hình ảnh (`.png`, `.jpg`, `.pdf`, `.eps`, ...) và tệp trung gian biên dịch khác (`.aux`, `.log`, `.sty`, `.cls`, ...) bị bỏ qua ngay khi duyệt archive và cộng vào bộ đếm `removed_files`, không đi vào `working_corpus/`.
- Các tệp `.tex` và `.bib` được giữ **nguyên vẹn từng byte** và bảo toàn cấu trúc đường dẫn tương đối (`relative paths`), giữ nguyên môi trường `figure` và lệnh `\includegraphics` trong mã LaTeX để phục vụ dựng cây tài liệu ở Giai đoạn 2.

### Xử lý ngoại lệ `.bbl` (`bbl-exception-v1`)

Trên arXiv, một số bài báo không đính kèm `.bib` và cũng không viết `\bibitem` trực tiếp trong `.tex`, mà chỉ cung cấp tệp `.bbl` đã biên dịch sẵn. Module `src.bbl_handling.apply_bbl_source_policy()` xử lý từng phiên bản theo quy tắc ba nhánh:

1. **Đã có `.bib` hoặc `\bibitem` đang hoạt động:** Nếu phiên bản đã có tệp `.bib` hoặc có lệnh `\bibitem` nằm ngoài vùng chú thích TeX (`% ...`) trong `.tex`, tệp `.bbl` được loại khỏi corpus và lưu nguyên bản bytes cùng mã SHA-256 vào thư mục artifact bên ngoài corpus (`derived_bibliography/`).
2. **Thiếu cả `.bib` lẫn `\bibitem`:** Hệ thống chạy bộ chuyển đổi cục bộ `convert_structured_bbl()` (giới hạn tệp 20 MiB, UTF-8, hỗ trợ cấu trúc BibLaTeX `\entry` / `\field` không dùng mạng):
   - **Chuyển đổi thành công:** Lưu tệp `.bbl` gốc và tệp `.bib` dẫn xuất vào kho artifact ngoài corpus kèm index và SHA-256; loại `.bbl` khỏi corpus.
   - **Chuyển đổi thất bại** (ví dụ tệp dùng `\begin{thebibliography}` đã dàn trang sẵn nên không thể khôi phục chắc chắn các trường tác giả/tiêu đề/năm, hoặc không phải UTF-8): Giữ nguyên `.bbl` trong corpus và ghi rõ mã lý do (`rendered_thebibliography_is_not_reversible_locally`, `not_utf8`, ...) vào trường `bbl_policy` trong `manifest.json`.
3. **Không đọc được `.tex` để phân loại:** Không sửa hoặc xóa `.bbl` và không đánh dấu phiên bản tuân thủ chính sách cho tới khi kiểm tra lại.

Thao tác này không làm thay đổi nội dung hay mã băm của các tệp `.tex`/`.bib` gốc; khi khôi phục (`restore`) hoặc tiếp tục (`resume`), hệ thống xác minh cả checksum trong corpus lẫn index/artifact ngoài corpus.

## 4. Xử lý bản ghi rỗng (PDF-only) và lỗi HTTP 404

Mọi phiên bản được phát hiện trong danh sách `v1..vN` đều phải có bản ghi trạng thái trong `manifest.json`:
- **Phiên bản chỉ có PDF/PostScript hoặc HTML nén gzip:** Được ghi trạng thái kết thúc `no_tex_source` kèm danh sách tệp rỗng `[]` (`kept_bytes = 0`), không tạo thư mục `vN/` rỗng trên đĩa.
- **Phiên bản gặp HTTP 404 tại `/src/{id}vN`:** Theo quy tắc của `CorpusStorage`, HTTP 404 không tự động bị chuyển thành `no_tex_source`. Hệ thống tiến hành bước đối soát bằng chứng rút bài (`verify_withdrawal` qua trang `/abs/{id}vN`):
  - Nếu có bằng chứng phiên bản đã bị tác giả rút, trạng thái được ghi là `withdrawn_version` (trạng thái kết thúc hợp lệ).
  - Nếu không xác nhận được withdrawn và vẫn 404 sau kiểm tra, phiên bản giữ trạng thái `http_error_404_unverified` (lỗi vĩnh viễn có ghi chú). Khi chuẩn hóa (`m1-tables-v3`), bài báo vẫn được giữ một hàng trong bảng `papers` nếu có metadata hợp lệ, đồng thời phiên bản lỗi được liệt kê trong `source_exceptions` của báo cáo kiểm định.

## 5. Các lớp kiểm soát an toàn và chính sách mở lại (`source-extract-v2`)

### Giới hạn an toàn giải nén

Để phòng chống tấn công ghi đè đường dẫn và bom nén khi giải nén từ nguồn mở, `src.m1.arxiv.source` áp đặt các lớp bảo vệ sau (chi tiết toàn bộ ngưỡng, đơn vị và căn cứ được tổng hợp tại trang [Tham số và cơ chế đã chọn](08-parameters.ipynb)):
1. **Chống path traversal và ký tự cấm:** Từ chối mọi mục có đường dẫn tuyệt đối, chứa `..`, dấu `\`, ký tự `< > : " | ? *`, ký tự điều khiển hoặc độ dài vượt giới hạn.
2. **Chặn liên kết và tệp đặc biệt:** Từ chối mọi symbolic link, hardlink, FIFO, file thiết bị hoặc sparse file ngay cả khi tệp đó thuộc diện sẽ bị lọc.
3. **Giới hạn kích thước và số lượng thành viên:** Tối đa **100 MiB** cho tệp tải về (`MAX_DOWNLOAD_BYTES`), tối đa **1 GiB** cho tổng dung lượng giải nén tạm (`MAX_UNPACKED_BYTES`, xóa ngay thư mục tạm sau khi lọc ảnh) và tối đa **10.000** thành viên trong một archive (`MAX_MEMBERS`).

### Các lỗi ở runtime cũ dẫn tới chính sách hiện hành

Các chính sách `source-extract-v2`, `html-submission-v1` và `zip-signature-v1` ra đời từ những phiên bản bị chặn nhầm trong các lượt chạy trước (runtime trước `54e13ad`). Ở runtime cũ, `CorpusStorage.resume()` mở lại một lần các phiên bản này để tải lại theo chính sách mới. Đợt tổ chức lại mã (03/12/2026) đã bỏ cơ chế mở lại đó, vì bộ dữ liệu cuối được chạy lại từ đầu trên bố cục Drive mới và áp dụng các chính sách dưới đây ngay từ lần tải đầu tiên:

| **Trạng thái / lỗi cũ** | **Ví dụ điển hình** | **Nguyên nhân theo chính sách cũ** | **Quy tắc hiện hành** |
| :--- | :--- | :--- | :--- |
| `unsafe_archive` | `2501.06756` (`con.tex`), `2501.04303v2` (`sec/con.tex`) | Từ chối tên thiết bị Windows (`CON`, `AUX`, `NUL`...) dù hợp lệ trên Linux/Colab/Drive. | Giữ tệp trong corpus (`source-extract-v2`); kiểm tra tên thiết bị chỉ áp cho thư mục output do người dùng chọn. |
| `unsafe_archive` | `2501.07057v2` (tệp ảnh `fig.`) | Từ chối tên kết thúc bằng dấu chấm/khoảng trắng kể cả ở tệp hình sẽ bị lọc. | Chỉ kiểm tra quy tắc này với tệp được giữ (`.tex`, `.bib`, `.bbl`); traversal và link vẫn chặn trên mọi tệp. |
| `size_limit` | `2501.04238`, `2501.05596v2` | Giới hạn giải nén tạm 200 MiB quá nhỏ đối với gói nhiều ảnh độ phân giải cao. | Nâng `MAX_UNPACKED_BYTES` lên 1 GiB (`source-extract-v2`). |
| `unsupported_source` | `2501.04189`, `2501.06045` | Plain TeX chỉ nhận diện được ở dấu `\bye`/`\end` cuối tệp (> 64 KiB). | Kiểm tra thêm 64 KiB cuối tệp cho dấu kết thúc Plain TeX (`source-extract-v2`). |
| `invalid_response` | `2507.18567v1` (EPTCS) | Bài nộp HTML nén gzip bị nhầm là trang lỗi HTML. | Xếp payload HTML nén gzip vào `no_tex_source` (`html-submission-v1`). |
| `archive_error` | `2502.11434v1` (`PKS0605-085.bbl`) | Chỉ kiểm tra 2 byte `PK` nên tar có tệp đầu `PK...` bị đọc nhầm thành ZIP. | Yêu cầu chữ ký ZIP đầy đủ 4 byte `PK\x03\x04` / `PK\x05\x06` / `PK\x07\x08` (`zip-signature-v1`). |

Phiên bản vẫn lỗi dưới chính sách hiện hành giữ nguyên trạng thái lỗi kèm bằng chứng. Các trạng thái lỗi vĩnh viễn được chấp nhận (`unsafe_archive`, `size_limit`, `http_error_404_unverified`) không còn chặn việc tra lịch sử phiên bản của bài từ runtime `1fb4f6f`, nên bài vẫn có metadata đầy đủ và được xuất chính thức với ghi chú ngoại lệ source.
