"""Build offline report with execution; preserve previous output when fresh."""
import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BOOK = ROOT / "report_book"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fresh", action="store_true", help="Archive previous _build, then execute without its cache")
    args = parser.parse_args()
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    evidence = ROOT / ".report-build" / stamp
    evidence.mkdir(parents=True)
    if args.fresh and (BOOK / "_build").exists():
        (BOOK / "_build").rename(evidence / "previous-build")
    env = dict(os.environ, JB_ALLOW_NODEENV="no", PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1")
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    env.setdefault("BASE_URL", "/Arxiv-Project-Group10-Report")
    # Make the same interpreter kernel available without changing user Jupyter config.
    kernel = evidence / "jupyter" / "kernels" / "python3"
    kernel.mkdir(parents=True)
    (kernel / "kernel.json").write_text(json.dumps({"argv": [sys.executable, "-m", "ipykernel_launcher", "-f", "{connection_file}"],
                                                   "display_name": "Python 3 (report)", "language": "python"}), encoding="utf-8")
    env["JUPYTER_PATH"] = str(evidence / "jupyter") + (os.pathsep + env["JUPYTER_PATH"] if env.get("JUPYTER_PATH") else "")
    env["JUPYTER_RUNTIME_DIR"] = str(evidence / "jupyter-runtime")
    # Notebook figures must be emitted as rich outputs, not discarded by Agg.
    env["MPLBACKEND"] = "module://matplotlib_inline.backend_inline"
    command = [sys.executable, "-m", "jupyter_book", "build", "--html", "--execute", "--strict", "--ci", "--execute-parallel", "1"]
    inputs = {}
    for directory, dirs, files in os.walk(BOOK):
        dirs[:] = [d for d in dirs if d not in {"_build", "__pycache__", ".ipynb_checkpoints"}]
        for name in files:
            path = Path(directory) / name
            inputs[str(path.relative_to(BOOK))] = hashlib.sha256(path.read_bytes()).hexdigest()
    record = dict(command=command, base_url=env["BASE_URL"], fresh=args.fresh, started_at=stamp, inputs_sha256=inputs)
    (evidence / "build.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    print("Executing:", subprocess.list2cmdline(command), flush=True)
    print("Build evidence:", evidence.relative_to(ROOT), flush=True)
    with (evidence / "build.log").open("w", encoding="utf-8") as log:
        with subprocess.Popen(command, cwd=BOOK, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              encoding="utf-8", errors="replace") as process:
            for line in process.stdout:
                # Jupyter prints a local session token; it is not report evidence.
                sanitized = re.sub(r"(token=)[A-Za-z0-9_-]+", r"\1[REDACTED]", line)
                print(sanitized, end="", flush=True)
                log.write(sanitized)
                log.flush()
            code = process.wait()
    if code == 0:
        from verify_build import compatible_routes, verify
        try:
            compatible_routes()
            record["verification"] = verify()
        except Exception as error:
            record["verification_error"] = str(error)
            print("Build verification FAILED:", error, flush=True)
            code = 1
    record.update(exit_code=code, finished_at=datetime.now(timezone.utc).isoformat())
    (evidence / "build.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    raise SystemExit(code)


if __name__ == "__main__":
    main()
