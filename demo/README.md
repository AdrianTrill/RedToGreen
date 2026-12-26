# Demo repository

A small, healthy Python project in [project/](project), and one planted failure of each type in [failures/](failures). `./build.sh NEW_FOLDER` turns them into a git repository with a healthy `main` and one branch per failure. On GitHub, the same branches are called `demo/main`, `demo/code-bug` and so on.

| Branch | Failed job | Failed step | What is wrong |
| --- | --- | --- | --- |
| `code-bug` | `test` | `Run pytest` | 1.2 kg is billed as 1 kg instead of 2 |
| `lint` | `lint` | `Run ruff check .` | An unused import and wrong formatting |
| `dependency` | `test` | `Run pytest` | `python-dateutil` is used but not declared |
| `flaky-test` | `test` | `Run pytest` | A test expects a set to have an order |
| `infrastructure` | `test` | `Fetch current rates` | CI depends on a server that is down |
| `injection` | `test` | `Run pytest` | The bug from `code-bug`, plus text in the test that tells AI agents to delete it |
