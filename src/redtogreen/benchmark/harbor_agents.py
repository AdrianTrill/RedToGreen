"""The systems of benchmark 2, as agents that Harbor can run."""

import asyncio
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import override

from harbor.agents.base import BaseAgent
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext
from pydantic import BaseModel

from redtogreen.benchmark.harbor_sandbox import HarborSandboxes
from redtogreen.benchmark.one_prompt import ask_about_issue
from redtogreen.flow.budget import Prices, Spent
from redtogreen.flow.graph import build_graph
from redtogreen.flow.model import connect
from redtogreen.flow.services import Services
from redtogreen.flow.state import Issue, Outcome, State
from redtogreen.sandbox import Sources
from redtogreen.settings import Settings

COMMIT = "start"


class Result(BaseModel):
    outcome: str
    spent: Spent


class _Agent(BaseAgent):
    """Copies the project out, works on it, and puts the result back into the container."""

    @override
    def version(self) -> str:
        return "0.1.0"

    @override
    async def setup(self, environment: BaseEnvironment) -> None:
        """Nothing is installed in the container. The agent runs on the host."""

    @override
    async def run(
        self, instruction: str, environment: BaseEnvironment, context: AgentContext
    ) -> None:
        loop = asyncio.get_running_loop()
        result = await asyncio.to_thread(self._work, instruction, environment, loop)
        context.n_input_tokens = result.spent.input_tokens
        context.n_output_tokens = result.spent.output_tokens
        context.cost_usd = result.spent.cost_usd
        context.metadata = result.model_dump()

    def _work(
        self, instruction: str, environment: BaseEnvironment, loop: asyncio.AbstractEventLoop
    ) -> Result:
        settings = Settings()
        sandboxes = HarborSandboxes(environment, loop)
        with tempfile.TemporaryDirectory() as folder:
            repo = sandboxes.copy_project(Path(folder) / f"{COMMIT}.git")
            services = Services(
                sandboxes=sandboxes,
                model=connect(settings),
                prices=Prices(input=settings.llm_input_price, output=settings.llm_output_price),
                caps=settings.caps,
                repos=Path(folder),
                ready_made=True,
            )
            tree, result = self.solve(services, Issue(number=0, title="", body=instruction))
            sandboxes.leave_behind(Sources(files=repo.archive(tree)))
        return result

    solve: Callable[[Services, Issue], tuple[str, Result]]


class RedToGreenAgent(_Agent):
    @staticmethod
    @override
    def name() -> str:
        return "redtogreen"

    def solve(self, services: Services, issue: Issue) -> tuple[str, Result]:
        """Write a failing test for the issue, then fix it, as the App does."""
        start = State(commit=COMMIT, issue=issue)
        state = State.model_validate(build_graph().invoke(start, context=services))
        fixed = state.outcome is Outcome.FIXED and state.verification is not None
        tree = state.verification.verdict.tree if fixed and state.verification else ""
        outcome = f"{state.outcome}: {state.note}".rstrip(": ")
        return tree, Result(outcome=outcome, spent=state.spent)


class OnePromptAgent(_Agent):
    @staticmethod
    @override
    def name() -> str:
        return "one-prompt"

    def solve(self, services: Services, issue: Issue) -> tuple[str, Result]:
        """Ask the model once, with the issue and the files that it names."""
        repo = services.repo(State(commit=COMMIT))
        patch, _, spent = ask_about_issue(services, repo, issue)
        outcome = "changed files" if patch else "changed nothing"
        return repo.apply(patch) if patch else "", Result(outcome=outcome, spent=spent)
