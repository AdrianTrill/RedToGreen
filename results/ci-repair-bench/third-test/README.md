# CI-REPAIR-BENCH: third test cases

### All cases (150)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 116 (77%) | 70% to 83% | 119 (79%) | 116 of 134 (87%) | 10 | 15.8 min | $0.0491 |
| One prompt | 94 (63%) | 55% to 70% | - | 94 of 129 (73%) | 5 | 0.2 min | $0.0069 |
| Formatters, no AI | 40 (27%) | 20% to 34% | - | 40 of 66 (61%) | 1 | 1.9 min | $0.0000 |

### Only formatting or linting (52)

| System | Fixed | 95% interval | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 50 (96%) | 87% to 99% | 50 of 50 (100%) | 0 | 8.0 min | $0.0219 |
| One prompt | 45 (87%) | 75% to 93% | 45 of 51 (88%) | 0 | 0.1 min | $0.0030 |
| Formatters, no AI | 30 (58%) | 44% to 70% | 30 of 34 (88%) | 0 | 2.2 min | $0.0000 |

### Everything else (98)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 66 (67%) | 58% to 76% | 69 (70%) | 66 of 84 (79%) | 10 | 18.1 min | $0.0636 |
| One prompt | 49 (50%) | 40% to 60% | - | 49 of 78 (63%) | 5 | 0.3 min | $0.0090 |
| Formatters, no AI | 10 (10%) | 6% to 18% | - | 10 of 32 (31%) | 1 | 1.9 min | $0.0000 |

### Is the difference real?

| Compared with | Only RedToGreen | Only the other | By chance |
| --- | --- | --- | --- |
| One prompt: fixed | 23 | 1 | less than 0.1% |
| One prompt: wrong patch | 6 | 23 | 0.2% |
| Formatters, no AI: fixed | 76 | 0 | less than 0.1% |
| Formatters, no AI: wrong patch | 10 | 18 | 18.5% |

Each row counts the cases where the two systems differ. A wrong patch is one that fails the real
check. The last column says how often chance alone would lead to a gap this large, if both systems
were equally good.

### What the sandbox and the reviewer are worth

| RedToGreen's patches | Right |
| --- | --- |
| Tested in the sandbox | 92 of 102 (90%) |
| Untested | 24 of 32 (75%) |
| The reviewer would merge it | 114 of 128 (89%) |
| The reviewer has doubts | 2 of 3 (67%) |
| The reviewer has no opinion | 0 of 3 (0%) |

### Runs that downloaded the project itself from PyPI

- RedToGreen: 191, 164, 378, 512, 78, 203, 159, 507, 150, 569, 85, 503, 184, 189, 421, 175, 174, 573, 153, 392, 176, 226, 396, 496, 516, 162, 166, 459, 284, 144, 81, 170, 406, 502, 518, 91, 90, 177, 96, 563, 413, 89, 36, 381, 173, 570, 88, 295, 167, 417, 156, 168, 181, 178
- One prompt: 191, 164, 378, 512, 203, 159, 507, 150, 85, 503, 184, 189, 175, 174, 573, 153, 392, 176, 396, 496, 516, 162, 166, 144, 81, 170, 502, 518, 91, 177, 89, 36, 381, 173, 295, 156, 168, 181, 178
- Formatters, no AI: 512, 507, 503, 189, 392, 176, 162, 144, 406, 518, 91, 177, 381, 366, 14

### All cases without such a run (94)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 71 (76%) | 66% to 83% | 71 (76%) | 71 of 81 (88%) | 4 | 13.1 min | $0.0460 |
| One prompt | 58 (62%) | 52% to 71% | - | 58 of 81 (72%) | 3 | 0.1 min | $0.0069 |
| Formatters, no AI | 30 (32%) | 23% to 42% | - | 30 of 48 (62%) | 1 | 2.4 min | $0.0000 |
