"""The project as the agent sees it: files to read and change, and commands to run.

Everything happens inside the sandbox. What the agent asks for is never opened on the host.
"""

import re
import shlex
from collections.abc import Callable
from pathlib import PurePosixPath

from redtogreen.checks.patch import WORKFLOWS
from redtogreen.flow.budget import Meter
from redtogreen.flow.text import excerpt, with_line_endings_of
from redtogreen.sandbox import Sandbox

MAX_LINES = 400
MAX_OUTPUT = 10_000
MAX_COMMAND_SECONDS = 300
PROJECT_FOLDER = re.compile(r"^/(workspace|testbed|app|repo)/")
DIFF = "git diff --no-renames --no-color --no-ext-diff --no-textconv --binary"

# Setup steps can change files too, for example by formatting them. A three-way merge applies only
# the agent's changes to the original. If both changed the same lines, the whole file is taken.
# "cp -p" keeps the date of the index. Without it, git misses changes made right after a checkout.
WRITE_PATCH = """
index=$(git rev-parse --git-dir)/index
cp -p "$index" "$index-patch"
final=$(export GIT_INDEX_FILE="$index-patch"; git add --update && git write-tree)
commit=$(git commit-tree -p {start} -m final "$final")
if git diff --quiet {original} {start}; then
    {diff} {original} "$final" > {file}
elif merged=$(git merge-tree --write-tree --merge-base={start} {original} "$commit"); then
    {diff} {original} "$(echo "$merged" | head -n 1)" > {file}
else
    git diff --name-only -z {start} "$final" | xargs -0 {diff} {original} "$final" -- > {file}
fi
"""
CONTINUE_FROM_PATCH = """
export GIT_INDEX_FILE=$(git rev-parse --git-dir)/index-patch
git read-tree {original}
git apply --cached {file}
earlier=$(git write-tree)
unset GIT_INDEX_FILE
changed="git diff --name-only -z --no-renames {original} $earlier"
$changed --diff-filter=d | xargs -0 -r git checkout --quiet "$earlier" --
$changed --diff-filter=D | xargs -0 -r git rm --quiet --force --
"""


class ToolInputError(Exception):
    """The agent asked for something impossible. The message tells it what to do instead."""


class Workbench:
    def __init__(
        self,
        sandbox: Sandbox,
        meter: Meter,
        patch: str = "",
        refuse: Callable[[str], str] | None = None,
    ) -> None:
        """Continue from an earlier patch, if there is one."""
        self._sandbox = sandbox
        self._meter = meter
        self._refuse = refuse
        self._patch_file = f"{sandbox.scratch}/patch"
        self._original = sandbox.run("git rev-parse HEAD").output.strip()
        sandbox.run("git add --update; git commit --quiet --allow-empty --message=start")
        self._start = sandbox.run("git rev-parse HEAD").output.strip()
        if patch:
            sandbox.upload(self._patch_file, patch.encode())
            self._run_script(CONTINUE_FROM_PATCH)

    @property
    def folder(self) -> str:
        return self._sandbox.workspace

    def read_file(self, path: str, first_line: int = 1) -> str:
        """Read a file with line numbers, 400 lines at a time. Start at first_line."""
        lines = self._load(path).splitlines()
        shown = lines[first_line - 1 : first_line - 1 + MAX_LINES]
        numbered = [f"{number:5} {line}" for number, line in enumerate(shown, first_line)]
        left = len(lines) - (first_line - 1 + len(shown))
        return "\n".join(numbered) + (f"\n({left} more lines)" if left > 0 else "")

    def search(self, pattern: str, folder: str = ".") -> str:
        """Search the project's files with a regular expression, as `git grep` does."""
        command = f"git grep -n -I -E -e {shlex.quote(pattern)} -- {_quoted(folder)} | head -n 80"
        return self._run(command) or "No matches."

    def replace_text(self, path: str, old: str, new: str) -> str:
        """Replace a piece of a file. `old` must match exactly and occur once."""
        _refuse_workflows(path)
        text = self._load(path)
        if not self._sandbox.run(f"git ls-files --error-unmatch -- {_quoted(path)}").passed:
            raise ToolInputError(
                f"{path} isn't part of the project, but was created by a command. So a change to "
                "it would be lost. Solve it in the project itself."
            )
        old, new = with_line_endings_of(text, old), with_line_endings_of(text, new)
        if text.count(old) != 1 or not old:
            raise ToolInputError(f"`old` occurs {text.count(old)} times in {path}, not once.")
        self._save(path, text.replace(old, new))
        return f"Changed {path}."

    def create_file(self, path: str, text: str) -> str:
        """Create a new file."""
        _refuse_workflows(path)
        if self._sandbox.run(f"test -e {_quoted(path)}").passed:
            raise ToolInputError(f"{path} already exists. Use replace_text.")
        self._save(path, text)
        self._sandbox.run(f"git add --intent-to-add --force -- {_quoted(path)}")
        return f"Created {path}."

    def run_command(self, command: str) -> str:
        """Run a shell command in the project folder. Only PyPI can be reached from here.

        Changes to existing files count as part of the fix, for example those of a formatter. New
        files only count if you make them with create_file.
        """
        reason = self._refuse(command) if self._refuse else ""
        if reason:
            raise ToolInputError(reason)
        return self._run(command)

    def patch(self) -> str:
        """Describe every change to files that existed before, and the files the agent created."""
        self._run_script(WRITE_PATCH)
        return _decode(self._sandbox.download(self._patch_file), "The patch")

    def _run_script(self, script: str) -> None:
        done = self._sandbox.run(
            script.format(
                original=self._original, start=self._start, diff=DIFF, file=self._patch_file
            )
        )
        if not done.passed:
            raise RuntimeError(f"The agent's changes can't be handled: {done.output}")

    def _run(self, command: str) -> str:
        self._meter.check_time()
        seconds = min(MAX_COMMAND_SECONDS, self._meter.seconds_left)
        result = self._sandbox.run(command, seconds=seconds)
        ending = "" if result.passed else f"\n(exit code {result.exit_code})"
        if result.timed_out:
            ending = f"\n(stopped after {result.seconds:.0f} seconds)"
        return excerpt(result.output, MAX_OUTPUT) + ending

    def _load(self, path: str) -> str:
        return _decode(self._sandbox.download(f"{self._sandbox.workspace}/{_inside(path)}"), path)

    def _save(self, path: str, text: str) -> None:
        saved = self._sandbox.upload(f"{self._sandbox.workspace}/{_inside(path)}", text.encode())
        if not saved.passed:
            raise ToolInputError(f"{path} can't be written: {saved.output.strip()}")


def _inside(path: str) -> str:
    """Return the path relative to the project, refusing any that lead out of it."""
    clean = PurePosixPath(PROJECT_FOLDER.sub("", path))
    if clean.is_absolute() or ".." in clean.parts:
        raise ToolInputError(f"{path} is outside the project.")
    return str(clean)


def _quoted(path: str) -> str:
    return shlex.quote(_inside(path))


def _refuse_workflows(path: str) -> None:
    if _inside(path).startswith(WORKFLOWS):
        raise ToolInputError(
            "Workflow files can't be changed. If the fix needs it, describe the change in the "
            "workflow_suggestion of finish."
        )


def _decode(content: bytes | None, name: str) -> str:
    if content is None:
        raise ToolInputError(f"{name} doesn't exist or isn't a readable file.")
    try:
        return content.decode()
    except UnicodeDecodeError:
        raise ToolInputError(f"{name} isn't UTF-8 text.") from None
