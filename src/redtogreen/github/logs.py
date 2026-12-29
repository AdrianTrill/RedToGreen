"""Reads the log of a CI job.

A log is untrusted: whatever runs in CI can print anything. So it is only used to find out which
of the steps in the workflow file failed. The command itself always comes from that file.
"""

import re
from difflib import SequenceMatcher

from redtogreen.github.expressions import could_be
from redtogreen.github.workflow import RunnableJob, RunnableStep

ESCAPE_CODES = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
# A log can start with a byte order mark, sometimes in the wrong encoding.
TIMESTAMPS = re.compile(r"^(?:\ufeff|ï»¿)?\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z ?", re.MULTILINE)
FAILED = re.compile(
    r"^##\[error\](?:Process completed with exit code|The operation was canceled)", re.M
)
ANY_ERROR = re.compile(r"^##\[error\]", re.MULTILINE)
STEP_START = re.compile(r"^##\[group\]Run (.*)$", re.MULTILINE)


def clean_log(log: str) -> str:
    """Remove the colors and timestamps that GitHub adds to every line."""
    return TIMESTAMPS.sub("", ESCAPE_CODES.sub("", log)).replace("\r\n", "\n")


def until_failure(log: str) -> str:
    """Return the cleaned log up to the line that reports the failure."""
    log = clean_log(log)
    end = FAILED.search(log) or ANY_ERROR.search(log)
    return log[: end.end()] if end else log


def failed_step(log: str, job: RunnableJob) -> tuple[RunnableStep, str] | None:
    """Return the step of this job that failed, together with its part of the cleaned log."""
    log = clean_log(log)
    end = FAILED.search(log) or ANY_ERROR.search(log)
    if end is None:
        return None
    error_line = log[end.start() :].split("\n")[0]
    unknown_script = False
    for start in reversed(list(STEP_START.finditer(log, 0, end.start()))):
        part = log[start.start() : end.start()]
        step = _find_step(job, start[1].strip(), part)
        if step:
            # A script that isn't in the job can only come from an action. Otherwise, the step
            # that failed looks different in the workflow file, and it isn't this earlier one.
            return None if unknown_script and step.action is None else (step, part + error_line)
        unknown_script = unknown_script or "\nshell: " in part.partition("##[endgroup]")[0]
    return None


def _find_step(job: RunnableJob, title: str, part: str) -> RunnableStep | None:
    """Find the step that a part of a log belongs to.

    GitHub names a step after its first line, which several steps can share, for example to
    activate an environment. But it also prints the whole script, so the most similar one wins.
    Some scripts contain values that only CI knows, so they are compared without those.
    """
    printed = part.partition("\nshell: ")[0].splitlines()[1:]

    def similarity(step: RunnableStep) -> float:
        script = (step.command or "").strip().splitlines()
        return SequenceMatcher(None, script, printed).ratio()

    named = [step for step in job.steps if title in {step.action, step.first_line} - {None, ""}]
    if not named:
        script = "\n".join(printed).strip()
        named = [step for step in [*job.steps, *job.skipped] if could_be(script, step.script)]
    return max(named, key=similarity, default=None)
