# CI-REPAIR-BENCH: test cases

### All cases (50)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 27 (54%) | 40% to 67% | 27 (54%) | 27 of 31 (87%) | 4 | 5.2 min | $0.0326 |
| One prompt | 26 (52%) | 39% to 65% | - | 26 of 40 (65%) | 1 | 0.1 min | $0.0064 |
| Formatters, no AI | 10 (20%) | 11% to 33% | - | 10 of 20 (50%) | 0 | 0.5 min | $0.0000 |

### Only formatting or linting (15)

| System | Fixed | 95% interval | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 9 (60%) | 36% to 80% | 9 of 9 (100%) | 0 | 2.4 min | $0.0034 |
| One prompt | 9 (60%) | 36% to 80% | 9 of 14 (64%) | 1 | 0.1 min | $0.0034 |
| Formatters, no AI | 5 (33%) | 15% to 58% | 5 of 8 (62%) | 0 | 0.5 min | $0.0000 |

### Everything else (35)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 18 (51%) | 36% to 67% | 18 (51%) | 18 of 22 (82%) | 4 | 7.0 min | $0.0451 |
| One prompt | 17 (49%) | 33% to 64% | - | 17 of 26 (65%) | 0 | 0.2 min | $0.0077 |
| Formatters, no AI | 5 (14%) | 6% to 29% | - | 5 of 12 (42%) | 0 | 0.4 min | $0.0000 |

### Is the difference real?

| Compared with | Only RedToGreen | Only the other | By chance |
| --- | --- | --- | --- |
| One prompt: fixed | 8 | 7 | 100.0% |
| One prompt: wrong patch | 3 | 13 | 2.1% |
| Formatters, no AI: fixed | 19 | 2 | less than 0.1% |
| Formatters, no AI: wrong patch | 3 | 9 | 14.6% |

Each row counts the cases where the two systems differ. A wrong patch is one that fails the real
check. The last column says how often chance alone would lead to a gap this large, if both systems
were equally good.

### Runs that downloaded the project itself from PyPI

- RedToGreen: 95, 160, 420, 204, 326, 76, 186, 169, 69, 407, 386, 500, 155, 508, 182, 187, 202, 172, 196
- One prompt: 95, 160, 204, 326, 186, 169, 69, 386, 500, 155, 508, 182, 187, 202, 196, 572
- Formatters, no AI: 160, 326, 186, 500, 508, 187, 196

### All cases without such a run (30)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 15 (50%) | 33% to 67% | 15 (50%) | 15 of 17 (88%) | 2 | 4.0 min | $0.0303 |
| One prompt | 15 (50%) | 33% to 67% | - | 15 of 24 (62%) | 0 | 0.1 min | $0.0082 |
| Formatters, no AI | 5 (17%) | 7% to 34% | - | 5 of 13 (38%) | 0 | 0.6 min | $0.0000 |
