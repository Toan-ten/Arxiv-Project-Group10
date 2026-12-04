# Kế hoạch M3 trước khi chuyển sang pipeline nhóm

Tài liệu này ghi lại kế hoạch cũ. Lệnh chạy, quota và giao thức đánh giá hiện hành nằm trong [hướng dẫn M3](m3.md); dùng `python -m scripts.m3 --help`.

# Kế hoạch thực hiện M3 cho MSSV 24120260

## 1. Phạm vi và điều kiện đầu vào

Phạm vi xử lý gồm 5.000 ID từ `2501.02642` đến `2501.07641`. Mỗi BibTeX entry chỉ được so khớp với references có arXiv ID của chính bài báo chứa entry. Kho dữ liệu đầu vào là dataset `anhtuan200806/Group_10_24120260`, commit `414777868eda8929cfc4ba29ceaae1f888d3b6df`.

| Bảng | Số dòng đầu vào | Vai trò |
| --- | ---: | --- |
| papers | 4.992 | Metadata các bài báo trong bản chuẩn hóa M1 |
| references | 76.565 | Không gian ứng viên theo từng bài báo |
| elements | 1.002.130 | Nội dung đã phân tích ở M2 |
| hierarchy | 1.408.266 | Quan hệ cấu trúc theo phiên bản |
| bibtex | 115.612 | Các entry cần so khớp |

Có 2.299 bài có BibTeX, 3.507 bài có references và 1.724 bài có cả hai bảng. Trong giao này, 1.510 bài có ít nhất 20 entry. Các bài ngoài giao vẫn được giữ ở các bảng tương ứng; thí nghiệm matching hiện tại không suy diễn ứng viên cho các bài thiếu references. Các số đếm này mô tả bản dữ liệu hiện có, không chứng minh M1/M2 đã hoàn tất về mặt nội dung.

## 2. Đối chiếu yêu cầu và đầu ra

| Yêu cầu trong `request/matching.md` | Cách thực hiện | Bằng chứng nghiệm thu |
| --- | --- | --- |
| Ít nhất 5 bài gán nhãn thủ công, mỗi bài ≥20 entry | Dành riêng 5 bài có đầy đủ tập đối chiếu; tạo phiếu và nguồn gốc từng quyết định | CSV có reviewer, evidence và đáp án; không còn ô trống |
| Ít nhất 10% số bài ngoài tập thủ công | Dùng mẫu 500 bài trong phần đủ đầu vào, lấy mẫu với seed cố định; mẫu không giao với 5 bài dành riêng | `split.json`, đủ 500/4.995 bài theo mẫu số toàn phạm vi |
| Mỗi entry có một đáp án hoặc không có đáp án | Tạo nhãn cho toàn bộ entry của mỗi bài đã chọn; đối chiếu từng đáp án với references cùng bài | `labels.json`; số nhãn khớp số entry |
| Bài toán học có giám sát | Phân loại nhị phân cặp entry–reference rồi xếp hạng xác suất | Ma trận ứng viên đầy đủ m×n; mô hình logistic regression |
| Valid và test mỗi tập có 1 bài thủ công + 1 bài tự động | Cố định trước từng bài của cả hai nguồn; chờ phiếu thủ công để ghép đủ | Không có bài xuất hiện ở nhiều partition |
| Train chứa phần còn lại | 498 bài tự động; bổ sung 3 bài thủ công khi có nhãn | Thống kê theo partition và nguồn nhãn |
| MRR@5 trên test | Tính trung bình trên toàn bộ entry có nhãn; đáp án rỗng và đáp án không nằm trong top 5 nhận 0 | Tử số, mẫu số và kết quả theo tập |
| predictions đúng schema | Mỗi entry một dòng, 9 cột; partition là dictionary, các ID là string | Kiểm tra khóa, kiểu cột và ứng viên hợp lệ |
| Dataset public, 6 bảng có shard | Giữ 5 bảng đầu vào; thêm shard của predictions và YAML config | Commit HF; đối chiếu checksum từng file |

## 3. Trình tự chạy

1. Khóa phiên bản dữ liệu và tạo checksum cho từng shard đầu vào. Kiểm tra các khóa không trùng, arXiv ID đúng phạm vi và không có reference thiếu ID.
2. Nhóm BibTeX và references theo `arxiv_id`. Duyệt toàn bộ số bài để lập thống kê đủ/thiếu đầu vào.
3. Chọn trước 5 bài dành cho người kiểm tra, ưu tiên bài có 20 entry để giảm khối lượng đối chiếu. Tạo `manual_review/labels.csv` và `source.json`, chứa toàn bộ entry và toàn bộ ứng viên của từng bài.
4. Lấy mẫu 500 bài còn lại bằng seed `24120260`. Chốt partition theo bài trước khi huấn luyện: 1 bài test, 1 bài valid, 498 bài train.
5. Chuẩn hóa chữ Unicode, dấu câu, lệnh định dạng TeX và tên tác giả. Giữ nguyên bản dữ liệu M1/M2; chỉ tạo biểu diễn dùng cho matching.
6. Tạo nhãn bằng ID arXiv trong URL, tiêu đề khớp duy nhất, hoặc tiêu đề rất giống kèm tác giả và khoảng cách với ứng viên đứng thứ hai. Nếu không có quy tắc chấp nhận, gán nhãn rỗng và lưu lý do `no_rule_match`. Đây là nhãn suy đoán: rỗng không chứng minh rằng không có reference đúng.
7. Liệt kê đủ m×n cặp trong mỗi bài đã chọn. Mỗi entry có đáp án tạo đúng một cặp dương; entry mang nhãn rỗng tạo hàng toàn âm. Không lấy mẫu bớt cặp âm trong thí nghiệm đầu tiên.
8. Tạo 9 đặc trưng bên dưới. Huấn luyện scaler và mô hình chỉ bằng train; thử C thuộc `{0.1, 1, 10}`; chọn C theo MRR@5 trên valid, ưu tiên C nhỏ hơn khi bằng điểm.
9. Xếp hạng toàn bộ ứng viên cùng bài bằng xác suất mô hình; xử lý hòa điểm bằng ID tăng dần; lấy tối đa 5 ID khác nhau. Nếu có dưới 5 ứng viên, các vị trí còn lại để null.
10. Chỉ sau khi chọn mô hình mới tính MRR@5 test. Báo cáo điểm của mô hình và baseline cùng mẫu số. Điểm trên nhãn do quy tắc sinh thể hiện mức độ tái hiện quy tắc, chưa đo độ đúng độc lập trên người gán nhãn.
11. Xuất predictions cho các bài thực sự thuộc train/valid/test. Kiểm tra số dòng bằng số entry, không có bài ngoài phạm vi, không có ứng viên ngoài cùng bài, khóa `(arxiv_id, citation_key)` không trùng, ba partition không giao nhau.
12. Viết dataset card tiếng Việt gồm mục tiêu, nguồn và phạm vi, schema, phương pháp, kết quả, giới hạn và hướng dẫn tái lập. Tải lên HF bằng gói chỉ chứa dữ liệu công bố và README. Kiểm tra lại commit, trạng thái public, metadata YAML và checksum trên Hub.
13. Khi có nhãn do người kiểm tra, chạy lại với `--manual-labels`; kiểm tra đủ 5 bài và đủ toàn bộ entry, ghép 3 bài train + 1 valid + 1 test đã dành riêng, chọn lại mô hình bằng valid và đánh giá lại test. Chỉ khi bước này đạt mới ghi nhận hoàn tất giao thức nhãn và chia tập của đề.

## 4. Đặc trưng và cơ sở lựa chọn

| Đặc trưng | Ý nghĩa | Giới hạn |
| --- | --- | --- |
| title_exact | Tiêu đề trùng sau chuẩn hóa | Nhạy với cách parser trích tiêu đề |
| title_jaccard | Tỷ lệ giao/hợp tập từ | Bỏ qua thứ tự từ |
| title_ratio | Độ giống chuỗi chuẩn hóa | Có thể cao giữa hai tiêu đề gần nhau |
| author_jaccard | Giao/hợp họ tác giả | Tên ghép và tên viết tắt có thể gây sai |
| year_exact | Năm BibTeX bằng năm ngày reference | Ngày S2 có thể là ngày công bố |
| year_near | Chênh lệch năm không quá 1 | Chỉ là tín hiệu phụ |
| title_missing | Thiếu một trong hai tiêu đề | Giúp mô hình phân biệt thiếu dữ liệu với khác nội dung |
| authors_missing | Thiếu tác giả ở ít nhất một phía | Như trên |
| year_missing | Thiếu năm ở ít nhất một phía | Như trên |

Không dùng `citation_key`, ID bài hoặc nhãn làm đặc trưng. Quy tắc gán nhãn dùng tiêu đề và tác giả có chung tín hiệu với mô hình; chia theo bài không loại bỏ thiên lệch do nguồn nhãn này. Không dùng LLM hoặc embedding được huấn luyện trước trong mô hình.

Tài liệu phương pháp: [LogisticRegression](https://scikit-learn.org/stable/modules/generated/sklearn.linear_model.LogisticRegression.html), [StandardScaler](https://scikit-learn.org/stable/modules/generated/sklearn.preprocessing.StandardScaler.html). Các hệ số class weight cân bằng được tính từ tập train; scaler cũng chỉ học trên train.

## 5. Lệnh chạy và lưu kết quả

```bash
python -m pip install -r requirements-m3.txt
python scripts/run_m3_supervised.py \
  --references /duong/dan/references.parquet \
  --bibtex /duong/dan/bibtex.parquet \
  --output /duong/dan/m3_run
```

Để dùng shard thay cho file đơn, truyền thư mục chứa các file `*.parquet` cho từng bảng. Để hoàn tất nhãn đã kiểm tra, thêm `--manual-labels /duong/dan/labels_da_duyet.csv` và dùng một thư mục output mới. `NO_MATCH` là đáp án rỗng đã xem xét; ô trống là chưa gán nhãn và chương trình phải từ chối. Không sửa phiếu trống thành null hàng loạt.

Môi trường đã chạy được lưu theo phiên bản trong báo cáo thực nghiệm; lượt hiện tại dùng Python 3.14.4. Tệp `requirements-m3.txt` dành cho môi trường M3 riêng.

Các artifact gồm `summary.json`, `split.json`, `labels.json`, `model.joblib`, `manual_review/`, và `data/predictions/`. Artifact chạy giữ cục bộ; gói HF gồm sáu thư mục bảng và README. Không tải môi trường Python, log hoặc model lên dataset.

## 6. Kiểm thử và điều kiện công bố

Kiểm thử offline phải bao phủ mẫu số MRR, đáp án rỗng, thứ hạng ngoài top 5, thiếu metadata, tiêu đề trùng nhiều ứng viên, ID ngoài phạm vi, khóa trùng, schema dự đoán và xử lý ngày ISO. Chạy toàn bộ pytest và compileall trước khi giao mã; ghi nhận rõ lỗi nền nếu có. Kết quả thực nghiệm, phiên bản thư viện, tham số được chọn, số cặp và số dòng dự đoán được lấy trực tiếp từ `summary.json`.

Một lượt chạy chỉ có nhãn quy tắc vẫn có thể công bố sáu bảng dạng bản thực nghiệm. Bản này chưa đáp ứng phần 5 bài gán nhãn thủ công và thành phần thủ công của valid/test. Ngoài ra cần giải quyết các giới hạn đầu vào M1/M2 trước khi tuyên bố bộ dữ liệu hoàn chỉnh về nội dung.

## 7. Kết quả lượt chạy ngày 27/11/2026

Lượt chạy đã xuất 25.353 dòng predictions của 500 bài thành 3 shard. Tập train có 498 bài, 25.307 entry; valid có 1 bài, 29 entry; test có 1 bài, 17 entry. Ma trận có 895.854 cặp, trong đó train có 895.194 cặp và 8.579 cặp dương. C được chọn là 0,1.

MRR@5 valid đạt 0,724138; test đạt 0,176471, bằng baseline. Test có 3 entry được gán ID và 14 nhãn rỗng; cả 3 đáp án có ID đứng thứ nhất. Mẫu số vẫn là toàn bộ 17 entry. Kết quả này không chứng minh cải thiện so với baseline hoặc hiệu quả trên nhãn do người kiểm tra.

Phiếu đối chiếu gồm 5 bài: `2501.02649`, `2501.02652`, `2501.02726`, `2501.03123`, `2501.03531`, mỗi bài có 20 entry. Các bài này được dành riêng và chưa xuất hiện trong predictions của lượt chạy.

## 8. Kế hoạch hoàn tất sau bản thực nghiệm

Xem [phân tích hiện trạng và danh sách nhiệm vụ hoàn tất M3](m3_completion_backlog_vi.md), đối chiếu ngày 29/11/2026. Tài liệu này bổ sung chủ trì, phụ thuộc, đầu ra và tiêu chí nghiệm thu cho từng nhiệm vụ; phân biệt phạm vi 24120260 với yêu cầu toàn nhóm.
