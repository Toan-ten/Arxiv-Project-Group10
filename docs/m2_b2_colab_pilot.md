# B2 — Qualification và pilot Colab CPU riêng

Notebook: [m2_b2_colab_pilot.ipynb](../notebooks/m2/m2_b2_colab_pilot.ipynb).
Đây là **draft chưa phát hành**; chưa có candidate commit đã duyệt hoặc kết quả Colab thật.
Không dùng notebook benchmark A (`m2_colab_benchmark.ipynb`) hay campaign A cho B2.

## Identity và quarantine

Policy mới `b2-bibliography-semantic-quarantine-v2` thay policy v1 trong workflow B2 mới.
Competing bibliography metadata giữ UNRESOLVED cùng key/version/fields/provenance; không chọn winner.
Reference-list còn trong content, hoặc literal References heading bị loại mà không có entry evidence,
được quarantine qua working sidecar. Source gate chỉ đọc compilation path của đúng version;
không tạo keys/metadata, không đổi parser hoặc ba Parquet schemas.
Đây là bounded detection, **không phải chứng minh mọi dạng bibliography thủ công đều được nhận diện**.

- `statuses.success`, `raw_success_versions`, `success_rate_versions` vẫn là raw parser metrics.
- `gate_accepted_success_versions` chỉ đếm native audit PASS + publication quality CLEAR;
  không thay cho semantic review hoặc accepted recovery so với benchmark.
- `quarantined_success_versions` và `acceptance_status` phân biệt raw successes chưa được nhận.
- Quarantine áp dụng toàn publication union. `quality.json` giữ issues/evidence;
  CSV giữ mọi statuses, Parquet vẫn là working/unfiltered data, không được đưa thẳng vào M3/bản nộp.
- `processed`/`completed` chứng nhận processing/audit trong scope; `REPORT_COMPLETE` chứng nhận snapshot.
  READY chỉ khi quality CLEAR, mọi selected version success/empty_no_tex, và dataset đủ full-cohort scope/coverage.
  Không đổi raw success thành parse_error để che lỗi, không tạo READY thủ công.

Manifest trong `config/m2_b2_candidate.json` và `config/m2_b2_windows_candidate.json` vẫn là snapshot cũ.
Không tự repin chúng. Qualification hiện tại dùng manifests riêng ngoài repository, explicit freeze có byte pins.
Helper/policy mới tạo identity mới; không resume campaign cũ hoặc copy checkpoints A/Round1.

## Trước freeze/push

1. Review toàn diff và untracked files; chỉ stage code/tests/docs/notebook được duyệt.
2. Kiểm tra Git LF conversion: fingerprint của working bytes có thể khác clean checkout sau commit.
   Chốt source bytes trên checkout sạch, rerun qualification tương ứng; không repin chỉ để test xanh.
3. Ghi đúng SHA candidate chứa toàn bộ fixes, parser fingerprint, source/helper/ranges/requirements hashes.
   Cập nhật notebook pins bằng bytes đã kiểm chứng. SHA rỗng hoặc sai pins phải tiếp tục fail closed.
4. Giữ riêng profile A/Round1 và 58 historical failures đang bị identity/pin guards chặn.
   Không tuyên bố full repository CI xanh; cần thống nhất qualification entrypoint B2 trước release.
5. Chỉ sau phê duyệt mới commit/push bình thường; tác vụ chuẩn bị này không tự thực hiện.

## Chạy pilot sau phát hành

1. Mở notebook B2 từ SHA đã duyệt. Chọn Runtime CPU; Python >=3.11.
2. Configuration: `CANDIDATE_COMMIT` SHA đầy đủ, `STUDENT_ID` của người chạy,
   `COHORT_NUMBER` đúng assigned range. Mặc định một cohort (101), không có full200 action.
3. Input regular directory phải chứa trực tiếp đủ ba files:
   `cohort_XXXX_corpus.tar.gz`, `.manifest.json`, `.tar.gz.sha256` cùng stem.
   Giữ source read-only. Shortcuts/symlinks hiện bị B2 profile từ chối; không tự sửa Drive để vượt guard.
4. Setup mount Drive, tải code/dependencies vào `/content`, xác minh clean checkout và byte pins;
   explicit freeze experimental manifests vào `/content`, không ghi corpus/campaign.
5. Plan chỉ đọc input Drive và ghi local catalog. Kiểm SHA, owner, archive identity/coverage và campaign path.
6. Smoke ghi scratch/campaign riêng, chỉ 1 publication nhưng mọi versions; audit report trước Run.
7. Run ghi một full cohort vào campaign B2 mới. Review raw/quarantined counts, errors, quality,
   Parquet schemas/rows, citation/version associations, checksums và READY theo đúng scope.
8. Runtime mới: cùng Configuration → Setup → Plan → Resume (`run`). Các completed artifacts phải re-audit
   trước skip; mất scratch được giải nén lại từ archive đã pin. Không parse lại native checkpoints hợp lệ.
9. Report/Audit không gọi parser; có thể tạo immutable snapshot mới. Nếu scratch mất, Resume trước Report.
   Hard-kill còn writer lock: dừng, xác minh runtime cũ đã chết và review thủ công; không auto-delete lock.

Chưa kiểm chứng Colab/Linux Parquet/Resume, Drive/FUSE atomicity, interrupted persistence hoặc runtime kill thật.
Native timing loại archive/audit/report; pilot không phải final performance benchmark. Không tự upload Hugging Face.

## Kiểm thử offline tối thiểu

```powershell
.\venv\Scripts\python.exe -X utf8 -B -m pytest tests/test_m2_b2_release.py tests/test_m2_b2_workflow.py tests/test_m2_b2_qualification.py tests/test_m2_b2_colab_readiness.py tests/test_m2_b2_pilot_notebook.py -q
```

Core/environment/acronym/bibliography controls vẫn phải chạy khi freeze parser candidate.
Hai legacy acronym tests nay kiểm first-use, repeated short plural, rồi reset/full plural bằng exact sentence sequence;
đã gỡ hai XFAIL stale. Undefined acronym success-retention vẫn là XFAIL theo chính sách rejection rõ ràng.
Không dùng XFAIL/skip/repin để che regression.
