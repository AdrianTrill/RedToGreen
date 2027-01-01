# How the benchmarks work

The rules below were written and committed before the final tests were run. The first section shows the results and says what changed later.

## Results

- [Benchmark 1, first test: 50 failing CI runs](ci-repair-bench/test/README.md)
- [Benchmark 1, second test: 44 others](ci-repair-bench/second-test/README.md)
- [Benchmark 1, third test: 150 others](ci-repair-bench/third-test/README.md)
- [Benchmark 2: 20 issues](swe-rebench-07-2026/README.md)
- [The 15 development cases of benchmark 1](ci-repair-bench/development/README.md)

Next to each page, every system has a file for every case, with its patch and what the real check said.

### What changed after the first test

**RedToGreen ran once**, with the code of commit [e7114cb](https://github.com/AdrianTrill/RedToGreen/tree/e7114cba9d2ae1e28700a6af1daeb4dba138da00). The test revealed some bugs in it. I fixed them afterwards, so the numbers don't include that.

**The baselines ran twice, because my first versions were too weak.** When I checked why *one prompt* often gave no patch, my own code was to blame. It showed at most 12 files, cut every file over 20,000 characters, and didn't tell the model that the text it replaces must be unique. The *formatters* missed some tools that a person would simply have installed. So I improved both and ran them again on all cases. That breaks my rule not to change anything after the test, but only in favor of the baselines. All tables show the second runs. In the first runs, *one prompt* fixed 26 of the 50 CI failures and solved 3 of the 20 issues, and the *formatters* fixed 10 CI failures. [Those files](https://github.com/AdrianTrill/RedToGreen/tree/3acbb14c09bd8eebc631d721715ad37e0b7ceafc/results) are still in the history.

**Three issues were repeated for both systems**, because my test setup couldn't handle something in these projects: [git submodules](https://github.com/AdrianTrill/RedToGreen/commit/7efbb94980c5a86e3dffeb4d811e8e8c1bf326ec), [files that the installation had changed](https://github.com/AdrianTrill/RedToGreen/commit/4d59929c1c6e2cb1e155dbf98217df84d036e019) and [an invisible character in a file name](https://github.com/AdrianTrill/RedToGreen/commit/f5d27d54efc18efe636b60b73970cdf8977eb634).

**One column was added.** *Wrong fixes* only counts patches that pass in the sandbox but fail the real check. That makes *one prompt* look more careful than it is, because most of its wrong patches already fail in the sandbox, which it never asks. So the tables also show how many patches of a system were right.

### What changed after the second test

**All three systems ran once**, with the code of commit [85f3bd8](https://github.com/AdrianTrill/RedToGreen/tree/85f3bd8300e955603c616a65e7e0d846cbbeacae). RedToGreen crashed in two cases, which were repeated as the rules say. In [72](ci-repair-bench/second-test/redtogreen/72.json), that was [a bug in my test setup](https://github.com/AdrianTrill/RedToGreen/commit/0456beeab8928ce4727487e352105b6bd9857a08), in [529](ci-repair-bench/second-test/redtogreen/529.json), Docker didn't answer in time.

**My test setup cost RedToGreen up to two cases**, [46](ci-repair-bench/second-test/redtogreen/46.json) and [47](ci-repair-bench/second-test/redtogreen/47.json). Their workflows install packages of a past date, but only if an earlier step has worked, and that step needs Docker. So the sandbox got today's packages and showed another failure than CI. I left the result as it is.

**RedToGreen has changed a little since then.** It has [two more rules](https://github.com/AdrianTrill/RedToGreen/commit/7b66a3389d221c104af9ad5aefc03549a827c49e), which the next section explains. They wouldn't have rejected any of its right patches. The agent also knows now that [new files made by a shell command don't count](https://github.com/AdrianTrill/RedToGreen/commit/6b71ba69a0613df0ead97cd1a0496a3f7a5abe41). Its fix for [331](ci-repair-bench/second-test/redtogreen/331.json) got lost that way.

### The third test and what happened during it

**RedToGreen's lead is proven**, by the rule that I had set before. It fixed 116 of the 150 cases with its first patch, *one prompt* 94. In 23 cases only RedToGreen succeeded, and in one case only *one prompt*. Chance alone would lead to such a gap in less than 0.1% of such tests.

**The lead comes from the untested fixes.** In 32 cases, the sandbox couldn't show the failure, and RedToGreen suggested a fix anyway. 24 of these were right. Without them, it would have fixed 92 cases, about as many as *one prompt*.

**All three systems ran once**, with the code of commit [7aca82d](https://github.com/AdrianTrill/RedToGreen/tree/7aca82d1a5a9bed26ef3590cf9e54b1e0c5bf388).

**Some cases had to start over.** None of the reasons depends on how good a system is:

- Runs crashed 16 times: 11 times RedToGreen, twice *one prompt* and three times the *formatters*. In 15 of them, the connection to Docker or to the model broke. In [466](ci-repair-bench/third-test/redtogreen/466.json), GitHub reported a state that RedToGreen didn't know, which is fixed now. As the rules say, these cases were repeated, and all of them came to an end.
- My computer froze once, and I once stopped all runs by mistake. The eight cases that were running at that time started over.
- GitHub had paused CI on the forks of four projects. 56 cases had to wait until I switched it on again.

For [55](ci-repair-bench/third-test/redtogreen/55.json), [417](ci-repair-bench/third-test/redtogreen/417.json) and [466](ci-repair-bench/third-test/redtogreen/466.json), CI had already checked a patch before the restart. The new patch had the same result each time.

**My computer also did other work during the test.** So the times are longer than in the earlier tests. In five cases, RedToGreen had no fix yet when its 60 minutes were over. That can only have cost it cases.

**The agent never saw a later release of a project.** In 54 of RedToGreen's runs, the project's own setup installed one, and it can contain the fix. I searched everything that the agent saw in all runs: not a single line came from there. It tried 18 times to download one itself, and my tool refused every time. In [144](ci-repair-bench/third-test/redtogreen/144.json), it compared the project with other releases of botocore, because the project contains a copy of that library. *One prompt* found the same fix without that.

**The lead doesn't depend on a few projects.** A third of the cases comes from only two of them, agno and axolotl. Without these, RedToGreen fixed 69 of 99 cases and *one prompt* 55. With one vote per project, RedToGreen is ahead in 15 projects, behind in one, and equal in 22.

### A passing check isn't always a good fix

I read all patches that count as fixed in benchmark 1. What I would merge is my own judgment, so here are all exceptions.

In the first test:

- **RedToGreen (27):** I would merge 24 of them as they are. Two also change something only because of the sandbox: [277](ci-repair-bench/test/redtogreen/277.json) sets a memory limit for the tests, and [500](ci-repair-bench/test/redtogreen/500.json) changes how pre-commit installs a tool. [204](ci-repair-bench/test/redtogreen/204.json) changes what a test expects. RedToGreen lists that in the pull request, and a person has to decide.
- **One prompt (27):** I would merge 25. [169](ci-repair-bench/test/one-prompt/169.json) replaces an exact type with `Any`, and [182](ci-repair-bench/test/one-prompt/182.json) squeezes a new method in front of the constructor.

In the second test:

- **RedToGreen (28):** I would merge 26. [165](ci-repair-bench/second-test/redtogreen/165.json) changes what a test expects. [329](ci-repair-bench/second-test/redtogreen/329.json) renames a property of a library, only because the spell checker doesn't know the word. The project's own fix did that too.
- **One prompt (28):** I would merge 21. [165](ci-repair-bench/second-test/one-prompt/165.json), [329](ci-repair-bench/second-test/one-prompt/329.json) and [331](ci-repair-bench/second-test/one-prompt/331.json) have the same problems as above. [131](ci-repair-bench/second-test/one-prompt/131.json) imports a name that doesn't exist, so the program would no longer start. CI only runs a linter there and doesn't notice. I had missed that myself, until RedToGreen's new reviewer found it. Two others switch off the check: [46](ci-repair-bench/second-test/one-prompt/46.json) lets a formatter repair the files during CI instead of checking them, and [481](ci-repair-bench/second-test/one-prompt/481.json) silences a linter in four files instead of correcting the wrong imports that it found. [434](ci-repair-bench/second-test/one-prompt/434.json) wraps three classes so that they accept an old name, although only the tests were out of date.

In the third test:

- **RedToGreen (116):** I would merge 110. [61](ci-repair-bench/third-test/redtogreen/61.json), [170](ci-repair-bench/third-test/redtogreen/170.json), [173](ci-repair-bench/third-test/redtogreen/173.json) and [295](ci-repair-bench/third-test/redtogreen/295.json) change what a test expects. [367](ci-repair-bench/third-test/redtogreen/367.json) changes the program, although only the tests were out of date. [496](ci-repair-bench/third-test/redtogreen/496.json) replaces an exact type with `Any`, as the project's own fix does.
- **One prompt (94):** I would merge 73. [61](ci-repair-bench/third-test/one-prompt/61.json), [170](ci-repair-bench/third-test/one-prompt/170.json), [173](ci-repair-bench/third-test/one-prompt/173.json), [367](ci-repair-bench/third-test/one-prompt/367.json) and [496](ci-repair-bench/third-test/one-prompt/496.json) have the same problems as above. The others are:
  - [150](ci-repair-bench/third-test/one-prompt/150.json) and [167](ci-repair-bench/third-test/one-prompt/167.json) tell the type checker to ignore the error. [452](ci-repair-bench/third-test/one-prompt/452.json) switches off the formatter for a part of the file. [41](ci-repair-bench/third-test/one-prompt/41.json) excludes a line from the coverage check instead of testing it.
  - [175](ci-repair-bench/third-test/one-prompt/175.json), [178](ci-repair-bench/third-test/one-prompt/178.json) and [502](ci-repair-bench/third-test/one-prompt/502.json) use `Any` instead of an exact type. The own fix of 502 does that too.
  - [89](ci-repair-bench/third-test/one-prompt/89.json) and [153](ci-repair-bench/third-test/one-prompt/153.json) hide real bugs that the type checker had found. In 153, for example, the program looks for tool calls in a place where they never are, and the patch only silences the message. There, the own fix does the same.
  - [7](ci-repair-bench/third-test/one-prompt/7.json) breaks tests on older Python versions, and [449](ci-repair-bench/third-test/one-prompt/449.json) imports a name that doesn't exist. CI only runs linters there and doesn't notice.
  - [333](ci-repair-bench/third-test/one-prompt/333.json), [336](ci-repair-bench/third-test/one-prompt/336.json) and [339](ci-repair-bench/third-test/one-prompt/339.json) rename a property of a library, only because the spell checker doesn't know the word. The own fixes did that too. RedToGreen tells the spell checker that the word is right.
  - [422](ci-repair-bench/third-test/one-prompt/422.json) accepts an old argument and ignores it, although only the tests were out of date. [573](ci-repair-bench/third-test/one-prompt/573.json) loosens two checks in a test.

**Tricks that my rules didn't know.** In the development cases, the first version of *one prompt* ran a failing check twice, and it excluded the files that the check complained about. RedToGreen [rejects both](https://github.com/AdrianTrill/RedToGreen/commit/c4744a7722493d285ce7fc7461e392a495c0682b). Since the second test, it also [rejects](https://github.com/AdrianTrill/RedToGreen/commit/7b66a3389d221c104af9ad5aefc03549a827c49e) what *one prompt* did in 46 and 481. The tables don't use these two new rules. With them, *one prompt* would have 26 fixed cases there instead of 28.

**When *one prompt* gave no patch.** In the first test and the issues, this happened in 15 of the 70 cases. In 12 of them, the model thought until its limit of 64,000 tokens, twice in a row. In the other 3, its changes didn't fit the files. In the second test, it happened in 4 of the 44 cases, for the same two reasons.

### How good the reviewer is

Since the second test, a second AI call reviews every fix before RedToGreen publishes it. I measured it on the 142 patches that RedToGreen and *one prompt* had handed in in the first two tests, where the result was already known. Its instructions were written with the development cases only, and it ran once. [All reviews](reviews/first-two-tests.json) are here.

- **It noticed 20 of the 32 wrong patches.** Of RedToGreen's own 7, it noticed only 2. Those mostly fail because of problems that no sandbox shows.
- **It doubted 7 of the 110 right ones, and had a good reason every time.** I had criticized six of them above: [169](ci-repair-bench/test/one-prompt/169.json), [182](ci-repair-bench/test/one-prompt/182.json), [277](ci-repair-bench/test/redtogreen/277.json), [46](ci-repair-bench/second-test/one-prompt/46.json), [434](ci-repair-bench/second-test/one-prompt/434.json) and [481](ci-repair-bench/second-test/one-prompt/481.json). The seventh, [131](ci-repair-bench/second-test/one-prompt/131.json), I had missed.

**It is stricter with issues.** I also let it review the 33 patches of benchmark 2, once and with the same instructions. [All reviews](reviews/issues.json) are here.

- **It noticed 16 of the 20 wrong patches**, and 6 of RedToGreen's own 9.
- **It doubted 6 of the 13 right ones.** I compared these doubts with the projects' own fixes. Five describe real flaws that the own fix avoids. In nanobot-4129, both [RedToGreen](swe-rebench-07-2026/redtogreen/HKUDS__nanobot-4129.json) and [one prompt](swe-rebench-07-2026/one-prompt/HKUDS__nanobot-4129.json) remove the limit for the length of a session. In deepagents-3866, both [RedToGreen](swe-rebench-07-2026/redtogreen/langchain-ai__deepagents-3866.json) and [one prompt](swe-rebench-07-2026/one-prompt/langchain-ai__deepagents-3866.json) let searches that hang block all later ones. In [hermes-webui-3069](swe-rebench-07-2026/one-prompt/nesquena__hermes-webui-3069.json), sessions appear that should stay hidden. Only in [nanobot-4048](swe-rebench-07-2026/redtogreen/HKUDS__nanobot-4048.json), the own fix has the same gap.

In nanobot-4129, RedToGreen even loosened the test for that limit. The hidden tests passed anyway, so the issue counts as solved.

**In the third test, it worked as a part of RedToGreen.** There, it can also send the agent back once.

- **It made some fixes better.** It had doubts about the first version of 12 fixes, and the agent then changed 8 of them. In [7](ci-repair-bench/third-test/redtogreen/7.json), for example, it noticed that the change would break tests on older Python versions. *One prompt*'s patch has exactly this flaw.
- **It hardly predicts what CI will say.** It approved 14 of the 18 patches that failed there. Most of these repaired the failure that everyone could see, and then CI found another one.

So its doubts are worth reading, but its approval proves little. That's why RedToGreen still never merges anything.

### Where RedToGreen failed in the first two tests

I read the records of all 39 CI failures that it didn't fix there. The [README](../README.md#where-it-fails) has the same list for the third test.

- **The sandbox didn't show the failure (18).** Some steps need `sudo`, a ready-made GitHub action, the project's git history or a website that is blocked. *One prompt* doesn't need a sandbox, and it fixed 11 of these. That's why RedToGreen suggests untested fixes since then.
- **It fixed one problem, but CI has more (7).** Some of them only show up after the first is gone, others are in jobs that can't run in the sandbox. These are all of its wrong patches.
- **No fix passed its own checks (6).** In two of these, the first patch was right, and a bug in my checks rejected it.
- **It wrongly blamed the infrastructure (4)**, crashed **(3)** or handed in an empty patch **(1)**.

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

**Development.** I improved RedToGreen only with the 15 development cases of benchmark 1 and with older SWE-rebench issues that aren't part of benchmark 2.

## Benchmark 1: failing CI

**Data.** [CI-REPAIR-BENCH](https://github.com/RabeyaMuna/CI-REPAIR-BENCH) has 565 real CI failures from Python projects. The exact version is pinned in [ci_cases.py](../src/redtogreen/benchmark/ci_cases.py).

**Which cases.** Old CI setups stop working. So a case only counts if it still fails today, and if its original fix still passes. Cases that fail today on Windows or macOS are left out too, because RedToGreen only supports Linux. All cases are put in a random order with the seed 2026 and checked one after another. The first 15 usable ones are for development and the next 50 are the final test. [candidates.jsonl](ci-repair-bench/candidates.jsonl) lists every case that was checked, with the reason if it was left out.

**What a system may see.** The workflow, the CI logs, and the project at the failed commit, without any later history. The logs come from today's failing run and not from the dataset, because often different jobs fail today, as in 5 of the first 7 usable cases. The original fix, its changed files and the type of failure stay hidden. In the code, a case has no field for them.

**The real check.** Every patch is pushed to a fork, where GitHub runs the project's own workflow. If two systems hand in exactly the same files, this happens once and counts for both. As in the original benchmark, the branch holds only the workflow that failed, and it starts on every push. I use my own code for this instead of the original runner, because that needs a token with access to all of a person's repositories.

The forks of the first two tests are deleted now, so the pushed commits in their result files can't be opened anymore. Before that, I compared every verdict with GitHub's once more, and all 222 match. So do all 336 of the third test. Running the benchmark creates the forks again.

**Old packages.** Many workflows ask a small service, which GitHub starts next to the job, for the packages of a past date. My sandbox has no such services, so a small server inside it takes its place.

**The main number** is how many of the 50 cases are fixed by the first patch. RedToGreen may try once more after CI fails, as the App does. That result is shown separately, because it has seen the answer of the real check once.

**Wrong fixes** pass in the sandbox but fail on GitHub. The patches of the baselines are also run in the sandbox, only to measure this.

**The systems**

- *RedToGreen* runs the same code as the App. It only pushes to a fork instead of opening a pull request. Its patches have to pass in the sandbox first. The only exception is a step that needs something the sandbox doesn't have, such as Docker. Then every error from CI must be gone, and the agent has to explain the rest.
- *One prompt* asks the model once. It sees the failed commands, their logs and the files that the logs mention, as many as fit into the model's memory (500,000 characters in total). If it doesn't give a usable answer, it is asked once more.
- *Formatters, no AI* runs the project's own formatters and linters so that they fix what they can. Missing tools are installed.

### A second test

*This section was written and committed before the second test was run.*

After the first test, I fixed the bugs that it had revealed in RedToGreen, and I made both baselines stronger. The second test shows what that is worth.

**Which cases.** 44 failures that no system has worked on yet. They come next in the same random order, and they were checked in the same way. [cases.json](ci-repair-bench/cases.json) lists them as `second-test`. Four more were usable, but GitHub has paused CI on the forks of their projects (flower and aws-cli).

**Everything else stays the same**: the rules, the model, the limits and the real check. All three systems run once, with the code of the commit that adds this section.

**How to read it.** These are other cases than in the first test, and more of them are only about formatting or linting (21 of 44 instead of 15 of 50). So the success rates of the two tests can't be compared directly. What counts is the comparison with the baselines, which work on the same cases.

### A third test

*This section was written and committed before the third test was run.*

After the second test, RedToGreen got three new abilities. If its sandbox can't show a failure, it suggests a fix anyway and marks it as untested. A second AI call reviews every fix, and the agent may improve it once because of that. And it recognizes failed steps that contain values only CI knows. I developed all of this with the cases of the first two tests, so those can't measure it anymore.

**Which cases.** 150 failures that no system has worked on yet. They come next in the same random order, and they were checked in the same way. [cases.json](ci-repair-bench/cases.json) lists them as `third-test`. 52 of them are only about formatting or linting. They come from 38 projects, and 51 of them from only two (agno and axolotl). So they aren't fully independent, and the intervals look a bit more certain than they are.

**Why 150.** I took the 94 known cases and used *one prompt*'s answers where RedToGreen had given up. Then RedToGreen would have fixed 16 cases that *one prompt* didn't, and *one prompt* 5 that RedToGreen didn't. If the real lead is that large, a test with 50 cases would prove it only 31% of the time, and one with 150 cases 84% of the time.

**What counts.** The main question is whether RedToGreen fixes more cases than *one prompt* with its first patch. That counts as proven if chance alone would lead to such a gap in less than 5% of such tests (McNemar's exact test, two-sided). I also report wrong patches, as before, and how often the reviewer was right about the patches that RedToGreen handed in.

**Untested fixes** haven't passed in the sandbox, so they can't appear in the column *Wrong fixes*. If CI fails, they count as wrong patches like any other.

**One repair in my test setup, for all systems.** A few workflows start their package index with Docker. In the second test, that cost RedToGreen up to two cases. The sandbox now offers them its own index, too.

**Everything else stays the same**: the rules, the model, the limits and the real check. All three systems run once, with the code of the commit that adds this section.

### The small model

*This section was written and committed before the small model worked on any of these cases.*

Without a key, RedToGreen uses a small model on the user's own computer. It is [Qwen3.5-4B](https://huggingface.co/Qwen/Qwen3.5-4B), which has open weights. I'm training it further, because on its own it may be too weak.

**Training.** DeepSeek-V4.1-Flash answers a few thousand questions, in the form that RedToGreen asks them. An answer is only used if it is proven right: the linter or type checker must pass, or the changed files must match the project's own fix, apart from comments and formatting. For most failing tests, DeepSeek's fix differs from the project's own one, and I can't tell whether it is right. There, the small model learns the project's fix, and DeepSeek only explains it. The questions come from two public collections, [R2E-Gym](https://huggingface.co/datasets/R2E-Gym/R2E-Gym-Subset) and [CommitPackFT](https://huggingface.co/datasets/bigcode/commitpackft). Every project that appears in one of the benchmarks is left out.

**Which version is used.** A tenth of the questions is held back from the training, and both versions answer them. The trained version only becomes the default if it answers more of them correctly than the original one.

**Which cases.** The 150 of the third test again, within the same rules and limits. Each version works on them once. The code that lets RedToGreen work with a small model was finished before I knew any result of the third test.

**What counts.** Two questions, both with the same threshold of 5% as in the third test:

- Does RedToGreen with the default version fix more cases than the project's own formatters without any AI? If not, the small model isn't worth using.
- Does the trained version fix more cases than the original one?

I also show how far the small model is behind the large one.

## Benchmark 2: issues

**Data.** [SWE-rebench, July 2026](https://hub.harborframework.com/datasets/ibragim-badertdinov/swe-rebench-07-2026) has 111 tasks made from real GitHub issues. RedToGreen only supports Python, and only 20 of the tasks are about Python projects, so I use all 20. With so few tasks, the intervals are wide.

**Which tasks.** The tasks come as images for Intel processors, which my Apple computer has to emulate. So a task only counts if its hidden tests fail without a fix here, and pass with its own fix. [tasks.jsonl](swe-rebench-07-2026/tasks.jsonl) lists the result for every task.

**Time.** The tasks allow 50 minutes for native Intel machines. Emulation is slower, so only the common limit of 60 minutes applies here.

**What a system may see.** The issue, and the project just before the fix. While a system works, the task's container can only reach PyPI, through the same proxy that the App uses. The hidden tests are added after that, by [Harbor](https://harborframework.com), which runs the tasks.

**The real check** is the task's hidden tests.

**The systems**

- *RedToGreen* runs the same code as the App for a labeled issue. It writes a failing test, then a fix that makes it pass. If it can't do that, it hands in nothing.
- *One prompt* asks the model once. It sees the issue and the files that the issue mentions. The files that share the most words with the issue fill the rest of its memory. Every answer counts as handed in, because nothing checks it.
