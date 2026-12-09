# Back-test — weekly, 490 symbols, 31545 signals

Returns are direction-adjusted (short = inverse). Baseline = same direction, every bar.

| Horizon | n | Mean ret | Hit rate | Baseline mean (long) | Baseline hit (long) |
|---|---|---|---|---|---|
| 4 bars | 31172 | 0.07% | 50.0% | 1.78% | 54.0% |
| 8 bars | 30661 | 0.36% | 51.2% | 3.63% | 55.8% |
| 13 bars | 29978 | 0.40% | 50.8% | 6.06% | 57.3% |

### Splits at 8 bars

| Bucket | n | Mean ret | Hit rate |
|---|---|---|---|
| all longs (res->sup) | 15825 | 3.61% | 56.5% |
| all shorts (sup->res) | 14836 | -3.12% | 45.6% |
| vol confirmed | 9189 | 1.83% | 53.0% |
| not vol confirmed | 21472 | -0.27% | 50.5% |
| low score | 10293 | -0.28% | 50.8% |
| mid score | 10152 | -0.23% | 50.1% |
| high score | 10216 | 1.59% | 52.7% |