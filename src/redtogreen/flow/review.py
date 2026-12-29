"""Has the model look at a finished change once more, as a second pair of eyes.

It doesn't get to see how the author explained the change, because that could talk it into agreeing.
Its opinion is meant for the person who decides. It can't merge anything.
"""

from redtogreen.flow import prompts
from redtogreen.flow.agent import work_on_review
from redtogreen.flow.budget import Meter
from redtogreen.flow.hooks import with_hooks
from redtogreen.flow.job import run_step
from redtogreen.flow.services import Services, limits_for
from redtogreen.flow.state import Review, State
from redtogreen.flow.workbench import Workbench

MAX_FILES = 200_000


def review(state: State, services: Services, meter: Meter) -> Review | None:
    """Return what the model thinks of the change, or None if it doesn't come to a conclusion.

    It works in a sandbox of its own that already holds the change, so it can try things out.
    """
    if state.verification is None:
        return None
    meter.check()
    repo, verdict = services.repo(state), state.verification.verdict
    files: dict[str, str] = {}
    room = MAX_FILES
    for change in repo.changed_files(verdict.tree):
        before = repo.find(change.path)
        if before is not None and len(before) <= room:
            files[change.path] = before
            room -= len(before)
    task = prompts.review_task(state.fixable, state.issue, files, verdict.patch)
    limits = limits_for(meter)
    sources = with_hooks(repo, verdict.tree, services.cache)
    python = state.fixable[0].job.python
    with services.sandboxes.open(sources, python=python, limits=limits) as sandbox:
        for problem in state.fixable:
            for step in problem.job.preparation(before=problem.step.number):
                run_step(sandbox, step, limits.command_seconds)
        bench = Workbench(sandbox, meter, refuse=services.refuse)
        return work_on_review(services.model, meter, bench, task)
