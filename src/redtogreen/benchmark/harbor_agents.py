"""The systems of benchmark 2, as agents that Harbor can run."""

import asyncio
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import override

import docker
from harbor.agents.base import BaseAgent
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

from redtogreen.benchmark.attempt import Solution
from redtogreen.benchmark.harbor_sandbox import HarborSandboxes
from redtogreen.benchmark.one_prompt import ask_about_issue
from redtogreen.benchmark.own_package import asks_for, package_names, refusal
from redtogreen.checks.patch import check_patch
from redtogreen.flow.budget import Prices
from redtogreen.flow.graph import build_graph
from redtogreen.flow.model import connect
from redtogreen.flow.services import Services
from redtogreen.flow.state import Issue, Outcome, State
from redtogreen.sandbox import Sources
from redtogreen.sandbox.network import behind_proxy
from redtogreen.settings import Settings

COMMIT = "start"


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
        solution = await asyncio.to_thread(self._work, instruction, environment, loop)
        context.n_input_tokens = solution.spent.input_tokens
        context.n_output_tokens = solution.spent.output_tokens
        context.cost_usd = solution.spent.cost_usd
        context.metadata = solution.model_dump(mode="json")

    def _work(
        self, instruction: str, environment: BaseEnvironment, loop: asyncio.AbstractEventLoop
    ) -> Solution:
        """Let the system work without internet access, because the real fix is online."""
        settings = Settings()
        sandboxes = HarborSandboxes(environment, loop)
        client = docker.from_env()
        container = client.containers.get(sandboxes.container)
        with behind_proxy(client, container), tempfile.TemporaryDirectory() as folder:
            repo = sandboxes.copy_project(Path(folder) / f"{COMMIT}.git")
            names = package_names(repo, sandboxes.project)
            services = Services(
                sandboxes=sandboxes,
                model=connect(settings),
                prices=Prices(input=settings.llm_input_price, output=settings.llm_output_price),
                caps=settings.caps,
                repos=Path(folder),
                ready_made=True,
                refuse=refusal(names),
            )
            tree, solution = self.solve(services, Issue(number=0, title="", body=instruction))
            sandboxes.leave_behind(Sources(files=repo.archive(tree)))
        ran = sandboxes.commands
        solution.downloaded_itself = any(asks_for(names, command) for command in ran)
        return solution

    solve: Callable[[Services, Issue], tuple[str, Solution]]


class RedToGreenAgent(_Agent):
    @staticmethod
    @override
    def name() -> str:
        return "redtogreen"

    def solve(self, services: Services, issue: Issue) -> tuple[str, Solution]:
        """Write a failing test for the issue, then fix it, as the App does."""
        start = State(commit=COMMIT, issue=issue)
        state = State.model_validate(build_graph().invoke(start, context=services))
        (self.logs_dir / "state.json").write_text(state.model_dump_json())
        solution = Solution(
            outcome=f"{state.outcome}: {state.note}".rstrip(": "), spent=state.spent
        )
        if state.outcome is not Outcome.FIXED or state.verification is None:
            return "", solution
        tree = state.verification.verdict.tree
        solution.patch = services.repo(start).diff(tree)
        return tree, solution


class OnePromptAgent(_Agent):
    @staticmethod
    @override
    def name() -> str:
        return "one-prompt"

    def solve(self, services: Services, issue: Issue) -> tuple[str, Solution]:
        """Ask the model once, with the issue and the files that it names."""
        repo = services.repo(State(commit=COMMIT))
        patch, explanation, spent = ask_about_issue(services, repo, issue)
        solution = Solution(outcome=explanation, patch=patch, spent=spent)
        if not patch:
            return "", solution
        solution.broken_rules = check_patch(repo, patch).rejections
        return repo.apply(patch), solution
