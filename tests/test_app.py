"""Tests the GitHub App from webhook to pull request, against a fake GitHub and a real database."""

import hashlib
import hmac
import json
import socket
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import psycopg
import pytest
from docker import DockerClient
from fastapi.testclient import TestClient
from githubkit.exception import RequestTimeout
from langchain_core.messages import AIMessage
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from redtogreen.flow.budget import Prices
from redtogreen.flow.graph import build_app_graph
from redtogreen.flow.state import SAVED_TYPES
from redtogreen.github.app import App
from redtogreen.github.events import FailedRun, LabeledIssue, Resume, understand
from redtogreen.github.server import build_routes, catch_up
from redtogreen.github.store import MAX_TRIES, Status, Store, connect_pool
from redtogreen.github.worker import BROKEN, Worker
from redtogreen.sandbox import DockerSandboxes
from redtogreen.settings import Caps
from tests.fake_github import REPOSITORY, FakeGitHub
from tests.scripted import FINISH, ScriptedModel, call, diagnose
from tests.test_flow import FIX_ROUNDING

pytestmark = pytest.mark.docker

SECRET = "webhook-secret"
RUN = 7
RUN_ID = f"{REPOSITORY}/run-{RUN}-1"
FIX_BRANCH = f"redtogreen/run-{RUN}-1"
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


@pytest.fixture(scope="module")
def database(docker_client: DockerClient) -> Iterator[str]:
    container = docker_client.containers.run(
        "postgres:18-alpine",
        detach=True,
        auto_remove=True,
        environment={"POSTGRES_PASSWORD": "test"},
        ports={"5432/tcp": ("127.0.0.1", 0)},
        tmpfs={"/var/lib/postgresql": ""},
    )
    try:
        container.reload()
        ports = container.ports["5432/tcp"]
        assert ports
        port = ports[0]["HostPort"]
        url = f"postgresql://postgres:test@127.0.0.1:{port}/postgres"
        for _ in range(100):
            try:
                psycopg.connect(url, connect_timeout=1).close()
                break
            except psycopg.OperationalError:
                time.sleep(0.2)
        yield url
    finally:
        container.kill()


class WatchedStore(Store):
    def statuses(self) -> dict[str, Status]:
        with self._pool.connection() as connection:
            rows = connection.execute("SELECT id, status FROM runs").fetchall()
        return {row["id"]: Status(row["status"]) for row in rows}


@pytest.fixture
def store(database: str) -> Iterator[WatchedStore]:
    with connect_pool(database) as pool:
        store = WatchedStore(pool)
        store.set_up()
        with pool.connection() as connection:
            connection.execute("TRUNCATE runs, deliveries")
            connection.execute("DROP TABLE IF EXISTS checkpoints, checkpoint_blobs")
            connection.execute("DROP TABLE IF EXISTS checkpoint_writes, checkpoint_migrations")
        yield store


@pytest.fixture
def github(demo_repo: Path, tmp_path: Path) -> FakeGitHub:
    repository = tmp_path / "remote" / f"{REPOSITORY}.git"
    subprocess.run(["git", "clone", "-q", "--bare", demo_repo, repository], check=True)
    return FakeGitHub(repository)


@pytest.fixture(scope="module")
def key() -> str:
    create = ["openssl", "genrsa", "2048"]
    return subprocess.run(create, check=True, capture_output=True, text=True).stdout


@pytest.fixture
def app(github: FakeGitHub, key: str) -> Iterator[App]:
    with github.serve() as address:
        yield App(1, key, base_url=address)


def test_server_that_never_answers_does_not_block_the_app(
    key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("redtogreen.github.app.TIMEOUT", 0.2)
    with socket.create_server(("127.0.0.1", 0)) as silent:
        app = App(1, key, base_url=f"http://127.0.0.1:{silent.getsockname()[1]}")

        with pytest.raises(RequestTimeout):
            app.project(1, REPOSITORY).newest_commit("main")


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


def _event(
    commit: str, branch: str = "code-bug", changes: Mapping[str, object] | None = None
) -> dict[str, Any]:
    run = {
        "id": RUN,
        "run_attempt": 1,
        "conclusion": "failure",
        "head_branch": branch,
        "head_sha": commit,
        "head_repository": {"full_name": REPOSITORY},
        "path": ".github/workflows/ci.yml",
        "pull_requests": [],
    }
    return {
        "action": "completed",
        "workflow_run": {**run, **(changes or {})},
        "repository": {"full_name": REPOSITORY},
        "installation": {"id": 1},
    }


def _issue_event(label: str = "redtogreen") -> dict[str, Any]:
    return {
        "action": "labeled",
        "label": {"name": label},
        "issue": {
            "number": 12,
            "title": "Small parcels are too cheap, says @boss",
            "body": "A parcel of 1.2 kg is billed as 1 kg. Every started kilogram should count.",
            "updated_at": "2026-12-27T10:00:00Z",
        },
        "repository": {"full_name": REPOSITORY, "default_branch": "no-test"},
        "installation": {"id": 1},
    }


def _start(
    github: FakeGitHub,
    store: WatchedStore,
    branch: str = "code-bug",
    changes: Mapping[str, object] | None = None,
) -> None:
    github.failed_jobs[RUN] = {"test": FAILED_LOG}
    commit = github.git("rev-parse", branch)
    store.accept("first", understand("workflow_run", _event(commit, branch, changes)))


def _finish_ci(github: FakeGitHub, store: WatchedStore, run: int, conclusion: str) -> str:
    """Let CI finish on the newest commit of the pull request."""
    commit = github.git("rev-parse", FIX_BRANCH)
    github.runs[commit] = (run, "completed", conclusion)
    event = _event(commit, FIX_BRANCH, {"id": run, "conclusion": conclusion})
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


class TestWebhooks:
    @pytest.fixture
    def client(self, store: WatchedStore) -> TestClient:
        return TestClient(build_routes(store, SECRET))

    def _send(self, client: TestClient, delivery: str, signature: str | None = None) -> Any:  # noqa: ANN401
        body = json.dumps(_event("abc")).encode()
        right = "sha256=" + hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        headers = {
            "X-GitHub-Event": "workflow_run",
            "X-GitHub-Delivery": delivery,
            "X-Hub-Signature-256": right if signature is None else signature,
        }
        return client.post("/webhooks", content=body, headers=headers)

    @pytest.mark.parametrize("signature", ["", "sha256=0000", "sha256=" + "0" * 64])
    def test_wrong_signature_is_refused(
        self, client: TestClient, store: WatchedStore, signature: str
    ) -> None:
        assert self._send(client, "one", signature).status_code == 401
        assert store.statuses() == {}
        assert not store.knows("one")

    def test_each_delivery_is_handled_once(self, client: TestClient, store: WatchedStore) -> None:
        answers = [self._send(client, "one"), self._send(client, "one")]

        assert [answer.status_code for answer in answers] == [202, 202]
        assert [answer.json() for answer in answers] == [{"new": True}, {"new": False}]
        assert store.statuses() == {RUN_ID: Status.QUEUED}


class TestEvents:
    def test_failed_run_is_worked_on(self) -> None:
        wanted = understand(
            "workflow_run", _event("abc", changes={"pull_requests": [{"number": 3}]})
        )

        assert isinstance(wanted, FailedRun)
        assert (wanted.branch, wanted.commit, wanted.pull_request) == ("code-bug", "abc", 3)

    @pytest.mark.parametrize(
        "changes",
        [
            pytest.param({"head_repository": {"full_name": "someone/demo"}}, id="fork"),
            pytest.param({"head_repository": None}, id="deleted fork"),
            pytest.param({"conclusion": "success"}, id="passed"),
            pytest.param({"conclusion": "cancelled"}, id="cancelled"),
        ],
    )
    def test_other_runs_are_ignored(self, changes: dict[str, object]) -> None:
        assert understand("workflow_run", _event("abc", changes=changes)) is None

    def test_own_branches_never_start_a_run(self) -> None:
        event = _event("abc", branch=FIX_BRANCH)

        assert understand("workflow_run", event) == Resume(repository=REPOSITORY, commit="abc")

    def test_own_run_that_nobody_waits_for_is_ignored(self, store: WatchedStore) -> None:
        store.accept("one", Resume(repository=REPOSITORY, commit="abc"))

        assert store.claim() is None

    @pytest.mark.parametrize(("label", "wanted"), [("redtogreen", True), ("bug", False)])
    def test_only_the_right_label_starts_work_on_an_issue(self, label: str, wanted: bool) -> None:
        understood = understand("issues", _issue_event(label))

        assert isinstance(understood, LabeledIssue) is wanted

    def test_missed_webhooks_are_fetched_once(
        self, github: FakeGitHub, app: App, store: WatchedStore
    ) -> None:
        lost = {"event": "workflow_run", "payload": _event("abc"), "status_code": 0}
        arrived = {**lost, "guid": "arrived", "status_code": 202}
        github.deliveries = [{**lost, "guid": "lost"}, arrived]

        catch_up(app, store)
        catch_up(app, store)

        assert store.statuses() == {RUN_ID: Status.QUEUED}
        assert store.knows("lost")
        assert not store.knows("arrived")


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
        store.accept("first", understand("issues", _issue_event()))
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
        store.accept("first", understand("issues", _issue_event()))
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
