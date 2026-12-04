# Golden M1 tại S0

`m1_notebook.json.gz` là JSON nén gzip (mtime=0), sinh từ **chính cây S0**, không lấy expected từ code nhánh lịch sử. [Metadata](m1_notebook_metadata.json) ghi HEAD, runtime, Python/pyarrow thực khi sinh, số tệp và checksum JSON gốc. `m1_public_api.json` khóa chữ ký hiện tại; `m1_import_inventory.json` ghi các consumer M2/M3 và SHA ref đã khảo sát.

Chạy kiểm tra từ gốc repo:

```bash
PYTHONPATH="$PWD/tests/offline_runtime:$PWD" .venv/bin/python -m pytest -q tests/test_m1_golden_equivalence.py
```

Test chạy fixture hai lần trong hai interpreter mới, kiểm cả hai giống nhau và khớp golden. Không tự cập nhật expected khi pytest chạy. `flock` tuần tự hóa fixture; thư mục `/tmp/m1-s0-00000000` được tạo độc quyền và tự dọn khi thoát bình thường. Không dùng thư mục đó cho dữ liệu khác.

Khi cần xem hoặc đề xuất golden mới:

```bash
PYTHONHASHSEED=0 PYTHONPATH="$PWD/tests/offline_runtime:$PWD" .venv/bin/python tests/m1_golden_fixture.py /tmp/m1-s0-candidate.json
.venv/bin/python tests/m1_import_inventory.py
```

Chỉ thay golden sau khi so diff, nêu rõ lý do và kiểm hai lần sinh lại. Trong refactor giữ hành vi, expected không được thay để che regression. Thay phiên bản Python/pyarrow có thể làm khác bytes tar/Parquet; phải kiểm hàng/schema, JSON và checksum trước khi chấp nhận.

Snapshot chứa mọi tệp cuối, SHA-256 bytes thật, số byte, JSON hoặc hàng/schema Parquet khi áp dụng; thêm kết quả API, stdout, HTTP calls và thứ tự gọi `_atomic_json`. Các giá trị thời gian, UUID, PID, tên tạm, tar metadata, tài nguyên và metadata máy/Git được cấp bằng đầu vào giả cố định. Đường dẫn trong phần đọc được thay bằng `<WORKSPACE>`/`<REPO>`; checksum không bị lọc hay thay thế. Metadata môi trường giả trong output không phải kết quả benchmark local hoặc Colab. Không gọi dịch vụ thật: cả opener HTTP, DNS/socket kết nối và tiến trình bên ngoài đều bị chặn hoặc thay bằng fixture.

Phạm vi và giới hạn chi tiết nằm trong [kế hoạch refactor](../../docs/architecture/m1_refactor_plan.md).
