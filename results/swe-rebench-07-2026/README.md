# SWE-rebench, July 2026

### All tasks (20)

| System | Fixed | 95% interval | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 9 (45%) | 26% to 66% | 9 of 18 (50%) | 9 | 9.2 min | $0.0987 |
| One prompt | 4 (20%) | 8% to 42% | 4 of 15 (27%) | 11 | 2.0 min | $0.0179 |

### Is the difference real?

| Compared with | Only RedToGreen | Only the other | By chance |
| --- | --- | --- | --- |
| One prompt: fixed | 6 | 1 | 12.5% |
| One prompt: wrong patch | 2 | 4 | 68.8% |

Each row counts the cases where the two systems differ. A wrong patch is one that fails the real
check. The last column says how often chance alone would lead to a gap this large, if both systems
were equally good.

### Runs that downloaded the project itself from PyPI

None.
