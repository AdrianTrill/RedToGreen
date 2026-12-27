"""Remembers webhooks and runs in PostgreSQL, so that a restart loses nothing."""

from datetime import timedelta
from enum import StrEnum
from typing import Any

from psycopg import Connection
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel

from redtogreen.github.events import FailedRun, LabeledIssue, Resume, Start, run_id

MAX_TRIES = 3
RETRY_PAUSE = timedelta(minutes=5)
"""An outage of the model or of GitHub often lasts minutes. The second pause is twice as long."""

TABLES = """
CREATE TABLE IF NOT EXISTS deliveries (
    id text PRIMARY KEY,
    received_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS runs (
    id text PRIMARY KEY,
    status text NOT NULL,
    start jsonb NOT NULL,
    waiting_for text,
    waiting_since timestamptz,
    tries integer NOT NULL DEFAULT 0,
    not_before timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
"""

CLAIM = """
UPDATE runs SET status = 'running', tries = tries + 1, updated_at = now()
WHERE id = (
    SELECT id FROM runs WHERE status = 'queued' AND not_before <= now()
    ORDER BY updated_at LIMIT 1 FOR UPDATE SKIP LOCKED
)
RETURNING id, start, now() - waiting_since AS waited
"""


class Status(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    WAITING = "waiting"
    DONE = "done"
    FAILED = "failed"


class Run(BaseModel):
    id: str
    start: Start
    waited: timedelta | None
    """How long it has been waiting for CI, or None if it hasn't reached that point."""


class Store:
    def __init__(
        self,
        pool: ConnectionPool[Connection[dict[str, Any]]],
        retry_pause: timedelta = RETRY_PAUSE,
    ) -> None:
        self._pool = pool
        self._retry_pause = retry_pause

    def set_up(self) -> None:
        """Create the tables, and queue the runs that a restart interrupted."""
        with self._pool.connection() as connection:
            connection.execute(TABLES, prepare=False)
            connection.execute("UPDATE runs SET status = 'queued' WHERE status = 'running'")

    def knows(self, delivery: str) -> bool:
        with self._pool.connection() as connection:
            found = connection.execute("SELECT 1 FROM deliveries WHERE id = %s", [delivery])
            return found.fetchone() is not None

    def accept(self, delivery: str, request: FailedRun | LabeledIssue | Resume | None) -> bool:
        """Note a webhook and act on it, both or neither. Return False if it was handled before."""
        with self._pool.connection() as connection, connection.transaction():
            new = connection.execute(
                "INSERT INTO deliveries (id) VALUES (%s) ON CONFLICT DO NOTHING", [delivery]
            ).rowcount
            if not new:
                return False
            if isinstance(request, FailedRun | LabeledIssue):
                connection.execute(
                    "INSERT INTO runs (id, status, start) VALUES (%s, 'queued', %s)"
                    " ON CONFLICT DO NOTHING",
                    [run_id(request), request.model_dump_json()],
                )
            if isinstance(request, Resume):
                connection.execute(
                    "UPDATE runs SET status = 'queued', updated_at = now()"
                    " WHERE status = 'waiting' AND waiting_for = %s"
                    " AND start->>'repository' = %s",
                    [request.commit, request.repository],
                )
            return True

    def claim(self) -> Run | None:
        """Take the next run, so that no other worker gets it."""
        with self._pool.connection() as connection:
            row = connection.execute(CLAIM).fetchone()
        return Run.model_validate(row) if row else None

    def wait(self, run: str, commit: str) -> None:
        """Put a run aside until CI has finished on a commit."""
        with self._pool.connection() as connection:
            connection.execute(
                "UPDATE runs SET status = 'waiting', tries = 0, updated_at = now(),"
                " waiting_since = CASE WHEN waiting_for = %(commit)s"
                " THEN waiting_since ELSE now() END, waiting_for = %(commit)s"
                " WHERE id = %(run)s",
                {"commit": commit, "run": run},
            )

    def finish(self, run: str) -> None:
        self._set(run, Status.DONE)

    def retry_or_fail(self, run: str) -> Status:
        """Queue a run again after an error, unless it has failed too often."""
        with self._pool.connection() as connection:
            row = connection.execute(
                "UPDATE runs SET updated_at = now(), not_before = now() + tries * %s,"
                " status = CASE WHEN tries < %s THEN 'queued' ELSE 'failed' END"
                " WHERE id = %s RETURNING status",
                [self._retry_pause, MAX_TRIES, run],
            ).fetchone()
        return Status(row["status"]) if row else Status.FAILED

    def wake_waiting(self, older_than: timedelta) -> None:
        """Check on runs that have waited for a while, in case a webhook got lost."""
        with self._pool.connection() as connection:
            connection.execute(
                "UPDATE runs SET status = 'queued', updated_at = now()"
                " WHERE status = 'waiting' AND updated_at < now() - %s",
                [older_than],
            )

    def statuses(self) -> dict[str, Status]:
        with self._pool.connection() as connection:
            rows = connection.execute("SELECT id, status FROM runs").fetchall()
        return {row["id"]: Status(row["status"]) for row in rows}

    def _set(self, run: str, status: Status) -> None:
        with self._pool.connection() as connection:
            connection.execute(
                "UPDATE runs SET status = %s, updated_at = now() WHERE id = %s", [status, run]
            )


def connect_pool(database_url: str) -> ConnectionPool[Connection[dict[str, Any]]]:
    """Open the connections that the store and LangGraph share."""
    return ConnectionPool(
        database_url,
        min_size=1,
        max_size=5,
        open=True,
        kwargs={"row_factory": dict_row, "prepare_threshold": 0, "autocommit": True},
    )
