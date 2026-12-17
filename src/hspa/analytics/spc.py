"""Statistical process control (SPC) for health-system KPIs.

XmR (individuals and moving-range) charts with the run rules used in NHS "Making Data Count"
and common QI practice:

  1. a point outside the 3-sigma process limits
  2. a run of 7 or more consecutive points on one side of the centre line (a shift)
  3. 6 or more consecutive points all increasing or all decreasing (a trend)
  4. 2 of 3 consecutive points beyond 2 sigma on the same side

When a sustained shift is confirmed, limits are recalculated from the new phase
("re-basing"), which is how an improvement such as a new triage model is locked in.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

D2 = 1.128  # bias constant for the moving range of n = 2


@dataclass
class Phase:
    start: int
    end: int          # exclusive
    centre: float
    sigma: float


def xmr_limits(x: np.ndarray) -> tuple[float, float]:
    """Centre line and sigma estimated from the average moving range (robust to shifts within phase)."""
    mr = np.abs(np.diff(x))
    return float(np.mean(x)), float(np.mean(mr) / D2) if len(mr) else 0.0


def detect_signals(x: np.ndarray, centre: float, sigma: float, run_len: int = 7, trend_len: int = 6) -> dict:
    n = len(x)
    out = {k: np.zeros(n, dtype=bool) for k in ("outside", "shift", "trend", "two_of_three")}
    out["outside"] = np.abs(x - centre) > 3 * sigma
    side = np.sign(x - centre)
    run = 1
    for i in range(1, n):
        run = run + 1 if side[i] == side[i - 1] and side[i] != 0 else 1
        if run >= run_len:
            out["shift"][i - run + 1:i + 1] = True
    d = np.sign(np.diff(x))
    run = 1
    for i in range(1, len(d)):
        run = run + 1 if d[i] == d[i - 1] and d[i] != 0 else 1
        if run >= trend_len - 1:
            out["trend"][i - run + 1:i + 2] = True
    beyond = np.abs(x - centre) > 2 * sigma
    for i in range(2, n):
        w = slice(i - 2, i + 1)
        if beyond[w].sum() >= 2 and abs(side[w].sum()) >= 2:
            out["two_of_three"][w] = beyond[w] & (side[w] == np.sign(side[w].sum()))
    return out


def phased_xmr(series: pd.Series, breaks=None, auto: bool = False, baseline: int = 12,
               run_len: int = 7) -> tuple[pd.DataFrame, list[Phase]]:
    """Fit an XmR chart with separate limits for each process phase.

    breaks : dates of *known* process changes (here taken from the SCD2 facility dimension,
             e.g. a new triage model or added beds). Re-basing only at explained changes is
             standard QI practice; seasonal crowding then shows up as special cause, which
             is what it is.
    auto   : additionally re-base at any sustained run of `run_len` points that starts after a
             `baseline`-point baseline (exploratory use only).
    """
    x = series.to_numpy(dtype=float)
    idx = pd.DatetimeIndex(series.index)
    cuts = sorted({int(idx.searchsorted(pd.Timestamp(b))) for b in (breaks or [])} - {0, len(x)})
    bounds = [0] + cuts + [len(x)]
    phases: list[Phase] = []
    for a, b in zip(bounds[:-1], bounds[1:]):
        start = a
        while start < b:
            end = b
            if auto and b - start >= 2 * baseline:
                c, s = xmr_limits(x[start:start + baseline])
                sig = detect_signals(x[start:b], c, s, run_len)["shift"]
                runs = np.flatnonzero(sig[baseline:] & ~np.r_[False, sig[baseline:-1]]) + baseline
                if len(runs) and b - (start + runs[0]) >= baseline:
                    end = start + int(runs[0])
            c, s = xmr_limits(x[start:end])
            phases.append(Phase(start, end, c, s))
            start = end
    rows = []
    for ph in phases:
        seg = x[ph.start:ph.end]
        sig = detect_signals(seg, ph.centre, ph.sigma, run_len)
        for j, v in enumerate(seg):
            rows.append({
                "period": series.index[ph.start + j], "value": v, "centre": ph.centre,
                "ucl": ph.centre + 3 * ph.sigma, "lcl": max(ph.centre - 3 * ph.sigma, 0.0),
                "phase": len([p for p in phases if p.start <= ph.start]),
                **{f"sig_{k}": bool(sig[k][j]) for k in sig},
            })
    df = pd.DataFrame(rows)
    df["special_cause"] = df[[c for c in df if c.startswith("sig_")]].any(axis=1)
    return df, phases
