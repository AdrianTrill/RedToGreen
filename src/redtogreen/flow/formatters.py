"""The baseline without AI: runs the project's own formatters and linters so that they fix files."""

import re

from redtogreen.checks.patch import WORKFLOWS
from redtogreen.flow.budget import Meter, Prices, Spent
from redtogreen.flow.hooks import CONFIG, with_hooks
from redtogreen.flow.job import run_step
from redtogreen.flow.services import Services
from redtogreen.flow.state import Problem
from redtogreen.flow.workbench import Workbench
from redtogreen.github.workflow import DEFAULT_PYTHON
from redtogreen.gitrepo import GitRepo
from redtogreen.sandbox import Limits, Sandbox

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
    (re.compile(r"\btypos\b"), [r"\s--diff\b"], " --write-changes"),
    (re.compile(r"\bcodespell\b"), [], " --write-changes"),
    (re.compile(r"\bpre-commit\s+run\b"), [], ""),
]
TOOL = re.compile(
    r"\b(black|isort|ruff|yapf|autopep8|autoflake|docformatter|typos|codespell|pre-commit)\b"
)
COMMAND_NOT_FOUND = 127
CONFIGURED = {
    "[tool.isort]": ("isort", "isort ."),
    "[tool.black]": ("black", "black ."),
    "[tool.ruff": ("ruff", "ruff check --fix .; ruff format ."),
}


def run_formatters(
    services: Services, repo: GitRepo, problems: list[Problem], limits: Limits
) -> tuple[str, Spent]:
    """Run the fixing version of every failed command, and return the changes as a patch."""
    meter = Meter(services.caps, Prices(input=0, output=0), Spent())
    python = problems[0].job.python if problems else DEFAULT_PYTHON
    sources = with_hooks(repo, repo.original_tree, services.cache)
    with services.sandboxes.open(sources, python=python, limits=limits) as sandbox:
        for problem in problems:
            for step in problem.job.preparation(before=problem.step.number):
                run_step(sandbox, step, limits.command_seconds)
        bench = Workbench(sandbox, meter)
        known = [_fix_with_tools(sandbox, problem) for problem in problems]
        if not known or not all(known):
            for command in configured_tools(repo):
                sandbox.run(command)
        # Some tools tidy up workflow files too. No system may change them.
        sandbox.run(f"git checkout --quiet HEAD -- {WORKFLOWS}")
        return bench.patch(), meter.spent


def _fix_with_tools(sandbox: Sandbox, problem: Problem) -> bool:
    """Fix what the failed step and those after it complain about. False if they use no known tool.

    Each step first runs as it is, because it may also install the tool that it uses. The failed
    one may even fix files itself, for example if `make check` calls pre-commit.
    """
    known = False
    for step in problem.job.steps:
        if step.command is None or step.number < problem.step.number:
            continue
        commands = fixing_commands(step.command)
        known = known or bool(commands)
        failed = step.number == problem.step.number and not step.runs_tests
        for command in [step.command, *commands] if commands or failed else []:
            result = sandbox.run(command, env=step.env, folder=step.folder)
            if result.exit_code == COMMAND_NOT_FOUND and (tool := TOOL.search(command)):
                sandbox.run(f"pip install {tool[0]}")
                sandbox.run(command, env=step.env, folder=step.folder)
    return known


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


def configured_tools(repo: GitRepo) -> list[str]:
    """Fall back to the tools that the project configures, for example if CI calls `make`."""
    if repo.find(CONFIG) is not None:
        return ["pip install pre-commit", "pre-commit run --all-files"]
    settings = repo.find("pyproject.toml") or ""
    return [
        f"command -v {tool} || pip install {tool}; {command}"
        for section, (tool, command) in CONFIGURED.items()
        if section in settings
    ]
