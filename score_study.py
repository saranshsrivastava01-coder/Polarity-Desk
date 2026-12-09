"""
score_study.py -- do alternative score weightings rank signals better than the
current one?  Uses outputs/backtest_<tf>_signals.csv (from backtest.py).

Excess return = direction-adjusted return minus the same-direction any-bar
baseline.  A good score puts high-excess signals at the top.  Weights are fitted
on half the symbols and judged on the other half, so it isn't grading its own homework.
Usage: python score_study.py [daily|weekly]
"""
import os, re, sys
import numpy as np, pandas as pd

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "outputs")
tf = sys.argv[1] if len(sys.argv) > 1 else "weekly"
h = {"daily": 10, "weekly": 8}[tf]

r = pd.read_csv(os.path.join(OUT, f"backtest_{tf}_signals.csv")).dropna(subset=[f"r{h}"])
md = open(os.path.join(OUT, f"backtest_{tf}.md")).read()
bm = float(re.search(rf"^\| {h} bars \| \d+ \| [-\d.]+% \| [\d.]+% \| ([-\d.]+)%", md, re.M).group(1)) / 100
r["ex"] = r[f"r{h}"] - r["dir"] * bm
r["vol"] = r["vol"].astype(int)
r["age"] = r["age"].clip(upper=1)
r["t6"] = r["touches"].clip(upper=6)

variants = {
    "old score (10/touch, +15 vol, +20 age)": 10 * r.t6 + 15 * r.vol + 20 * r.age,
    "volume only": r.vol.astype(float) + 0.001 * r.age,
    "NEW score (2/touch, +40 vol, +20 age)": 2 * r.t6 + 40 * r.vol + 20 * r.age,
    "no touches (+15 vol, +20 age)": 15 * r.vol + 20 * r.age,
    "age only": r.age,
    "touches only": r.t6.astype(float),
}

# fit on even-numbered symbols, test on odd
syms = sorted(r.symbol.unique()); train_s = set(syms[::2])
tr, te = r[r.symbol.isin(train_s)], r[~r.symbol.isin(train_s)]
X = lambda d: np.column_stack([np.ones(len(d)), d.vol, d.age, d.t6, d.t6 ** 2])
beta, *_ = np.linalg.lstsq(X(tr), tr.ex, rcond=None)
variants["fitted on train half (OLS)"] = pd.Series(X(r) @ beta, index=r.index)
print(f"{tf}, {h}-bar hold, {len(r)} signals, {len(syms)} symbols; fitted coefs "
      f"[const, vol, age, touches, touches^2] = {np.round(beta * 100, 3)} (% units)\n")

def rank_table(d, name_filter=None):
    rows = []
    for name, sc in variants.items():
        s = sc.loc[d.index]
        q = pd.qcut(s.rank(method="first"), 5, labels=False)
        by = d.groupby(q).ex.mean() * 100
        se = d.ex.std() / np.sqrt(len(d) / 5) * 100
        rows.append([name, by.iloc[0], by.iloc[-1], by.iloc[-1] - by.iloc[0], se * 1.41, s.rank().corr(d.ex.rank())])
    return pd.DataFrame(rows, columns=["score", "bottom 20% excess", "top 20% excess", "top - bottom", "approx se of gap", "rank corr"]).round(2)

print("ALL signals (in-sample for the fitted row):"); print(rank_table(r).to_string(index=False))
print("\nHELD-OUT symbols only (fair test of the fitted row):"); print(rank_table(te).to_string(index=False))
for label, d in [("longs (res->sup)", te[te.dir == 1]), ("shorts (sup->res)", te[te.dir == -1])]:
    print(f"\nHeld-out, {label}:"); print(rank_table(d).to_string(index=False))
