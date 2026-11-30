# Chạy M3 theo tập bài đã khóa (M3-V2-03)

Pipeline `scripts/run_m3_supervised.py` chạy cho một thành viên mỗi lần. Tập bài thủ công và tự động không chọn lại trong lượt chạy mà đọc từ `pools.json` (schema `m3-pools-v1`, tạo bằng `scripts/build_m3_pools.py`), nên nhãn và split giữ nguyên khi thay snapshot dev bằng M1/M2 cuối.

## Cấu hình

`--run-config` là JSON gom đường dẫn cho cả bốn thành viên; đường dẫn tương đối tính từ thư mục chứa tệp. Mẫu cho snapshot dev: `config/m3_dev_snapshot.example.json` (đặt bản sao tại `local_runs/m3_group/m3_dev_snapshot.json`).

```json
{
  "pools": "pools/pools_m3-dev-2026-11-30.json",
  "output": "runs_dev",
  "members": {
    "24120260": {"references": "…/references", "bibtex": "…/bibtex", "manual_labels": "labels/labels_24120260.csv"}
  }
}
```

`references`/`bibtex` nhận thư mục shard hoặc một tệp Parquet. `manual_labels` không bắt buộc. Khi dữ liệu cuối về, tạo tệp cấu hình mới trỏ tới bảng cuối, giữ nguyên `pools`.

## Các bước

```bash
CFG=local_runs/m3_group/m3_dev_snapshot.json
python scripts/run_m3_supervised.py --run-config $CFG --member 24120260 --experiment-id <id> --step <bước>
```

| `--step` | Kết quả trong `<output>/<MSSV>/<id>/` |
|---|---|
| `prepare` | `input_fingerprint.json`, `run_manifest.json` (tập bài, split, `pools_sha256`) |
| `review` | `manual_review/labels.csv` (phiếu trống) và `source.json`; không ghi đè phiếu đã có |
| `split` | `labels.json` (provenance từng nhãn), `split.json`, `audit.json` khi có nhãn thủ công |
| `features`, `train` | ma trận cặp; `model.joblib`, chọn `C` bằng valid |
| `export` | `data/predictions/part-0000{0,1,2}.parquet` |
| `all` (mặc định) | thêm `validation_report.json`, `summary.json` |

Mỗi lần gọi đọc lại bảng và kiểm `input_fingerprint.json` và `run_manifest.json` của thư mục: bảng khác, `pools.json` khác hoặc split khác thì dừng và yêu cầu `--experiment-id` mới.

Split: trong mỗi tập (tự động, thủ công), bài đầu tiên theo thứ tự trong `pools.json` vào `test`, bài thứ hai vào `valid`, còn lại `train`. Khi chưa có nhãn thủ công, lượt chạy chỉ gồm bài tự động và `summary.status = provisional_missing_manual_labels`.

## Dữ liệu đổi

- Bài thủ công trong `pools.json` không còn đủ điều kiện (mất BibTeX/references hoặc dưới 20 entry): dừng, liệt kê bài. Ghi quyết định ở M3-V2-12 rồi mới chạy tiếp.
- Bài tự động mất dữ liệu: thay bằng `automatic_reserve` theo thứ tự; danh sách thay ghi trong `run_manifest.json` và `summary.pools`.
- Mỗi dòng phiếu có `input_fingerprint` của chính bài (BibTeX + references, không phụ thuộc cách chia shard). Bài đổi nội dung thì nhãn của bài bị từ chối cho tới khi đối chiếu theo mục 4 `docs/m3_data_contract.md`; bài khác đổi không ảnh hưởng.

## Nhãn thủ công

1. `--step review`, rồi `python scripts/build_m3_review_page.py <…>/manual_review --title <MSSV>` để có `review.html`.
2. Gán nhãn theo `docs/m3_labeling_guide_vi.md`, xuất `labels_<MSSV>.csv`.
3. Kiểm quota cả nhóm:

   ```bash
   python scripts/check_m3_manual_quota.py \
     --member 24120260=labels_24120260.csv --manifest 24120260=<…>/run_manifest.json \
     ... (bốn thành viên) --output quota.json
   ```

4. Chạy đủ bước với `--manual-labels` (hoặc `manual_labels` trong cấu hình). `--release` bắt buộc có `--pools` và đủ nhãn thủ công; `UNRESOLVED` còn sót làm lượt chạy dừng.
