# RedToGreen

A GitHub App that turns failing CI runs into tested draft pull requests.

**Status:** in development. It can find and check fixes on your machine. The GitHub App comes next.

## Try it

You need [uv](https://docs.astral.sh/uv/), git, Docker 28 or newer, and an open-weight model behind an OpenAI-compatible API.

```bash
uv sync
cp .env.example .env   # then fill in your model
demo/build.sh /tmp/demo-repo
uv run redtogreen fix /tmp/demo-repo code-bug --job test --step "Run pytest"
```

This prints a report and a patch, and sends nothing to GitHub. [demo/](demo/README.md) lists the other failures you can try. The first run takes longer because it builds two images.

## How it works

1. **Reproduce.** It repeats the failed CI step in a sandbox, up to ten times. If the same code both passes and fails, the test is flaky.
2. **Classify.** The model names the kind of failure. Flaky tests and infrastructure problems are reported, not fixed.
3. **Fix.** An agent reads the project, changes it and runs the failed step.
4. **Verify.** Plain code checks the patch, then runs it in a fresh sandbox. If it is rejected, the agent hears why and can try again, up to three patches in total.

Every run has a cap on model calls, minutes and cost.

## The model proposes, plain code decides

A patch is rejected if it

- deletes, renames or skips a test, or drops one of its cases
- removes an assertion, or makes one that can never fail
- hides a failure, for example with `|| true`
- changes a workflow file
- doesn't fix the original failure
- breaks a later step or another test
- makes a test disappear from the results, however it does that

If a patch changes what an existing test expects, the report lists the old and new version. The rules are in [src/redtogreen/checks/](src/redtogreen/checks), with a test for each in [tests/test_checks.py](tests/test_checks.py) and [tests/test_flow.py](tests/test_flow.py).

## Safety

Code from a repository can do anything, so it runs in a container that

- has no secrets, no folders from your machine and no access to Docker
- runs as a normal user without special rights
- can only reach `pypi.org` and `files.pythonhosted.org`, through a proxy
- can't reach your machine or other sandboxes
- has limits on memory, CPU, processes, time and output

[tests/test_sandbox_isolation.py](tests/test_sandbox_isolation.py) and [tests/test_sandbox_limits.py](tests/test_sandbox_limits.py) check each of these.

Logs and files can also contain instructions aimed at the agent. The model is told to ignore them, but the checks don't rely on that: a test uses an agent that obeys a planted instruction, and its patches are still rejected.

The sandbox leaves one small container running, `redtogreen-proxy`. To remove it, run `docker rm -f redtogreen-proxy`.

## Development

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

`uv run pytest -m "not docker"` skips the slow tests that need Docker.

## License

[MIT](LICENSE)
