"""The real check: runs a project's own workflow on GitHub and tells whether it passes.

It follows the rules of CI-REPAIR-BENCH: the branch holds only the workflow that failed, which
starts on every push, and a fix counts if the whole run succeeds.
"""

import re
from enum import StrEnum
from pathlib import Path

from redtogreen.benchmark.ci_cases import Case
from redtogreen.benchmark.forks import Forks
from redtogreen.github.workflow import FOLDER
from redtogreen.gitrepo import GitRepo

TRIGGERS = re.compile(
    r"^(?P<quote>['\"]?)on(?P=quote)[ \t]*:.*\n(?:(?:[ \t]+.*|[ \t]*|#.*|-.*)\n)*", re.MULTILINE
)
CALLED_WORKFLOW = re.compile(r"\.github/workflows/([\w.-]+\.ya?ml)")


class Conclusion(StrEnum):
    PASSED = "passed"
    FAILED = "failed"
    RUNNING = "running"


class Judge:
    def __init__(self, forks: Forks, folder: Path) -> None:
        self._forks = forks
        self._folder = folder

    def start(self, case: Case, label: str, commit: str, patch: str = "") -> str:
        """Push a commit of the project, with or without a patch, and return what CI runs on."""
        project = self._forks.project(case.owner, case.name)
        repo = GitRepo.open(self._folder / f"{commit}.git", case.url, commit)
        given = case.starting_point(repo)
        tree = GitRepo(repo.path, given).apply(patch) if patch else given
        tree = keep_one_workflow(repo, tree, case.workflow_path, case.workflow)
        return project.push(repo, tree, commit, f"case-{case.id}/{label}", f"Case {case.id}")

    def conclusion(self, case: Case, pushed: str) -> Conclusion:
        status = self._forks.project(case.owner, case.name).ci_status(pushed)
        if status is None:
            return Conclusion.RUNNING
        return Conclusion.PASSED if status[0] else Conclusion.FAILED

    def failed_logs(self, case: Case, pushed: str) -> dict[str, str]:
        """Return the logs of the jobs that failed, by the name GitHub shows."""
        project = self._forks.project(case.owner, case.name)
        status = project.ci_status(pushed)
        failed_runs = status[1] if status else []
        return {name: log for run in failed_runs for name, log in project.failed_logs(run).items()}

    def give_up(self, case: Case, pushed: str) -> None:
        """Stop a run that takes too long, so that it doesn't block the others."""
        self._forks.project(case.owner, case.name).cancel_ci(pushed)


def keep_one_workflow(repo: GitRepo, tree: str, path: str, text: str) -> str:
    """Leave only the workflow that failed and those it calls, and start it on every push."""
    called = {f"{FOLDER}{name}" for name in CALLED_WORKFLOW.findall(text)}
    files: dict[str, bytes | None] = {
        other: None
        for other in repo.list_folder(FOLDER, tree)
        if other.endswith((".yml", ".yaml", "actions.lock")) and other not in called
    }
    return repo.replace(tree, {**files, path: start_on_push(text).encode()})


def start_on_push(workflow: str) -> str:
    """Replace the triggers and leave every other line as it is."""
    changed, count = TRIGGERS.subn("on: push\n", f"{workflow.rstrip()}\n", count=1)
    if count == 0:
        raise ValueError("The workflow has no triggers")
    return changed
