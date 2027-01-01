"""A small GitHub for tests. It answers over HTTP and keeps its data in a real git repository."""

import base64
import os
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from datetime import datetime
from pathlib import Path
from types import UnionType
from typing import Any, Literal, Union, get_args, get_origin

import uvicorn
from fastapi import FastAPI, HTTPException, Request, Response
from githubkit_schemas.latest import models
from pydantic import BaseModel

REPOSITORY = "owner/demo"
REPO = "/repos/owner/demo"


@contextmanager
def serve(app: FastAPI) -> Iterator[str]:
    """Run an app on a free port and return the address."""
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error"))
    thread = threading.Thread(target=server.run)
    thread.start()
    try:
        while not server.started:
            time.sleep(0.01)
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join()


class FakeGitHub:
    def __init__(self, repository: Path) -> None:
        self.repository = repository
        self.failed_jobs: dict[int, dict[str, str]] = {}
        """Logs of failed jobs, by workflow run and job name."""
        self.runs: dict[str, tuple[int, str, str | None]] = {}
        """Number, status and conclusion of the CI run of a commit."""
        self.pull_requests: list[dict[str, Any]] = []
        self.comments: list[tuple[str, str]] = []
        self.tokens: list[dict[str, Any]] = []
        self.deliveries: list[dict[str, Any]] = []

    def git(self, *arguments: str, stdin: bytes | None = None, index: str = "") -> str:
        identity = ["-c", "user.name=bot", "-c", "user.email=bot@localhost"]
        result = subprocess.run(
            ["git", f"--git-dir={self.repository}", *identity, *arguments],
            input=stdin,
            capture_output=True,
            check=True,
            env={**os.environ, **({"GIT_INDEX_FILE": index} if index else {})},
        )
        return result.stdout.decode().strip()

    def serve(self) -> AbstractContextManager[str]:
        return serve(self._routes())

    def _routes(self) -> FastAPI:
        app = FastAPI()

        @app.post("/app-manifests/{code}/conversions", status_code=201)
        def create_app(code: str) -> dict[str, Any]:
            created = example(models.AppManifestsCodeConversionsPostResponse201)
            keys = {"pem": f"key for {code}", "webhook_secret": "hook-secret"}
            address = "https://github.com/apps/redtogreen"
            return {**created, **keys, "id": 42, "name": "RedToGreen", "html_url": address}

        @app.post("/app/installations/{installation}/access_tokens", status_code=201)
        async def create_token(installation: int, request: Request) -> dict[str, Any]:
            body = await request.body()
            self.tokens.append(await request.json() if body else {})
            return example(
                models.InstallationToken, token="secret-token", expires_at="2099-01-01T00:00:00Z"
            )

        @app.get(REPO + "/actions/runs/{run}/jobs")
        def list_jobs(run: int) -> dict[str, Any]:
            pending = {"name": "Clean up", "number": 1, "status": "pending", "conclusion": None}
            jobs = [
                example(models.Job, id=run * 100 + number, name=name, conclusion="failure")
                | {"steps": [pending]}
                for number, name in enumerate(self.failed_jobs.get(run, {}))
            ]
            return {"total_count": len(jobs), "jobs": jobs}

        @app.get(REPO + "/actions/jobs/{job}/logs")
        def read_log(job: int) -> Response:
            return Response(list(self.failed_jobs[job // 100].values())[job % 100])

        @app.get(REPO + "/actions/runs")
        def list_runs(head_sha: str) -> dict[str, Any]:
            found = [self.runs[head_sha]] if head_sha in self.runs else []
            runs = [
                example(models.WorkflowRun, id=number, status=status, conclusion=conclusion)
                for number, status, conclusion in found
            ]
            return {"total_count": len(runs), "workflow_runs": runs}

        @app.get(REPO + "/branches/{branch}")
        def read_branch(branch: str) -> dict[str, Any]:
            found = self.git("for-each-ref", "--format=%(objectname)", f"refs/heads/{branch}")
            if not found:
                raise HTTPException(404)
            commit = example(models.Commit, sha=found)
            return example(models.BranchWithProtection, name=branch, commit=commit)

        @app.post(REPO + "/git/blobs", status_code=201)
        def create_blob(body: dict[str, str]) -> dict[str, Any]:
            content = base64.b64decode(body["content"])
            sha = self.git("hash-object", "-w", "--stdin", stdin=content)
            return example(models.ShortBlob, sha=sha)

        @app.post(REPO + "/git/trees", status_code=201)
        def create_tree(body: dict[str, Any]) -> dict[str, Any]:
            index = str(self.repository / "fake-index")
            self.git("read-tree", body["base_tree"], index=index)
            for entry in body["tree"]:
                if entry["sha"] is None:
                    self.git("update-index", "--force-remove", entry["path"], index=index)
                else:
                    info = f"{entry['mode']},{entry['sha']},{entry['path']}"
                    self.git("update-index", "--add", "--cacheinfo", info, index=index)
            return example(models.GitTree, sha=self.git("write-tree", index=index))

        @app.post(REPO + "/git/commits", status_code=201)
        def create_commit(body: dict[str, Any]) -> dict[str, Any]:
            parents = [option for parent in body["parents"] for option in ("-p", parent)]
            sha = self.git("commit-tree", body["tree"], *parents, "-m", body["message"])
            return example(models.GitCommit, sha=sha)

        @app.post(REPO + "/git/refs", status_code=201)
        def create_ref(body: dict[str, str]) -> dict[str, Any]:
            if self.git("for-each-ref", body["ref"]):
                raise HTTPException(422, "Reference already exists")
            self.git("update-ref", body["ref"], body["sha"])
            return example(models.GitRef, ref=body["ref"])

        @app.patch(REPO + "/git/refs/{ref:path}")
        def update_ref(ref: str, body: dict[str, Any]) -> dict[str, Any]:
            self.git("update-ref", f"refs/{ref}", body["sha"])
            return example(models.GitRef, ref=f"refs/{ref}")

        @app.get(REPO + "/pulls")
        def list_pulls(head: str) -> list[dict[str, Any]]:
            branch = head.split(":")[1]
            return [
                example(models.PullRequestSimple, number=number)
                for number, pull in enumerate(self.pull_requests, 1)
                if pull["head"] == branch
            ]

        @app.post(REPO + "/pulls", status_code=201)
        def create_pull(body: dict[str, Any]) -> dict[str, Any]:
            self.pull_requests.append(body)
            return example(models.PullRequest, number=len(self.pull_requests))

        @app.patch(REPO + "/pulls/{number}")
        def update_pull(number: int, body: dict[str, Any]) -> dict[str, Any]:
            self.pull_requests[number - 1].update(body)
            return example(models.PullRequest, number=number)

        @app.post(REPO + "/issues/{number}/comments", status_code=201)
        def comment_on_issue(number: int, body: dict[str, str]) -> dict[str, Any]:
            self.comments.append((f"#{number}", body["body"]))
            return example(models.IssueComment)

        @app.post(REPO + "/commits/{commit}/comments", status_code=201)
        def comment_on_commit(commit: str, body: dict[str, str]) -> dict[str, Any]:
            self.comments.append((commit, body["body"]))
            return example(models.CommitComment)

        @app.get("/app/hook/deliveries")
        def list_deliveries() -> list[dict[str, Any]]:
            return [
                example(
                    models.HookDeliveryItem,
                    id=number,
                    guid=delivery["guid"],
                    status_code=delivery["status_code"],
                )
                for number, delivery in reversed(list(enumerate(self.deliveries)))
            ]

        @app.get("/app/hook/deliveries/{number}")
        def read_delivery(number: int) -> dict[str, Any]:
            delivery = self.deliveries[number]
            return {"event": delivery["event"], "request": {"payload": delivery["payload"]}}

        return app


def example(model: type[BaseModel], **known: object) -> dict[str, Any]:
    """Fill every required field of a GitHub model, so that GitHubKit accepts the answer."""
    values = {
        field.alias or name: _example_value(field.annotation)
        for name, field in model.model_fields.items()
        if field.is_required()
    }
    return {**values, **known}


def _example_value(kind: Any) -> Any:  # noqa: ANN401
    options = get_args(kind)
    if get_origin(kind) is Literal:
        return options[0]
    if get_origin(kind) in (Union, UnionType):
        return None if type(None) in options else _example_value(options[0])
    if get_origin(kind) is list:
        return []
    if get_origin(kind) is not None:
        return _example_value(options[0])
    if isinstance(kind, type) and issubclass(kind, BaseModel):
        return example(kind)
    simple = {str: "", int: 0, bool: False, float: 0.0, datetime: "2026-01-01T00:00:00Z"}
    return simple.get(kind)
