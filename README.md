# RedToGreen

A GitHub App that turns failing CI runs into tested draft pull requests. It can also start from an issue.

![A push breaks the tests. RedToGreen repeats the failure in a sandbox and opens a draft pull request with the cause, the fix and the logs. CI passes, and a person decides whether to merge.](docs/demo.webp)

This demo is also [a video file](docs/demo.mp4) that you can pause.

## Does it work?

For more than half of the CI failures, and for almost half of the issues. I tested it on 94 real CI failures and 20 real issues from open-source projects, none of which I had used for development. The model is DeepSeek-V4.1-Flash, which has open weights.

| | First test: 50 CI failures | Second test: 44 others | 20 issues |
| --- | --- | --- | --- |
| **RedToGreen** | 27 fixed, 4 wrong | 28 fixed, 3 wrong | 9 solved, 9 wrong |
| **One prompt** to the same model | 27 fixed, 13 wrong | 28 fixed, 12 wrong | 4 solved, 11 wrong |
| **Formatters** of the project, no AI | 13 fixed, 11 wrong | 11 fixed, 6 wrong | – |

A CI failure counts as fixed if the first patch passes the project's own CI, an issue if its hidden tests pass. A wrong patch is one that fails there. In the other cases, there was no patch at all.

The first test revealed eight bugs in RedToGreen, which I fixed. Then I [published the plan for the second test](https://github.com/AdrianTrill/RedToGreen/commit/85f3bd8300e955603c616a65e7e0d846cbbeacae) and ran it once.

- **On CI failures, one prompt fixes just as many**, in both tests. The log mostly says what is wrong and names the files, so one question to the model is often enough.
- **But RedToGreen is wrong much less often**, in both tests too. It handed in 7 wrong patches, one prompt 25. That's because it tries every patch in a sandbox and stays silent if it fails. Chance alone would rarely lead to such gaps: 3.5% of the time in the first test, and 1.2% in the second.
- **On issues, RedToGreen solves more.** An issue rarely says where the problem is, but RedToGreen can search the project and try things out. That isn't proven, though: with only 20 issues, chance alone would lead to a gap this large 12.5% of the time.
- **The price is time.** RedToGreen takes 5 to 7 minutes for a typical CI failure and 9 for an issue. One prompt takes seconds or a few minutes. Both cost less than 10 cents on average.

These tests used earlier versions. Since then, RedToGreen also suggests untested fixes and has every fix reviewed. A third test with 150 new failures will show what that is worth. [Its plan](results/README.md#a-third-test) was published before the test began.

The rules, all tables and every patch are in [results/](results/README.md). That page also says why I ran the baselines of the first test twice: my first version of one prompt was too weak.

### Where it fails

I read the records of all 39 CI failures that RedToGreen didn't fix:

- **The sandbox didn't show the failure (18).** Some steps need `sudo`, a ready-made GitHub action, the project's git history or a website that is blocked. One prompt doesn't need a sandbox, and it fixed 11 of these.
- **It fixed one problem, but CI has more (7).** Some of them only show up after the first is gone, others are in jobs that can't run in the sandbox. These are all of its wrong patches.
- **No fix passed its own checks (6).** In two of these, the first patch was right, and a bug in my checks rejected it.
- **It wrongly blamed the infrastructure (4)**, crashed **(3)** or handed in an empty patch **(1)**.

So the weak point isn't the model. It is how closely the sandbox matches the real CI.

On issues, it ran out of steps twice. In the other 9 unsolved issues, its patch passes its own test but not the hidden ones. A test that it writes itself only proves what it has understood.

### What the numbers can't tell

- **The model may know some of the fixes.** It came out in September 2026, when all of them were public. So the comparison says more than the absolute numbers.
- **The tests are small.** With 95% confidence, RedToGreen's real success rate is between 40% and 67% in the first test, between 49% and 76% in the second, and between 26% and 66% for issues.
- **The second test doesn't prove that my fixes helped.** Its cases are easier: 21 of 44 are only about formatting or linting, against 15 of 50 before. One prompt improved just as much.
- **A green CI isn't always a good fix.** I read every patch that counts as fixed. In the second test, one prompt passed CI twice by switching off the check. RedToGreen never did, and it now [rejects such patches](https://github.com/AdrianTrill/RedToGreen/commit/7b66a3389d221c104af9ad5aefc03549a827c49e).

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
