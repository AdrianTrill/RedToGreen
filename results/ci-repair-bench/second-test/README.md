# CI-REPAIR-BENCH: second test cases

### All cases (44)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 28 (64%) | 49% to 76% | 28 (64%) | 28 of 31 (90%) | 3 | 6.6 min | $0.0202 |
| One prompt | 28 (64%) | 49% to 76% | - | 28 of 40 (70%) | 2 | 0.1 min | $0.0055 |
| Formatters, no AI | 11 (25%) | 15% to 39% | - | 11 of 17 (65%) | 1 | 0.9 min | $0.0000 |

### Only formatting or linting (21)

| System | Fixed | 95% interval | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 15 (71%) | 50% to 86% | 15 of 15 (100%) | 0 | 3.5 min | $0.0053 |
| One prompt | 16 (76%) | 55% to 89% | 16 of 21 (76%) | 0 | 0.1 min | $0.0024 |
| Formatters, no AI | 9 (43%) | 24% to 63% | 9 of 12 (75%) | 0 | 1.0 min | $0.0000 |

### Everything else (23)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 13 (57%) | 37% to 74% | 13 (57%) | 13 of 16 (81%) | 3 | 11.6 min | $0.0338 |
| One prompt | 12 (52%) | 33% to 71% | - | 12 of 19 (63%) | 2 | 0.2 min | $0.0083 |
| Formatters, no AI | 2 (9%) | 2% to 27% | - | 2 of 5 (40%) | 1 | 0.8 min | $0.0000 |

### Is the difference real?

| Compared with | Only RedToGreen | Only the other | By chance |
| --- | --- | --- | --- |
| One prompt: fixed | 6 | 6 | 100.0% |
| One prompt: wrong patch | 1 | 10 | 1.2% |
| Formatters, no AI: fixed | 19 | 2 | less than 0.1% |
| Formatters, no AI: wrong patch | 2 | 5 | 45.3% |

Each row counts the cases where the two systems differ. A wrong patch is one that fails the real
check. The last column says how often chance alone would lead to a gap this large, if both systems
were equally good.

### Runs that downloaded the project itself from PyPI

- RedToGreen: 72, 87, 152, 188, 84, 165, 154, 198, 408, 195, 179
- One prompt: 72, 87, 188, 84, 165, 154, 198, 195, 179
- Formatters, no AI: 72, 198, 179

### All cases without such a run (33)

| System | Fixed | 95% interval | Fixed after a second try | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 18 (55%) | 38% to 70% | 18 (55%) | 18 of 20 (90%) | 2 | 4.4 min | $0.0206 |
| One prompt | 20 (61%) | 44% to 75% | - | 20 of 30 (67%) | 1 | 0.1 min | $0.0068 |
| Formatters, no AI | 9 (27%) | 15% to 44% | - | 9 of 13 (69%) | 0 | 1.0 min | $0.0000 |
