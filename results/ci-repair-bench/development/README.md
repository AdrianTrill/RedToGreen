# CI-REPAIR-BENCH: development cases

### All cases (15)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 12 (80%) | 55% to 93% | 12 (80%) | 12 of 13 (92%) | 1 | 4.6 min | $0.0202 |
| One prompt | 7 (47%) | 25% to 70% | - | 7 of 14 (50%) | 0 | 0.1 min | $0.0056 |
| Formatters, no AI | 4 (27%) | 11% to 52% | - | 4 of 7 (57%) | 0 | 0.4 min | $0.0000 |

### Only formatting or linting (6)

| System | Fixed | 95% interval | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 6 (100%) | 61% to 100% | 6 of 6 (100%) | 0 | 2.8 min | $0.0048 |
| One prompt | 2 (33%) | 10% to 70% | 2 of 5 (40%) | 0 | 0.5 min | $0.0071 |
| Formatters, no AI | 4 (67%) | 30% to 90% | 4 of 5 (80%) | 0 | 0.5 min | $0.0000 |

### Everything else (9)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 6 (67%) | 35% to 88% | 6 (67%) | 6 of 7 (86%) | 1 | 5.8 min | $0.0305 |
| One prompt | 5 (56%) | 27% to 81% | - | 5 of 9 (56%) | 0 | 0.1 min | $0.0046 |
| Formatters, no AI | 0 (0%) | 0% to 30% | - | 0 of 2 (0%) | 0 | 0.4 min | $0.0000 |

### Is the difference real?

| Compared with | Only RedToGreen | Only the other | By chance |
| --- | --- | --- | --- |
| One prompt: fixed | 5 | 0 | 6.2% |
| One prompt: wrong patch | 0 | 6 | 3.1% |
| Formatters, no AI: fixed | 8 | 0 | 0.8% |
| Formatters, no AI: wrong patch | 0 | 2 | 50.0% |

Each row counts the cases where the two systems differ. A wrong patch is one that fails the real
check. The last column says how often chance alone would lead to a gap this large, if both systems
were equally good.

### Runs that downloaded the project itself from PyPI

- RedToGreen: 86, 171, 180, 74, 64, 574, 519
- One prompt: 86, 171, 180, 74, 64, 574, 519

### All cases without such a run (8)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 5 (62%) | 31% to 86% | 5 (62%) | 5 of 6 (83%) | 1 | 2.7 min | $0.0334 |
| One prompt | 1 (12%) | 2% to 47% | - | 1 of 7 (14%) | 0 | 0.8 min | $0.0092 |
| Formatters, no AI | 4 (50%) | 22% to 78% | - | 4 of 7 (57%) | 0 | 0.5 min | $0.0000 |
