# Kiểm định bibliography M2 ngoại tuyến

Công cụ đọc tar corpus M1 và bảng M2 có sẵn; không thực thi TeX, gọi mạng,
giải nén corpus hoặc sửa parser. Mỗi lần chạy ghi một JSON mới ngoài đầu vào:

```bash
PYTHONPATH="$PWD" .venv/bin/python -m scripts.audit_m2_bibliography \
  --corpus /duong/dan/input \
  --bibtex /duong/dan/final_tables/bibtex.parquet \
  --outcomes /duong/dan/final_tables/version_outcomes.json \
  --output /duong/dan/bibfix_runs/baseline.json
```

`--corpus` nhận một tar gzip hoặc thư mục chứa `cohort_*_corpus.tar.gz`.
Công cụ từ chối output đã tồn tại, đường dẫn tar không an toàn, liên kết và
nguồn lặp. Đầu ra giữ SHA-256 của archive, bảng, outcomes, script và module M2;
`code_commit` chỉ commit checkout, còn hash xác định cả mã chưa commit.

## Đơn vị và sáu nhóm số đo

- Nhóm A: phiên bản có BBL, không `.bib`, không `thebibliography` trong TeX.
  Số bài nhóm A không có dòng bảng khác số phiên bản `parse_error` có BBL đọc
  được. BBL đọc được chỉ xác nhận bộ đọc entry, chưa chứng minh lỗi nằm ở thân TeX.
- Mất title dạng trích dẫn: đếm entry nguồn thiếu title nhưng có cặp dấu
  ``…'' hoặc “…” sau tác giả, trước venue kiểu IEEE. Có bộ đếm riêng cho
  BBL và các phiên bản `success`.
- Sai year: so năm parser với nhãn năm hoặc một năm duy nhất trong ngữ cảnh
  xuất bản sau khi che URL/DOI/arXiv ID/dải trang. Ca mơ hồ không khẳng định sai.
- Title còn lệnh: đếm title parser có control word. Đây là tín hiệu rà soát;
  lệnh toán có nội dung cần được giữ đúng, không xóa hàng loạt để đạt số 0.
- BBL không đọc được: đếm tệp bị parser từ chối và lưu lỗi cụ thể.
- Title `bibinfo` bị mất và key vắng trực tiếp: lưu riêng key có ứng viên cùng
  DOI hoặc title/authors và key chưa khớp. Có thể đọc `citation_aliases` nếu
  outcomes cung cấp; ứng viên định danh chưa chứng minh alias.

Các bộ đếm entry tính theo file/phiên bản, gồm cả lặp qua phiên bản. Chúng không
phải số dòng bảng sau dedup. `source_parser` kiểm trường bị mất ngay khi đọc;
`table_source_occurrence` kiểm trường thiếu ở dòng bảng khớp nguồn. Một dòng
bảng có thể có nhiều lần xuất hiện nguồn, nên không cộng hai phạm vi này.
`table_unmatched_source` giữ các entry chưa khớp bảng ở trạng thái `REVIEW`:
chưa xác minh entry được giữ bởi đường biên dịch hay đã đổi alias.

## Phân loại trường thiếu

- `LOST`: nguồn có bằng chứng trường, gồm nhãn, ranh giới `newblock`, dấu trích
  dẫn hoặc giá trị parser đã đọc nhưng bảng không giữ.
- `ABSENT`: nguồn có cấu trúc trường rõ nhưng thiếu nhãn tương ứng, hoặc mẫu
  AAS được nhận diện là không in title.
- `REVIEW`: chưa đủ bằng chứng kết luận. BBL bị chặn giữ marker ứng viên ở
  `blocked_source`; marker trong định nghĩa/điều kiện không được coi là entry
  tĩnh. Trường cần rà soát không được gộp vào `ABSENT` để báo đã hoàn tất.

Phạm vi chỉ gồm BBL và `thebibliography` trong TeX. Công cụ không xác minh root,
đường biên dịch hay tất cả macro của class; tài liệu phụ có thể nằm trong kiểm
kê. Nguồn không giải mã UTF-8 được cần rà soát encoding. Dòng bảng không khớp
nguồn BBL/bibitem nằm ngoài phân loại trường. Đầu ra ghi các giới hạn này để
tránh xem baseline như chứng nhận chất lượng dữ liệu cuối.

Fixture hồi quy trong `tests/fixtures/m2_bibliography/` chỉ giữ đoạn nhỏ từ
nguồn thật, kèm archive/path/hash và phạm vi cắt. `xfail(strict=True)` ghi hành
vi mong đợi cho MS2–MS4; MS1 không sửa parser để gỡ các marker đó.
