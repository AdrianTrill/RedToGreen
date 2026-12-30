"""Checks the short questions for small models, and how an answer becomes a patch."""

from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from redtogreen.flow.budget import Meter, Prices, Spent
from redtogreen.flow.edits import EditError, apply_edits, read_edits
from redtogreen.flow.focus import SHORT_FILE, find_excerpts
from redtogreen.flow.questions import ask_for_fix
from redtogreen.flow.state import Problem, Proposal
from redtogreen.github.workflow import RunnableJob, RunnableStep
from redtogreen.gitrepo import GitRepo
from redtogreen.settings import Caps
from tests.helpers import repo_of
from tests.scripted import ScriptedModel

SHOP = "import os\nimport sys\n\n\ndef total(price, count):\n    return price + count\n"
LONG = "\n".join(f"line_{number} = {number}" for number in range(1, 1001)) + "\n"
TEST = "from shop import total\n\n\ndef test_total():\n    assert total(2, 3) == 6\n"
LOG = "tests/test_shop.py:5: AssertionError\nFAILED tests/test_shop.py::test_total - assert 5 == 6"
NOTES = "Shop\n=====\n\nPrices\n======\nold\n"


@pytest.fixture
def repo(tmp_path: Path) -> GitRepo:
    files = {"shop.py": SHOP, "tests/test_shop.py": TEST, "data/long.py": LONG, "notes.rst": NOTES}
    return repo_of(tmp_path, files)


def _block(path: str, old: str, new: str) -> str:
    return f"{path}\n<<<<<<< SEARCH\n{old}=======\n{new}>>>>>>> REPLACE\n"


RIGHT = _block("shop.py", "    return price + count\n", "    return price * count\n")


def _ask(repo: GitRepo, *answers: str) -> tuple[Proposal, ScriptedModel]:
    model = ScriptedModel(answers=[AIMessage(answer) for answer in answers])
    step = RunnableStep(number=0, label="Run pytest", command="pytest")
    job = RunnableJob(id="test", name="test", python="3.12", runner="ubuntu-latest", steps=[step])
    meter = Meter(Caps(), Prices(input=0, output=0), Spent())
    return ask_for_fix(model, meter, repo, [Problem(job=job, step=step, log=LOG)]), model


def test_answer_becomes_a_patch_with_its_explanation(repo: GitRepo) -> None:
    proposal, model = _ask(repo, f"It adds instead of multiplying.\n\n{RIGHT}")

    assert "-    return price + count\n+    return price * count" in proposal.patch
    assert proposal.explanation == "It adds instead of multiplying."
    question = model.asked[0][-1].text
    assert "def total(price, count):" in question
    assert "assert 5 == 6" in question


def test_edit_that_does_not_fit_gets_a_second_chance(repo: GitRepo) -> None:
    proposal, model = _ask(repo, _block("shop.py", "return a + b\n", "return a * b\n"), RIGHT)

    assert "price * count" in proposal.patch
    assert "occurs 0 times in shop.py" in model.asked[1][-1].text


def test_nothing_is_proposed_without_a_usable_edit(repo: GitRepo) -> None:
    assert _ask(repo, "I don't know.", "Still no idea.")[0].patch == ""


@pytest.mark.parametrize(
    ("path", "old", "new", "expected"),
    [
        ("shop.py", "import os\n", "", SHOP.removeprefix("import os\n")),
        (
            "notes.rst",
            "Prices\n======\nold\n",
            "Prices\n======\nnew\n",
            NOTES.replace("old", "new"),
        ),
        ("new.py", "", "x = 1\n", "x = 1\n"),
    ],
    ids=["a deleted line leaves no gap", "a heading doesn't end the block", "new file"],
)
def test_edits_change_exactly_what_they_say(
    repo: GitRepo, path: str, old: str, new: str, expected: str
) -> None:
    assert repo.read(path, apply_edits(repo, read_edits(_block(path, old, new)))) == expected


def test_wrong_file_name_gets_a_hint(repo: GitRepo) -> None:
    with pytest.raises(EditError, match=r"Did you mean shop\.py"):
        apply_edits(repo, read_edits(_block("shops.py", "import os\n", "")))


def test_code_that_a_failed_test_uses_is_shown(repo: GitRepo) -> None:
    """The log only names the test, but the bug is in what it calls."""
    shown = {excerpt.path: str(excerpt) for excerpt in find_excerpts(repo, LOG, 5_000)}

    assert "return price + count" in shown["shop.py"]
    assert "data/long.py" not in shown


def test_only_the_surroundings_of_a_place_are_shown_in_a_long_file(repo: GitRepo) -> None:
    (excerpt,) = find_excerpts(repo, "data/long.py:500:1: F821 undefined name", 5_000)

    assert "line_500 = 500" in str(excerpt)
    assert "line_1 = 1\n" not in str(excerpt)
    assert len(excerpt.shown) < SHORT_FILE


def test_excerpts_never_need_more_room_than_there_is(repo: GitRepo) -> None:
    log = "\n".join(f"data/long.py:{line}:1: F821" for line in range(100, 1000, 100))

    assert sum(len(str(excerpt)) for excerpt in find_excerpts(repo, log, 3_000)) <= 3_000
