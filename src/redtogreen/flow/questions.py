"""Fixes a failure by asking short questions, for models that are too small to work as an agent.

An agent needs many steps and has to keep track of them. Here, plain code picks what the model gets
to see, and the model only has to answer one question at a time.
"""

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from redtogreen.flow import prompts
from redtogreen.flow.budget import Meter
from redtogreen.flow.edits import EditError, apply_edits, read_edits, read_explanation
from redtogreen.flow.focus import find_excerpts
from redtogreen.flow.state import Problem, Proposal, Verification
from redtogreen.gitrepo import GitRepo

ATTEMPTS = 2
ROOM_FOR_FILES = 10_000
"""Characters. With the log, a question stays below about 5,000 tokens."""


def ask_for_fix(
    model: BaseChatModel,
    meter: Meter,
    repo: GitRepo,
    problems: list[Problem],
    rejected: tuple[Proposal, Verification] | None = None,
) -> Proposal:
    """Return a patch and the reason for it. `rejected` is the last attempt, if there was one."""
    log = "\n".join(problem.log for problem in problems)
    excerpts = find_excerpts(repo, log, ROOM_FOR_FILES)
    question = prompts.short_question(problems, [str(excerpt) for excerpt in excerpts], rejected)
    messages = [SystemMessage(prompts.ANSWER_SHORTLY), HumanMessage(question)]
    said = ""
    for _ in range(ATTEMPTS):
        meter.check()
        answer = model.invoke(messages)
        if isinstance(answer, AIMessage):
            meter.record(answer)
        text = answer.text
        said = read_explanation(text) or said
        try:
            tree = apply_edits(repo, read_edits(text))
        except EditError as error:
            messages = [
                *messages[:2],
                answer,
                HumanMessage(f"{error} Answer again, with all edits."),
            ]
            continue
        return Proposal(patch=repo.diff(tree), explanation=said)
    return Proposal(patch="", explanation=said)
