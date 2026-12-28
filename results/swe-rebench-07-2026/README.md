# SWE-rebench, July 2026

### All tasks (20)

| System | Fixed | 95% interval | Right patches | Wrong fixes | Median time | Cost each |
| --- | --- | --- | --- | --- | --- | --- |
| RedToGreen | 9 (45%) | 26% to 66% | 9 of 18 (50%) | 9 | 9.2 min | $0.0987 |
| One prompt | 3 (15%) | 5% to 36% | 3 of 13 (23%) | 10 | 2.2 min | $0.0093 |

### Is the difference real?

| Compared with | Only RedToGreen | Only the other | By chance |
| --- | --- | --- | --- |
| One prompt: fixed | 6 | 0 | 3.1% |
| One prompt: wrong patch | 3 | 4 | 100.0% |

Each row counts the cases where the two systems differ. A wrong patch is one that fails the real
check. The last column says how often chance alone would lead to a gap this large, if both systems
were equally good.

### Runs that downloaded the project itself from PyPI

None.
