"""Checks that an agent can't copy the solution from a later release of the project."""

from pathlib import Path

import pytest

from redtogreen.benchmark.own_package import asks_for, package_names, was_installed
from redtogreen.gitrepo import GitRepo

NAMES = frozenset({"my-project"})


def test_every_published_part_is_known(demo_repo: Path, tmp_path: Path) -> None:
    repo = GitRepo.fetch(tmp_path / "repo.git", str(demo_repo), "code-bug")
    files: dict[str, bytes | None] = {
        "pyproject.toml": b'[project]\nname = "Main_Part"\n',
        "libs/a/pyproject.toml": b'[tool.poetry]\nname = "part-a"\n',
        "libs/b/pyproject.toml": b'[tool.flit.metadata]\ndist-name = "part_b"\n',
        "libs/c/setup.py": b'setup(\n    name="part.c",\n)\n',
        "tests/data/pyproject.toml": b'[project]\nname = "requests"\n',
    }
    repo.start_from(repo.replace(repo.original_tree, files))

    assert package_names(repo, "repo") == {"main-part", "part-a", "part-b", "part-c", "repo"}


@pytest.mark.parametrize(
    "command",
    [
        "cd /tmp && pip download my_project==0.0.23 --no-deps -d /tmp/up3 2>&1 | tail -3",
        "pip install 'My.Project[dev]>=1'",
        "pip index versions my-project",
        "uv pip install --target /tmp/new my-project",
        "uv run --with my-project python compare.py",
        "uvx my-project --version",
        "curl -s https://pypi.org/pypi/my-project/json",
        "python -c \"get('https://files.pythonhosted.org/packages/ab/my_project-2.0.tar.gz')\"",
    ],
)
def test_download_of_the_project_is_noticed(command: str) -> None:
    assert asks_for(NAMES, command)


@pytest.mark.parametrize(
    "command",
    [
        "pip install -e .",
        "pip install -e ./libs/my-project",
        "pip install my-project-plugin",
        "pip install requests; grep my-project setup.py",
        "pip show my-project; pip uninstall -y my-project",
        "uv run my-project --version",
        "pytest tests/my-project",
        "curl https://files.pythonhosted.org/packages/ab/my_project_plugin-2.0.tar.gz",
    ],
)
def test_other_commands_are_allowed(command: str) -> None:
    assert not asks_for(NAMES, command)


@pytest.mark.parametrize(
    ("packages", "expected"),
    [({"my_project-2.0"}, True), ({"my_project_plugin-2.0", "pytest-9.2.0"}, False)],
)
def test_installed_release_is_noticed(packages: set[str], expected: bool) -> None:
    assert was_installed(NAMES, packages) is expected
