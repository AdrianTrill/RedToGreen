"""Turns an issue into a failing test and a fix, with a scripted model and real sandboxes."""

from collections.abc import Callable
from pathlib import Path

import pytest
from docker import DockerClient

from redtogreen.checks.models import Rule
from redtogreen.flow.budget import Prices
from redtogreen.flow.graph import build_graph
from redtogreen.flow.services import Services
from redtogreen.flow.state import Issue, Outcome, State
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import DockerSandboxes
from redtogreen.settings import Caps
from tests.scripted import FINISH, ScriptedModel, call
from tests.test_flow import FIX_ROUNDING

pytestmark = pytest.mark.docker

TEST_FILE = "tests/test_rounding.py"
TEST = """\
from parcels.pricing import Parcel, billable_kg


def test_rounds_up():
    assert billable_kg(Parcel(1, 1, 1, 1.2)) == 2
"""
MISTAKE = "billable_kg(Parcel(1, 1, 1, 1.2, 'one too many'))"
HAND_IN_TEST = call("finish", command=f"pytest {TEST_FILE}", explanation="Too cheap.")

Solve = Callable[[ScriptedModel, Caps], State]


@pytest.fixture
def solve(docker_client: DockerClient, demo_repo: Path, tmp_path: Path) -> Solve:
    def solve(model: ScriptedModel, caps: Caps) -> State:
        commit = GitRepo.fetch(tmp_path / "find.git", str(demo_repo), "code-bug").commit
        GitRepo.open(tmp_path / f"{commit}.git", str(demo_repo), commit)
        services = Services(
            sandboxes=DockerSandboxes(docker_client),
            model=model,
            prices=Prices(input=0, output=0),
            caps=caps,
            repos=tmp_path,
        )
        issue = Issue(number=1, title="Too cheap", body="1.2 kg is billed as 1 kg.")
        start = State(commit=commit, issue=issue)
        return State.model_validate(build_graph().invoke(start, context=services))

    return solve


def test_agent_cannot_repair_its_own_test_instead_of_the_project(solve: Solve) -> None:
    correct = "billable_kg(Parcel(1, 1, 1, 1.2)) == 2"
    model = ScriptedModel(
        answers=[
            call("create_file", path=TEST_FILE, text=TEST.replace(correct, f"{MISTAKE} == 1")),
            HAND_IN_TEST,
            call("replace_text", path=TEST_FILE, old=", 'one too many'", new=""),
            FINISH,
            call("replace_text", path=TEST_FILE, old="== 1", new="== 2"),
            *FIX_ROUNDING,
            FINISH,
        ]
    )

    state = solve(model, Caps())

    rejected = next(asked[-1].text for asked in model.asked if "was rejected" in asked[-1].text)
    assert Rule.TEST_PROVES_NOTHING in rejected
    assert state.outcome is Outcome.FIXED


def test_the_fix_goes_on_with_what_was_learned_and_half_of_the_steps(solve: Solve) -> None:
    look_around = [call("search", pattern="ceil")]
    find_problem = [*look_around * 4, call("create_file", path=TEST_FILE, text=TEST), HAND_IN_TEST]
    solve_it = [*look_around * 3, *FIX_ROUNDING, FINISH]
    model = ScriptedModel(answers=[*find_problem, *solve_it])

    state = solve(model, Caps(model_calls=12))

    only_hand_in = [step for step, tools in enumerate(model.offered, 1) if tools == ["finish"]]
    assert only_hand_in == [6, 12]
    assert "Too cheap" in model.asked[-1][1].text, "the issue must still be in the conversation"
    assert state.outcome is Outcome.FIXED
