"""The baseline without AI: runs the project's own formatters and linters so that they fix files."""

import re

from redtogreen.flow.budget import Meter, Prices, Spent
from redtogreen.flow.hooks import with_hooks
from redtogreen.flow.job import run_step
from redtogreen.flow.nodes import Services
from redtogreen.flow.state import Problem
from redtogreen.flow.workbench import Workbench
from redtogreen.gitrepo import ORIGINAL, GitError, GitRepo
from redtogreen.sandbox import Limits, Sandbox, open_sandbox

# How to turn a command that only checks into one that also fixes.
FIXERS = [
    (re.compile(r"\bblack\b"), [r"\s--(check|diff)\b"], ""),
    (re.compile(r"\bisort\b"), [r"\s--(check-only|check|diff)\b", r"\s-c\b"], ""),
    (re.compile(r"\bruff\s+format\b"), [r"\s--(check|diff)\b"], ""),
    (re.compile(r"\bruff\b(?!\s+format)"), [r"\s--(no-fix|diff)\b"], " --fix"),
    (re.compile(r"\byapf\b"), [r"\s(--diff|-d)\b"], " --in-place"),
    (re.compile(r"\bautopep8\b"), [r"\s(--diff|-d)\b"], " --in-place"),
    (re.compile(r"\bautoflake\b"), [r"\s(--check(-diff)?|-c|-cd)\b"], " --in-place"),
    (re.compile(r"\bdocformatter\b"), [r"\s(--check|-c)\b"], " --in-place"),
    (re.compile(r"\bpre-commit\s+run\b"), [], ""),
]
CONFIGURED = {
    "[tool.isort]": "isort .",
    "[tool.black]": "black .",
    "[tool.ruff": "ruff check --fix .; ruff format .",
}


def run_formatters(
    services: Services, repo: GitRepo, problems: list[Problem], limits: Limits
) -> tuple[str, Spent]:
    """Run the fixing version of every failed command, and return the changes as a patch."""
    meter = Meter(services.caps, Prices(input=0, output=0), Spent())
    if not problems:
        return "", meter.spent
    python = problems[0].job.python
    sources = with_hooks(repo, ORIGINAL, services.hooks)
    with open_sandbox(services.docker, sources, python=python, limits=limits) as sandbox:
        for problem in problems:
            for step in problem.job.steps:
                if step.command is not None and step.number < problem.step.number:
                    run_step(sandbox, step, limits.command_seconds)
        bench = Workbench(sandbox, meter)
        for problem in problems:
            _fix_with_tools(sandbox, repo, problem)
        return bench.patch(), meter.spent


def _fix_with_tools(sandbox: Sandbox, repo: GitRepo, problem: Problem) -> None:
    steps = [step for step in problem.job.steps if step.number >= problem.step.number]
    commands = [(step, fixed) for step in steps for fixed in fixing_commands(step.command or "")]
    for step, command in commands:
        sandbox.run(command, env=step.env, folder=f"/workspace/{step.folder}")
    if not commands:
        for command in _configured_tools(repo):
            sandbox.run(command)


def fixing_commands(script: str) -> list[str]:
    """Rewrite the lines of a script that call a known tool, so that it fixes what it finds."""
    commands: list[str] = []
    for line in script.replace("\\\n", " ").splitlines():
        for tool, checking, option in FIXERS:
            if tool.search(line) and "install" not in line:
                for pattern in checking:
                    line = re.sub(pattern, "", line)
                commands.append(line.strip() + ("" if option.strip() in line.split() else option))
                break
    return commands


def _configured_tools(repo: GitRepo) -> list[str]:
    """Fall back to the tools that pyproject.toml configures, for example if CI calls `make`."""
    try:
        settings = repo.read("pyproject.toml")
    except GitError:
        return []
    return [command for section, command in CONFIGURED.items() if section in settings]
