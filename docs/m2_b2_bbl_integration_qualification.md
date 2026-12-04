# Qualification riêng cho B2 + BBL integration

Tài liệu này áp dụng cho merge đang chờ review giữa frozen B2 `ccd841c857537f750eec4a835959cfec49ad3967` và BBL `4e02707351a097b8e4f3e19d9a2148de0b188af5`. Không thay published runtime, notebook hoặc campaign cũ. Qualification local không phải production release.

## Hợp đồng đầu ra

Theo [Milestone 2](https://hcmus-cs-ta.github.io/lab-book/intro-ds/statement/parsing/), đầu ra chính gồm `elements`, `hierarchy`, `bibtex`: content/hierarchy theo compilation path, reference extraction, cross-version deduplication và field unionization. Các trạng thái xử lý và provenance bên dưới là quy ước kỹ thuật của nhóm.

- `success`: body đã parse; chỉ trạng thái này được tính raw body parsing success.
- `bibliography_only` / `bbl_fallback`: giữ bibliography có evidence riêng dù body không parse được. Không có body elements, document root hoặc hierarchy cho version này. Giữ `error`, `error_origin`, `body_parse_error`, bibliography count/source/evidence và own-version aliases. Không tính hai trạng thái này là body success.
- BibTeX metadata chưa phân xử phải được giữ evidence/conflict rõ ràng. Báo raw success và supplementary quality/quarantine riêng; không xem conflict là metadata đúng và không tự chọn năm/tác giả thắng.
- `versions` và các trường `bibliography_sources`, `bibliography_evidence`, scoped aliases là **metadata phụ trợ trong publication checkpoint**, không phải cột mới của ba bảng. Giữ chúng để audit/Resume và truy vết source; không chuyển sang bảng chính hoặc xóa để vượt equality test lịch sử.

## Các context kiểm thử

Không thay original assertions hoặc pins để làm xanh current checkout.

| Context | Bộ kiểm chứng |
|---|---|
| Published A / frozen B2 | Original tests và auditor giữ nguyên; chạy đúng source/helper commit tương ứng. |
| Pending B2 + BBL integration | `tests/test_m2_b2_bbl_qualification.py`, integration/native tests, profile riêng hash bytes thật và cả `HEAD`/`MERGE_HEAD`. |
| Published BBL notebook | Notebook publication và runtime là hai artifacts ghim SHA riêng. Verify runtime source đúng SHA của notebook; không mặc định parser integration tương thích runtime đó. |

Các candidate equivalents giữ selection/permutation/Resume assertions gốc và typed serialization diagnostics nhưng dùng integration auditor. Kiểm tra schema/checksum/value/provenance và own-version bibliography vẫn bắt buộc. Auditor integration giữ toàn bộ frozen checks, thêm converter-level checks cho bibliography-only; A/B2 auditors gốc không đổi.

Fixture Dou/Parrella/Yao có ba tác giả: `Dou, B.`, `Parrella, M. L.`, `Yao, Q.`; `(2016)` là year. Historical expectation ghép hai người và gắn năm vào tên không phải mục tiêu correctness cho reader mới. Test integration giữ đủ ba người, year, title punctuation, citation và dedup; historical fixture vẫn được bảo toàn.

## Identity và audit local

Ví dụ PowerShell, với output mới nằm ngoài repository:

```powershell
python -m scripts.m2_b2_bbl_qualification freeze D:\NM_KHDL\qualification-new\integration.json
python -m scripts.m2_b2_bbl_qualification verify D:\NM_KHDL\qualification-new\integration.json
python -m pytest tests/test_m2_b2_bbl_qualification.py tests/test_m2_b2_bbl_native_audit.py tests/test_m2_b2_bbl_integration.py -q
```

`freeze` là thao tác chủ động, không tự repin. Profile kiểm tra actual source/helper SHA-256, parent identity và `production_release=False`. Nếu bytes/parents đổi, profile cũ bị reject. `audit_candidate()` verify profile rồi kiểm tra actual native parser fingerprint, ba Parquet tables, checkpoint equality, hierarchy và citations. Diagnostic phân biệt tuple/list representation với real value mismatch; chuẩn hóa JSON không che khác biệt giá trị.

Full combined suite trên checkout integration có thể vẫn báo các failure của context lịch sử; phải lưu **tất cả exact FAIL IDs**, chỉ rõ test có PASS ở context đúng hay không và candidate equivalent nào kiểm chứng invariant đó. Không deselect, skip, XFAIL hoặc gọi toàn CI xanh để che những failures này. Lịch sử 58 A/Round1 và 4 published-context failures tiếp tục được công khai.

Sau một merge commit được phê duyệt riêng, phải tạo và kiểm chứng identity/profile cho commit mới; profile pending-merge này cố ý không dùng được khi không còn `MERGE_HEAD`. Không dùng profile hiện tại để Resume campaign A, B2 cũ hoặc Colab đã publish. Việc release notebook/runtime mới là một tác vụ riêng.
