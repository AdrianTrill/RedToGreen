# How the benchmarks work

These rules were written and committed before the final test was run.

## Benchmark 1: failing CI

**Data.** [CI-REPAIR-BENCH](https://github.com/RabeyaMuna/CI-REPAIR-BENCH) has 565 real CI failures from Python projects. The exact version is pinned in [ci_cases.py](../src/redtogreen/benchmark/ci_cases.py).

**Which cases.** Old CI setups stop working. So a case only counts if it still fails today, and if its original fix still passes. Cases that fail today on Windows or macOS are left out too, because RedToGreen only supports Linux. All cases are put in a random order with the seed 2026 and checked one after another. The first 15 usable ones are for development and the next 50 are the final test. [candidates.jsonl](ci-repair-bench/candidates.jsonl) lists every case that was checked, with the reason if it was left out.

**What a system may see.** The workflow, the CI logs, and the project at the failed commit, without any later history. The logs come from today's failing run and not from the dataset, because often different jobs fail today, as in 5 of the first 7 usable cases. The original fix, its changed files and the type of failure stay hidden. In the code, a case has no field for them.

**The real check.** Every patch is pushed to a fork, where GitHub runs the project's own workflow. As in the original benchmark, the branch holds only the workflow that failed, and it starts on every push. I use my own code for this instead of the original runner, because that needs a token with access to all of a person's repositories.

**What counts as fixed.** The whole workflow passes, and the patch doesn't break a rule, for example by deleting a test. A case without a patch counts as not fixed.

**Limits.** A system may use 40 model calls, 30 minutes and $0.50 per case. These are the App's normal limits.

**The main number** is how many of the 50 cases are fixed by the first patch. RedToGreen may try once more after CI fails, as the App does. That result is shown separately, because it has seen the answer of the real check once.

**Wrong fixes** pass in the sandbox but fail the real check.

**The systems**

- *RedToGreen* runs the same code as the App. It only pushes to a fork instead of opening a pull request.
- *One prompt* asks the same model once, with the same settings and the same limit on cost. It sees the failed commands, their logs and the files that the logs mention.
- *Formatters, no AI* runs the project's own formatters and linters so that they fix what they can.

**Statistics.** Success rates come with 95% Wilson intervals. All systems work on the same cases, so they are compared with McNemar's exact test.

**Flagged runs.** If a run installs the project itself from PyPI, it is listed, because later versions contain the fix.

**Costs** use the public price of the model, $0.045 per million input tokens and $0.25 per million output tokens. The model runs on a private server, so nothing was actually paid.
