"""Runs pre-commit in a sandbox that can't reach GitHub."""

import subprocess
from pathlib import Path

import pytest
from docker import DockerClient

from redtogreen.flow.hooks import CONFIG, with_hooks
from redtogreen.github.workflow import parse_workflow
from redtogreen.gitrepo import GitError, GitRepo
from redtogreen.sandbox import open_sandbox

HOOKS = """
repos:
  - repo: https://github.com/astral-sh/ruff-pre-commit
    rev: v0.14.0
    hooks: [{id: ruff-check}, {id: ruff-format}]
  - repo: https://github.com/pre-commit/mirrors-prettier
    rev: v3.1.0
    hooks: [{id: prettier}]
  - repo: local
    hooks: [{id: licenses, name: Licenses, entry: licenses, language: golang}]
"""


def _project(folder: Path, config: str) -> GitRepo:
    origin = folder / "origin"
    origin.mkdir()
    (origin / CONFIG).write_text(config)
    (origin / "app.py").write_text("import os\nx = {  'a':1 }\n")
    git = ["git", "-C", str(origin), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q", "-b", "main"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-qm", "start", "--no-gpg-sign"], check=True)
    return GitRepo.fetch(folder / "repo.git", str(origin), "main")


@pytest.mark.docker
def test_checks_run_without_access_to_github(docker_client: DockerClient, tmp_path: Path) -> None:
    repo = _project(tmp_path, HOOKS)
    sources = with_hooks(repo, repo.original_tree, tmp_path / "cache")

    with open_sandbox(docker_client, sources) as sandbox:
        assert not sandbox.run("curl -s -m 5 https://github.com").passed
        sandbox.run("pip install -q pre-commit")
        result = sandbox.run("pre-commit run --all-files")
        code = sandbox.run("cat app.py").output

    assert sources.env == {"SKIP": "licenses,prettier"}, "they need downloads from other places"
    assert not result.passed
    assert "`os` imported but unused" in result.output
    assert code == 'import os\n\nx = {"a": 1}\n', "the formatter has fixed the file"


@pytest.mark.parametrize(
    ("url", "revision"),
    [
        ("https://example.com/owner/name", "v1"),
        ("file:///etc", "v1"),
        ("https://github.com/../name", "v1"),
        ("https://github.com/owner/name", "--upload-pack=touch /tmp/evil"),
        ("ext::sh -c evil", "v1"),
    ],
)
def test_only_plain_github_addresses_are_downloaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, url: str, revision: str
) -> None:
    repo = _project(tmp_path, f"repos: [{{repo: '{url}', rev: '{revision}', hooks: []}}]")
    monkeypatch.setattr(GitRepo, "open", lambda *_: pytest.fail("this must not be downloaded"))

    assert with_hooks(repo, repo.original_tree, tmp_path / "cache").github_copies == b""


def test_names_that_look_like_options_are_refused(tmp_path: Path) -> None:
    with pytest.raises(GitError, match="option"):
        GitRepo.fetch(tmp_path / "a", "https://github.com/a/b", "--upload-pack=evil")
    with pytest.raises(GitError, match="option"):
        GitRepo.fetch(tmp_path / "b", "--upload-pack=evil", "main")


def test_common_actions_become_commands() -> None:
    workflow = parse_workflow("""
jobs:
  lint:
    steps:
      - uses: actions/checkout@v7
      - uses: pre-commit/action@v3.0.1
      - uses: psf/black@stable
        with: {version: "24.1.0", src: src}
      - uses: chartboost/ruff-action@v1
        with: {args: format --check}
      - uses: crate-ci/typos@v1.28.4
        with: {config: typos.toml}
      - uses: psf/black@7ae5d2c
""")
    ((_, job),) = workflow.all_runnable

    assert [step.command for step in job.steps] == [
        None,
        "pip install pre-commit\npre-commit run --show-diff-on-failure --all-files",
        "pip install black==24.1.0\nblack --check --diff src",
        "pip install ruff\nruff format --check ",
        "pip install typos==1.28.4\ntypos --config typos.toml .",
        "pip install black\nblack --check --diff .",
    ]
    assert job.steps[1].label == "Run pre-commit/action@v3.0.1"
