"""What goes into a sandbox and what comes out."""

from pathlib import Path

from pydantic import BaseModel, ConfigDict


class Limits(BaseModel):
    model_config = ConfigDict(frozen=True)

    memory_mb: int = 2048
    cpus: float = 2.0
    processes: int = 512
    command_seconds: float = 1_200
    lifetime_seconds: int = 4_000
    output_bytes: int = 1_000_000


class Sources(BaseModel):
    """What a sandbox is filled with."""

    model_config = ConfigDict(frozen=True)

    files: bytes
    """The project, as a tar archive."""
    github_copies: bytes = b""
    """Repositories to use in place of GitHub, as a tar archive with folders like owner/name."""
    env: dict[str, str] = {}
    downloads: Path | None = None
    """Where an earlier sandbox may have left the packages it downloaded."""


class CommandResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    command: str
    exit_code: int
    output: str
    seconds: float
    timed_out: bool = False

    @property
    def passed(self) -> bool:
        return self.exit_code == 0
