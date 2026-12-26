"""Tests the GitHub App from webhook to pull request, against a fake GitHub and a real database."""

import hashlib
import hmac
import json
import subprocess
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path
from typing import Any

import psycopg
import pytest
from docker import DockerClient
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from redtogreen.flow.budget import Prices
from redtogreen.flow.graph import build_app_graph
from redtogreen.flow.state import SAVED_TYPES
from redtogreen.github.app import App
from redtogreen.github.events import Resume, Start, understand
from redtogreen.github.server import build_routes, catch_up
from redtogreen.github.store import MAX_TRIES, Status, Store, connect_pool
from redtogreen.github.worker import Worker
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


@pytest.fixture
def store(database: str) -> Iterator[Store]:
    with connect_pool(database) as pool:
        store = Store(pool)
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


@pytest.fixture
def app(github: FakeGitHub, tmp_path: Path) -> Iterator[App]:
    key = subprocess.run(["openssl", "genrsa", "2048"], check=True, capture_output=True, text=True)
    with github.serve() as address:
        yield App(1, key.stdout, base_url=address)


NewWorker = Callable[[list[AIMessage]], Worker]


@pytest.fixture
def new_worker(
    docker_client: DockerClient, database: str, store: Store, app: App, tmp_path: Path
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
                docker=docker_client,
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


def _start(
    github: FakeGitHub,
    store: Store,
    branch: str = "code-bug",
    changes: Mapping[str, object] | None = None,
) -> None:
    github.failed_jobs[RUN] = {"test": FAILED_LOG}
    commit = github.git("rev-parse", branch)
    store.accept("first", understand("workflow_run", _event(commit, branch, changes)))


def _finish_ci(github: FakeGitHub, store: Store, run: int, conclusion: str) -> str:
    """Let CI finish on the newest commit of the pull request."""
    commit = github.git("rev-parse", FIX_BRANCH)
    github.runs[commit] = (run, "completed", conclusion)
    event = _event(commit, FIX_BRANCH, {"id": run, "conclusion": conclusion})
    store.accept(f"ci-{run}", understand("workflow_run", event))
    return commit


class TestWebhooks:
    @pytest.fixture
    def client(self, store: Store) -> TestClient:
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
        self, client: TestClient, store: Store, signature: str
    ) -> None:
        assert self._send(client, "one", signature).status_code == 401
        assert store.statuses() == {}
        assert not store.knows("one")

    def test_each_delivery_is_handled_once(self, client: TestClient, store: Store) -> None:
        answers = [self._send(client, "one"), self._send(client, "one")]

        assert [answer.status_code for answer in answers] == [202, 202]
        assert [answer.json() for answer in answers] == [{"new": True}, {"new": False}]
        assert store.statuses() == {RUN_ID: Status.QUEUED}


class TestEvents:
    def test_failed_run_is_worked_on(self) -> None:
        wanted = understand(
            "workflow_run", _event("abc", changes={"pull_requests": [{"number": 3}]})
        )

        assert isinstance(wanted, Start)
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

    def test_own_run_that_nobody_waits_for_is_ignored(self, store: Store) -> None:
        store.accept("one", Resume(repository=REPOSITORY, commit="abc"))

        assert store.claim() is None

    def test_missed_webhooks_are_fetched_once(
        self, github: FakeGitHub, app: App, store: Store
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
        self, github: FakeGitHub, store: Store, new_worker: NewWorker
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
        self, github: FakeGitHub, store: Store, new_worker: NewWorker
    ) -> None:
        _start(github, store)
        new_worker([diagnose("code bug"), *FIX_ROUNDING, FINISH]).work_once()
        _finish_ci(github, store, run=8, conclusion="success")

        new_worker([]).work_once()

        assert store.statuses() == {RUN_ID: Status.DONE}
        assert github.comments == []

    def test_second_attempt_is_the_last(
        self, github: FakeGitHub, store: Store, new_worker: NewWorker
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
        self, github: FakeGitHub, store: Store, new_worker: NewWorker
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
        self, github: FakeGitHub, store: Store, new_worker: NewWorker
    ) -> None:
        _start(github, store, "flaky-test", {"pull_requests": [{"number": 5}]})
        github.failed_jobs[RUN] = {"test": FLAKY_LOG}

        new_worker([diagnose("flaky test")]).work_once()

        ((where, text),) = github.comments
        assert where == "#5"
        assert "## Cause: flaky test" in text
        assert github.pull_requests == []

    def test_failure_that_cannot_be_matched_is_explained_on_the_commit(
        self, github: FakeGitHub, store: Store, new_worker: NewWorker
    ) -> None:
        _start(github, store)
        github.failed_jobs[RUN] = {"unknown job": FAILED_LOG}

        new_worker([]).work_once()

        ((where, text),) = github.comments
        assert where == github.git("rev-parse", "code-bug")
        assert "couldn't match the failure" in text

    def test_run_goes_on_where_an_error_stopped_it(
        self, github: FakeGitHub, store: Store, new_worker: NewWorker
    ) -> None:
        """The scripted model has no more answers, which is an error in the middle of the fix."""
        _start(github, store)
        new_worker([diagnose("code bug")]).work_once()
        assert store.statuses() == {RUN_ID: Status.QUEUED}

        new_worker([*FIX_ROUNDING, FINISH]).work_once()

        assert store.statuses() == {RUN_ID: Status.WAITING}

    def test_run_that_keeps_failing_is_given_up(
        self, github: FakeGitHub, store: Store, new_worker: NewWorker
    ) -> None:
        _start(github, store)
        github.failed_jobs.clear()
        github.git("update-ref", "-d", "refs/heads/code-bug")
        github.git("gc", "--quiet", "--prune=now")

        for _ in range(MAX_TRIES):
            assert new_worker([]).work_once()

        assert store.statuses() == {RUN_ID: Status.FAILED}
        assert store.claim() is None

    def test_download_token_can_only_read_this_repository(
        self, github: FakeGitHub, store: Store, new_worker: NewWorker
    ) -> None:
        _start(github, store)
        github.failed_jobs[RUN] = {"unknown job": FAILED_LOG}

        new_worker([]).work_once()

        assert {"repositories": ["demo"], "permissions": {"contents": "read"}} in github.tokens
