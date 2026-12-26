"""Writes results to GitHub."""

from redtogreen.flow.report import write_report, write_title
from redtogreen.flow.state import Origin, PullRequest, State
from redtogreen.github.project import Project
from redtogreen.gitrepo import GitRepo


class GitHubPublisher:
    def __init__(self, project: Project, repo: GitRepo) -> None:
        self._project = project
        self._repo = repo

    def publish(self, state: State) -> PullRequest:
        """Open a draft pull request, or add another commit to the one that is open."""
        origin = _origin(state)
        if state.verification is None:
            raise RuntimeError("Only a verified fix can be published")
        title = write_title(state)
        parent = state.pull_request.commit if state.pull_request else state.commit
        commit = self._project.push(
            self._repo, state.verification.verdict.tree, parent, origin.fix_branch, title
        )
        number = self._project.open_draft(
            origin.fix_branch, origin.branch, title, write_report(state)
        )
        return PullRequest(number=number, commit=commit)

    def comment(self, state: State) -> None:
        """Explain the outcome where the failure happened, or on the open pull request."""
        opened = state.pull_request.number if state.pull_request else None
        self._project.comment(
            write_report(state), opened or _origin(state).pull_request, state.commit
        )


def _origin(state: State) -> Origin:
    if state.origin is None:
        raise RuntimeError("This run didn't come from GitHub")
    return state.origin
