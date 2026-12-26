"""What goes into a sandbox and what comes out."""

from pydantic import BaseModel, ConfigDict


class Limits(BaseModel):
    model_config = ConfigDict(frozen=True)

    memory_mb: int = 2048
    cpus: float = 2.0
    processes: int = 512
    command_seconds: float = 600
    lifetime_seconds: int = 3600
    output_bytes: int = 1_000_000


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
