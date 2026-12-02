# Kiểm tra sẵn sàng bàn giao M1 theo thành viên (`scripts/m1_readiness.py`)

Công cụ chỉ đọc, ngoại tuyến để kiểm tra một thành viên đã đủ điều kiện bàn giao M1 chưa và sớm phát hiện các ID bị chặn xuất chính thức (ví dụ thiếu `version_history`).

## Cách chạy

```bash
python -m scripts.m1_readiness \
  --drive-root /duong/dan/drive_nhom_hoac_thanh_vien \
  --mssv 24120260 \
  --json /duong/dan/ngoai_drive/readiness_24120260.json
```

- `--drive-root`: thư mục Drive của cả nhóm (chứa `<MSSV>/`) hoặc thư mục Drive của chính thành viên (chứa `06_validation/`, `07_tables/`, ...). Công cụ **không ghi bất kỳ tệp nào** vào `--drive-root`.
- `--mssv`: mã số sinh viên trong `config/group10_id_ranges.json`.
- `--json` (tùy chọn): lưu báo cáo JSON chi tiết ra ngoài `--drive-root`.

## Các hạng mục kiểm tra

Mỗi mục báo trạng thái `pass` / `fail` / `missing`, số đếm dạng tử số/mẫu số (`rate = null` khi mẫu số bằng 0) và đường dẫn bằng chứng:

1. **Phạm vi (`scope`)**: đối chiếu MSSV với `config/group10_id_ranges.json`, số cohort và số vị trí ID được giao qua `build_member_selection()`.
2. **Kiểm định mới nhất (`validation`)**: đọc `06_validation/*/validation_report.json` mới nhất theo `updated_at`, kiểm MSSV, `scope == "member_full_assignment"`, `selection_fingerprint`, `status == "completed"`, `rules_version`, không còn `issues`, và liệt kê từng ID bị chặn kèm lý do (ví dụ `metadata_missing_fields=version_history`, `source_incomplete_without_permanent_exception`, `references_status=...`).
3. **Chuẩn hóa & Official export (`normalization_and_export`)**: kiểm sự tồn tại của `normalization_report.json` và `official/manifest.json`, `s2_incomplete_cohorts` rỗng, `table_validation.is_valid == true`, và đối chiếu khớp `evidence_fingerprint` giữa validation, normalization và official.
4. **Xác minh bảng official (`official_tables`)**: gọi trực tiếp logic kiểm shard, SHA-256, byte, Arrow schema, `tables_contract` và `validate_tables()` của `scripts/verify_m1_group_tables.py` cho bộ `official/` của thành viên.

## Kết luận và mã thoát

| Kết luận (`verdict`) | Ý nghĩa | Mã thoát |
|---|---|---:|
| `READY` | Cả 4 mục đều `pass`. | `0` |
| `NOT_READY` | Có ít nhất một mục `fail` (ví dụ ID bị chặn, lệch `evidence_fingerprint`, hỏng shard, sai MSSV/scope). | `1` |
| `INCOMPLETE` | Không có mục `fail`, nhưng còn thiếu bằng chứng (ví dụ chưa có `validation_report.json` hoặc chưa có `official/`). Không bao giờ trả về `READY`. | `1` |
| Lỗi dùng lệnh | Thiếu tham số, `--drive-root` không tồn tại hoặc `--json` nằm trong `--drive-root`. | `2` |
