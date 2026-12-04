# Phân tích hiện trạng và kế hoạch hoàn thành M3

Ngày đối chiếu: 29/11/2026. Phạm vi đã kiểm tra: MSSV 24120260, 5.000 ID từ `2501.02642` đến `2501.07641`. Các số liệu dưới đây không đại diện cho dữ liệu của thành viên khác.

## 1. Căn cứ và hiện trạng

Căn cứ yêu cầu là `request/matching.md` và `request/index.md` trong workspace. Đầu ra thực nghiệm lấy từ `local_runs/m3_24120260/run/summary.json`, `split.json`, báo cáo kiểm thử và biên nhận tải lên. Ngày đối chiếu, API Hugging Face xác nhận dataset public tại commit `531ef7d712efcd192c53b70255f168b2ba4d577c`, có 6 config và 53 shard Parquet. Mã M3 trong worktree `Arxiv-Project-Group10-m3`, nhánh `feat/m3-supervised-member-export`, commit `7e90acb`.

| Hạng mục | Đã có | Phần còn thiếu hoặc cần củng cố |
| --- | --- | --- |
| Dữ liệu đầu vào | papers: 4.992; references: 76.565; bibtex: 115.612; 1.724 bài có cả references và BibTeX | Snapshot M1 còn lỗi xác minh S2; M2 có 3.955 phiên bản lỗi phân tích; cần khóa dữ liệu và kiểm toán đầu vào |
| Nhãn | 500 bài, 25.353 entry được gán nhãn bằng quy tắc | Chưa có nhãn do người kiểm tra cho 5 bài; 16.750 entry mang nhãn rỗng do không đạt quy tắc |
| Đặc trưng | 9 đặc trưng tiêu đề, tác giả, năm và cờ thiếu dữ liệu | Chưa có thí nghiệm loại từng nhóm đặc trưng và phân tích lỗi theo nhóm |
| Mô hình | StandardScaler + LogisticRegression; thử C = 0,1; 1; 10, chọn theo valid | Cần chạy lại sau khi nhãn và giao thức đánh giá hoàn chỉnh |
| Chia tập | Train: 498 bài/25.307 entry; valid: 1 bài/29 entry; test: 1 bài/17 entry | Valid và test mỗi tập thiếu 1 bài do người gán nhãn |
| Đánh giá | MRR@5 valid = 0,724138; test = 0,176471, bằng baseline | Chưa có đánh giá trên nhãn độc lập; test hiện quá nhỏ để suy rộng |
| Dataset | predictions đúng 9 cột; đủ 6 bảng; checksum 53 shard đã xác minh | Cần kiểm tra lại toàn bộ gói sau lần cập nhật M2 và chạy M3 cuối |
| Mã và tài liệu | Kế hoạch thực thi, môi trường và 18 kiểm thử M3 đã đạt trong lượt trước | Mã mới chưa được đẩy lên GitHub; chưa chứng minh cài lại từ môi trường sạch; 2 kiểm thử M1 nền còn lỗi |
| Hồ sơ nộp | README dataset tiếng Việt | Chưa kiểm chứng poster M3 và hồ sơ nộp của cả nhóm trong lượt đối chiếu này |

MRR test hiện tại bằng 3/17: cả 3 entry có nhãn ID đều đứng thứ nhất, còn 14 nhãn rỗng đóng góp 0. Đây là kết quả của bộ nhãn quy tắc, chưa chứng minh mô hình đạt chất lượng matching trên dữ liệu độc lập. Không đổi mẫu số để làm điểm tăng. Đề không quy định ngưỡng MRR tối thiểu.

## 2. Yêu cầu bắt buộc của đề

1. Làm sạch dữ liệu, tạo nhãn, xây dựng đặc trưng, huấn luyện mô hình có giám sát và đánh giá.
2. Mỗi thành viên có ít nhất 5 bài được gán nhãn thủ công; mỗi bài ít nhất 20 entry, tổng ít nhất 100 entry. Một entry có đúng một reference phù hợp hoặc không có reference phù hợp trong tập references cùng bài.
3. Gán nhãn tự động cho ít nhất 10% số bài ngoài tập thủ công; gán nhãn toàn bộ entry của mỗi bài được chọn. Với 5.000 bài và đúng 5 bài thủ công, ngưỡng là `ceil(4.995 × 10%) = 500` bài. Không tính lại mẫu số chỉ trên 1.724 bài đang đủ đầu vào.
4. Valid và test của mỗi thành viên đều có 1 bài thủ công và 1 bài tự động; train chứa các bài đã gán nhãn còn lại. Chia theo bài báo, không chia ngẫu nhiên các cặp của cùng một bài sang nhiều tập.
5. Xếp hạng top 5 ứng viên cùng bài, tính MRR@5 trên toàn bộ entry có nhãn của test; đáp án không xuất hiện trong top 5 nhận 0.
6. Xuất predictions chỉ cho các bài thuộc train/valid/test: `arxiv_id`, `partition`, `citation_key`, `groundtruth_arxiv_id`, `cand_1` đến `cand_5`. Mỗi entry một dòng; partition dạng dictionary, ID dạng string; đáp án và vị trí ứng viên thiếu được null.
7. Dataset cuối public trên HF, có 6 bảng Parquet chia shard và README khai báo config từng bảng; mã trong một repo GitHub public dùng chung cả dự án.
8. Nộp một poster PPTX, một trang A2 dọc; trình bày nhãn, đặc trưng, mô hình, kết quả và phân tích có căn cứ. Link dataset, link code và poster nộp qua Moodle theo hướng dẫn lớp.

Với nhóm có k thành viên, số bài thủ công tối thiểu là 5k và số entry thủ công tối thiểu là 100k; mỗi valid/test có k bài thủ công và k bài tự động. Phải kiểm đếm đủ phần của các thành viên, không dùng kết quả của riêng 24120260 để kết luận cả nhóm đã đạt. Cách hosting theo hướng dẫn giảng viên thực hành; phạm vi xử lý hiện tại vẫn chỉ gồm dữ liệu 24120260.

## 3. Phân công theo vai trò

| Vai trò đề xuất | Trách nhiệm |
| --- | --- |
| Đội M2 | Sửa parser; bàn giao các bảng, độ phủ, checksum và ánh xạ khóa thay đổi |
| Phụ trách dữ liệu và nhãn M3 | Kiểm toán đầu vào, hướng dẫn gán nhãn, kiểm tra nhãn và chốt tập |
| Phụ trách mô hình M3 | Đặc trưng, baseline, huấn luyện, chọn tham số bằng valid |
| Phụ trách tích hợp và báo cáo | Kiểm thử, phiên bản chạy, HF, README, poster và checklist nộp |

Đây là phân vai để nhóm tự gán người; không giả định số người của mỗi đội. Một người có thể kiêm vai trò. Người phát triển mô hình hạn chế xem đáp án của phần test độc lập trước khi chốt mô hình.

## 4. Danh sách nhiệm vụ

### M3-01 — Khóa bản dữ liệu và bằng chứng đầu vào

- **Ưu tiên:** P0. **Phụ trách:** dữ liệu M3. **Phụ thuộc:** không.
- Ghi commit HF, commit mã, phạm vi ID, schema, số dòng và SHA-256 từng shard vào manifest đầu vào. Lưu nguyên snapshot hiện có để làm mốc so sánh.
- Kiểm tra khóa trùng, kiểu cột, ID ngoài phạm vi, references không có ID, trường thiếu, citation key và độ phủ theo bài. Xác nhận nguồn bằng chứng cho các bài sẽ gán nhãn; không mặc định snapshot đã vượt qua kiểm toán M1.
- **Đầu ra dự kiến:** `input_manifest.json`, `input_quality.json`, danh sách bài đủ điều kiện và danh sách thiếu dữ liệu kèm nguyên nhân.
- **Đạt khi:** mọi dòng dùng cho thí nghiệm truy được tới shard đầu vào; trạng thái dữ liệu được kết luận rõ, không chỉ dựa vào việc đọc được Parquet.

### M3-02 — Thống nhất hợp đồng bàn giao với đội M2

- **Ưu tiên:** P0. **Phụ trách:** hai đội. **Phụ thuộc:** M3-01.
- Chốt schema và định nghĩa khóa. Mỗi bản bàn giao có phiên bản, checksum, độ phủ trước–sau và các thay đổi liên quan tới BibTeX.
- Khi M2 đổi hoặc hợp nhất `citation_key`, bàn giao ánh xạ `(arxiv_id, old_key) → new_key`. Nếu một khóa cũ tách thành nhiều entry, đưa ra đối chiếu lại thay vì tự sao chép nhãn. Thay đổi title/authors hoặc tập references cũng cần được đánh dấu dù khóa giữ nguyên.
- **Đầu ra:** mẫu biên bản bàn giao và bảng ánh xạ khóa.
- **Đạt khi:** thử nhập một bản thay đổi có thể phát hiện đúng nhãn cần cập nhật; dữ liệu chạy cũ không bị ghi đè.

### M3-03 — Tách khâu chuẩn bị dữ liệu, tạo nhãn, chia tập và chạy mô hình

- **Ưu tiên:** P0. **Phụ trách:** tích hợp M3. **Phụ thuộc:** M3-01, M3-02.
- Mã hiện tự chọn lại 5 bài dành riêng và lấy mẫu 500 bài mỗi lần chạy. Cùng seed vẫn có thể cho tập khác khi đầu vào M2 đổi. Chuyển danh sách bài và partition thành tệp cấu hình đã khóa; runner chỉ đọc và xác minh.
- Thêm tham số phạm vi thành viên, seed và manifest; bỏ giả định chỉ có một phạm vi nếu sau này chạy chung nhóm. Tách lượt thử nghiệm với lượt phát hành; chặn phát hành khi nhãn hoặc kiểm tra bắt buộc chưa đạt.
- Không ghi đè phiếu nhãn đã điền. Tệp nhãn đầu vào và phiếu trống đầu ra phải có đường dẫn riêng; mỗi lượt chạy dùng thư mục mới.
- **Đầu ra:** cấu hình phạm vi, `split_manifest.json`, CLI các bước và kiểm thử hợp đồng.
- **Đạt khi:** đổi thứ tự file không đổi tập; dữ liệu đổi phải được phát hiện bằng fingerprint; thiếu nhãn không thể tạo trạng thái hoàn tất giả.

### M3-04 — Hoàn thành bộ nhãn do người kiểm tra

- **Ưu tiên:** P0, bắt buộc theo đề. **Phụ trách:** dữ liệu/nhãn M3. **Phụ thuộc:** M3-01; phối hợp M3-03.
- Bộ phiếu hiện có gồm `2501.02649`, `2501.02652`, `2501.02726`, `2501.03123`, `2501.03531`; mỗi bài có 20 entry. Kiểm tra các bài còn phù hợp với bản dữ liệu đã khóa trước khi sử dụng.
- Đối chiếu toàn bộ ứng viên cùng bài; ghi ID đúng hoặc `NO_MATCH`, người kiểm tra và bằng chứng. Ô chưa quyết định vẫn là chưa gán nhãn. Người thứ hai rà lại các trường hợp khó hoặc bất đồng; đây là biện pháp kiểm soát chất lượng của nhóm, không phải số lượng bổ sung do đề bắt buộc.
- Tránh chỉ xem top 5 do mô hình gợi ý vì reference đúng có thể nằm ngoài danh sách đó.
- **Đầu ra:** `labels_reviewed.csv`, hướng dẫn gán nhãn và bảng xử lý bất đồng.
- **Đạt khi:** đủ ít nhất 5 bài, mỗi bài ít nhất 20 nhãn; tất cả đáp án hợp lệ trong references cùng bài và có nguồn quyết định. Nhãn do chương trình sinh không thay thế phần này.

### M3-05 — Kiểm soát chất lượng nhãn tự động

- **Ưu tiên:** P0. **Phụ trách:** dữ liệu/nhãn M3. **Phụ thuộc:** M3-01, M3-03.
- Giữ các quy tắc ID/tiêu đề/tác giả làm baseline gán nhãn. Lưu quy tắc đã kích hoạt, tham số và nguồn nhãn cho từng entry.
- Phân biệt nội bộ `matched`, `reviewed_no_match` và `unresolved`. Không coi `no_rule_match` là bằng chứng đã xác nhận không có đáp án. Nếu vẫn dùng nhãn rỗng do quy tắc trong học có giám sát, phải lưu đây là nhãn suy đoán và lượng hóa sai sót trên mẫu kiểm tra độc lập.
- Lấy mẫu kiểm tra cả nhãn dương, nhãn rỗng và nhóm thiếu metadata; ghi phương pháp lấy mẫu. Sửa quy tắc trên dữ liệu phát triển; không điều chỉnh quy tắc dựa vào đáp án test cuối.
- **Đầu ra:** nhãn của ít nhất 500 bài ngoài tập thủ công, thống kê toàn bộ entry, báo cáo sai sót theo quy tắc.
- **Đạt khi:** đạt tỷ lệ bài theo mẫu số toàn phạm vi, mỗi bài có nhãn cho toàn bộ entry theo phương pháp đã công bố; không báo cáo độ đúng khi chưa có mẫu đối chiếu.

### M3-06 — Chốt giao thức đánh giá và danh sách train/valid/test

- **Ưu tiên:** P0. **Phụ trách:** nhãn và tích hợp M3. **Phụ thuộc:** M3-03, M3-04, M3-05.
- Với đúng 5 bài thủ công và 500 bài tự động: train có 3 + 498 = 501 bài; valid có 1 + 1 = 2; test có 1 + 1 = 2. Số entry được đếm từ dữ liệu, không ấn định bằng số bài.
- Ghi rõ tiêu chí chọn bài trước khi đánh giá. Bộ code cũ dự kiến bài thủ công đầu tiên cho test và bài thứ hai cho valid; đây là cấu hình dự kiến, cần xác minh trong manifest cuối.
- Test tự động cũ là `2501.07519`, valid tự động cũ là `2501.04424`. Điểm và nhãn test cũ đã được xem nên phải công bố lịch sử này. Nếu nhóm cần một test mới chưa dùng, chọn một lần theo quy tắc đã chốt trước khi xem kết quả; không thử nhiều tập rồi chọn tập điểm cao.
- **Đầu ra:** `split_manifest.json` đã khóa và biên bản giao thức đánh giá.
- **Đạt khi:** không có bài xuất hiện ở nhiều tập; đủ nguồn nhãn và đủ số bài theo đề; mọi entry được sử dụng có nguồn nhãn rõ ràng.

### M3-07 — Kiểm chứng làm sạch dữ liệu và đặc trưng

- **Ưu tiên:** P1. **Phụ trách:** mô hình M3. **Phụ thuộc:** M3-01, M3-06.
- Rà Unicode, lệnh TeX, tiêu đề rỗng, tên tác giả viết tắt/tên ghép, năm lấy từ ngày ISO. Lưu nguyên dữ liệu gốc để đối chiếu trường hợp chuẩn hóa sai.
- Giữ 9 đặc trưng hiện có làm mốc. So sánh phân bố đặc trưng của cặp dương/âm trên train, tỷ lệ thiếu dữ liệu và các nhóm dễ nhầm. Không dùng nhãn, citation key hoặc ID bài làm đặc trưng học.
- Bổ sung hoặc sửa đặc trưng chỉ khi phân tích lỗi cho thấy có ích. Không bắt buộc đổi mô hình hay thêm embedding để hoàn tất đề.
- **Đầu ra:** bảng định nghĩa đặc trưng, biểu đồ phân bố và ví dụ trước–sau chuẩn hóa.
- **Đạt khi:** mỗi đặc trưng có công thức, lý do và dữ liệu phân tích; scaler chỉ học trên train.

### M3-08 — Huấn luyện và so sánh có kiểm soát

- **Ưu tiên:** P1. **Phụ trách:** mô hình M3. **Phụ thuộc:** M3-06, M3-07.
- Giữ baseline quy tắc và logistic regression hiện tại. Huấn luyện trên ma trận cặp cùng bài; mỗi entry có một cặp dương hoặc một hàng toàn âm theo nhãn.
- Chọn tham số trên valid. Chạy thí nghiệm bỏ nhóm tác giả, bỏ nhóm năm, hoặc chỉ dùng tiêu đề để kiểm tra đóng góp; nhóm có thể rút gọn số thí nghiệm theo kết quả phân tích lỗi.
- Nếu mô hình khác được thử, giữ cùng split, nhãn, ứng viên và cách tính điểm. Không kết luận tốt hơn chỉ từ điểm train hoặc từ MRR trên nhãn do cùng quy tắc tạo ra.
- **Đầu ra:** bảng thí nghiệm, cấu hình, model, runtime và feature analysis.
- **Đạt khi:** chọn được mô hình bằng valid và tái lập kết quả; mô hình không bắt buộc phải vượt baseline nhưng phải giải thích được kết quả.

### M3-09 — Đánh giá cuối và phân tích lỗi

- **Ưu tiên:** P0 cho bản nộp. **Phụ trách:** mô hình và báo cáo. **Phụ thuộc:** M3-08.
- Chốt mô hình rồi đánh giá test. Báo cáo MRR@5 gộp theo entry; tách thêm kết quả theo nguồn nhãn và theo bài để diễn giải. Khi gộp nhiều bài, không dùng trung bình không trọng số của MRR từng bài thay cho trung bình trên entry.
- Giữ entry có đáp án rỗng trong mẫu số và đóng góp 0. Có thể báo thêm top-1, recall@5 trên phần có đáp án như chỉ số phụ với mẫu số nêu rõ; các chỉ số này không thay MRR@5 theo đề.
- Phân loại lỗi: metadata thiếu/sai, nhãn sai, ứng viên thiếu, tiêu đề gần giống, tác giả hoặc năm gây nhầm. Tách điểm tự động khỏi đánh giá bằng người; không suy rộng từ một bài test.
- **Đầu ra:** `evaluation.json`, dự đoán theo entry, bảng phân tích lỗi và hình cho báo cáo/poster.
- **Đạt khi:** tử số/mẫu số tính lại được từ predictions và labels; không có kết luận vượt quá bằng chứng.

### M3-10 — Xuất và kiểm định predictions

- **Ưu tiên:** P0. **Phụ trách:** tích hợp M3. **Phụ thuộc:** M3-09.
- Xuất 9 cột theo đề; partition là dictionary `train/valid/test`. Mỗi `(arxiv_id, citation_key)` có đúng một dòng, tham chiếu được tới bibtex của cùng snapshot.
- Mỗi đáp án và cand có ID phải thuộc references cùng bài. Top 5 không trùng ID; nếu có ít hơn 5 ứng viên, để null vị trí còn lại. Không ép bài toán thành ghép một–một toàn cục giữa các entry và reference khi đề không yêu cầu.
- Kiểm tra số dòng bằng tổng entry của các bài thuộc các tập; không thêm dự đoán cho toàn bộ 5.000 bài chỉ để làm số lượng lớn hơn. M3 không yêu cầu predictions chứa các bài ngoài train/valid/test.
- **Đầu ra:** các shard `data/predictions/*.parquet`, schema và manifest checksum.
- **Đạt khi:** đọc lại Parquet khớp giá trị; các khóa, ứng viên, partition và số dòng đều qua kiểm định.

### M3-11 — Tái lập, kiểm thử và phát hành mã

- **Ưu tiên:** P0. **Phụ trách:** tích hợp. **Phụ thuộc:** M3-03; hoàn tất sau M3-10.
- Tạo môi trường sạch, cài phụ thuộc, chạy một mẫu offline rồi chạy đầy đủ theo hướng dẫn. Môi trường thực nghiệm cũ là Python 3.14.4; cần xác minh môi trường hỗ trợ thay vì mặc định các pin hiện tại tương thích Python 3.11/3.12.
- Bổ sung kiểm thử nhánh có đủ nhãn thủ công, giữ split khi cập nhật M2, không ghi đè nhãn, phân biệt nhãn chưa biết với NO_MATCH, kiểm định phát hành và chống nhầm config của các bảng. Nhánh chưa có nhãn đã được kiểm thử trong v1.
- Chạy kiểm thử phù hợp và full pytest; xử lý hoặc lập issue rõ ràng cho 2 lỗi M1 nền về runtime pin và đường dẫn allowlist Windows. Không ghi “CI đạt” nếu chưa chạy/kiểm tra CI.
- Tích hợp mã M3 vào repo public chung, giữ code và dữ liệu tách theo quy định. Kiểm tra đường dẫn cài đặt/chạy từ README.
- **Đầu ra:** commit/PR mã, hướng dẫn môi trường, log kiểm thử và kết quả chạy sạch.
- **Đạt khi:** người khác chạy lại được từ dữ liệu đã khóa; mọi lỗi còn lại có trạng thái minh bạch và không phá hợp đồng dữ liệu.

### M3-12 — Tích hợp bản M2 mới và khóa dữ liệu cuối

- **Ưu tiên:** P0 nếu nhóm đổi dữ liệu trước nộp. **Phụ trách:** hai đội và tích hợp. **Phụ thuộc:** M3-02; có thể tiến hành sau một lượt thử nghiệm M3.
- Đội M2 bàn giao bản đã kiểm toán; M3 tính diff theo khóa, nội dung và references. Đối chiếu lại nhãn bị ảnh hưởng, kiểm đếm lại số bài/entry và khóa split đã chốt.
- Không ghép predictions sinh từ bibtex cũ vào gói chứa bibtex mới mà chưa xác minh. Nếu dữ liệu/nhãn đổi, tạo experiment mới và chạy lại; giữ nguyên kết quả cũ để đối chiếu.
- **Đầu ra:** biên bản nhập bản M2, ánh xạ nhãn và manifest dataset cuối.
- **Đạt khi:** cả 6 bảng cùng một bản dữ liệu logic; phần thay đổi truy vết được. Nếu có bản cập nhật sau khi chốt test, cần công bố và quản lý phiên bản đánh giá tương ứng.

### M3-13 — README khoa học và phát hành HF

- **Ưu tiên:** P0. **Phụ trách:** báo cáo và tích hợp. **Phụ thuộc:** M3-10, M3-11, M3-12 nếu có cập nhật M2.
- Cập nhật phạm vi, nguồn, schema, cách tạo nhãn, chia tập, đặc trưng, mô hình, tham số, kết quả, baseline, giới hạn và lệnh tái lập. Mọi số liệu lấy từ artifact của cùng lượt chạy.
- Giữ YAML một config mỗi bảng. Năm bảng đầu có thể dùng split tải dữ liệu `train`; predictions ánh xạ train/validation/test và giải thích cột partition dùng `valid`.
- Tải gói lên public HF; kiểm tra commit, checksum, config, khả năng đọc/streaming. Lỗi 503 của dịch vụ viewer phải được phân biệt với lỗi file; cần kiểm chứng đọc file trực tiếp và thử viewer lại khi dịch vụ hoạt động.
- **Đầu ra:** link dataset, commit phát hành, README và biên nhận xác minh.
- **Đạt khi:** tải được 6 bảng, schema đúng và số liệu báo cáo khớp dữ liệu. Không gắn nhãn “hoàn tất” chỉ vì đủ 6 thư mục.

### M3-14 — Poster và hồ sơ nộp nhóm

- **Ưu tiên:** P0. **Phụ trách:** báo cáo, phối hợp cả hai đội. **Phụ thuộc:** M3-09, M3-11, M3-13.
- Soạn một trang poster A2 dọc bằng PPTX: bài toán, dữ liệu/nhãn, đặc trưng có phân tích, mô hình, MRR so với baseline, ví dụ lỗi và giới hạn. Trình bày số liệu theo đúng phạm vi cá nhân hoặc toàn nhóm, có nhãn phạm vi rõ ràng.
- Rà toàn bộ số liệu giữa poster, README, artifact và dữ liệu; dẫn nguồn tài liệu phương pháp đã dùng. Chuẩn bị người trình bày giải thích nhãn rỗng, mẫu số MRR và lý do chọn mô hình.
- Kiểm tra đủ link code public, dataset theo hướng dẫn hosting của lớp, poster PPTX và phần của các thành viên trước khi nộp Moodle. Không tự suy đoán deadline hoặc quy định hosting chưa có bằng chứng.
- **Đầu ra:** poster PPTX A2 dọc, checklist và bộ link nộp đã mở kiểm tra.
- **Đạt khi:** đủ các đầu mục của đề và đủ phạm vi thành viên; hồ sơ nhất quán với kết quả thật.

## 5. Thứ tự triển khai cho hai đội

| Đợt | Đội M3 | Đội M2 | Điều kiện chuyển đợt |
| --- | --- | --- | --- |
| A — Khóa nền | M3-01, 02, 03 | Thống nhất schema, bảng diff/alias | M3 chạy được trên snapshot cố định |
| B — Hoàn thiện nhãn | M3-04 và 05 song song, sau đó 06 | Sửa parser và kiểm toán bản cải thiện | Đủ nhãn, đủ thành phần valid/test, split đã khóa |
| C — Thí nghiệm | M3-07, 08; phát triển kiểm thử M3-11 | Bàn giao bản ứng viên | Chọn mô hình bằng valid, phân tích đặc trưng hoàn tất |
| D — Tích hợp cuối | M3-12, chạy lại 07–09 nếu dữ liệu đổi, sau đó 10–11 | Khóa bản dữ liệu đã bàn giao | Predictions khớp snapshot cuối, kết quả tái lập |
| E — Công bố và nộp | M3-13, 14 | Cung cấp số liệu M2 và giới hạn | Dataset, code, README, poster và bộ link đạt checklist |

Không cần đợi M2 sửa hết lỗi mới bắt đầu nhãn và đặc trưng M3. Phải đợi bản dữ liệu được nhóm chốt trước khi xuất predictions và báo cáo kết quả cuối cùng cho bản đó. Các “đợt” là thứ tự phụ thuộc, không phải cam kết thời gian; nhóm tự gán người và thời hạn theo lịch nộp đã xác minh.

## 6. Checklist hoàn tất

- [ ] Đủ nhãn theo số thành viên, đúng số bài và số entry tối thiểu.
- [ ] Mẫu tự động đạt tỷ lệ trên toàn phạm vi ngoài tập thủ công.
- [ ] Valid/test đủ thành phần theo đề; các bài không giao nhau giữa các tập.
- [ ] Danh sách tập và phiên bản dữ liệu được khóa, nhãn đổi có lịch sử.
- [ ] Đặc trưng có lý do, phân tích dữ liệu và thí nghiệm đóng góp phù hợp.
- [ ] Mô hình được chọn bằng valid; test có lịch sử sử dụng công khai.
- [ ] MRR@5 tính đúng và đối chiếu lại được từ từng entry.
- [ ] Predictions đúng 9 cột, đúng phạm vi bài và cùng snapshot với bibtex/references.
- [ ] Sáu bảng public, chia shard, có YAML và đọc được.
- [ ] Mã public chung, môi trường và lệnh chạy đã tái lập.
- [ ] Các lỗi kiểm thử và hạn chế dữ liệu được xử lý hoặc giải trình rõ.
- [ ] README, poster A2 dọc PPTX và link nộp thống nhất.

Kế hoạch này đánh giá và tổ chức công việc; không tự thay đổi dataset đang public hoặc kết quả thí nghiệm v1.
