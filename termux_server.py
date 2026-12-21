#!/usr/bin/env python3
"""Read-only local dashboard server for Termux. Never exposes repository secrets."""
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parent
ALLOWED = {"index.html", "dashboard.js", "style.css", "data/state.json"}

class DashboardHandler(SimpleHTTPRequestHandler):
    def translate_path(self, path):
        clean = unquote(urlsplit(path).path).lstrip("/")
        if clean in ("", "/"):
            clean = "index.html"
        if clean not in ALLOWED:
            return str(ROOT / "__not_found__")
        return str(ROOT / clean)

    def log_message(self, fmt, *args):
        print("DASHBOARD:", fmt % args)

if __name__ == "__main__":
    host, port = "127.0.0.1", 8000
    print(f"Termux dashboard: http://{host}:{port}")
    print("Read-only allowlist server; secrets and repository files are not served.")
    ThreadingHTTPServer((host, port), DashboardHandler).serve_forever()
