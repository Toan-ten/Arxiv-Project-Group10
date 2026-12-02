# B2 coverage: qualification candidate riêng

Workflow này dùng để kiểm chứng local trước freeze, không phải published Colab release. Chạy mỗi action bằng một Python process mới sau khi chỉnh code; không dùng hot reload của runtime cũ để chứng nhận identity mới. Parser scientific semantics và ba schemas không đổi. Giữ nguyên pilot profile, notebook và runtime đã publish.

## Đóng băng profile local tường minh

Chạy từ repository bằng venv hiện có:

```powershell
.\venv\Scripts\python.exe -X utf8 -B -m scripts.m2_b2_coverage freeze-candidate --manifest D:\NM_KHDL\m2_b2_candidate_qualification\candidate-coverage.json
```

Lệnh chỉ ghi file qualification mới ở ngoài repository. File đã có với bytes khác sẽ bị từ chối; không ghi đè profile cũ. Source hashes và parser fingerprint lấy từ cùng một snapshot bytes, helpers/dependencies/ranges được ghi SHA-256 thực tế. `profile_kind=candidate_qualification`, `production_release=false` và `allow_cross_fingerprint_resume=false` phân biệt rõ với published runtime. `base_commit` là parent Git hiện tại, không khẳng định dirty source đã có trong commit đó.

## Cấu hình và chạy

Tạo JSON ngoài repository, với các trường:

- `manifest`: đường dẫn candidate profile vừa freeze.
- `runtime_commit`: full SHA lấy từ `git rev-parse HEAD`, khớp `base_commit`.
- `local_qualification`: boolean `true`, không dùng chuỗi hoặc số.
- `student_id`, `start_cohort`, `end_cohort`: phạm vi kiểm chứng nhỏ, ví dụ chỉ cohort101; input phải có đúng triplets M1.
- `input_roots`: danh sách thư mục archive local chỉ đọc.
- `output_root`, `scratch_root`: hai thư mục mới, tách nhau và tách khỏi input/code/campaign cũ.
- `timeout_seconds`: giới hạn parse mỗi version, số dương.

```powershell
.\venv\Scripts\python.exe -X utf8 -B -m scripts.m2_b2_coverage plan --config D:\NM_KHDL\m2_b2_candidate_qualification\candidate-config.json
.\venv\Scripts\python.exe -X utf8 -B -m scripts.m2_b2_coverage smoke --config D:\NM_KHDL\m2_b2_candidate_qualification\candidate-config.json
.\venv\Scripts\python.exe -X utf8 -B -m scripts.m2_b2_coverage run --config D:\NM_KHDL\m2_b2_candidate_qualification\candidate-config.json
.\venv\Scripts\python.exe -X utf8 -B -m scripts.m2_b2_coverage resume --config D:\NM_KHDL\m2_b2_candidate_qualification\candidate-config.json
.\venv\Scripts\python.exe -X utf8 -B -m scripts.m2_b2_coverage report --config D:\NM_KHDL\m2_b2_candidate_qualification\candidate-config.json
```

Plan chỉ đọc. Smoke dùng campaign riêng và giữ tất cả versions của publication được chọn. Run/Resume ghi receipts, completion markers và reports nhẹ; không xuất ba Parquet datasets. Report kiểm lại profile/checksums/receipts và không parse hoặc materialize input. Native Parquet qualification dùng B2 release workflow riêng, không biến metrics receipts thành native checkpoints.

Identity được xác minh trước thao tác và trước khi ghi receipt/completion. Nếu profile/source/helper đổi trong lúc parse, dừng trước khi chứng nhận kết quả. Lock đang có phải được giữ để review; không tự xóa lock của writer khác. Resume cùng profile/campaign chỉ reuse receipts khớp source/version/provenance và checksums. Không xóa hoặc tái sử dụng campaign A/published B2.

Nếu source, helper hoặc Git base thay đổi, profile cũ bị từ chối. Cần qualification mới và file profile/output mới được review; không đổi hash hoặc base bằng tay để chạy tiếp. Kết quả raw success vẫn chịu bibliography/manual-References quarantine. Không coi `COMPLETE` hoặc native audit PASS là metadata đã được phân xử.

## Published guards

`profile()` ở published mode chỉ hoạt động khi original pilot bytes khớp checkout; không ghép fingerprint mới với hashes cũ. Candidate profile không được chấp nhận ở published mode dù đưa một SHA có thật. Kiểm tra Git blobs của published commits và các tests source-pins vẫn giữ assertions cũ. Các guards cố ý đòi published checkout được báo riêng, không skip/XFAIL hay repin sang candidate để làm xanh suite.
