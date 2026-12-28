"""Registers a GitHub App with exactly the permissions it needs.

GitHub calls this the manifest flow: it shows a page where only the name is left to confirm, and
then hands over the App's keys. They go straight into files, so nobody has to copy them.
"""

import html
import json
import re
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from githubkit import GitHub
from pydantic import BaseModel

from redtogreen.github.app import TIMEOUT

HOMEPAGE = "https://github.com/AdrianTrill/RedToGreen"
KEY_FILE = Path("redtogreen.private-key.pem")
ENV_FILE = Path(".env")

# "workflows" is missing on purpose. Without it, GitHub itself refuses changes to workflow files.
PERMISSIONS = {
    "actions": "read",
    "contents": "write",
    "issues": "write",
    "metadata": "read",
    "pull_requests": "write",
}
EVENTS = ["issues", "workflow_run"]


class CreatedApp(BaseModel):
    name: str
    key_file: Path
    install_url: str


def manifest(name: str, webhook_url: str, callback: str) -> dict[str, object]:
    return {
        "name": name,
        "url": HOMEPAGE,
        "hook_attributes": {"url": webhook_url},
        "redirect_url": callback,
        "public": False,
        "default_permissions": PERMISSIONS,
        "default_events": EVENTS,
    }


def register(name: str, webhook_url: str, github: GitHub[Any] | None = None) -> CreatedApp:
    """Open the page, wait until the App is created, and save its keys."""
    github = github or GitHub(timeout=TIMEOUT)
    code = _wait_for_code(name, webhook_url)
    created = github.rest.apps.create_from_manifest(code).parsed_data
    KEY_FILE.touch(mode=0o600)
    KEY_FILE.write_text(created.pem)
    save_settings(
        ENV_FILE,
        {
            "GITHUB_APP_ID": str(created.id),
            "GITHUB_PRIVATE_KEY": str(KEY_FILE),
            "GITHUB_WEBHOOK_SECRET": created.webhook_secret or "",
        },
    )
    return CreatedApp(
        name=created.name, key_file=KEY_FILE, install_url=f"{created.html_url}/installations/new"
    )


def save_settings(file: Path, settings: dict[str, str]) -> None:
    """Set variables in an .env file and keep all others."""
    text = file.read_text() if file.exists() else ""
    file.touch(mode=0o600)
    for name, value in settings.items():
        line = f"{name}={value}"
        literal = line.replace("\\", r"\\")
        text, found = re.subn(rf"^{name}=.*$", literal, text, flags=re.MULTILINE)
        if not found:
            text = f"{text.rstrip()}\n{line}\n".lstrip()
    file.write_text(text)


def _wait_for_code(name: str, webhook_url: str) -> str:
    """Show the form, and return the code that GitHub sends back to this computer."""
    state = secrets.token_urlsafe(16)
    codes: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            query = parse_qs(urlparse(self.path).query)
            if query.get("state") == [state] and "code" in query:
                codes.append(query["code"][0])
                self._reply("<p>Done. You can close this page and go back to the terminal.</p>")
            else:
                self._reply(_form(name, webhook_url, callback, state))

        def _reply(self, body: str) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(f"<!doctype html><title>RedToGreen</title>{body}".encode())

        def log_message(self, format: str, *args: object) -> None:
            """Keep the code out of the terminal."""

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        callback = f"http://localhost:{server.server_port}/"
        webbrowser.open(callback)
        while not codes:
            server.handle_request()
    return codes[0]


def _form(name: str, webhook_url: str, callback: str, state: str) -> str:
    content = html.escape(json.dumps(manifest(name, webhook_url, callback)))
    return (
        f'<form action="https://github.com/settings/apps/new?state={state}" method="post">'
        f'<input type="hidden" name="manifest" value="{content}">'
        "<p>GitHub will ask you to confirm the name.</p>"
        "<button autofocus>Continue to GitHub</button></form>"
    )
