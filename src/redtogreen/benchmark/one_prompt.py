"""The simplest way to use the model: one question with the log and the files it names."""

import io
import re
import tarfile
from collections import Counter
from collections.abc import Iterable, Iterator, Mapping
from itertools import chain, zip_longest
from math import log

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, ConfigDict, ValidationError

from redtogreen.flow.budget import Meter, Spent
from redtogreen.flow.services import Services
from redtogreen.flow.state import Issue, Problem
from redtogreen.flow.text import excerpt, untrusted, with_line_endings_of
from redtogreen.github.logs import until_failure
from redtogreen.gitrepo import GitError, GitRepo

MAX_LOG = 100_000
MEMORY = 500_000
"""Characters that the model can read. After that, it still has room for its longest answer."""
ATTEMPTS = 2
WORD = re.compile(r"[A-Za-z_]\w{3,}")
FILE_NAME = re.compile(r"[\w./-]+\.(?:py|pyi|toml|cfg|ini|txt|ya?ml|json|md|rst)\b")
WORK_FOLDER = re.compile(r"/home/runner/work/[^/]+/[^/]+/")

TASK = """\
You repair Python projects whose CI run failed. You see the files that the logs mention, then the
failed commands and their logs. Answer by calling the Repair tool once, with the smallest change
that makes CI pass. Don't delete or skip tests, and don't change workflow files. This is your only
answer and you can't look at anything else, so always include the edits."""


ISSUE_TASK = """\
You solve issues of Python projects. You see files of the project, then an issue. The files that
match it best come last. Answer by calling the Repair tool once, with the smallest change that
solves the issue. Don't delete or skip tests. This is your only answer and you can't look at
anything else, so always include the edits."""


class Edit(BaseModel):
    model_config = ConfigDict(use_attribute_docstrings=True)

    path: str
    old: str
    """Text that occurs exactly once in the file. Empty to create a new file."""
    new: str


class Repair(BaseModel):
    """Change the project so that CI passes."""

    explanation: str
    edits: list[Edit]


def ask_once(
    services: Services, repo: GitRepo, problems: list[Problem], logs: Mapping[str, str]
) -> tuple[str, str, Spent]:
    """Return a patch, what the model said about it, and what it cost.

    `logs` are the complete logs of the failed jobs, in case nobody knows which step failed.
    """
    return _ask(services, repo, TASK, _question(repo, problems, logs))


def ask_about_issue(services: Services, repo: GitRepo, issue: Issue) -> tuple[str, str, Spent]:
    """Issues often name no file, so the best matches are added. Otherwise it could only guess."""
    text = f"{issue.title}\n{issue.body}"
    files = chain(_mentioned_files(repo, [text]), _best_matches(repo, text))
    question = _with_files(files, untrusted("issue", excerpt(text, MAX_LOG)))
    return _ask(services, repo, ISSUE_TASK, question)


def _ask(services: Services, repo: GitRepo, task: str, question: str) -> tuple[str, str, Spent]:
    """Ask the question, and ask it again if the answer can't be used."""
    meter = Meter(services.caps, services.prices, Spent())
    model = services.model.bind_tools([Repair])
    said = "The model gave no usable answer."
    for _ in range(ATTEMPTS):
        answer = model.invoke([SystemMessage(task), HumanMessage(question)])
        if isinstance(answer, AIMessage):
            meter.record(answer)
        try:
            repair = Repair.model_validate(answer.tool_calls[0]["args"])
        except (AttributeError, IndexError, ValidationError):
            continue
        patch = _apply(repo, repair.edits)
        if patch:
            return patch, repair.explanation, meter.spent
        said = f"Its changes don't fit the files. {repair.explanation}"
    return "", said, meter.spent


def _question(repo: GitRepo, problems: list[Problem], logs: Mapping[str, str]) -> str:
    failures = [(_describe(problem), problem.log) for problem in problems] or [
        (f"The job {name!r} failed.", until_failure(log)) for name, log in logs.items()
    ]
    share = MAX_LOG // max(1, len(failures))
    parts = [f"{what}\n\n{untrusted('ci-log', excerpt(log, share))}" for what, log in failures]
    files = _mentioned_files(repo, [log for _, log in failures])
    return _with_files(files, "\n\n".join(parts))


def _describe(problem: Problem) -> str:
    command = untrusted("command", problem.step.command or "")
    return f"The step {problem.step.label!r} of the job {problem.job.id!r} failed.\n\n{command}"


def _with_files(files: Iterable[tuple[str, str]], question: str) -> str:
    """Put whole files in front of a question, as many as fit. The best ones are closest to it."""
    room = MEMORY - len(question)
    shown: dict[str, str] = {}
    for path, content in files:
        if path not in shown and len(content) <= room:
            shown[path] = f"File {path}:\n{untrusted('file', content)}"
            room -= len(content)
    return "\n\n".join([*reversed(shown.values()), question])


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


def _mentioned_files(repo: GitRepo, texts: list[str]) -> Iterator[tuple[str, str]]:
    """Return the project's files that the texts name. Those at the end of a log come first,
    because that is where the errors are.

    Many logs name files relative to a subfolder. Such a name counts if only one file fits it.
    """
    names = [reversed(FILE_NAME.findall(WORK_FOLDER.sub("", text))) for text in texts]
    paths = repo.files()
    for mentioned in dict.fromkeys(chain.from_iterable(zip_longest(*names, fillvalue=""))):
        name = mentioned.removeprefix("./")
        fitting = [name] if name in paths else [path for path in paths if path.endswith(f"/{name}")]
        content = repo.find(fitting[0]) if len(fitting) == 1 else None
        if content is not None:
            yield fitting[0], content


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
