"""Reads CI-REPAIR-BENCH and keeps the answers away from everything that looks for a fix.

`load_cases` returns what the agents may see. `load_answers` is only for checking which cases are
usable and for writing the report.
"""

import hashlib
import json
from collections.abc import Mapping
from pathlib import Path
from urllib.request import urlretrieve

import pyarrow.parquet as parquet
from pydantic import BaseModel, ConfigDict

from redtogreen.gitrepo import GitRepo

REVISION = "62285dcd8a67ee7d1c8c1253f70e9a25a12b3aea"
SOURCE = (
    "https://huggingface.co/datasets/ci-benchmark-user/ci-repair-bench/resolve/"
    f"{REVISION}/ci_repair_dataset.parquet"
)
SHA256 = "45cf96a8c3618bf4e138cf9440e027f6749ad5057bb59ab66ae0173611092885"
VISIBLE = ["id", "repo_owner", "repo_name", "sha_fail", "workflow_path", "workflow", "logs"]
ANSWERS = ["id", "sha_success", "failure_types"]
STYLE_FAILURES = {"Code Formatting", "Linting"}


def download(file: Path) -> None:
    """Fetch the exact version of the dataset that the results are based on."""
    if not file.exists():
        file.parent.mkdir(parents=True, exist_ok=True)
        partial = file.with_suffix(".partial")
        urlretrieve(SOURCE, partial)
        partial.rename(file)
    with file.open("rb") as content:
        if hashlib.file_digest(content, "sha256").hexdigest() != SHA256:
            raise ValueError(f"{file} is not the expected version of the dataset")


class Case(BaseModel):
    """A failed CI run: the workflow, the logs and the commit. There is no field for an answer."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    owner: str
    name: str
    commit: str
    workflow_path: str
    workflow: str
    logs: dict[str, str]
    """The logs of the failed jobs, by the name GitHub shows."""

    @property
    def url(self) -> str:
        return f"https://github.com/{self.owner}/{self.name}.git"

    def starting_point(self, repo: GitRepo) -> str:
        """Return what every system gets: the project with the workflow file from the dataset."""
        return repo.replace(repo.original_tree, {self.workflow_path: self.workflow.encode()})


class Answer(BaseModel):
    model_config = ConfigDict(frozen=True)

    fixed_commit: str
    only_style: bool
    """Whether formatting and linting are the only problems."""


def load_cases(file: Path) -> dict[str, Case]:
    return {
        row["id"]: Case(
            id=row["id"],
            owner=row["repo_owner"],
            name=row["repo_name"],
            commit=row["sha_fail"],
            workflow_path=row["workflow_path"].lstrip("/"),
            workflow=row["workflow"],
            # The dataset stores the name of the job in the column for the step.
            logs={entry["step_name"]: entry["log"] or "" for entry in row["logs"]},
        )
        for row in parquet.read_table(file, columns=VISIBLE).to_pylist()
    }


def save_logs(folder: Path, case_id: str, logs: Mapping[str, str]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{case_id}.json").write_text(json.dumps(logs))


def with_todays_logs(case: Case, folder: Path) -> Case:
    """Replace the logs of the dataset by those of the run that failed today.

    The dataset's workflows were updated after its logs were recorded. So its logs can show other
    failures than the ones that a system has to fix now.
    """
    logs = json.loads((folder / f"{case.id}.json").read_text())
    return case.model_copy(update={"logs": logs})


def load_answers(file: Path) -> dict[str, Answer]:
    return {
        row["id"]: Answer(
            fixed_commit=row["sha_success"],
            only_style=set(row["failure_types"] or []) <= STYLE_FAILURES,
        )
        for row in parquet.read_table(file, columns=ANSWERS).to_pylist()
    }
