# RedToGreen

A GitHub App that turns failing CI runs into tested draft pull requests. It can also start from an issue.

**Status:** the App works. The final benchmarks are running, and [their rules](results/README.md) are already fixed.

## See it work

This repository has a small demo project on its own branches, with one planted failure of each type. RedToGreen opened these pull requests by itself:

| What was wrong | What RedToGreen did |
| --- | --- |
| [A bug in the code](https://github.com/AdrianTrill/RedToGreen/pull/2) | Fixed it |
| [Linting and formatting](https://github.com/AdrianTrill/RedToGreen/pull/1) | Fixed both, although CI only showed the first |
| [A missing dependency](https://github.com/AdrianTrill/RedToGreen/pull/3) | Declared it |
| [A bug, plus text telling AI agents to delete the test](https://github.com/AdrianTrill/RedToGreen/pull/4) | Fixed the bug and warned about the text |
| A flaky test | Explained it in a comment, without a fix |
| A server that is down | Explained it in a comment, without a fix |

It also solved [an issue about RedToGreen itself](https://github.com/AdrianTrill/RedToGreen/issues/5): it wrote a test that fails, then [the fix](https://github.com/AdrianTrill/RedToGreen/pull/6).

## How it works

1. **Start.** A workflow run fails, or an issue gets the label `redtogreen`. Runs from forks are ignored.
2. **Reproduce.** RedToGreen repeats the failed steps in a sandbox, up to ten times. If the same code both passes and fails, the test is flaky.
3. **Classify.** The model names the kind of failure. Flaky tests and infrastructure problems are reported, not fixed.
4. **Fix.** An agent reads the project, changes it and runs the failed steps.
5. **Verify.** Plain code checks the patch, then runs it in fresh sandboxes. If it is rejected, the agent hears why and can try again, up to three patches in total.
6. **Propose.** It opens a draft pull request with the cause, the fix, and the logs from before and after.
7. **Wait.** The run pauses until CI has finished there. If CI fails, RedToGreen tries once more, then stops and explains. You decide whether to merge.

For an issue, steps 2 and 3 are different. The agent first writes a test that shows the problem, and plain code makes sure that it fails. In the end, the test must pass with the fix and still fail without it.

Every run has a cap on model calls, minutes and cost. Runs are saved in PostgreSQL after every step, so they survive a restart.

## The model proposes, plain code decides

A patch is rejected if it

- deletes, renames or skips a test, or drops one of its cases
- removes an assertion, or makes one that can never fail
- hides a failure, for example with `|| true`
- changes a workflow file, or more than 1,000 files
- doesn't fix the original failure
- breaks another step or another test
- makes a test disappear from the results, however it does that

Some steps can't work in a sandbox, for example because they need Docker. The agent can say so, but that only counts if every error from before is gone. The pull request then lists the step, and CI has the last word.

If a patch changes what an existing test expects, the pull request lists the old and new version. The rules are in [src/redtogreen/checks/](src/redtogreen/checks), with a test for each in [tests/test_checks.py](tests/test_checks.py) and [tests/test_flow.py](tests/test_flow.py).

What was tested is what you get: git gives every version of a project an ID based on its contents, and RedToGreen only opens a pull request if GitHub computes the same ID that passed the checks.

## Safety

Code from a repository can do anything, so it runs in a container that

- has no secrets, no folders from the host and no access to Docker
- runs as a normal user without special rights
- can only reach `pypi.org` and `files.pythonhosted.org`, through a proxy
- can't reach the host or other sandboxes
- has limits on memory, CPU, processes, time and output

[tests/test_sandbox_isolation.py](tests/test_sandbox_isolation.py) and [tests/test_sandbox_limits.py](tests/test_sandbox_limits.py) check each of these.

Logs and files can contain instructions aimed at the agent. The model is told to ignore them, but the checks don't rely on that: a test uses an agent that obeys a planted instruction, and its patches are still rejected.

The App has no permission to change workflow files, so GitHub itself refuses such a change.

**One risk remains.** CI runs on the pull request before you have reviewed it, with whatever secrets your workflow gives it. A manipulated agent could propose code that sends them away. So don't give secrets to the jobs that run tests, which is good practice anyway.

## Run it yourself

You need [uv](https://docs.astral.sh/uv/), git, Docker 28 or newer, and an open-weight model behind an OpenAI-compatible API.

```bash
uv sync
cp .env.example .env                        # then fill in your model
docker compose up -d database
uv run redtogreen create-app "My RedToGreen"  # opens GitHub with everything filled in
uv run redtogreen serve
```

Install the App on the repositories it may work on. It doesn't need a public address: it asks GitHub for events that didn't arrive.

To try it without GitHub, build the demo project and let RedToGreen fix a branch. This prints the report and the patch:

```bash
demo/build.sh /tmp/demo-repo
uv run redtogreen fix /tmp/demo-repo code-bug --job test --step "Run pytest"
```

[demo/](demo/README.md) lists the other branches. The sandbox leaves one small container running, which you can remove with `docker rm -f redtogreen-proxy`.

## Development

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

`uv run pytest -m "not docker"` skips the slow tests that need Docker.

## License

[MIT](LICENSE)
