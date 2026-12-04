"""Validate report sources without executing computational content or networking."""
from pathlib import Path
import ast
import json
import re
import sys
from urllib.parse import unquote

import nbformat
import yaml

ROOT = Path(__file__).resolve().parents[1]
BOOK = ROOT / "report_book"


def validate():
    from import_m2_snapshot import check_current
    from prepare_m2_final import validate_bundle
    final = BOOK / "data/m2_final"
    if (final / "receipt.json").exists():
        validate_bundle(final)
        print("M2 input snapshot: final group merge and measured benchmark; receipt valid")
    else:
        print("M2 input snapshot:", check_current())
    config = yaml.safe_load((BOOK / "myst.yml").read_text(encoding="utf-8"))
    targets = []

    def walk(items):
        for item in items:
            if "file" in item:
                target = BOOK / item["file"]
                if not target.is_file():
                    raise ValueError(f"Missing TOC page: {target}")
                targets.append(target)
            walk(item.get("children", []))

    walk(config["project"]["toc"])
    assets = list(config["project"].get("bibliography", []))
    if config["site"].get("options", {}).get("style"):
        assets.append(config["site"]["options"]["style"])
    for name in assets:
        if not (BOOK / name).is_file():
            raise ValueError(f"Missing local asset: {name}")
    code_cells = 0
    texts = []
    for path in targets:
        if path.suffix == ".ipynb":
            n = nbformat.read(path, as_version=4)
            nbformat.validate(n)
            if n.metadata.get("kernelspec", {}).get("name") != "python3":
                raise ValueError(f"Missing python3 kernelspec: {path}")
            for cell in n.cells:
                if cell.cell_type == "markdown":
                    texts.append((path, cell.source))
                elif cell.cell_type == "code":
                    code_cells += 1
                    ast.parse(cell.source)
                    if "remove-input" not in cell.metadata.get("tags", []):
                        raise ValueError(f"Code must use remove-input: {path}")
                    if re.search(r"(?:requests\.(?:get|post)|urlopen|run_m[12]_|subprocess\.)", cell.source):
                        raise ValueError(f"Unexpected pipeline/network call: {path}")
        else:
            text = path.read_text(encoding="utf-8")
            texts.append((path, text))
    link_count = 0
    for path, text in texts:
        text = re.sub(r"```.*?```", "", text, flags=re.S)
        for link in re.findall(r"\]\(([^)]+)\)", text):
            link = unquote(link.split("#")[0])
            if not link or re.match(r"[a-zA-Z][a-zA-Z0-9+.-]*:", link):
                continue
            destination = (path.parent / link).resolve()
            if not destination.is_relative_to(BOOK) or not destination.exists():
                raise ValueError(f"Broken local link: {path.relative_to(ROOT)} -> {link}")
            link_count += 1
    print(f"PASS: {len(targets)} TOC pages; {code_cells} notebook code cells; {link_count} local links; YAML/assets/kernelspecs valid")
    return targets


if __name__ == "__main__":
    validate()
