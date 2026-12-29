# CI-REPAIR-BENCH: test cases

### All cases (50)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 27 (54%) | 40% to 67% | 27 (54%) | 27 of 31 (87%) | 4 | 5.2 min | $0.0326 |
| One prompt | 27 (54%) | 40% to 67% | - | 27 of 40 (68%) | 2 | 0.1 min | $0.0080 |
| Formatters, no AI | 13 (26%) | 16% to 40% | - | 13 of 24 (54%) | 0 | 0.4 min | $0.0000 |

### Only formatting or linting (15)

| System | Fixed | 95% interval | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 9 (60%) | 36% to 80% | 9 of 9 (100%) | 0 | 2.4 min | $0.0034 |
| One prompt | 9 (60%) | 36% to 80% | 9 of 13 (69%) | 1 | 0.1 min | $0.0053 |
| Formatters, no AI | 8 (53%) | 30% to 75% | 8 of 11 (73%) | 0 | 0.4 min | $0.0000 |

### Everything else (35)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 18 (51%) | 36% to 67% | 18 (51%) | 18 of 22 (82%) | 4 | 7.0 min | $0.0451 |
| One prompt | 18 (51%) | 36% to 67% | - | 18 of 27 (67%) | 1 | 0.2 min | $0.0092 |
| Formatters, no AI | 5 (14%) | 6% to 29% | - | 5 of 13 (38%) | 0 | 0.4 min | $0.0000 |

### Is the difference real?

| Compared with | Only RedToGreen | Only the other | By chance |
| --- | --- | --- | --- |
| One prompt: fixed | 10 | 10 | 100.0% |
| One prompt: wrong patch | 3 | 12 | 3.5% |
| Formatters, no AI: fixed | 19 | 5 | 0.7% |
| Formatters, no AI: wrong patch | 2 | 9 | 6.5% |

Each row counts the cases where the two systems differ. A wrong patch is one that fails the real
check. The last column says how often chance alone would lead to a gap this large, if both systems
were equally good.

### Runs that downloaded the project itself from PyPI

- RedToGreen: 95, 160, 420, 204, 326, 76, 186, 169, 69, 407, 386, 500, 155, 508, 182, 187, 202, 172, 196
- One prompt: 95, 160, 204, 186, 169, 69, 386, 500, 155, 508, 182, 187, 202, 172, 196
- Formatters, no AI: 160, 326, 186, 500, 508, 187, 196

### All cases without such a run (31)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 15 (48%) | 32% to 65% | 15 (48%) | 15 of 17 (88%) | 2 | 4.0 min | $0.0294 |
| One prompt | 15 (48%) | 32% to 65% | - | 15 of 25 (60%) | 1 | 0.1 min | $0.0092 |
| Formatters, no AI | 8 (26%) | 14% to 43% | - | 8 of 16 (50%) | 0 | 0.4 min | $0.0000 |
