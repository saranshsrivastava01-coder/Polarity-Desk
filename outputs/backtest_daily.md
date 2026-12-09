# Back-test — daily, 490 symbols, 198644 signals

Returns are direction-adjusted (short = inverse). Baseline = same direction, every bar.

| Horizon | n | Mean ret | Hit rate | Baseline mean (long) | Baseline hit (long) |
|---|---|---|---|---|---|
| 5 bars | 198302 | 0.08% | 49.8% | 0.58% | 51.8% |
| 10 bars | 197593 | 0.02% | 49.9% | 1.12% | 53.1% |
| 20 bars | 196125 | -0.00% | 49.9% | 2.23% | 55.0% |

### Splits at 10 bars

| Bucket | n | Mean ret | Hit rate |
|---|---|---|---|
| all longs (res->sup) | 99550 | 1.17% | 53.3% |
| all shorts (sup->res) | 98043 | -1.15% | 46.5% |
| vol confirmed | 61230 | 0.41% | 50.4% |
| not vol confirmed | 136363 | -0.15% | 49.7% |
| low score | 66124 | -0.15% | 49.8% |
| mid score | 65968 | 0.11% | 50.1% |
| high score | 65501 | 0.10% | 49.9% |