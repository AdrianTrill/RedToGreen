"""The simplest way to use the model: one question with the log and the files it names."""

import io
import re
import tarfile
from collections import Counter
from collections.abc import Mapping
from math import log

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, ValidationError

from redtogreen.flow.budget import Meter, Spent
from redtogreen.flow.services import Services
from redtogreen.flow.state import Issue, Problem
from redtogreen.flow.text import excerpt, untrusted, with_line_endings_of
from redtogreen.gitrepo import GitError, GitRepo

MAX_LOG = 40_000
MAX_FILE = 20_000
MAX_FILES = 12
ENOUGH_FILES = 5
ATTEMPTS = 2
WORD = re.compile(r"[A-Za-z_]\w{3,}")
FILE_NAME = re.compile(r"[\w./-]+\.(?:py|pyi|toml|cfg|ini|txt|ya?ml|json|md|rst)\b")
WORK_FOLDER = re.compile(r"/home/runner/work/[^/]+/[^/]+/")

TASK = """\
You repair Python projects whose CI run failed. You see the failed commands, their logs and the
files that the logs mention. Answer by calling the Repair tool once, with the smallest change that
makes CI pass. Don't delete or skip tests, and don't change workflow files. This is your only
answer and you can't look at anything else, so always include the edits."""


ISSUE_TASK = """\
You solve issues of Python projects. You see an issue, the files that it mentions and those that
match it best. Answer by calling the Repair tool once, with the smallest change that solves the
issue. Don't delete or skip tests. This is your only answer and you can't look at anything else, so
always include the edits."""


class Edit(BaseModel):
    path: str
    old: str
    """Text that occurs exactly once in the file. Empty to create a new file."""
    new: str


class Repair(BaseModel):
    """Change the project so that CI passes."""

    explanation: str
    edits: list[Edit]


def ask_once(services: Services, repo: GitRepo, problems: list[Problem]) -> tuple[str, str, Spent]:
    """Return a patch, what the model said about it, and what it cost."""
    return _ask(services, repo, TASK, _question(repo, problems))


def ask_about_issue(services: Services, repo: GitRepo, issue: Issue) -> tuple[str, str, Spent]:
    """Issues often name no file, so the best matches are added. Otherwise it could only guess."""
    text = f"{issue.title}\n{issue.body}"
    files = dict(_mentioned_files(repo, text))
    for path, content in _best_matches(repo, text):
        if len(files) < ENOUGH_FILES:
            files.setdefault(path, content)
    parts = [untrusted("issue", excerpt(text, MAX_LOG)), *_shown(files)]
    return _ask(services, repo, ISSUE_TASK, "\n\n".join(parts))


def _ask(services: Services, repo: GitRepo, task: str, question: str) -> tuple[str, str, Spent]:
    """Ask the question, and ask it again if the model thinks until its limit without an answer."""
    meter = Meter(services.caps, services.prices, Spent())
    model = services.model.bind_tools([Repair])
    for _ in range(ATTEMPTS):
        answer = model.invoke([SystemMessage(task), HumanMessage(question)])
        if isinstance(answer, AIMessage):
            meter.record(answer)
        try:
            repair = Repair.model_validate(answer.tool_calls[0]["args"])
        except (AttributeError, IndexError, ValidationError):
            continue
        return _apply(repo, repair.edits), repair.explanation, meter.spent
    return "", "The model gave no usable answer.", meter.spent


def _question(repo: GitRepo, problems: list[Problem]) -> str:
    share = MAX_LOG // max(1, len(problems))
    parts: list[str] = []
    for problem in problems:
        parts.append(f"The step {problem.step.label!r} of the job {problem.job.id!r} failed.")
        parts.append(untrusted("command", problem.step.command or ""))
        parts.append(untrusted("ci-log", excerpt(problem.log, share)))
    logs = "\n".join(problem.log for problem in problems)
    return "\n\n".join([*parts, *_shown(dict(_mentioned_files(repo, logs)))])


def _shown(files: Mapping[str, str]) -> list[str]:
    return [
        f"File {path}:\n{untrusted('file', excerpt(content, MAX_FILE))}"
        for path, content in files.items()
    ]


def _best_matches(repo: GitRepo, text: str) -> list[tuple[str, str]]:
    """Return the Python files that share the most words with a text. Rare words count more."""
    wanted = set(WORD.findall(text))
    files: dict[str, str] = {}
    with tarfile.open(fileobj=io.BytesIO(repo.archive())) as archive:
        for entry in archive:
            content = archive.extractfile(entry) if entry.name.endswith(".py") else None
            if content:
                files[entry.name] = content.read().decode(errors="replace")
    shared = {path: wanted & set(WORD.findall(content)) for path, content in files.items()}
    spread = Counter(word for words in shared.values() for word in words)

    def score(path: str) -> float:
        return sum(log(len(files) / spread[word]) for word in shared[path])

    return [(path, files[path]) for path in sorted(files, key=score, reverse=True)]


def _mentioned_files(repo: GitRepo, log: str) -> list[tuple[str, str]]:
    """Return the project's files that a log names, those mentioned first come first.

    Many logs name files relative to a subfolder. Such a name counts if only one file fits it.
    """
    names = dict.fromkeys(
        name.removeprefix("./") for name in FILE_NAME.findall(WORK_FOLDER.sub("", log))
    )
    paths = repo.files()
    files: dict[str, str] = {}
    for name in names:
        fitting = [name] if name in paths else [path for path in paths if path.endswith(f"/{name}")]
        content = repo.find(fitting[0]) if len(fitting) == 1 else None
        if content is not None and len(files) < MAX_FILES:
            files[fitting[0]] = content
    return list(files.items())


def _apply(repo: GitRepo, edits: list[Edit]) -> str:
    """Turn the edits into a patch. An edit that doesn't fit is left out."""
    changed: dict[str, str] = {}
    for edit in edits:
        text = changed.get(edit.path) or repo.find(edit.path) or ""
        old, new = (with_line_endings_of(text, piece) for piece in (edit.old, edit.new))
        if not text and not old:
            changed[edit.path] = new
        elif old and text.count(old) == 1:
            changed[edit.path] = text.replace(old, new)
    try:
        tree = repo.replace(
            repo.original_tree, {path: text.encode() for path, text in changed.items()}
        )
    except GitError:
        return ""
    return repo.diff(tree)
