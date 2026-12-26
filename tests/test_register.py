"""Creates an App the way a person does: open the page, press the buttons, get sent back."""

import html
import json
import re
import threading
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

import pytest
from githubkit import GitHub

from redtogreen.github import register
from tests.fake_github import FakeGitHub


def test_app_is_created_and_its_keys_are_saved(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked_for: dict[str, object] = {}

    def person(page: str) -> None:
        """Read the form and confirm it. GitHub then sends the browser back with a code."""
        form = urlopen(page).read().decode()
        content = re.search(r'name="manifest" value="(.*?)"', form)
        state = re.search(r"state=([\w-]+)", form)
        assert content
        assert state
        asked_for.update(json.loads(html.unescape(content[1])))
        callback = str(asked_for["redirect_url"])
        urlopen(f"{callback}?{urlencode({'code': 'forged', 'state': 'wrong'})}").read()
        urlopen(f"{callback}?{urlencode({'code': 'real', 'state': state[1]})}").read()

    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        "webbrowser.open", lambda page: threading.Thread(target=person, args=(page,)).start()
    )
    Path(".env").write_text("LLM_MODEL=some-model\nGITHUB_APP_ID=\n")

    with FakeGitHub(tmp_path).serve() as address:
        created = register.register("RedToGreen", "https://example.org", GitHub(base_url=address))

    assert created.install_url == "https://github.com/apps/redtogreen/installations/new"
    assert created.key_file.read_text() == "key for real"
    assert created.key_file.stat().st_mode & 0o077 == 0
    assert Path(".env").read_text().splitlines() == [
        "LLM_MODEL=some-model",
        "GITHUB_APP_ID=42",
        "GITHUB_PRIVATE_KEY=redtogreen.private-key.pem",
        "GITHUB_WEBHOOK_SECRET=hook-secret",
    ]
    permissions = asked_for["default_permissions"]
    assert isinstance(permissions, dict)
    assert "workflows" not in permissions
