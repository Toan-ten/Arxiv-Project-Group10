"""Serve built HTML under the same project base URL as GitHub Pages."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import argparse

HTML = Path(__file__).resolve().parents[1] / "report_book/_build/html"
BASE = "/Arxiv-Project-Group10-Report"


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(HTML), **kwargs)

    def send_header(self, keyword, value):
        # SimpleHTTPRequestHandler adds a slash to directory URLs after our
        # path translation. Keep that redirect inside the project mount.
        if keyword.lower() == "location" and value.startswith("/") and not value.startswith(BASE + "/"):
            value = BASE + value
        super().send_header(keyword, value)

    def do_GET(self):
        if urlsplit(self.path).path in {"/", BASE}:
            self.send_response(302)
            self.send_header("Location", BASE + "/")
            self.end_headers()
            return
        if not self.path.startswith(BASE + "/"):
            self.send_error(404)
            return
        self.path = self.path[len(BASE):]
        super().do_GET()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    print(f"Preview: http://127.0.0.1:{args.port}{BASE}/", flush=True)
    ThreadingHTTPServer(("127.0.0.1", args.port), Handler).serve_forever()
