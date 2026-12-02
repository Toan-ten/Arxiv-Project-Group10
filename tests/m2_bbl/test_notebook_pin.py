"""The BBL convert notebook must pin a committed runtime whose parser equals this checkout."""
import ast
import json
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
NOTEBOOK = REPO / "notebooks/m2/m2_bbl_convert.ipynb"


def _config():
    nb = json.loads(NOTEBOOK.read_text(encoding="utf-8"))
    source = next("".join(c["source"]) for c in nb["cells"]
                  if c["cell_type"] == "code" and "BBL_RUNTIME_COMMIT =" in "".join(c["source"]))
    return {n.targets[0].id: ast.literal_eval(n.value) for n in ast.parse(source).body
            if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name)
            and isinstance(n.value, ast.Constant)}


def test_notebook_pins_a_committed_runtime_with_identical_parser():
    pin = _config()["BBL_RUNTIME_COMMIT"]
    assert len(pin) == 40
    git = ["git", "-C", str(REPO)]
    subprocess.run(git + ["cat-file", "-e", pin + "^{commit}"], check=True)
    subprocess.run(git + ["merge-base", "--is-ancestor", pin, "HEAD"], check=True)
    subprocess.run(git + ["diff", "--quiet", pin, "HEAD", "--", "src/m2", "requirements-m2.txt"], check=True)


def test_notebook_refuses_other_runtime_and_leaves_sources_empty():
    nb_text = NOTEBOOK.read_text(encoding="utf-8")
    assert "rev-parse" in nb_text and "BBL_RUNTIME_COMMIT" in nb_text
    config = _config()
    assert config["OUTPUT_ROOT"] == ""
    assert "drive.google.com" not in nb_text
