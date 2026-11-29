# M3-V2-01 · Khóa và kiểm toán dữ liệu đầu vào

> **Cập nhật phạm vi ngày 29/11/2026:** M3-V2-01 hiện áp dụng cho **toàn bộ Nhóm 10**, gồm 20.000 ID của bốn thành viên. Kế hoạch chi tiết bên dưới là phần kiểm toán dữ liệu `24120260` đã hoàn tất và được giữ làm bằng chứng thành phần. [Gói kiểm toán nhóm](https://drive.google.com/drive/folders/1cFJAjlQFSOlZ4QyLTDcFurJ5IfNZdI1N) ghi 75 file hiện có, các nguồn đã ghim và 5.000 ID của Toàn đang chờ ba bảng M2. Thẻ [M3-V2-01](https://trello.com/c/hhmh9bhB) ở **Cần hỗ trợ** cho đến khi có bản M2 của Toàn và các ngoại lệ được xử lý, kiểm lại độc lập.

**Trương Tuấn Anh thực hiện. Lê Thành Đạt nhận bàn giao và nghiệm thu.** Hạn trên Trello là **10:00 thứ Hai, 30/11/2026**, giờ Việt Nam. Công việc gồm khóa phiên bản, kiểm toán năm bảng đầu vào và giao bằng chứng cho Đạt. Kết quả được dùng tiếp trong M3-V2-02 để thống nhất bàn giao M2 và M3-V2-03 để khóa cấu hình pipeline. [Thẻ M3-V2-01](https://trello.com/c/hhmh9bhB) · [M3-V2-02](https://trello.com/c/71cbDvjK) · [M3-V2-03](https://trello.com/c/2HGnnZeR)

## 1. Phạm vi và mốc đối chiếu

- **Phạm vi cá nhân** gồm 5.000 ID được giao cho MSSV 24120260, từ `2501.02642` đến `2501.07641`, tính cả hai đầu.
- **Commit dữ liệu** là `531ef7d712efcd192c53b70255f168b2ba4d577c`. Khóa đúng năm thư mục `papers`, `references`, `elements`, `hierarchy`, `bibtex`. Bảng `predictions` trong repo là đầu ra của lượt chạy trước. [Commit dữ liệu trên Hugging Face](https://huggingface.co/datasets/anhtuan200806/Group_10_24120260/tree/531ef7d712efcd192c53b70255f168b2ba4d577c)
- **Commit mã đã dùng cho thực nghiệm** là `7e90acbd9e0cc86b037c187c4784fc8f448ad199`. Nếu dùng mã kiểm toán mới, ghi commit hoặc SHA-256 của script và phiên bản PyArrow riêng trong biên bản chạy.
- **Nguồn giải thích thiếu dữ liệu** gồm báo cáo chuẩn hóa, kiểm định M1/S2, báo cáo độ phủ và kết quả từng phiên bản M2. Ghi nguồn, phiên bản và mức độ có bằng chứng cho từng kết luận. [Báo cáo chuẩn hóa M1](https://drive.google.com/file/d/1W-BqDtsyBGEhi4YqLhy6amI1_gHpp1wf/view) · [Kiểm định M1](https://drive.google.com/file/d/1TOUqpduHIJiJ2oHvELnbFpBwtAkZOOUJ/view) · [Độ phủ M2](https://drive.google.com/file/d/1jYBhEMDpxTwy40UM_EOQCdc_lJCvl3HS/view)

Đối chiếu sơ bộ trên bản cục bộ cho thấy 50 shard khớp SHA-256 với manifest phát hành. Các shard trong cùng bảng có cùng schema. Phép quét khóa sơ bộ cho thấy không có khóa nghiệp vụ trùng, khóa null/rỗng, hay ID bài thuộc phạm vi xử lý bị nằm ngoài dải giao ở cả năm bảng. ID ứng viên trong `references` đều có dạng ID arXiv mới hoặc cũ. Các kiểm tra này là mốc để đối chiếu lại từ snapshot bàn giao.

| Bảng | Shard | Số dòng đối chiếu | Khóa quét trên toàn bộ shard |
| --- | ---: | ---: | --- |
| `papers` | 10 | 4.992 | `arxiv_id` |
| `references` | 10 | 76.565 | `(arxiv_id, ref_arxiv_id)` |
| `elements` | 10 | 1.002.130 | `element_id` |
| `hierarchy` | 10 | 1.408.266 | `(arxiv_id, version, element_id, parent_id)` |
| `bibtex` | 10 | 115.612 | `(arxiv_id, citation_key)` |

`bibtex` có 2.299 bài, `references` có 3.507 bài và hai bảng giao nhau ở 1.724 bài. Bốn nhóm theo dữ liệu hiện diện gồm 1.724 bài có cả hai, 575 bài chỉ có BibTeX, 1.783 bài chỉ có references và 918 bài thiếu cả hai. Tổng bằng 5.000 ID giao. “Có cả hai” là điều kiện để tạo cặp ứng viên, còn mức độ tin cậy của dữ liệu cần đối chiếu bằng chứng M1/M2.

## 2. Lịch thực hiện

Các khung giờ dưới đây là cách chia đề xuất trong lịch Trello đã chốt. Báo cáo Drive có thể được lấy trong lúc tải Parquet. Đạt có thể bắt đầu tải cùng commit ngay từ đầu và đối chiếu checksum sau khi nhận manifest.

| Giờ Việt Nam | Người làm | Công việc và điểm kiểm tra |
| --- | --- | --- |
| 08:00–08:20 | Tuấn Anh | Lấy đúng 50 shard bằng commit cố định. Ghi lệnh, thư mục và commit. Kiểm tra danh sách file trước khi phân tích. |
| 08:20–08:45 | Tuấn Anh | Tính SHA-256, số byte, số dòng, schema mỗi shard. Quét khóa, phạm vi và liên kết chính. Lưu manifest và kiểm tra bản nguồn khớp với manifest. |
| 08:45–09:20 | Tuấn Anh | Lập bảng 5.000 ID. Tổng hợp trường thiếu, phân loại bằng chứng M1/S2 và kết quả M2. Đối chiếu năm bài dành cho gán nhãn. |
| 09:20–09:40 | Tuấn Anh | Viết báo cáo chất lượng và bảng ngoại lệ. Kiểm tra số liệu khớp manifest. Đặt bản dữ liệu ở chế độ chỉ đọc, đặt kết quả kiểm toán ở thư mục riêng. |
| 09:40–10:00 | Đạt | Mở gói, kiểm tra độc lập từ bản tải trên máy Đạt, ghi kết quả và xác nhận mục đích sử dụng trên Trello. |

## 3. Checklist thực hiện

1. **Lấy dữ liệu theo commit.** Dùng thư mục đích mới, giữ nguyên đường dẫn tương đối `data/<bảng>/part-*.parquet`. Kiểm tra có đúng 50 shard và 10 shard mỗi bảng. Nếu đường truyền chậm, có thể dùng bản cục bộ đã có sau khi so checksum với manifest phát hành. Đạt kiểm tra lại độc lập từ commit ghim.

   ```bash
   hf download anhtuan200806/Group_10_24120260 \
     --repo-type dataset \
     --revision 531ef7d712efcd192c53b70255f168b2ba4d577c \
     --include 'data/papers/*.parquet' \
     --include 'data/references/*.parquet' \
     --include 'data/elements/*.parquet' \
     --include 'data/hierarchy/*.parquet' \
     --include 'data/bibtex/*.parquet' \
     --local-dir ./snapshot_24120260_531ef7d
   ```

2. **Tạo `input_manifest.json`.** Ghi repo và commit dữ liệu đầy đủ, commit mã, MSSV, khoảng ID, số ID, đường dẫn tương đối và thời gian kiểm toán. Với mỗi shard, ghi bảng, đường dẫn, số byte, SHA-256, số dòng và schema gồm thứ tự cột, kiểu và khả năng nhận null. Ghi tổng dòng theo bảng. Đối chiếu với checksum của commit hoặc biên nhận phát hành, đọc từng file bằng PyArrow rồi kiểm tra schema giữa các shard. Đặt riêng thư mục snapshot chỉ đọc sau khi xác minh. Nếu cần tải lại hoặc cập nhật, dùng một thư mục riêng.

3. **Kiểm tra khóa, ID và liên kết.** Quét xuyên tất cả shard bằng các khóa trong bảng trên. Báo rõ khóa null, rỗng, chỉ chứa khoảng trắng, trùng hoặc có ký tự điều khiển. Với `citation_key`, đối chiếu quy ước của parser và giữ nguyên chữ hoa/chữ thường. Với `hierarchy`, kiểm tra phiên bản nguyên dương, nút và cha liên kết đúng bài theo quy ước gốc của M2. Với `references`, kiểm tra `arxiv_id` của bài trích dẫn thuộc phạm vi 24120260 và `ref_arxiv_id` có định dạng hợp lệ. `ref_arxiv_id` có thể chỉ đến bài ngoài phạm vi. Thống kê riêng sự hiện diện trong `papers` của ID bài trích dẫn hoặc bài được phân tích. Ghi các lỗi hoặc ngoại lệ cùng bảng, shard, khóa và bằng chứng để người nhận tra lại.

4. **Lập `input_articles.csv` cho đủ 5.000 ID.** Mỗi dòng ghi `arxiv_id`, `has_paper`, `bibtex_count`, `reference_count`, `coverage_group`, `m1_evidence_status`, số phiên bản M2 theo trạng thái và lý do thiếu dữ liệu nếu xác minh được. Lưu danh sách lọc các bài có cả BibTeX/references và danh sách còn thiếu. Dùng tập ID từ khoảng giao làm bảng gốc để các bài vắng cả hai bảng vẫn có mặt. Xác định riêng số bài có đủ điều kiện cấu trúc, số bài thiếu bằng chứng M1 và số chưa đối chiếu được. Nếu báo cáo S2 chỉ xác nhận trạng thái ở cấp cohort, lưu trạng thái đó và để mức bài là chưa xác minh khi thiếu bằng chứng cấp bài.

5. **Tạo `input_quality.json` và ghi ngoại lệ.** Báo số null, chuỗi rỗng, danh sách rỗng và giá trị sai định dạng cho các trường liên quan. Mỗi tỷ lệ ghi tử số và mẫu số. Đối chiếu những điểm đã biết sau đây với nguồn và ghi rõ mức độ ảnh hưởng:
   - Tám ID thiếu ở `papers` là `2501.04189`, `2501.04238`, `2501.04303`, `2501.05596`, `2501.06045`, `2501.06756`, `2501.07057`, `2501.07553`. Ghi tình trạng theo báo cáo M1; chỉ kết luận nguyên nhân cụ thể khi có bằng chứng.
   - Báo cáo snapshot M1 ghi nhận bốn lỗi `arxiv_identity_mismatch` tại cohort 0180 và 0186. Đối chiếu các ID `2501.05589`, `2501.05601`, `2501.05603`, `2501.06206` với kiểm định và checkpoint. Bài không có dòng references có thể do thiếu bằng chứng crawl hoặc do không có tham chiếu có arXiv ID trong bản xuất. Chỉ ghi xác nhận danh sách rỗng khi có bằng chứng của bước thu thập.
   - Schema Arrow của `papers.arxiv_id`, `references.arxiv_id` và `references.ref_arxiv_id` khai báo nullable, trong khi đề quy định non-null. Phép quét sơ bộ chưa thấy giá trị null/rỗng tại các khóa này. Ghi riêng độ toàn vẹn giá trị và sai khác khai báo schema. Nếu Đạt chấp nhận dùng bản ghim để phát triển, vẫn theo dõi việc sửa schema khi xuất bản cuối. [Đặc tả M1, mục Crawling](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/)
   - M2 đã ghi 8.076 phiên bản. Kết quả gồm 3.480 thành công, 3.955 lỗi parser, 605 không có TeX và 36 thiếu nguồn. Kiểm kê theo ID và giữ riêng từng trạng thái. Thống kê thiếu tiêu đề, tác giả và năm của `bibtex` vì các trường này đi vào matching.
   - Đối chiếu năm bài dành cho M3-V2-04 có còn đủ 20 entry mỗi bài trong snapshot khóa, có references cùng bài, và mọi `citation_key` trong phiếu đều còn tồn tại. Ghi riêng bất kỳ bài nào cần kiểm tra lại về nguồn M1. Bước này chỉ xác minh đầu vào của phiếu.

## 4. Gói bàn giao cho Đạt

| Tệp dự kiến | Nội dung tối thiểu |
| --- | --- |
| `input_manifest.json` | Repo, commit, dải ID, phiên bản công cụ, tổng theo bảng và thông tin của 50 shard |
| `input_quality.json` | Phép kiểm, số lượng lỗi, mẫu số thống kê, nguồn bằng chứng và bảng ngoại lệ |
| `input_articles.csv` | Đủ 5.000 ID, trạng thái dữ liệu và bằng chứng theo bài |
| `eligible_articles.csv` và `missing_inputs.csv` | Hai danh sách lọc từ bảng đầy đủ, có lý do và trạng thái bằng chứng |
| `verify_snapshot.py` và `HANDOFF.md` | Script kiểm SHA-256, số dòng, schema từ thư mục nhận; lệnh tải/chạy, phiên bản công cụ, link tệp và mẫu xác nhận |

Tuấn Anh đính kèm link gói bàn giao trên [thẻ M3-V2-01](https://trello.com/c/hhmh9bhB). Dùng link mà Đạt mở được trên máy mình, cùng lệnh tải và vị trí snapshot tương đối. Ghi cách sử dụng ngoại lệ, người chịu trách nhiệm theo dõi và việc cần làm khi đổi snapshot.

Đạt tải đúng commit, chạy script kiểm tra trên bản của mình và xác nhận **50/50 checksum khớp**, **50/50 số dòng từng shard khớp**, **5/5 bảng đọc được**, cùng sai khác schema đã ghi. Nếu checksum sai, tải lại shard lỗi từ đúng commit và đối chiếu lần nữa. Nếu còn sai hoặc phát hiện khóa bắt buộc lỗi, ghi file/khóa trên thẻ để Tuấn Anh xử lý trước nghiệm thu.

Mẫu xác nhận trên Trello:

> Mình đã kiểm trên máy của mình với commit HF `531ef7d712efcd192c53b70255f168b2ba4d577c`. Checksum đạt __/50, số dòng đạt __/50, số bảng đọc đạt __/5. Các ngoại lệ đã xem là __. Mình xác nhận dùng snapshot này cho __ hoặc cần xử lý __. Log kiểm tra nằm tại __.

## 5. Điều kiện đóng thẻ

- [ ] Manifest đủ và khớp bản snapshot chỉ đọc. Mọi dòng đầu vào dùng cho thí nghiệm truy được đến file và commit.
- [ ] Có báo cáo khóa, phạm vi, ID tham chiếu, chất lượng trường và danh sách đủ/thiếu cho cả 5.000 ID. Tổng các nhóm nối lại đúng 5.000.
- [ ] Tám bài thiếu, lỗi S2 và độ phủ M2 đều có bằng chứng hoặc trạng thái chưa xác minh. Sai khác schema có ghi nhận riêng.
- [ ] Link bàn giao, lệnh tải và lệnh kiểm chạy được từ máy Đạt. Không dùng đường dẫn tuyệt đối trên máy Tuấn Anh làm cách duy nhất để truy cập.
- [ ] Đạt đã đối chiếu và phản hồi trên thẻ, gồm quyết định chấp nhận các ngoại lệ cho mục đích sử dụng cụ thể.

Tuấn Anh chuyển thẻ sang **Chờ nhận xét** khi gói sẵn sàng. Đạt chuyển sang **Đã xong** sau khi kiểm tra độc lập và xác nhận. Khi xác minh còn thiếu, ghi đầu mục, nguyên nhân và người xử lý trên thẻ.
