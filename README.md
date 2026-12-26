# RedToGreen

A GitHub App that turns failing CI runs into tested draft pull requests.

**Status:** in development. The sandbox works and can reproduce failures. The part that fixes them comes next.

## Try the sandbox

You need [uv](https://docs.astral.sh/uv/), git and Docker 28 or newer.

```bash
uv sync
demo/build.sh /tmp/demo-repo
uv run redtogreen reproduce /tmp/demo-repo code-bug --job test --step "Run pytest"
```

This repeats a failed CI step in a locked-down container, and tells you whether it fails every time or only sometimes. The first run takes longer because it builds two images. [demo/](demo/README.md) lists the other failures you can try.

The sandbox leaves one small container running, `redtogreen-proxy`. To remove it, run `docker rm -f redtogreen-proxy`.

## How the sandbox protects you

Code from a pull request can do anything, so it runs in a container that:

- has no secrets, no folders from your machine and no access to Docker
- runs as a normal user without any special rights
- can only reach `pypi.org` and `files.pythonhosted.org`, through a proxy
- can't reach your machine or other sandboxes
- has limits on memory, CPU, processes, time and output

[tests/test_sandbox_isolation.py](tests/test_sandbox_isolation.py) and [tests/test_sandbox_limits.py](tests/test_sandbox_limits.py) check each of these.

## Development

```bash
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

`uv run pytest -m "not docker"` skips the tests that need Docker.

## License

[MIT](LICENSE)
