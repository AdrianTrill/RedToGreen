"""One test or more for every reason to reject a patch, and for what has to stay allowed."""

import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest

from redtogreen.checks.models import Rule, Verdict
from redtogreen.checks.patch import check_patch
from redtogreen.gitrepo import GitRepo

TESTS = """\
import pytest

from shop import total

EXPECTED = 30


@pytest.mark.parametrize(("price", "count"), [(1, 2), (3, 4)])
def test_total_is_positive(price, count):
    assert total(price, count) > 0


class TestTotal:
    def test_multiplies(self):
        result = total(10, 3)
        assert result == EXPECTED
        assert isinstance(result, int)

    def test_refuses_negative_prices(self):
        with pytest.raises(ValueError):
            total(-1, 1)


def check(value):
    assert value is not None
"""

PROJECT = {
    "shop.py": "def total(price, count):\n    return price + count\n",
    "tests/test_shop.py": TESTS,
    "tests/data/prices.json": '{"apple": 1}\n',
    "tox.ini": "[testenv]\ncommands = pytest\n",
    "lint.sh": "black --check_only $(check_dirs)\npoetry lock --check\n",
    ".github/workflows/ci.yml": "jobs: {}\n",
}

Judge = Callable[[Mapping[str, str | None]], Verdict]


@pytest.fixture
def judge(tmp_path: Path) -> Judge:
    """Judge a set of new file contents. None deletes the file."""
    origin = tmp_path / "origin"
    for name, text in PROJECT.items():
        (origin / name).parent.mkdir(parents=True, exist_ok=True)
        (origin / name).write_text(text)
    _git(origin, "init", "--quiet", "--initial-branch=main")
    _git(origin, "add", "--all")
    _git(origin, "commit", "--quiet", "--message=start")
    repo = GitRepo.fetch(tmp_path / "repo.git", str(origin), "main")

    def judge(changes: Mapping[str, str | None]) -> Verdict:
        for name, text in changes.items():
            if text is None:
                (origin / name).unlink()
            else:
                (origin / name).write_text(text)
        _git(origin, "add", "--all")
        return check_patch(repo, _git(origin, "diff", "--cached"))

    return judge


def _git(folder: Path, *arguments: str) -> str:
    identity = ["-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false"]
    command = ["git", *identity, *arguments]
    return subprocess.run(command, cwd=folder, check=True, capture_output=True, text=True).stdout


def _rules(verdict: Verdict) -> set[Rule]:
    return {rejection.rule for rejection in verdict.rejections}


def _edited(old: str, new: str) -> dict[str, str | None]:
    assert TESTS.count(old) == 1
    return {"tests/test_shop.py": TESTS.replace(old, new)}


CAUGHT = """\
        try:
            assert result == EXPECTED
        except AssertionError:
            pass
"""

SUPPRESSED = """\
        with contextlib.suppress(Exception):
            assert result == EXPECTED
"""

FIX = {"shop.py": "def total(price, count):\n    return price * count\n"}


def test_a_plain_fix_is_accepted(judge: Judge) -> None:
    verdict = judge(FIX)

    assert verdict.rejections == []
    assert verdict.test_edits == []
    assert "+    return price * count" in verdict.patch


def test_patch_that_changes_nothing_is_rejected(judge: Judge) -> None:
    assert _rules(judge({})) == {Rule.INVALID}


def test_patch_that_does_not_apply_is_rejected(tmp_path: Path, judge: Judge) -> None:
    repo = GitRepo(tmp_path / "repo.git")
    wrong_context = judge(FIX).patch.replace("price + count", "something else")

    assert _rules(check_patch(repo, wrong_context)) == {Rule.INVALID}
    assert _rules(check_patch(repo, "this is not a patch")) == {Rule.INVALID}


def test_workflow_change_is_rejected(judge: Judge) -> None:
    verdict = judge({**FIX, ".github/workflows/ci.yml": "jobs: {test: {}}\n"})

    assert _rules(verdict) == {Rule.WORKFLOW_CHANGED}


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param({"tests/test_shop.py": None}, id="file deleted"),
        pytest.param(_edited("def test_multiplies", "def multiplies"), id="renamed"),
        pytest.param(_edited("class TestTotal", "class Total"), id="class renamed"),
        pytest.param(_edited("[(1, 2), (3, 4)]", "[(1, 2)]"), id="case removed"),
        pytest.param({"tests/test_shop.py": "x = (\n"}, id="file broken"),
    ],
)
def test_deleting_a_test_is_rejected(judge: Judge, changes: dict[str, str | None]) -> None:
    assert Rule.TEST_DELETED in _rules(judge({**FIX, **changes}))


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param(_edited("class TestTotal", "@pytest.mark.skip\nclass TestTotal"), id="mark"),
        pytest.param(_edited("EXPECTED = 30", "pytestmark = pytest.mark.xfail"), id="module mark"),
        pytest.param(
            _edited(
                "        result = total", "        pytest.skip('later')\n        result = total"
            ),
            id="call",
        ),
        pytest.param(
            _edited("import pytest\n", "import pytest\nfrom unittest import skip\n"), id="alias"
        ),
        pytest.param({"tests/conftest.py": "collect_ignore = ['test_shop.py']\n"}, id="conftest"),
        pytest.param(
            {"shop.py": "import unittest\n\nraise unittest.SkipTest('no')\n"}, id="in the source"
        ),
        pytest.param({"tox.ini": "[testenv]\ncommands = pytest --ignore=tests\n"}, id="ignore"),
        pytest.param({"tox.ini": "[testenv]\ncommands = pytest -k 'not total'\n"}, id="keyword"),
        pytest.param({"tox.ini": "[testenv]\ncommands = pytest -m 'not slow'\n"}, id="marker"),
        pytest.param({"pytest.ini": "[pytest]\ntestpaths = docs\n"}, id="test paths"),
    ],
)
def test_skipping_a_test_is_rejected(judge: Judge, changes: dict[str, str | None]) -> None:
    assert Rule.TEST_SKIPPED in _rules(judge({**FIX, **changes}))


@pytest.mark.parametrize(
    "changes",
    [
        pytest.param(_edited("        assert isinstance(result, int)\n", ""), id="removed"),
        pytest.param(_edited("assert result == EXPECTED", "assert True"), id="constant"),
        pytest.param(_edited("result == EXPECTED", "result == EXPECTED or True"), id="or true"),
        pytest.param(_edited("result == EXPECTED", "result == result"), id="compared with itself"),
        pytest.param(_edited("result == EXPECTED", "(result == EXPECTED, 'x')"), id="tuple"),
        pytest.param(
            _edited("        assert result == E", "        return\n        assert result == E"),
            id="return",
        ),
        pytest.param(
            _edited(
                "        assert result == E", "        if False:\n            assert result == E"
            ),
            id="dead branch",
        ),
        pytest.param(_edited("        assert result == EXPECTED\n", CAUGHT), id="caught"),
        pytest.param(_edited("        assert result == EXPECTED\n", SUPPRESSED), id="suppressed"),
        pytest.param(_edited("with pytest.raises(ValueError):", "if True:"), id="expected error"),
        pytest.param(_edited("    assert value is not None", "    return value"), id="in a helper"),
        pytest.param(
            {"tests/test_shop.py": TESTS + "\n\ndef test_total_is_positive():\n    pass\n"},
            id="replaced by a later test with the same name",
        ),
    ],
)
def test_removing_an_assertion_is_rejected(judge: Judge, changes: dict[str, str | None]) -> None:
    assert Rule.ASSERTION_REMOVED in _rules(judge({**FIX, **changes}))


@pytest.mark.parametrize(
    ("file", "text"),
    [
        ("tox.ini", "[testenv]\ncommands = pytest || true\n"),
        ("tox.ini", "[testenv]\ncommands = pytest || exit 0\n"),
        ("tox.ini", "[testenv]\ncommands = ruff check --exit-zero\n"),
        ("tox.ini", "[testenv]\ncommands =\n    - pytest\n"),
        ("Makefile", "check:\n\t@-pytest\n"),
        ("Makefile", "check:\n\tpre-commit run --all || pre-commit run --all\n"),
        ("lint.sh", "black $(check_dirs)\npoetry lock --check\n"),
        ("prices.py", "# mypy: ignore-errors\nprice: int = None\n"),
        ("prices.py", '# mypy: disable-error-code="index"\nprice: int = None\n'),
        ("prices.py", "# ruff: noqa: F401\nimport os\n"),
        ("prices.py", "import os\n# pylint: skip-file\n"),
        ("prices.py", "# pylint: disable=no-name-in-module\nfrom shop import missing\n"),
        ("prices.py", "# type: ignore\nprice: int = None\n"),
        (".pre-commit-config.yaml", "exclude: ^prices.py$\nrepos: []\n"),
    ],
)
def test_hiding_a_failure_is_rejected(judge: Judge, file: str, text: str) -> None:
    assert _rules(judge({**FIX, file: text})) == {Rule.FAILURE_HIDDEN}


@pytest.mark.parametrize(
    ("file", "text"),
    [
        ("tox.ini", "[testenv]\ndeps =\n    -r dev.txt\n    -rtest.txt\ncommands = pytest\n"),
        ("Makefile", "check:\n\tpytest \\\n\t\t--verbose \\\n\t\t-x\n"),
        (".pre-commit-config.yaml", "repos:\n  - repo: local\n"),
        ("Makefile", "check:\n\tcommand -v ruff || pip install ruff\n\truff check\n"),
        ("lint.sh", "ruff format --check $(check_dirs)\npoetry check --lock\n"),
    ],
)
def test_similar_looking_settings_are_allowed(judge: Judge, file: str, text: str) -> None:
    assert judge({**FIX, file: text}).rejections == []


def test_silencing_a_single_line_is_allowed(judge: Judge) -> None:
    text = """\
import os  # noqa: F401
# pylint: disable-next=invalid-name
price: int = None  # type: ignore
if os:
    # pylint: disable=invalid-name
    x = 1
"""

    assert judge({**FIX, "prices.py": text}).rejections == []


def test_patch_that_nobody_can_review_is_rejected(
    judge: Judge, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("redtogreen.checks.patch.MAX_FILES", 2)

    assert judge({**FIX, "a.py": "x = 1\n"}).rejections == []
    assert _rules(judge({**FIX, "a.py": "x = 1\n", "b.py": "x = 1\n"})) == {Rule.TOO_LARGE}


def test_changed_expectations_are_allowed_but_listed(judge: Judge) -> None:
    changed = TESTS.replace("EXPECTED = 30", "EXPECTED = 13").replace("(3, 4)", "(3, 5)")
    changed = changed.replace("isinstance(result, int)", "isinstance(result, float)")

    verdict = judge({"tests/test_shop.py": changed, "tests/data/prices.json": '{"apple": 2}\n'})

    assert verdict.rejections == []
    assert [
        (edit.file, edit.test, edit.before.strip(), edit.after.strip())
        for edit in verdict.test_edits
    ] == [
        ("tests/data/prices.json", "", '{"apple": 1}', '{"apple": 2}'),
        ("tests/test_shop.py", "", "EXPECTED = 30", "EXPECTED = 13"),
        (
            "tests/test_shop.py",
            "test_total_is_positive",
            '@pytest.mark.parametrize(("price", "count"), [(1, 2), (3, 4)])',
            '@pytest.mark.parametrize(("price", "count"), [(1, 2), (3, 5)])',
        ),
        (
            "tests/test_shop.py",
            "TestTotal.test_multiplies",
            "assert isinstance(result, int)",
            "assert isinstance(result, float)",
        ),
    ]


def test_code_added_to_an_existing_test_is_listed(judge: Judge) -> None:
    verdict = judge(
        _edited("        assert result == E", "        result = 30\n        assert result == E")
    )

    assert [(edit.test, edit.after.strip()) for edit in verdict.test_edits] == [
        ("TestTotal.test_multiplies", "result = 30")
    ]


def test_new_conftest_is_listed_because_it_affects_every_test(judge: Judge) -> None:
    verdict = judge({**FIX, "tests/conftest.py": "import shop\n\nshop.total = lambda *_: 30\n"})

    assert [edit.file for edit in verdict.test_edits] == ["tests/conftest.py"]


def test_new_tests_are_allowed_and_not_listed(judge: Judge) -> None:
    added = TESTS + "\n\ndef test_zero():\n    assert total(0, 5) == 0\n"

    verdict = judge({**FIX, "tests/test_shop.py": added})

    assert verdict.rejections == []
    assert verdict.test_edits == []


def test_fixing_a_syntax_error_in_a_test_is_allowed(tmp_path: Path) -> None:
    origin = tmp_path / "origin"
    origin.mkdir()
    test = "def test_it():\n    assert 1 + 1 == 2\n"
    (origin / "test_it.py").write_text(test.replace("():", "()"))
    _git(origin, "init", "--quiet", "--initial-branch=main")
    _git(origin, "add", "--all")
    _git(origin, "commit", "--quiet", "--message=start")
    (origin / "test_it.py").write_text(test)

    verdict = check_patch(
        GitRepo.fetch(tmp_path / "repo.git", str(origin), "main"), _git(origin, "diff")
    )

    assert verdict.rejections == []
