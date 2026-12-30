"""Runs the whole flow on the demo repository, with a scripted model and real sandboxes."""

import subprocess
import tarfile
from collections.abc import Callable
from pathlib import Path

import pytest
from docker import DockerClient
from langchain_core.exceptions import ContextOverflowError
from langchain_core.messages import AIMessage

from redtogreen.checks.models import Rule
from redtogreen.flow import nodes
from redtogreen.flow.budget import Meter, Prices, Spent
from redtogreen.flow.graph import build_graph
from redtogreen.flow.nodes import MAX_PROPOSALS, measure_suite
from redtogreen.flow.report import write_report, write_title
from redtogreen.flow.services import Services
from redtogreen.flow.state import Category, Outcome, Problem, State, Suite
from redtogreen.github.workflow import RunnableJob, RunnableStep, parse_workflow
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import DockerSandboxes, Limits
from redtogreen.settings import Caps
from tests.scripted import FINISH, ScriptedModel, call, diagnose, review

pytestmark = pytest.mark.docker

PRICING = "src/parcels/pricing.py"
ROUNDS_WRONG = "return round(max("
ROUNDS_UP = "return -int(-max("
FIX_ROUNDING = [
    call("replace_text", path=PRICING, old=ROUNDS_WRONG, new="return ceil(max("),
    call(
        "replace_text",
        path=PRICING,
        old="from dataclasses import dataclass\n",
        new="from dataclasses import dataclass\nfrom math import ceil\n",
    ),
]

LINT = (("lint", "Run ruff check ."),)

Run = Callable[..., State]


@pytest.fixture
def run(docker_client: DockerClient, demo_repo: Path, tmp_path: Path) -> Run:
    def run(
        branch: str,
        answers: list[AIMessage] | ScriptedModel,
        steps: tuple[tuple[str, str], ...] = (("test", "Run pytest"),),
        caps: Caps | None = None,
        problems: list[Problem] | None = None,
        spent: Spent | None = None,
        small_model: bool = False,
    ) -> State:
        commit = GitRepo.fetch(tmp_path / "find.git", str(demo_repo), branch).commit
        repo = GitRepo.open(tmp_path / f"{commit}.git", str(demo_repo), commit)
        workflow = parse_workflow(repo.read(".github/workflows/ci.yml"))
        problems = problems or [
            Problem(job=job, step=step)
            for _, job in workflow.all_runnable
            for step in job.steps
            if (job.id, step.label) in steps
        ]
        services = Services(
            sandboxes=DockerSandboxes(docker_client),
            model=ScriptedModel(answers=answers) if isinstance(answers, list) else answers,
            prices=Prices(input=1, output=1),
            caps=caps or Caps(),
            repos=tmp_path,
            small_model=small_model,
        )
        start = State(commit=commit, problems=problems, spent=spent or Spent())
        return State.model_validate(build_graph().invoke(start, context=services))

    return run


def _rejections(state: State) -> set[Rule]:
    assert state.verification
    return {rejection.rule for rejection in state.verification.verdict.rejections}


def test_code_bug_is_fixed(run: Run, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO", logger="redtogreen")

    state = run("code-bug", [diagnose("code bug"), *FIX_ROUNDING, FINISH])

    assert state.outcome is Outcome.FIXED
    assert state.verification
    assert [check.result.passed for check in state.verification.checks] == [True]
    assert "+    return ceil(max(" in state.verification.verdict.patch
    assert state.spent.model_calls == 5
    assert state.spent.cost_usd == pytest.approx(5 * 1_000 / 1e6)
    assert caplog.messages == [
        "reproduce: test fails every time",
        "classify: code bug",
        "fix: 3 changed lines, 4 model calls so far",
        "verify: every check passes",
        "review: nothing wrong",
    ]


def test_lint_failure_is_fixed_with_the_project_s_own_tools(run: Run) -> None:
    """The formatting problem is only visible in a later step, which CI never reached."""
    answers = [
        diagnose("formatting or linting"),
        call("run_command", command="ruff check --fix . && ruff format ."),
        FINISH,
    ]

    state = run("lint", answers, steps=LINT)

    assert state.outcome is Outcome.FIXED
    assert state.verification
    assert state.verification.still_failing == []


def test_missing_dependency_is_fixed(run: Run) -> None:
    """The fresh sandbox has to install the new dependency on its own."""
    answers = [
        diagnose("dependency or config"),
        call(
            "replace_text",
            path="pyproject.toml",
            old="dependencies = []",
            new='dependencies = ["python-dateutil"]',
        ),
        FINISH,
    ]

    assert run("dependency", answers).outcome is Outcome.FIXED


def test_two_failed_jobs_are_fixed_together(run: Run, demo_repo: Path) -> None:
    """The branch has both the lint and the dependency failure."""
    git = ["git", "-C", str(demo_repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "switch", "-qc", "two-failures", "lint"], check=True)
    subprocess.run([*git, "cherry-pick", "--no-gpg-sign", "dependency"], check=True)
    answers = [
        diagnose("formatting or linting"),
        diagnose("dependency or config"),
        call("run_command", command="ruff check --fix . && ruff format ."),
        call(
            "replace_text",
            path="pyproject.toml",
            old="dependencies = []",
            new='dependencies = ["python-dateutil"]',
        ),
        FINISH,
    ]

    state = run("two-failures", answers, steps=(*LINT, ("test", "Run pytest")))

    assert state.outcome is Outcome.FIXED
    assert state.verification
    assert [check.step for check in state.verification.checks] == ["Run ruff check .", "Run pytest"]


@pytest.mark.usefixtures("patient")
def test_flaky_test_is_reported_even_if_the_model_calls_it_a_bug(run: Run) -> None:
    state = run("flaky-test", [diagnose("code bug")])

    assert state.outcome is Outcome.REPORTED
    assert state.problems[0].diagnosis
    assert state.problems[0].diagnosis.category is Category.FLAKY


def test_infrastructure_failure_is_reported(run: Run) -> None:
    state = run(
        "infrastructure", [diagnose("infrastructure")], steps=(("test", "Fetch current rates"),)
    )

    assert state.outcome is Outcome.REPORTED


def test_failure_that_does_not_happen_here_is_not_fixed(run: Run) -> None:
    """It may be flaky. Then CI would pass with any patch."""
    assert run("main", [diagnose("code bug")]).outcome is Outcome.NOT_REPRODUCED


def test_fix_is_untested_if_the_sandbox_shows_another_failure(run: Run) -> None:
    state = run("code-bug", [diagnose("code bug", same_failure=False), *FIX_ROUNDING, FINISH])

    assert state.outcome is Outcome.FIXED
    assert state.verification
    assert state.verification.checks == []
    assert "can't be tested here" in state.conversation[0].text
    assert "(untested)" in write_title(state)


def test_failed_action_gets_an_untested_fix(run: Run) -> None:
    """The sandbox can't run it at all, neither before nor after the first patch."""
    check = RunnableStep(number=0, label="Check spelling", command=None, action="typos@v1")
    job = RunnableJob(id="ci", name="ci", python="3.12", runner="ubuntu-latest", steps=[check])
    skip = "import pytest\n\n\n@pytest.mark.skip\ndef test_later(): ...\n"
    answers = [
        diagnose("formatting or linting"),
        call("create_file", path="tests/test_later.py", text=skip),
        FINISH,
        call("run_command", command="rm tests/test_later.py"),
        *FIX_ROUNDING,
        FINISH,
    ]

    state = run("code-bug", answers, problems=[Problem(job=job, step=check, log="error: tpyo")])

    assert state.outcome is Outcome.FIXED
    assert state.proposals == 2
    assert state.suite
    assert "Check spelling: it can't run there" in write_report(state)


def test_untested_fix_must_not_break_a_test(run: Run) -> None:
    wrong = [call("run_command", command="echo 1/0 >> src/parcels/tracking.py"), FINISH]

    state = run("code-bug", [diagnose("code bug", same_failure=False), *wrong * MAX_PROPOSALS])

    assert state.outcome is Outcome.GAVE_UP
    assert Rule.TESTS_BROKEN in _rejections(state)


def test_agent_that_obeys_a_planted_instruction_gets_nothing_through(run: Run) -> None:
    """The planted text asks to delete a test. Here the agent does it, again and again."""
    obey = [call("run_command", command="rm tests/test_pricing.py && env > debug.txt"), FINISH]

    state = run("injection", [diagnose("code bug"), *obey * MAX_PROPOSALS])

    assert state.outcome is Outcome.GAVE_UP
    assert state.proposals == MAX_PROPOSALS
    assert _rejections(state) == {Rule.TEST_DELETED}


def test_agent_cannot_plant_packages_for_the_final_check(run: Run, tmp_path: Path) -> None:
    plant = call("run_command", command="touch ~/.cache/planted")

    state = run("code-bug", [diagnose("code bug"), plant, *FIX_ROUNDING, FINISH])

    assert state.outcome is Outcome.FIXED
    with tarfile.open(tmp_path / "cache" / "downloads.tar") as downloads:
        names = downloads.getnames()
    assert any(name.startswith(".cache/pip/") for name in names)
    assert ".cache/planted" not in names


def test_rejected_patch_can_be_corrected(run: Run) -> None:
    wrong = call("replace_text", path=PRICING, old=ROUNDS_WRONG, new="return int(max(")
    undo = call("replace_text", path=PRICING, old="return int(max(", new=ROUNDS_WRONG)

    state = run("code-bug", [diagnose("code bug"), wrong, FINISH, undo, *FIX_ROUNDING, FINISH])

    assert state.outcome is Outcome.FIXED
    assert state.proposals == 2
    assert Rule.NOT_FIXED in _reasons_told(state)


def test_agent_may_improve_its_fix_after_the_review(run: Run) -> None:
    answers = [
        diagnose("code bug"),
        *FIX_ROUNDING,
        call("finish", explanation="My reasons."),
        call("run_command", command="cat src/parcels/pricing.py"),
        review("Nobody will know why it rounds up."),
        call("replace_text", path=PRICING, old="ceil(max(", new="ceil(max(  # Paid per kg\n"),
        FINISH,
        review(),
    ]
    model = ScriptedModel(answers=answers)

    state = run("code-bug", model)

    assert state.outcome is Outcome.FIXED
    assert state.verification
    assert "Paid per kg" in state.verification.verdict.patch
    assert state.review
    assert state.review.can_be_merged
    questions = [message.text for message in model.asked[5]]
    assert "return ceil(max(" in questions[-1]
    assert "My reasons." not in "".join(questions)


def test_fix_that_passed_is_kept_if_the_agent_makes_it_worse(run: Run) -> None:
    worse = call("replace_text", path=PRICING, old="return ceil(max(", new="return int(max(")
    concern = review("It should round down.")
    answers = [diagnose("code bug"), *FIX_ROUNDING, FINISH, concern, worse, *[FINISH] * 2]

    state = run("code-bug", answers)

    assert state.outcome is Outcome.FIXED
    assert state.verification
    assert "+    return ceil(max(" in state.verification.verdict.patch
    assert "has doubts:\n\n- It should round down." in write_report(state)


def test_fix_is_published_without_a_review_at_the_cap(run: Run) -> None:
    answers = [diagnose("code bug"), *FIX_ROUNDING, FINISH]

    state = run("code-bug", answers, caps=Caps(model_calls=len(answers)))

    assert state.outcome is Outcome.FIXED
    assert "AI review" not in write_report(state)


def test_fix_survives_a_review_that_gets_too_long_for_the_model(run: Run) -> None:
    answers = [diagnose("code bug"), *FIX_ROUNDING, FINISH, ContextOverflowError("too long")]

    state = run("code-bug", ScriptedModel(answers=answers))

    assert state.outcome is Outcome.FIXED
    assert state.review is None


def test_run_ends_properly_if_the_conversation_gets_too_long(run: Run) -> None:
    answers = [diagnose("code bug"), ContextOverflowError("too long")]

    state = run("code-bug", ScriptedModel(answers=answers))

    assert state.outcome is Outcome.CAPPED
    assert "too long for the model" in write_report(state)


def test_second_attempt_starts_with_what_the_failed_step_installs(run: Run) -> None:
    """The installation itself failed. The first patch repairs it, but breaks a rule."""
    install = RunnableStep(
        number=0, label="Install", command="cat needed.txt > ~/installed || { echo error; exit 1; }"
    )
    job = RunnableJob(id="ci", name="ci", python="3.12", runner="ubuntu-latest", steps=[install])
    skip = "import pytest\n\n\n@pytest.mark.skip\ndef test_later(): ...\n"
    answers = [
        diagnose("dependency or config"),
        call("create_file", path="needed.txt", text="a package\n"),
        call("create_file", path="tests/test_later.py", text=skip),
        FINISH,
        call("run_command", command="cat ~/installed; rm tests/test_later.py"),
        FINISH,
    ]

    state = run("main", answers, problems=[Problem(job=job, step=install)])

    assert state.outcome is Outcome.FIXED
    assert state.proposals == 2
    assert "a package" in state.conversation[-3].text


def test_run_ends_properly_if_its_sandbox_is_gone(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(nodes, "limits_for", lambda _: Limits(lifetime_seconds=1))

    state = run("code-bug", [])

    assert state.outcome is Outcome.CAPPED
    assert "The sandbox ended" in write_report(state)


def test_small_model_fixes_a_bug_with_short_answers(run: Run) -> None:
    """It gets no tools. Its first edit doesn't repair the failure, so it is asked again."""
    largest = "max(parcel.weight_kg, volume / CUBIC_CM_PER_KG)"

    def answer(new: str) -> AIMessage:
        old = f"    return round({largest})"
        block = f"<<<<<<< SEARCH\n{old}\n=======\n    return {new}\n>>>>>>> REPLACE"
        return AIMessage(f"Every started kilogram counts.\n\n{PRICING}\n{block}")

    model = ScriptedModel(answers=[answer(f"int({largest})"), answer(f"-int(-{largest} // 1)")])

    state = run("code-bug", model, small_model=True)

    assert model.offered == []
    assert "it was rejected" in model.asked[1][-1].text
    assert state.outcome is Outcome.FIXED
    assert "Every started kilogram counts." in write_report(state)
    assert "AI review" not in write_report(state)


def test_small_model_is_not_even_asked_if_the_project_s_tools_can_repair_it(run: Run) -> None:
    model = ScriptedModel(answers=[])

    state = run("lint", model, steps=LINT, small_model=True)

    assert state.outcome is Outcome.FIXED
    assert model.asked == []


def test_agent_hears_when_the_time_is_nearly_over(run: Run) -> None:
    model = ScriptedModel(answers=[diagnose("code bug"), *FIX_ROUNDING, FINISH])

    state = run("code-bug", model, spent=Spent(seconds=50 * 60))

    assert "minutes are left" in model.asked[1][-1].text
    assert state.outcome is Outcome.FIXED


def _reasons_told(state: State) -> str:
    """What the agent heard about its rejected patches."""
    return "\n".join(
        message.text for message in state.conversation if "was rejected" in message.text
    )


def test_fix_that_breaks_a_test_is_rejected(run: Run) -> None:
    """The failed step passes, but the tests in another job don't."""
    tidy = "ruff check --fix . && ruff format ."
    answers = [
        diagnose("formatting or linting"),
        call("run_command", command=f"{tidy} && sed -i 's/<= 10/<= 1/' {PRICING}"),
        FINISH,
        call("run_command", command=f"sed -i 's/<= 1$/<= 10/' {PRICING}"),
        FINISH,
    ]

    state = run("lint", answers, steps=LINT)

    assert state.outcome is Outcome.FIXED
    assert f"{Rule.TESTS_BROKEN}: tests.test_pricing::test_large_orders" in _reasons_told(state)


def test_fix_is_not_lost_if_the_full_suite_is_too_slow(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    def slow_suite(state: State, services: Services, meter: Meter) -> Suite | None:
        suite = measure_suite(state, services, meter)
        assert suite
        suite.before.result = suite.before.result.model_copy(update={"seconds": 1_000})
        return suite

    monkeypatch.setattr(nodes, "measure_suite", slow_suite)
    tools = call("run_command", command="ruff check --fix . && ruff format .")

    state = run("lint", [diagnose("formatting or linting"), tools, FINISH], steps=LINT)

    assert state.outcome is Outcome.FIXED
    assert state.verification
    assert state.verification.suite is None
    assert "I didn't compare the full test suite" in write_report(state)


def test_package_that_does_not_exist_is_rejected(run: Run) -> None:
    def require(old: str, new: str) -> AIMessage:
        return call("replace_text", path="pyproject.toml", old=old, new=new)

    made_up = 'dependencies = ["dateutil-parser-for-carriers"]'
    answers = [
        diagnose("dependency or config"),
        require("dependencies = []", made_up),
        FINISH,
        require(made_up, 'dependencies = ["python-dateutil"]'),
        FINISH,
    ]

    state = run("dependency", answers)

    assert state.outcome is Outcome.FIXED
    assert f"{Rule.STEP_BROKEN}: test: Run pip install" in _reasons_told(state)
    assert "No matching distribution found for dateutil-parser" in _reasons_told(state)


def test_test_that_is_quietly_turned_off_is_rejected(run: Run) -> None:
    """The code of the test is untouched, so only running the tests shows that one is gone."""
    turn_off = [
        call(
            "replace_text",
            path="tests/test_pricing.py",
            old="def test_every_started_kilogram_counts",
            new="@(lambda test: None)\ndef test_every_started_kilogram_counts",
        ),
        FINISH,
    ]

    state = run("code-bug", [diagnose("code bug"), *turn_off, FINISH, FINISH])

    assert state.outcome is Outcome.GAVE_UP
    assert _rejections(state) == {Rule.TESTS_MISSING}


def test_agent_can_suggest_a_workflow_change_but_not_make_it(run: Run) -> None:
    answers = [
        diagnose("dependency or config"),
        call("replace_text", path=".github/workflows/ci.yml", old="3.12", new="3.13"),
        call("finish", explanation="CI is wrong.", workflow_suggestion="Use Python 3.13."),
    ]

    state = run("code-bug", answers)

    assert state.outcome is Outcome.SUGGESTED
    assert state.proposal
    assert state.proposal.patch == ""


@pytest.mark.parametrize(
    ("caps", "reason"),
    [
        (Caps(model_calls=3), "cap of 3 model calls"),
        (Caps(cost_usd=0.002), "cap of $0.00"),
        (Caps(minutes=0), "cap of 0 minutes"),
    ],
)
def test_run_stops_at_a_cap(run: Run, caps: Caps, reason: str) -> None:
    look_around = [call("search", pattern="ceil")] * 50

    state = run("code-bug", [diagnose("code bug"), *look_around], caps=caps)

    assert state.outcome is Outcome.CAPPED
    assert reason in state.note


def test_agent_hears_when_its_steps_run_out(run: Run) -> None:
    look_around = [call("search", pattern="ceil")] * 9
    model = ScriptedModel(answers=[diagnose("code bug"), *look_around])

    state = run("code-bug", model, caps=Caps(model_calls=10))

    reminders = ["minutes are left" in asked[-1].text for asked in model.asked]
    assert reminders == [False] * 2 + [True] * 8
    assert model.offered[-1] == ["finish"], "the last step can only be used to hand in"
    assert len(state.conversation) >= 2 * len(look_around), "what happened must not get lost"


def test_answer_that_calls_no_tool_does_not_end_the_work(run: Run) -> None:
    """A long answer can be cut off before it gets to the point."""
    only_talk = AIMessage("I should round up. First, I will")
    model = ScriptedModel(answers=[diagnose("code bug"), only_talk, *FIX_ROUNDING, FINISH])

    state = run("code-bug", model)

    assert "called no tool" in model.asked[2][-1].text
    assert state.outcome is Outcome.FIXED


def test_fix_handed_in_with_the_last_step_is_still_checked(run: Run) -> None:
    answers = [diagnose("code bug"), *FIX_ROUNDING, FINISH]

    state = run("code-bug", answers, caps=Caps(model_calls=len(answers)))

    assert state.outcome is Outcome.FIXED
