# Thống kê M1 ngoại tuyến

Chạy từ worktree code; công cụ chỉ đọc dữ liệu đầu vào, không gọi mạng:

```bash
.venv/bin/python scripts/m1_group_statistics.py \
  --root ../local_validations/m1_group_final_2026-12 \
  --working-member 24120010 \
    ../local_validations/m1_group_final_2026-12/24120010_f4e9127 \
    f4e91276c0fd41942c2788cc76e93b2d90b48802 \
  --out-dir ../local_runs/m1_final_2026-12-02/stats_K
```

`--working-member MSSV DIRECTORY RUNTIME` là lựa chọn tường minh, có thể lặp lại; không tự tìm bảng working để thay official. Runtime phải là SHA đầy đủ. Công cụ kiểm phạm vi phân công, hợp đồng bảng, checksum/byte/số dòng trong normalization report và fingerprint khớp validation. Validation working được phép còn issues; issues được giữ trong kết quả, thành viên mang `PROVISIONAL`, `is_official=false`, `provisional=true` và provenance runtime riêng. Đây là kiểm đối chiếu artifact, không chứng nhận dữ liệu thô đã đầy đủ.

Runtime chốt của từng thành viên lấy từ `config/m1_final_runtimes.json` (`member_runtimes`); official và validation phải đúng runtime của chính MSSV đó, runtime chấp nhận cho thành viên khác không đủ. `group` / `GROUP` chỉ cộng thành viên official hợp lệ ở runtime chốt. Khi chỉ định working, mẫu số phân công của nhóm này bằng tổng vị trí của các thành viên official đã xác minh. `group_provisional` / `GROUP_PROVISIONAL` tính lại số đếm và chỉ số trên đủ bốn người; thiếu hoặc sai một người thì tổng tạm là null. Phân phối của từng thành viên, nhóm chốt và nhóm tạm có khóa riêng.

Gói working không có archive manifest nên mọi chỉ số kích thước trước/sau lọc ảnh của thành viên tạm và tổng bốn người là null, có lý do. Các giá trị byte được chép lại trong validation không thay thế bằng chứng archive. Phân phối kích thước của nhóm chốt chỉ gồm official. Số item S2 thô thiếu trong validation cũng là null; không thay bằng số dòng bảng references.

`INCOMPLETE` nghĩa là chưa đủ official hợp lệ của cả nhóm; mã thoát là 1 ngay cả khi có đủ bốn bộ dữ liệu tạm. `is_placeholder=false` nghĩa là có dữ liệu thật cho tất cả thành viên; kiểm thêm `provisional` và trạng thái official trước khi coi là chốt. Bài thành công ở chỉ số `crawl_success` phải có source `found_source_complete` và metadata `complete`; chỉ số này không khẳng định references hoàn tất.

## Loại trừ ID có lý do

`--exclude-id MSSV ARXIV_ID "lý do"` (lặp lại được) bỏ một ID khỏi bảng, integrity,
coverage và báo cáo kiểm định của thành viên trước khi đếm. Kết quả ghi
`excluded_ids` (ID → lý do), giữ `assigned_positions` gốc và thêm
`evaluated_positions`; mẫu số các tỷ lệ theo vị trí dùng `evaluated_positions`.
Dùng cho số liệu tạm khi một ID chưa thể xuất chính thức; không dùng để làm đẹp số.
