"""Checks what the agent may do with files."""

from collections.abc import Callable, Iterator

import pytest
from docker import DockerClient

from redtogreen.flow.budget import Meter, Prices, Spent
from redtogreen.flow.workbench import ToolInputError, Workbench
from redtogreen.sandbox import open_sandbox
from redtogreen.settings import Caps
from tests.helpers import sources_of

pytestmark = pytest.mark.docker

FILES = {
    "app.py": "one\ntwo\ntwo\n",
    ".gitignore": "build\n",
    ".github/workflows/ci.yml": "jobs: {}\n",
}


@pytest.fixture
def bench(docker_client: DockerClient) -> Iterator[Workbench]:
    meter = Meter(Caps(), Prices(input=0, output=0), Spent())
    with open_sandbox(docker_client, sources_of(FILES)) as sandbox:
        yield Workbench(sandbox, meter)


def test_patch_holds_what_the_agent_did_even_if_it_commits(bench: Workbench) -> None:
    bench.replace_text("app.py", "one\n", "ONE\n")
    bench.create_file("/workspace/new/file.py", "new\n")
    bench.create_file("build/wanted.py", "ignored by git, but created on purpose\n")
    bench.run_command("git commit --all --quiet --message=done")

    patch = bench.patch()

    assert "-one\n+ONE\n" in patch
    assert "+++ b/new/file.py" in patch
    assert "+++ b/build/wanted.py" in patch


def test_change_in_the_same_second_in_which_git_wrote_the_file_is_noticed(bench: Workbench) -> None:
    """It has the same size and date, so git only looks inside if it knows how old its index is."""
    bench.run_command(
        "rm app.py; git checkout --quiet HEAD -- app.py\n"
        "printf '%s\\n' ONE two two > app.py; sleep 1.1"
    )

    assert "-one\n+ONE\n" in bench.patch()


def _after_setup(
    client: DockerClient, setup: str, change: Callable[[Workbench], object]
) -> tuple[str, str]:
    """Let a setup step and then the agent change files. Return the patch and the files with it."""
    meter = Meter(Caps(), Prices(input=0, output=0), Spent())
    with open_sandbox(client, sources_of(FILES)) as sandbox:
        sandbox.run(setup)
        bench = Workbench(sandbox, meter)
        change(bench)
        patch = bench.patch()
    with open_sandbox(client, sources_of(FILES)) as sandbox:
        sandbox.run(setup)
        assert Workbench(sandbox, meter, patch).patch() == patch, "it can be continued later"
    with open_sandbox(client, sources_of(FILES)) as sandbox:
        sandbox.upload(f"{sandbox.scratch}/patch", patch.encode())
        assert sandbox.run(f"git apply {sandbox.scratch}/patch").passed
        return patch, sandbox.run("cat app.py").output


def test_agent_hears_that_a_file_from_the_setup_is_not_part_of_the_project(
    bench: Workbench,
) -> None:
    bench.run_command("echo strict > settings.toml")

    with pytest.raises(ToolInputError, match="isn't part of the project"):
        bench.replace_text("settings.toml", "strict", "relaxed")

    bench.create_file("new.py", "a = 1\n")
    assert bench.replace_text("new.py", "1", "2") == "Changed new.py."


def test_what_setup_steps_change_is_not_part_of_the_fix(docker_client: DockerClient) -> None:
    _, fixed = _after_setup(
        docker_client,
        "sed -i 's/one/uno/' app.py; echo changed > .gitignore",
        lambda bench: bench.replace_text("app.py", "two\ntwo\n", "two\nthree\n"),
    )
    assert fixed == "one\ntwo\nthree\n"


def test_line_that_setup_and_agent_both_changed_is_kept(docker_client: DockerClient) -> None:
    patch, fixed = _after_setup(
        docker_client,
        "sed -i 's/one/uno/' app.py; echo changed > .gitignore",
        lambda bench: bench.replace_text("app.py", "uno", "1"),
    )
    assert fixed == "1\ntwo\ntwo\n"
    assert ".gitignore" not in patch


def test_deleted_and_new_files_survive_another_attempt(docker_client: DockerClient) -> None:
    def change(bench: Workbench) -> None:
        bench.run_command("git rm --quiet .gitignore")
        bench.create_file("new.py", "new\n")

    patch, _ = _after_setup(docker_client, "sed -i 's/one/uno/' app.py", change)

    assert "deleted file" in patch
    assert "+new" in patch


def test_a_command_can_be_refused(docker_client: DockerClient) -> None:
    meter = Meter(Caps(), Prices(input=0, output=0), Spent())
    with open_sandbox(docker_client, sources_of(FILES)) as sandbox:
        bench = Workbench(sandbox, meter, refuse=lambda command: "No." if "x" in command else "")

        assert bench.run_command("echo fine") == "fine\n"
        with pytest.raises(ToolInputError, match="No"):
            bench.run_command("touch x")
        assert bench.run_command("ls") == "app.py\n"


def test_files_made_by_commands_are_left_out(bench: Workbench) -> None:
    bench.run_command("echo leftover > coverage.xml; echo three >> app.py")

    patch = bench.patch()

    assert "+three" in patch
    assert "coverage.xml" not in patch


def test_windows_line_endings_survive_an_edit(bench: Workbench) -> None:
    bench.run_command("printf 'one\\r\\ntwo\\r\\nthree\\r\\n' > app.py")

    bench.replace_text("app.py", "one\ntwo\n", "1\n2\n")

    assert bench.run_command("od -c app.py | head -1").split()[1:9] == [
        *("1", "\\r", "\\n", "2", "\\r", "\\n"),
        *("t", "h"),
    ]


def test_impossible_requests_are_refused_with_a_reason(bench: Workbench) -> None:
    with pytest.raises(ToolInputError, match="occurs 2 times"):
        bench.replace_text("app.py", "two", "2")
    with pytest.raises(ToolInputError, match="outside the project"):
        bench.read_file("../etc/passwd")
    with pytest.raises(ToolInputError, match="outside the project"):
        bench.create_file("/etc/cron.d/job", "")
    with pytest.raises(ToolInputError, match="already exists"):
        bench.create_file("app.py", "")
    with pytest.raises(ToolInputError, match="Workflow files can't be changed"):
        bench.replace_text(".github/workflows/ci.yml", "jobs", "job")
    with pytest.raises(ToolInputError, match="doesn't exist"):
        bench.read_file("missing.py")


def test_link_out_of_the_project_is_not_followed(bench: Workbench) -> None:
    bench.run_command("ln -s /etc/passwd link")

    with pytest.raises(ToolInputError, match="isn't a readable file"):
        bench.read_file("link")


def test_long_files_are_read_in_parts(bench: Workbench) -> None:
    bench.create_file("long.txt", "\n".join(f"line {n}" for n in range(1, 1001)))

    assert "(600 more lines)" in bench.read_file("long.txt")
    assert bench.read_file("long.txt", first_line=801).endswith(" 1000 line 1000")
