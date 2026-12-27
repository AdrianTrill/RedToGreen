"""A package index of the past: http://localhost:8629/<date>/<package>/ lists what PyPI had then.

It runs inside the sandbox, on any supported Python version, so it only uses what Python brings.
"""

import json
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

PORT = 8629
FORMAT = "application/vnd.pypi.simple.v1+json"


class Index(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        date, _, package = self.path.strip("/").rpartition("/")
        links = [] if package else ["ready"]
        if package:
            request = Request(f"https://pypi.org/simple/{package}/", headers={"Accept": FORMAT})
            try:
                with urlopen(request, timeout=60) as answer:
                    files = json.load(answer)["files"]
            except HTTPError as error:
                self.send_error(error.code)
                return
            day = date.strip("/") or "9999"
            links = [
                _link(file["filename"], _attributes(file))
                for file in files
                if file["upload-time"][:10] <= day
            ]
        if not links:
            self.send_error(404)
            return
        page = "<!DOCTYPE html><html><body>{}</body></html>".format("<br>\n".join(links)).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)


def _attributes(file: "dict[str, Any]") -> "dict[str, str]":
    attributes = {"href": "{}#sha256={}".format(file["url"], file["hashes"]["sha256"])}
    if file.get("requires-python"):
        attributes["data-requires-python"] = file["requires-python"]
    if file.get("yanked"):
        attributes["data-yanked"] = str(file["yanked"])
    return attributes


def _link(name: str, attributes: "dict[str, str]") -> str:
    listed = " ".join(f'{key}="{escape(value)}"' for key, value in attributes.items())
    return f"<a {listed}>{escape(name)}</a>"


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", PORT), Index).serve_forever()
