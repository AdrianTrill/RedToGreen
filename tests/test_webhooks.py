"""Tests what the App does with webhooks, and that a silent server can't block it."""

import hashlib
import hmac
import json
import socket
from typing import Any

import pytest
from fastapi.testclient import TestClient
from githubkit.exception import RequestTimeout

from redtogreen.github.app import App
from redtogreen.github.events import FailedRun, LabeledIssue, Resume, understand
from redtogreen.github.server import build_routes, catch_up
from redtogreen.github.store import Status
from tests.app_parts import FIX_BRANCH, RUN_ID, WatchedStore, event_of_issue, event_of_run
from tests.fake_github import REPOSITORY, FakeGitHub

pytestmark = pytest.mark.docker

SECRET = "webhook-secret"


class TestWebhooks:
    @pytest.fixture
    def client(self, store: WatchedStore) -> TestClient:
        return TestClient(build_routes(store, SECRET))

    def _send(self, client: TestClient, delivery: str, signature: str | None = None) -> Any:  # noqa: ANN401
        body = json.dumps(event_of_run("abc")).encode()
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
            "workflow_run", event_of_run("abc", changes={"pull_requests": [{"number": 3}]})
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
        assert understand("workflow_run", event_of_run("abc", changes=changes)) is None

    def test_own_branches_never_start_a_run(self) -> None:
        event = event_of_run("abc", branch=FIX_BRANCH)

        assert understand("workflow_run", event) == Resume(repository=REPOSITORY, commit="abc")

    def test_own_run_that_nobody_waits_for_is_ignored(self, store: WatchedStore) -> None:
        store.accept("one", Resume(repository=REPOSITORY, commit="abc"))

        assert store.claim() is None

    @pytest.mark.parametrize(("label", "wanted"), [("redtogreen", True), ("bug", False)])
    def test_only_the_right_label_starts_work_on_an_issue(self, label: str, wanted: bool) -> None:
        understood = understand("issues", event_of_issue(label))

        assert isinstance(understood, LabeledIssue) is wanted

    def test_missed_webhooks_are_fetched_once(
        self, github: FakeGitHub, app: App, store: WatchedStore
    ) -> None:
        lost = {"event": "workflow_run", "payload": event_of_run("abc"), "status_code": 0}
        arrived = {**lost, "guid": "arrived", "status_code": 202}
        github.deliveries = [{**lost, "guid": "lost"}, arrived]

        catch_up(app, store)
        catch_up(app, store)

        assert store.statuses() == {RUN_ID: Status.QUEUED}
        assert store.knows("lost")
        assert not store.knows("arrived")


def test_server_that_never_answers_does_not_block_the_app(
    key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("redtogreen.github.app.TIMEOUT", 0.2)
    with socket.create_server(("127.0.0.1", 0)) as silent:
        app = App(1, key, base_url=f"http://127.0.0.1:{silent.getsockname()[1]}")

        with pytest.raises(RequestTimeout):
            app.project(1, REPOSITORY).newest_commit("main")
