"""One repository on GitHub, as far as RedToGreen's App may read and change it."""

import base64
from typing import Any

from githubkit import GitHub
from githubkit.exception import RequestFailed
from githubkit_schemas.latest.types import ReposOwnerRepoGitTreesPostBodyPropTreeItemsType

from redtogreen.gitrepo import GitRepo

NOT_A_FAILURE = {"success", "skipped", "neutral"}
MISSING = 404
REFUSED = 422


class TreeMismatchError(Exception):
    """GitHub would store something other than what was tested."""


class Project:
    def __init__(self, github: GitHub[Any], repository: str) -> None:
        # GitHubKit forgets a client that nobody holds on to, even while `rest` is in use.
        self._github = github
        self._owner, self._name = repository.split("/")

    def newest_commit(self, branch: str) -> str | None:
        """Return the commit that a branch points to, or None if the branch is gone."""
        try:
            found = self._github.rest.repos.get_branch(self._owner, self._name, branch)
        except RequestFailed as error:
            if error.response.status_code == MISSING:
                return None
            raise
        return found.parsed_data.commit.sha

    def failed_logs(self, run: int) -> dict[str, str]:
        """Return the logs of all failed jobs, by the name that GitHub shows."""
        answer = self._github.rest.actions.list_jobs_for_workflow_run(
            self._owner, self._name, run, filter_="latest", per_page=100
        )
        # A step can be "pending", which GitHub's own description of its API doesn't mention.
        jobs = answer.json()["jobs"]
        return {job["name"]: self._log(job["id"]) for job in jobs if job["conclusion"] == "failure"}

    def ci_status(self, commit: str) -> tuple[bool, list[int]] | None:
        """Return whether CI passed and which runs failed, or None if it isn't finished."""
        runs = self._github.rest.actions.list_workflow_runs_for_repo(
            self._owner, self._name, head_sha=commit, per_page=100
        ).parsed_data.workflow_runs
        if not runs or any(run.status != "completed" for run in runs):
            return None
        failed = [run.id for run in runs if run.conclusion not in NOT_A_FAILURE]
        return not failed, failed

    def ci_has_started(self, commit: str) -> bool:
        runs = self._github.rest.actions.list_workflow_runs_for_repo(
            self._owner, self._name, head_sha=commit, per_page=1
        ).parsed_data
        return runs.total_count > 0

    def cancel_ci(self, commit: str) -> None:
        actions = self._github.rest.actions
        runs = actions.list_workflow_runs_for_repo(
            self._owner, self._name, head_sha=commit, per_page=100
        ).parsed_data.workflow_runs
        for run in runs:
            if run.status != "completed":
                actions.cancel_workflow_run(self._owner, self._name, run.id)

    def push(self, repo: GitRepo, tree: str, parent: str, branch: str, message: str) -> str:
        """Commit a tested tree on top of `parent` and point the branch at it.

        GitHub computes the ID of the new tree on its own. If it is the ID of the tree that passed
        the checks, every byte in the pull request is a byte that was tested.
        """
        git = self._github.rest.git
        entries: list[ReposOwnerRepoGitTreesPostBodyPropTreeItemsType] = []
        for change in repo.changed_files(tree):
            if change.content is not None:
                git.create_blob(
                    self._owner,
                    self._name,
                    data={
                        "content": base64.b64encode(change.content).decode(),
                        "encoding": "base64",
                    },
                )
            entries.append(
                {"path": change.path, "mode": change.mode, "type": "blob", "sha": change.blob}
            )
        created = git.create_tree(
            self._owner, self._name, data={"base_tree": repo.original_tree, "tree": entries}
        ).parsed_data
        if created.sha != tree:
            raise TreeMismatchError(f"GitHub has {created.sha}, but {tree} was tested")
        commit = git.create_commit(
            self._owner,
            self._name,
            data={"message": message, "tree": tree, "parents": [parent]},
        ).parsed_data.sha
        self._point(branch, commit)
        return commit

    def open_draft(self, branch: str, base: str, title: str, body: str) -> int:
        """Open a draft pull request, or update the one this branch already has."""
        pulls = self._github.rest.pulls
        existing = pulls.list(
            self._owner, self._name, head=f"{self._owner}:{branch}", state="open"
        ).parsed_data
        if existing:
            number = existing[0].number
            pulls.update(self._owner, self._name, number, data={"title": title, "body": body})
            return number
        return pulls.create(
            self._owner,
            self._name,
            data={"title": title, "body": body, "head": branch, "base": base, "draft": True},
        ).parsed_data.number

    def comment(self, body: str, thread: int | None, commit: str) -> None:
        """Comment on an issue or pull request, or on the commit if there is none."""
        if thread:
            self._github.rest.issues.create_comment(
                self._owner, self._name, thread, data={"body": body}
            )
        else:
            self._github.rest.repos.create_commit_comment(
                self._owner, self._name, commit, data={"body": body}
            )

    def _log(self, job: int) -> str:
        try:
            response = self._github.rest.actions.download_job_logs_for_workflow_run(
                self._owner, self._name, job
            )
        except RequestFailed as error:
            if error.response.status_code == MISSING:
                return ""
            raise
        return response.content.decode(errors="replace")

    def _point(self, branch: str, commit: str) -> None:
        """Create the branch, or move it if an interrupted run already created it."""
        git = self._github.rest.git
        try:
            git.create_ref(
                self._owner, self._name, data={"ref": f"refs/heads/{branch}", "sha": commit}
            )
        except RequestFailed as error:
            if error.response.status_code != REFUSED:
                raise
            git.update_ref(
                self._owner, self._name, f"heads/{branch}", data={"sha": commit, "force": True}
            )
