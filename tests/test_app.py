"""Tests the GitHub App from a failed run or an issue to a draft pull request.

GitHub is fake, but the database and the sandboxes are real.
"""

from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

import pytest
from docker import DockerClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from redtogreen.flow.budget import Prices
from redtogreen.flow.graph import build_app_graph
from redtogreen.flow.state import SAVED_TYPES
from redtogreen.github.app import App
from redtogreen.github.events import understand
from redtogreen.github.store import MAX_TRIES, Status, connect_pool
from redtogreen.github.worker import BROKEN, Worker
from redtogreen.sandbox import DockerSandboxes
from redtogreen.settings import Caps
from tests.app_parts import FIX_BRANCH, RUN, RUN_ID, WatchedStore, event_of_issue, event_of_run
from tests.fake_github import REPOSITORY, FakeGitHub
from tests.scripted import FINISH, ScriptedModel, call, diagnose
from tests.test_flow import FIX_ROUNDING

pytestmark = pytest.mark.docker

LOG = """\
2026-12-26T18:14:31.1Z ##[group]Run pytest
2026-12-26T18:14:32.3Z ##[endgroup]
2026-12-26T18:14:33.1Z FAILED tests/{test} - AssertionError
2026-12-26T18:14:33.2Z ##[error]Process completed with exit code 1.
"""
FAILED_LOG = LOG.format(test="test_pricing.py::test_every_started_kilogram_counts")
NEW_TEST = """\
from parcels.pricing import Parcel, billable_kg


def test_rounds_up():
    assert billable_kg(Parcel(1, 1, 1, 1.2)) == 2
"""
FLAKY_LOG = LOG.format(test="test_carriers.py::test_fan_is_the_first_carrier_for_romania")


NewWorker = Callable[[list[AIMessage]], Worker]


@pytest.fixture
def new_worker(
    docker_client: DockerClient, database: str, store: WatchedStore, app: App, tmp_path: Path
) -> Iterator[NewWorker]:
    """Create workers that share nothing but the database, as if the server had restarted."""
    with connect_pool(database) as pool:

        def new_worker(answers: list[AIMessage]) -> Worker:
            serializer = JsonPlusSerializer(allowed_msgpack_modules=SAVED_TYPES)
            checkpoints = PostgresSaver(pool, serde=serializer)
            checkpoints.setup()
            return Worker(
                app=app,
                store=store,
                graph=build_app_graph(checkpoints),
                sandboxes=DockerSandboxes(docker_client),
                model=ScriptedModel(answers=answers),
                prices=Prices(input=0, output=0),
                caps=Caps(),
                folder=tmp_path / "work",
                git_url=str(tmp_path / "remote"),
            )

        yield new_worker


def _start(
    github: FakeGitHub,
    store: WatchedStore,
    branch: str = "code-bug",
    changes: Mapping[str, object] | None = None,
) -> None:
    github.failed_jobs[RUN] = {"test": FAILED_LOG}
    commit = github.git("rev-parse", branch)
    store.accept("first", understand("workflow_run", event_of_run(commit, branch, changes)))


def _finish_ci(github: FakeGitHub, store: WatchedStore, run: int, conclusion: str) -> str:
    """Let CI finish on the newest commit of the pull request."""
    commit = github.git("rev-parse", FIX_BRANCH)
    github.runs[commit] = (run, "completed", conclusion)
    event = event_of_run(commit, FIX_BRANCH, {"id": run, "conclusion": conclusion})
    store.accept(f"ci-{run}", understand("workflow_run", event))
    return commit


def _skip_the_pause(database: str) -> None:
    with connect_pool(database) as pool, pool.connection() as connection:
        connection.execute("UPDATE runs SET not_before = now()")


def _remove_the_test_for_rounding(github: FakeGitHub) -> None:
    """Make a branch with the bug from code-bug that no test notices."""
    path = "tests/test_pricing.py"
    source = github.git("show", f"code-bug:{path}")
    start = source.index("def test_every_started_kilogram")
    end = source.index("def test_large_light")
    text = (source[:start] + source[end:] + "\n").encode()
    blob = github.git("hash-object", "-w", "--stdin", stdin=text)
    index = str(github.repository / "edit-index")
    github.git("read-tree", "code-bug", index=index)
    github.git("update-index", "--cacheinfo", f"100644,{blob},{path}", index=index)
    tree = github.git("write-tree", index=index)
    commit = github.git("commit-tree", tree, "-m", "Remove a test")
    github.git("update-ref", "refs/heads/no-test", commit)


class TestRuns:
    def test_failed_run_becomes_a_tested_draft_pull_request(
        self, github: FakeGitHub, store: WatchedStore, new_worker: NewWorker
    ) -> None:
        _start(github, store)

        assert new_worker([diagnose("code bug"), *FIX_ROUNDING, FINISH]).work_once()

        (pull,) = github.pull_requests
        assert (pull["head"], pull["base"], pull["draft"]) == (FIX_BRANCH, "code-bug", True)
        assert pull["title"] == "Fix failing CI: Run pytest"
        assert "## Cause: code bug" in pull["body"]
        assert github.git("rev-parse", f"{FIX_BRANCH}~1") == github.git("rev-parse", "code-bug")
        assert "return ceil(" in github.git("show", f"{FIX_BRANCH}:src/parcels/pricing.py")
        assert store.statuses() == {RUN_ID: Status.WAITING}

    def test_run_survives_a_restart_and_ends_when_ci_passes(
        self, github: FakeGitHub, store: WatchedStore, new_worker: NewWorker
    ) -> None:
        _start(github, store)
        new_worker([diagnose("code bug"), *FIX_ROUNDING, FINISH]).work_once()
        _finish_ci(github, store, run=8, conclusion="success")

        new_worker([]).work_once()

        assert store.statuses() == {RUN_ID: Status.DONE}
        assert github.comments == []

    def test_second_attempt_is_the_last(
        self, github: FakeGitHub, store: WatchedStore, new_worker: NewWorker
    ) -> None:
        _start(github, store)
        new_worker([diagnose("code bug"), *FIX_ROUNDING, FINISH]).work_once()
        github.failed_jobs[8] = github.failed_jobs[9] = {"test": FAILED_LOG}
        first = _finish_ci(github, store, run=8, conclusion="failure")
        add_note = call("create_file", path="NOTE.md", text="Second attempt.\n")

        new_worker([add_note, FINISH]).work_once()

        assert store.statuses() == {RUN_ID: Status.WAITING}
        assert len(github.pull_requests) == 1
        assert github.git("rev-parse", f"{FIX_BRANCH}~1") == first

        _finish_ci(github, store, run=9, conclusion="failure")
        new_worker([]).work_once()

        assert store.statuses() == {RUN_ID: Status.DONE}
        ((where, text),) = github.comments
        assert where == "#1"
        assert "CI still fails after a second attempt" in text

    def test_unfinished_ci_keeps_the_run_waiting(
        self, github: FakeGitHub, store: WatchedStore, new_worker: NewWorker
    ) -> None:
        """The first of several workflows finishing is not the end of CI."""
        _start(github, store)
        new_worker([diagnose("code bug"), *FIX_ROUNDING, FINISH]).work_once()
        commit = _finish_ci(github, store, run=8, conclusion="success")
        github.runs[commit] = (8, "in_progress", None)

        new_worker([]).work_once()

        assert store.statuses() == {RUN_ID: Status.WAITING}

    @pytest.mark.usefixtures("patient")
    def test_flaky_test_is_explained_on_the_failed_pull_request(
        self, github: FakeGitHub, store: WatchedStore, new_worker: NewWorker
    ) -> None:
        _start(github, store, "flaky-test", {"pull_requests": [{"number": 5}]})
        github.failed_jobs[RUN] = {"test": FLAKY_LOG}

        new_worker([diagnose("flaky test")]).work_once()

        ((where, text),) = github.comments
        assert where == "#5"
        assert "## Cause: flaky test" in text
        assert github.pull_requests == []

    def test_failure_that_cannot_be_matched_is_explained_on_the_commit(
        self, github: FakeGitHub, store: WatchedStore, new_worker: NewWorker
    ) -> None:
        _start(github, store)
        github.failed_jobs[RUN] = {"unknown job": FAILED_LOG}

        new_worker([]).work_once()

        ((where, text),) = github.comments
        assert where == github.git("rev-parse", "code-bug")
        assert "couldn't match the failure" in text

    def test_run_goes_on_where_an_error_stopped_it(
        self, github: FakeGitHub, store: WatchedStore, new_worker: NewWorker, database: str
    ) -> None:
        """The scripted model has no more answers, which is an error in the middle of the fix."""
        _start(github, store)
        new_worker([diagnose("code bug")]).work_once()
        assert store.statuses() == {RUN_ID: Status.QUEUED}
        _skip_the_pause(database)

        new_worker([*FIX_ROUNDING, FINISH]).work_once()

        assert store.statuses() == {RUN_ID: Status.WAITING}

    @pytest.mark.parametrize("what_happened", ["new commit", "deleted"])
    def test_branch_that_has_moved_on_is_left_alone(
        self, github: FakeGitHub, store: WatchedStore, new_worker: NewWorker, what_happened: str
    ) -> None:
        _start(github, store)
        if what_happened == "deleted":
            github.git("update-ref", "-d", "refs/heads/code-bug")
        else:
            github.git("update-ref", "refs/heads/code-bug", github.git("rev-parse", "main"))

        assert new_worker([]).work_once()

        assert store.statuses() == {RUN_ID: Status.DONE}
        assert github.comments == []
        assert github.pull_requests == []

    def test_run_that_keeps_failing_pauses_between_tries_and_is_given_up(
        self, github: FakeGitHub, store: WatchedStore, new_worker: NewWorker, database: str
    ) -> None:
        """The scripted model has no answers, as if its server was down for a long time."""
        _start(github, store)

        for _ in range(MAX_TRIES):
            assert github.comments == []
            assert new_worker([]).work_once()
            assert not new_worker([]).work_once()
            _skip_the_pause(database)

        assert store.statuses() == {RUN_ID: Status.FAILED}
        assert store.claim() is None
        assert [text for _, text in github.comments] == [BROKEN]

    def test_labeled_issue_becomes_a_pull_request_with_a_new_test(
        self, github: FakeGitHub, store: WatchedStore, new_worker: NewWorker
    ) -> None:
        _remove_the_test_for_rounding(github)
        store.accept("first", understand("issues", event_of_issue()))
        passing = NEW_TEST.replace("== 2", "== 1")
        answers = [
            call("create_file", path="tests/test_rounding.py", text=passing),
            call("finish", command="pytest tests/test_rounding.py", explanation="Too cheap."),
            call("replace_text", path="tests/test_rounding.py", old="== 1", new="== 2"),
            call("finish", command="pytest tests/test_rounding.py", explanation="Too cheap."),
            *FIX_ROUNDING,
            FINISH,
        ]

        new_worker(answers).work_once()

        assert store.statuses() == {f"{REPOSITORY}/issue-12-20261227100000": Status.WAITING}
        (pull,) = github.pull_requests
        assert (pull["base"], pull["draft"]) == ("no-test", True)
        assert pull["title"].startswith("Fix #12: Small parcels are too cheap")
        assert "@boss" not in pull["title"]
        assert pull["body"].startswith("Closes #12")
        assert "It fails without the fix." in pull["body"]
        branch = pull["head"]
        assert "== 2" in github.git("show", f"{branch}:tests/test_rounding.py")
        assert "return ceil(" in github.git("show", f"{branch}:src/parcels/pricing.py")

    def test_issue_without_a_failing_test_is_explained_on_the_issue(
        self, github: FakeGitHub, store: WatchedStore, new_worker: NewWorker
    ) -> None:
        _remove_the_test_for_rounding(github)
        store.accept("first", understand("issues", event_of_issue()))
        no_test = call("finish", command="true", explanation="I can't reproduce it.")
        fixes_instead = call("run_command", command="echo >> src/parcels/pricing.py")

        new_worker([no_test, fixes_instead, no_test, no_test]).work_once()

        ((where, text),) = github.comments
        assert where == "#12"
        assert "I couldn't write a test that shows the problem" in text
        assert "changes files that are not tests: src/parcels/pricing.py" in text
        assert github.pull_requests == []

    def test_download_token_can_only_read_this_repository(
        self, github: FakeGitHub, store: WatchedStore, new_worker: NewWorker
    ) -> None:
        _start(github, store)
        github.failed_jobs[RUN] = {"unknown job": FAILED_LOG}

        new_worker([]).work_once()

        assert {"repositories": ["demo"], "permissions": {"contents": "read"}} in github.tokens
