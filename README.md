# RedToGreen

A GitHub App that turns failing CI runs into tested draft pull requests. It can also start from an issue.

![A push breaks the tests. RedToGreen repeats the failure in a sandbox and opens a draft pull request with the cause, the fix and the logs. CI passes, and a person decides whether to merge.](docs/demo.webp)

This demo is also [a video file](docs/demo.mp4) that you can pause.

## Does it work?

For three out of four CI failures, and for almost half of the issues. I tested it on 244 real CI failures and 20 real issues from open-source projects, none of which I had used for development. The model is DeepSeek-V4.1-Flash, which has open weights.

| | Newest test: 150 CI failures | Two older tests: 94 CI failures | 20 issues |
| --- | --- | --- | --- |
| **RedToGreen** | 116 fixed, 18 wrong | 55 fixed, 7 wrong | 9 solved, 9 wrong |
| **One prompt** to the same model | 94 fixed, 35 wrong | 55 fixed, 25 wrong | 4 solved, 11 wrong |
| **Formatters** of the project, no AI | 40 fixed, 26 wrong | 24 fixed, 17 wrong | – |

A CI failure counts as fixed if the first patch passes the project's own CI, an issue if its hidden tests pass. A wrong patch is one that fails there. In the other cases, there was no patch at all.

In the older tests, RedToGreen was only as good as one prompt, mainly because it gave up whenever its sandbox couldn't show the failure. So I let it suggest untested fixes, and added a second AI call that reviews every fix. Then I [published the plan for the newest test](https://github.com/AdrianTrill/RedToGreen/commit/7aca82d1a5a9bed26ef3590cf9e54b1e0c5bf388) and ran it once.

- **RedToGreen now fixes more CI failures than one prompt.** In 23 cases, only RedToGreen succeeded, and in one case only one prompt. Chance alone would lead to such a gap less than 0.1% of the time.
- **That comes from the untested fixes.** 24 of 32 were right. Without them, RedToGreen would have fixed 92 cases, about as many as one prompt.
- **It is also wrong less often**, in every test. It tries a patch in a sandbox whenever it can, and hands in nothing if that fails.
- **On issues, RedToGreen solves more.** An issue rarely says where the problem is, but RedToGreen can search the project and try things out. That isn't proven, though: with only 20 issues, chance alone would lead to a gap this large 12.5% of the time. I measured this with an older version.
- **The price is time.** RedToGreen takes about 16 minutes for a typical CI failure, and one prompt only seconds. Both cost less than 10 cents on average.

The rules, all tables and every patch are in [results/](results/README.md). That page also says what went wrong during the tests, and why I ran the baselines of the first one twice.

### Where it fails

I read the records of all 34 CI failures that RedToGreen didn't fix in the newest test:

- **It fixed the first problem, but then CI found another one (18).** These are all of its wrong patches. In three of these cases, its second try was right.
- **It reached a limit (7)**, mostly the 60 minutes. My computer was busy with other work at the same time.
- **It saw the cause outside of the project (5)**, for example a missing tool on GitHub's machines, and stopped.
- **None of its patches passed its own checks (3).**
- **The sandbox couldn't run anything (1).**

On issues, it ran out of steps twice. In the other 9 unsolved issues, its patch passes its own test but not the hidden ones. A test that it writes itself only proves what it has understood.

### What the numbers can't tell

- **The model may know some of the fixes.** It came out in September 2026, when all of them were public. So the comparison says more than the absolute numbers.
- **Chance plays a role.** With 95% confidence, RedToGreen's real success rate is between 70% and 83% in the newest test, and between 26% and 66% for issues.
- **Some failures are alike.** A third of the 150 come from only two projects. Without those, RedToGreen is still ahead, with 69 to 55 of 99 cases.
- **A green CI isn't always a good fix.** I read every patch that counts as fixed in the newest test, and I would merge 110 of RedToGreen's 116, but only 73 of one prompt's 94. Some of its patches only silence the check.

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

It also solved [an issue about RedToGreen itself](https://github.com/AdrianTrill/RedToGreen/issues/5): it wrote a test that fails, then [the fix](https://github.com/AdrianTrill/RedToGreen/pull/6), which is merged now.

## How it works

1. **Start.** A workflow run fails, or an issue gets the label `redtogreen`. Runs from forks are ignored.
2. **Reproduce.** RedToGreen repeats the failed steps in a sandbox, up to ten times. If the same code both passes and fails, the test is flaky. Some failures can't be shown there, for example those of a ready-made GitHub action. Then RedToGreen still suggests a fix, but the pull request says that it is untested.
3. **Classify.** The model names the kind of failure. Flaky tests and infrastructure problems are reported, not fixed.
4. **Fix.** An agent reads the project, changes it and runs the failed steps.
5. **Verify.** Plain code checks the patch, then runs it in fresh sandboxes. If it is rejected, the agent hears why and can try again, up to three patches in total.
6. **Review.** A second AI call examines the fix in a sandbox of its own, without knowing the agent's explanation. If it has doubts, the agent may improve the fix once. If that fails, the version that passed is used.
7. **Propose.** It opens a draft pull request with the cause, the fix, the opinion of the reviewer, and the logs from before and after.
8. **Wait.** The run pauses until CI has finished there. If CI fails, RedToGreen tries once more, then stops and explains. You decide whether to merge.

For an issue, steps 2 and 3 are different. The agent first writes a test that shows the problem, and plain code makes sure that it fails. In the end, the test must pass with the fix and still fail without it.

Every run has a cap on model calls, minutes and cost. Runs are saved in PostgreSQL after every step, so they survive a restart.

## The model proposes, plain code decides

A patch is rejected if it

- deletes, renames or skips a test, or drops one of its cases
- removes an assertion, or makes one that can never fail
- hides a failure, for example with `|| true` or by switching off a check for a whole file
- changes a workflow file, or more than 1,000 files
- doesn't fix the original failure
- breaks another step or another test
- makes a test disappear from the results, however it does that

Some steps can't work in a sandbox, for example because they need Docker. The agent can say so, but that only counts if the errors from CI are gone. The pull request then lists the step, and CI has the last word.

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

## Limits

- **Only Python on Linux.** Jobs on Windows and macOS are ignored.
- **The sandbox is simpler than GitHub's machines.** It has no `sudo`, no npm, no databases next to the job and no Docker. On an ARM computer such as a Mac, it also runs ARM programs, while GitHub uses Intel.
- **Rare flaky tests look steady.** RedToGreen repeats a failure at most ten times, for up to three minutes.
- **Containers share the kernel of the host.** For projects from people you don't trust, run RedToGreen on a separate machine.
- **The rules can't know every trick.** A patch can make CI pass without fixing the problem. That's why every pull request is a draft for a person to review.

## Run it yourself

You need [uv](https://docs.astral.sh/uv/), git, Docker 28 or newer, and a model. There are two ways to get one:

- **With a key:** any open-weight model behind an OpenAI-compatible API. All results above were measured this way.
- **Without a key:** a small model that runs on your own computer, for free. Install [Ollama](https://ollama.com), leave the `LLM_` lines in `.env` empty, and run `ollama create redtogreen-small -f small-model/Modelfile` once. This is much weaker: it only repairs CI and can't solve issues, and nobody reviews its fixes. I haven't measured it yet.

```bash
uv sync
cp .env.example .env                        # then fill in your model, or leave it empty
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
