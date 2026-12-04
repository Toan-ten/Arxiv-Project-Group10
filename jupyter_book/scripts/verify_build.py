"""Fail if fresh execution, generated content or local HTML links are invalid."""
from html.parser import HTMLParser
import hashlib
import json
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
BOOK = ROOT / "report_book"
BASE = "/Arxiv-Project-Group10-Report"

# Compatibility for the old M2 overview route only.
LEGACY = {"index-2": "overview-1"}


def compatible_routes():
    from html import escape
    html = BOOK / "_build/html"
    for old, target in LEGACY.items():
        if old == target:
            continue
        if not (html / target / "index.html").is_file():
            raise ValueError(f"Missing compatibility destination: {target}")
        page = html / old / "index.html"
        if page.exists():
            if "<!-- group10-route-alias -->" in page.read_text(encoding="utf-8"):
                continue
            raise ValueError(f"Compatibility path collides with content: {old}")
        page.parent.mkdir(parents=True, exist_ok=True)
        destination = f"{BASE}/{target}/"
        page.write_text('<!doctype html><!-- group10-route-alias --><html lang="vi"><meta charset="utf-8">'
                        f'<meta http-equiv="refresh" content="0;url={escape(destination)}">'
                        '<title>Trang đã chuyển</title>'
                        f'<link rel="canonical" href="{escape(destination)}">'
                        f'<body><p>Tiếp tục đến <a href="{escape(destination)}">trang báo cáo</a>.</p></body></html>', encoding="utf-8")


class Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links = []

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag in {"a", "link", "script", "img", "iframe"}:
            value = values.get("src", values.get("href", ""))
            if value:
                self.links.append(value)


def verify():
    # Select only the cache keys referenced by the current exported AST. Old
    # source revisions may leave other cache files during a development build.
    # This mirrors the hash contract of the pinned MyST 1.11 engine.
    executed = []
    m2_executed = []
    for page in (BOOK / "_build/html").glob("*.json"):
        value = json.loads(page.read_text(encoding="utf-8"))
        if not isinstance(value, dict) or "mdast" not in value:
            continue
        nodes = []

        def walk(node):
            if isinstance(node, dict):
                if node.get("type") == "block" and node.get("kind") == "notebook-code":
                    code = next((c for c in node.get("children", []) if c.get("type") == "code" and c.get("executable")), None)
                    if code:
                        nodes.append(dict(kind="block", content=code["value"], raisesException=False))
                if node.get("jupyter_data", {}).get("output_type") == "error":
                    raise ValueError(f"Executed output error in {page.name}")
                for child in node.values():
                    walk(child)
            elif isinstance(node, list):
                for child in node:
                    walk(child)

        walk(value["mdast"])
        if nodes:
            key = hashlib.md5(("python3" + json.dumps(nodes, ensure_ascii=False, separators=(",", ":"))).encode("utf-8")).hexdigest()
            cache = BOOK / "_build/execute" / (key + ".ipynb")
            if not cache.is_file():
                raise ValueError(f"Missing current execution evidence for {page.name}")
            executed.append(cache)
            if any("from report_support import m2_" in node["content"] or "from final_report import m2_" in node["content"] for node in nodes):
                m2_executed.append(cache)
    expected = len(list((BOOK / "m1").glob("*.ipynb"))) + len(list((BOOK / "m2").glob("*.ipynb")))
    if len(executed) != expected:
        raise ValueError(f"Expected {expected} executed documents; found {len(executed)}")
    if len(m2_executed) != 2:
        raise ValueError("Both M2 notebooks must have fresh execution evidence")
    counts = {"documents": len(executed), "m2_documents": len(m2_executed), "cells": 0, "plotly": 0, "tables": 0, "png_figures": 0, "m2_tables": 0}
    for path in executed:
        n = json.loads(path.read_text(encoding="utf-8"))
        if not n.get("metadata", {}).get("mystContext", {}).get("timestamp"):
            raise ValueError(f"Missing execution provenance: {path}")
        for cell in n["cells"]:
            if cell["cell_type"] != "code":
                continue
            counts["cells"] += 1
            if cell.get("execution_count") is None:
                raise ValueError(f"Unexecuted cell: {path}")
            for out in cell.get("outputs", []):
                if out.get("output_type") == "error":
                    raise ValueError(f"Cell error in {path}: {out.get('evalue')}")
                data = out.get("data", {})
                counts["plotly"] += int("application/vnd.plotly.v1+json" in data)
                counts["png_figures"] += int("image/png" in data)
                markup = data.get("text/html", "")
                markup = "".join(markup) if isinstance(markup, list) else markup
                counts["tables"] += markup.count("<table")
                if path in m2_executed:
                    counts["m2_tables"] += markup.count("<table")
    if counts["m2_tables"] < 4:
        raise ValueError("Missing dynamically generated M2 tables")
    html = BOOK / "_build/html"
    if not (html / "index.html").exists():
        raise ValueError("Missing HTML export")
    checked = 0
    broken = []
    for page in html.rglob("*.html"):
        # Plotly standalone outputs may legitimately link to external resources.
        parser = Links()
        parser.feed(page.read_text(encoding="utf-8"))
        for link in parser.links:
            parsed = urlsplit(link)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            path = unquote(parsed.path)
            if path.startswith("/"):
                if not path.startswith(BASE + "/") and path != BASE:
                    broken.append((str(page.relative_to(html)), link, "base URL mismatch"))
                    continue
                destination = html / path[len(BASE):].lstrip("/")
            else:
                destination = page.parent / path
            if destination.is_dir():
                destination /= "index.html"
            if not destination.exists():
                broken.append((str(page.relative_to(html)), link, "missing file"))
            checked += 1
    if broken:
        raise ValueError(f"Broken HTML links/assets ({len(broken)}): {broken[:12]}")
    counts["html_links_assets"] = checked
    print("PASS build evidence:", json.dumps(counts))
    return counts


if __name__ == "__main__":
    verify()
