# Qualification riêng cho Parser B

Đây là hồ sơ experimental cho local candidate, không phải production release hoặc runtime Colab. Giữ nguyên campaign, notebook và guards của Parser A.

- Parser A fingerprint: `4e88c7fb0d3463c4c6815b5afff3f64066815068dd4c34db1e92528966d60b70`.
- Parser B fingerprint: `8e0af30f1f7f7e62a6e623592d8eab8c0f1e4fa1b9630a9bf5b304ce8cbc886c`.
- `config/m2_parser_b_candidate.json` ghim từng source file và strict audit helper.
- `scripts/m2_parser_candidate.py` kiểm tra checkout đang import, HEAD, source/helper bytes, fingerprint và native definition trước strict native audit.
- `allow_a_checkpoint_reuse=False`; không dùng legacy migration của A cho B.

## Phạm vi của hồ sơ đã kiểm chứng

`base_commit=4da6c83ad6fc63b6c53d786d1368c8e954bb48f4` là HEAD nền trong lúc qualification; parser B khi đó nằm trong working tree. Nhãn `uncommitted_candidate` mô tả hồ sơ lịch sử này, không khẳng định trạng thái Git hiện tại.

Khi lưu Round 1 bằng commit mới hoặc tạo Round 2, HEAD thay đổi: guard cố ý từ chối bằng `Candidate base differs; explicit requalification required`. Không đổi pin hoặc nới guard để bỏ qua. Trước khi dùng candidate workflow trên HEAD mới, cần một hồ sơ qualification riêng được review và kiểm chứng lại. Commit lưu experimental code không tự trở thành production release.

## Quy trình local

1. Freeze input theo toàn publication và mọi version; lưu SHA-256 trước khi parse.
2. `verify_candidate(repo, manifest_path)` phải PASS với đúng hồ sơ/checkout đã qualification; dùng output root riêng.
3. Chạy `runner.run()` với selection theo arXiv ID rồi version số. Không nới audit để bỏ qua thứ tự rows khác nhau.
4. Gọi `audit_candidate_attempt(attempt, rows, repo, manifest_path)`. JSON round-trip chỉ chuẩn hóa tuple/list tại ranh giới serialization; giá trị, checksum, provenance và bibliography evidence của đúng version vẫn phải khớp.
5. Resume chỉ dùng run definition có đúng input, selection, timeout và fingerprint B. Re-audit trước khi dùng output; không chép native checkpoints A vào B.
6. M3 phải đọc đồng bộ ba bảng từ cùng một publication union B. Không ghép elements/hierarchy A với bibtex B: canonical key và element ID có thể đổi khi phục hồi version khác.

## Kết quả và giới hạn

Bằng chứng ngoài Git: `D:\NM_KHDL\m2_parser_b_qualification`.

- Full M2 tại snapshot đã kiểm chứng: 1.104 PASS, 46 FAIL, 3 XFAIL cũ, 1 SKIP cũ.
- 46 FAIL: 28 native A identity guards, 15 legacy migration guards, 2 notebook byte pins A và 1 fingerprint assertion A. Chúng vẫn FAIL; không disable, đổi assertion hoặc thêm XFAIL.
- Sau chuẩn LF: 128 related tests PASS, gồm 51 content fixtures; 57 native cohort audits PASS.
- 247 historical controls giữ nguyên full payload; gồm 228 success và 19 parse_error.
- Development: 33/136 versions recovered; validation: 1/330; independent holdout: 0/202 recovered, 0 regressions. Không gộp development vào holdout hoặc ngoại suy tỷ lệ toàn corpus.

## Trước release Colab

Cần release SHA thật, checkout sạch, B-specific helper/CI qualification, byte pins và CPU-only Colab smoke/Resume riêng trước khi xem xét chạy 200 cohort. Không dùng HEAD nền hoặc hồ sơ local để tuyên bố production-ready.

Guards và notebook A vẫn giữ nguyên. Full suite B chưa xanh, workflow B chưa được qualification đầy đủ. Không trộn A/B checkpoints, không tự động tải dữ liệu hoặc chạy benchmark khi đọc tài liệu này.
