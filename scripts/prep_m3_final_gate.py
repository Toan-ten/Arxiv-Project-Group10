"""Prepare and record the M3-V2-12 final-data gate for one member.

Runs the M2 input contract checker (checksum, schema, coverage, entry diff,
label reconciliation) and writes a gate report with timestamp and paths.
M1 verification is run separately via verify_m1_group_tables.py (runtime e232528).

Usage:
  python scripts/prep_m3_final_gate.py \\
    --member 24120035 \\
    --m2-dir /path/to/m2_package \\
    --baseline-bibtex /path/to/dev/members/24120035/data/bibtex \\
    --labels labels_manual.csv \\
    --output /path/to/gate_reports
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--member", required=True, help="Member MSSV, e.g. 24120035")
    parser.add_argument("--m1-dir", help="Directory with M1 verified tables (optional)")
    parser.add_argument("--m2-dir", required=True, help="M2 package directory (data/{elements,hierarchy,bibtex}/*.parquet + checksums.json)")
    parser.add_argument("--baseline-bibtex", help="Dev snapshot bibtex dir for entry diff")
    parser.add_argument("--labels", help="CSV arxiv_id,citation_key[,label] for label reconciliation")
    parser.add_argument("--output", required=True, help="Output directory for gate report")
    args = parser.parse_args()

    out = Path(args.output)
    out.mkdir(parents=True, exist_ok=True)
    gate_time = datetime.now(timezone.utc).isoformat()

    report = {
        "member_id": args.member,
        "gate_time_utc": gate_time,
        "m1_dir": args.m1_dir,
        "m2_dir": args.m2_dir,
        "baseline_bibtex": args.baseline_bibtex,
        "labels": args.labels,
        "m1_verified": None,
        "m2_contract": None,
        "data_diff": None,
        "label_reconciliation": None,
        "status": "pending",
    }

    # M1 verification (external script, optional)
    if args.m1_dir:
        m1_script = REPO_ROOT / "scripts" / "verify_m1_group_tables.py"
        if m1_script.is_file():
            cmd = [sys.executable, str(m1_script), "--member", args.member, "--input", args.m1_dir]
            try:
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
                report["m1_verified"] = {
                    "returncode": proc.returncode,
                    "stdout_tail": proc.stdout[-2000:],
                    "stderr_tail": proc.stderr[-2000:],
                }
            except Exception as exc:
                report["m1_verified"] = {"error": str(exc)}
        else:
            report["m1_verified"] = {"skipped": "verify_m1_group_tables.py not found (M1 runtime e232528)"}

    # M2 contract check
    contract_script = REPO_ROOT / "scripts" / "check_m3_input_contract.py"
    cmd = [sys.executable, str(contract_script), "--member", args.member, "--package", args.m2_dir]
    if args.baseline_bibtex:
        cmd += ["--baseline-bibtex", args.baseline_bibtex]
    if args.labels:
        cmd += ["--labels", args.labels]
    contract_out = out / f"contract_{args.member}.json"
    cmd += ["--output", str(contract_out)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        report["m2_contract"] = {
            "returncode": proc.returncode,
            "stdout_tail": proc.stdout[-2000:],
            "stderr_tail": proc.stderr[-2000:],
        }
        if contract_out.is_file():
            contract = json.loads(contract_out.read_text(encoding="utf-8"))
            report["data_diff"] = contract.get("entry_diff") or contract.get("diff")
            report["label_reconciliation"] = contract.get("label_reconciliation") or contract.get("labels")
            report["m2_contract_summary"] = {
                k: contract.get(k) for k in ("contract", "member_id", "status", "coverage", "errors")
                if k in contract
            }
    except Exception as exc:
        report["m2_contract"] = {"error": str(exc)}

    # Determine overall status
    contract_ok = (report.get("m2_contract", {}).get("returncode") == 0)
    m1_ok = (report.get("m1_verified") is None or
             (isinstance(report.get("m1_verified"), dict) and report["m1_verified"].get("returncode") == 0) or
             (isinstance(report.get("m1_verified"), dict) and "skipped" in report["m1_verified"]))
    report["status"] = "gate_passed" if (contract_ok and m1_ok) else "gate_failed"

    gate_path = out / f"gate_report_{args.member}.json"
    gate_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"status": report["status"], "gate_report": str(gate_path)}, ensure_ascii=False, indent=2))
    return 0 if report["status"] == "gate_passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
