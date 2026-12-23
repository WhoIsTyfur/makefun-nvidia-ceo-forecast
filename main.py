"""Forecast Polymarket "Next CEO of NVIDIA?" Yes prices, minute by minute, 4 hours ahead, as five quantiles.

For each case file in the input dir, for every market and every minute h = 1..240 after the checkpoint, write the
0.05/0.25/0.5/0.75/0.95 quantiles of that minute's price.

Model: the quantiles of a market's h-minute price change are read from its own lookback (recency-weighted empirical
h-step changes), blended with a pooled distribution of all markets' changes normalized by price level, scaled, and
added to a center (the last price, or a recent robust level when the last tick is an unconfirmed spike).
"""
import json
import math
import os

TAUS = [0.05, 0.25, 0.5, 0.75, 0.95]
ANCHORS = [1, 2, 3, 5, 8, 12, 18, 25, 35, 50, 70, 95, 125, 160, 200, 240]

DEFAULT = {
    "w_own": 0.5,        # weight of a market's own quantiles vs the pooled ones (full history)
    "own_full": 1440,    # minutes of history for the full own weight
    "half_life": 0.0,    # recency half-life of change samples in minutes (0 = unweighted)
    "lvl_pow": 0.5,      # pooled normalization: (p(1-p))^lvl_pow
    "m_in": 1.0,         # multiplier on the 25/75 quantile offsets
    "m_out": 1.0,        # multiplier on the 5/95 quantile offsets
    "spike": 0,          # 1 = center on the recent median when the last tick is an unconfirmed jump
    "spike_n": 5,        # minutes of the recent window for the spike check
    "spike_k": 0.5,      # how far to move toward the recent median (0..1)
}


def level_scale(x, pw):
    x = min(max(x, 0.005), 0.995)
    return (x * (1.0 - x)) ** pw


def wquantiles(pairs, total_w, taus):
    """pairs: sorted list of (value, weight). Weighted quantiles with midpoint interpolation."""
    out = []
    if not pairs:
        return [0.0] * len(taus)
    acc = 0.0
    cum = []
    for v, w in pairs:
        cum.append(acc + 0.5 * w)
        acc += w
    j = 0
    n = len(pairs)
    for tau in taus:
        target = tau * total_w
        while j < n - 1 and cum[j + 1] < target:
            j += 1
        if target <= cum[0]:
            out.append(pairs[0][0])
        elif j >= n - 1:
            out.append(pairs[-1][0])
        else:
            c0, c1 = cum[j], cum[j + 1]
            f = (target - c0) / (c1 - c0) if c1 > c0 else 0.0
            out.append(pairs[j][0] * (1 - f) + pairs[j + 1][0] * f)
    return out


def interp_anchor(table, h):
    if h in table:
        return table[h]
    lo = max(a for a in ANCHORS if a <= h)
    hi = min(a for a in ANCHORS if a >= h)
    w = (math.log(h) - math.log(lo)) / (math.log(hi) - math.log(lo))
    return [table[lo][k] * (1 - w) + table[hi][k] * w for k in range(5)]


def center_of(p, prm):
    x = p[-1]
    if not prm["spike"] or len(p) < prm["spike_n"] + 2:
        return x
    recent = sorted(p[-prm["spike_n"] - 1:-1])
    med = recent[len(recent) // 2]
    prev = p[-2]
    # the last tick jumped away from a level that held over the recent window
    if abs(x - prev) > 0 and abs(prev - med) < 0.25 * abs(x - prev):
        return x + prm["spike_k"] * (med - x)
    return x


def forecast_case(case, params=None):
    prm = dict(DEFAULT)
    if params:
        prm.update(params)
    horizon = case["horizon_minutes"]
    markets = case["markets"]
    hl = prm["half_life"]
    decay = math.log(2) / hl if hl > 0 else 0.0
    own = []
    pooled_raw = {a: [] for a in ANCHORS}
    for m in markets:
        p = [float(v) for v in m["prices"]]
        n = len(p)
        sc = level_scale(sum(p[-240:]) / len(p[-240:]), prm["lvl_pow"])
        tab = {}
        for a in ANCHORS:
            if n <= a:
                tab[a] = None
                continue
            if decay:
                pairs = [(p[t + a] - p[t], math.exp(-decay * (n - 1 - a - t))) for t in range(n - a)]
            else:
                pairs = [(p[t + a] - p[t], 1.0) for t in range(n - a)]
            pairs.sort()
            tw = sum(w for _, w in pairs)
            tab[a] = wquantiles(pairs, tw, TAUS)
            pooled_raw[a].extend((v / sc, w / tw) for v, w in pairs)
        own.append((p, sc, tab, n))
    pooled = {}
    for a in ANCHORS:
        v = pooled_raw[a]
        v.sort()
        pooled[a] = wquantiles(v, sum(w for _, w in v), TAUS) if v else [0.0] * 5

    mult = [prm["m_out"], prm["m_in"], 1.0, prm["m_in"], prm["m_out"]]
    out = []
    for m, (p, sc, tab, n) in zip(markets, own):
        x = center_of(p, prm)
        w_own = prm["w_own"] * min(1.0, n / prm["own_full"])
        mixed = {}
        for a in ANCHORS:
            pq = [v * sc for v in pooled[a]]
            oq = tab[a]
            if oq is None:
                mq = pq
            else:
                mq = [w_own * oq[k] + (1 - w_own) * pq[k] for k in range(5)]
            mixed[a] = [mq[2] + (mq[k] - mq[2]) * mult[k] for k in range(5)]
        rows = []
        for h in range(1, horizon + 1):
            dq = interp_anchor(mixed, min(h, ANCHORS[-1]))
            row = []
            prev = 0.0
            for k in range(5):
                q = min(1.0, max(0.0, x + dq[k]))
                if k and q < prev:
                    q = prev
                q = round(q, 6)
                row.append(q)
                prev = q
            rows.append(row)
        out.append({"id": m["id"], "q": rows})
    return {"forecasts": out}


def main():
    in_dir = os.environ.get("MAKEFUN_INPUT_DIR", "/input")
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    names = sorted(f for f in os.listdir(in_dir) if f.endswith(".in"))
    for name in names:
        with open(os.path.join(in_dir, name), encoding="utf-8") as fh:
            case = json.load(fh)
        res = forecast_case(case)
        with open(os.path.join(out_dir, name[:-3] + ".out"), "w", encoding="utf-8") as fh:
            json.dump(res, fh, separators=(",", ":"))


if __name__ == "__main__":
    main()
