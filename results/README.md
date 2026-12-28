# How the benchmarks work

These rules were written and committed before the final tests were run. Everything that I added or changed later is in the first section.

## Results

- [Benchmark 1: 50 failing CI runs](ci-repair-bench/test/README.md)

Next to the page, every system has a file for every case, with its patch and what the real check said.

**Which version was tested.** Every system ran once, with the code of commit [e7114cb](https://github.com/AdrianTrill/RedToGreen/tree/e7114cba9d2ae1e28700a6af1daeb4dba138da00). The tests revealed some bugs in RedToGreen. I fixed them afterwards, so the numbers don't include that.

**One run was repeated.** In case 21, a bug in my own measurement stopped both baselines after they had handed in their patch. That must not count against them, so I [fixed it](https://github.com/AdrianTrill/RedToGreen/commit/b02994a1f769ae102eb06eeeb42ea2790f7e688e) and ran them again. The same bug also crashed RedToGreen in cases 21 and 22. That is its own fault, so it counts as not fixed.

**One column was added.** *Wrong fixes* only counts patches that pass in the sandbox but fail the real check. That made *one prompt* look more careful than it is, because most of its wrong patches already fail in the sandbox, which it never asks. So the tables now also show how many patches of a system were right.

**When one prompt gave no patch.** This happened 10 times. In 6 cases, the model thought until its limit of 64,000 tokens, twice in a row. In 4 cases, its changes didn't match the files.

## Rules for both benchmarks

**Same conditions.** RedToGreen and *one prompt* use the same model with the same settings and the same limits per case: 100 model calls, 60 minutes and $0.50. These are also the App's normal limits. The model is [DeepSeek-V4.1-Flash](https://huggingface.co/deepseek-ai/DeepSeek-V4.1-Flash), version 1017, with temperature 0. Its weights are open.

**The model may know some fixes.** It came out in September 2026, when all fixes in both benchmarks were already public. That helps both systems that use it, so the comparison between them says more than the absolute numbers.

**What counts as fixed.** The real check passes, and the patch doesn't break a rule, for example by deleting a test. A case without a patch counts as not fixed.

**Crashes.** The network, GitHub or the model can fail for a while, so a case is repeated if a system crashes. If that happens three times, it counts as not fixed. No case is left out.

**Right patches.** RedToGreen stays silent if it can't verify a fix, while *one prompt* nearly always answers. So this number counts only the cases for which a system handed in anything at all.

**Wrong fixes** are patches that passed every check before, but fail the real check.

**No looking up the solution.** Projects often publish the fix in a later release. In an early trial, the agent downloaded the next release from PyPI and copied the fix. So its command tool now refuses to download the project itself. Some projects still get their own release in another way, for example through their own setup steps. Those runs are listed below the results, together with a table without them.

**Statistics.** Success rates come with 95% Wilson intervals. All systems work on the same cases, so they are compared with McNemar's exact test.

**Costs** use the public price of the model, $0.045 per million input tokens and $0.25 per million output tokens. The model runs on a private server, so nothing was actually paid.

**Development.** I improved RedToGreen and the baselines only with the 15 development cases of benchmark 1 and with older SWE-rebench issues that aren't part of benchmark 2.

## Benchmark 1: failing CI

**Data.** [CI-REPAIR-BENCH](https://github.com/RabeyaMuna/CI-REPAIR-BENCH) has 565 real CI failures from Python projects. The exact version is pinned in [ci_cases.py](../src/redtogreen/benchmark/ci_cases.py).

**Which cases.** Old CI setups stop working. So a case only counts if it still fails today, and if its original fix still passes. Cases that fail today on Windows or macOS are left out too, because RedToGreen only supports Linux. All cases are put in a random order with the seed 2026 and checked one after another. The first 15 usable ones are for development and the next 50 are the final test. [candidates.jsonl](ci-repair-bench/candidates.jsonl) lists every case that was checked, with the reason if it was left out.

**What a system may see.** The workflow, the CI logs, and the project at the failed commit, without any later history. The logs come from today's failing run and not from the dataset, because often different jobs fail today, as in 5 of the first 7 usable cases. The original fix, its changed files and the type of failure stay hidden. In the code, a case has no field for them.

**The real check.** Every patch is pushed to a fork, where GitHub runs the project's own workflow. If two systems hand in exactly the same files, this happens once and counts for both. As in the original benchmark, the branch holds only the workflow that failed, and it starts on every push. I use my own code for this instead of the original runner, because that needs a token with access to all of a person's repositories.

**Old packages.** Many workflows ask a small service, which GitHub starts next to the job, for the packages of a past date. My sandbox has no such services, so a small server inside it takes its place.

**The main number** is how many of the 50 cases are fixed by the first patch. RedToGreen may try once more after CI fails, as the App does. That result is shown separately, because it has seen the answer of the real check once.

**Wrong fixes** pass in the sandbox but fail on GitHub. The patches of the baselines are also run in the sandbox, only to measure this.

**The systems**

- *RedToGreen* runs the same code as the App. It only pushes to a fork instead of opening a pull request. Its patches have to pass in the sandbox first. The only exception is a step that needs something the sandbox doesn't have, such as Docker. Then every error from CI must be gone, and the agent has to explain the rest.
- *One prompt* asks the model once. It sees the failed commands, their logs and the files that the logs mention. If the model doesn't give a usable answer, it is asked once more.
- *Formatters, no AI* runs the project's own formatters and linters so that they fix what they can.

## Benchmark 2: issues

**Data.** [SWE-rebench, July 2026](https://hub.harborframework.com/datasets/ibragim-badertdinov/swe-rebench-07-2026) has 111 tasks made from real GitHub issues. RedToGreen only supports Python, and only 20 of the tasks are about Python projects, so I use all 20. With so few tasks, the intervals are wide.

**Which tasks.** The tasks come as images for Intel processors, which my Apple computer has to emulate. So a task only counts if its hidden tests fail without a fix here, and pass with its own fix. [tasks.jsonl](swe-rebench-07-2026/tasks.jsonl) lists the result for every task.

**Time.** The tasks allow 50 minutes for native Intel machines. Emulation is slower, so only the common limit of 60 minutes applies here.

**What a system may see.** The issue, and the project just before the fix. While a system works, the task's container can only reach PyPI, through the same proxy that the App uses. The hidden tests are added after that, by [Harbor](https://harborframework.com), which runs the tasks.

**The real check** is the task's hidden tests.

**The systems**

- *RedToGreen* runs the same code as the App for a labeled issue. It writes a failing test, then a fix that makes it pass. If it can't do that, it hands in nothing.
- *One prompt* asks the model once. It sees the issue and the files that the issue mentions. If those are fewer than five, the files that share the most words with the issue are added. Every answer counts as handed in, because nothing checks it.
