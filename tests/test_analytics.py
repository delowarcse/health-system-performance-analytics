"""SPC, forecasting and risk adjustment on synthetic data with known answers."""
import numpy as np
import pandas as pd

from hspa.analytics import forecast, readmission, spc


def weekly(values, start="2025-01-06"):
    return pd.Series(values, index=pd.date_range(start, periods=len(values), freq="W-MON"))


def test_xmr_limits_match_textbook():
    x = np.array([10.0, 12, 11, 13, 12])
    centre, sigma = spc.xmr_limits(x)
    assert centre == x.mean()
    assert np.isclose(sigma, np.mean(np.abs(np.diff(x))) / 1.128)


def test_rules_fire_on_planted_signals():
    rng = np.random.default_rng(1)
    x = rng.normal(10, 1, 60)
    x[20] = 20                      # beyond 3 sigma
    x[40:48] += 2.5                 # sustained shift
    sig = spc.detect_signals(x, 10, 1)
    assert sig["outside"][20]
    assert sig["shift"][40:48].sum() >= 2


def test_phases_rebase_at_known_change():
    rng = np.random.default_rng(2)
    s = weekly(np.r_[rng.normal(2.4, 0.1, 18), rng.normal(1.5, 0.1, 40)])
    change = s.index[18]
    df, phases = spc.phased_xmr(s, breaks=[change])
    assert len(phases) == 2
    assert abs(phases[0].centre - 2.4) < 0.1 and abs(phases[1].centre - 1.5) < 0.1
    # with the re-base, a stable process after the change shows (almost) no special cause
    assert df.iloc[18:].special_cause.mean() < 0.15
    # without it, the whole post-change period is flagged
    df1, _ = spc.phased_xmr(s)
    assert df1.iloc[18:].special_cause.mean() > 0.5


def test_forecast_beats_seasonal_naive_on_seasonal_series():
    rng = np.random.default_rng(3)
    idx = pd.date_range("2024-01-01", periods=540, freq="D")
    dow = np.array([1.15, 1.05, 1.0, 0.98, 1.0, 0.9, 0.92])[idx.dayofweek]
    annual = 1 + 0.12 * np.cos(2 * np.pi * (idx.dayofyear - 15) / 365.25)
    y = pd.Series(rng.poisson(900 * dow * annual), index=idx, dtype=float)
    res = forecast.forecast(y, horizon=60)
    bt = res["backtest"].set_index("model")
    assert bt.loc[res["best_model"], "mase"] <= bt.loc["seasonal_naive", "mase"]
    fc = res["forecast"]
    assert len(fc) == 60
    assert (fc.lo95 <= fc.lo80).all() and (fc.lo80 <= fc.forecast).all() and (fc.forecast <= fc.hi80).all() and (fc.hi80 <= fc.hi95).all()


def test_poisson_limits_narrow_with_size():
    lo, hi = readmission.poisson_limits(np.array([20.0, 2000.0]), 0.998)
    assert lo[0] < lo[1] < 1 < hi[1] < hi[0]


def test_risk_adjustment_finds_the_outlier_not_the_sick_facility():
    """Facility S treats older, sicker patients (high crude rate, as expected after adjustment);
    facility X has average patients but a genuine excess. Only X should be flagged."""
    rng = np.random.default_rng(4)
    n = 12000
    fac = rng.choice(["A", "B", "S", "X"], n)
    age = rng.normal(60, 15, n) + np.where(fac == "S", 15, 0)
    chronic = rng.poisson(1.5 + np.where(fac == "S", 1.5, 0))
    logit = -3.2 + 0.03 * (age - 60) + 0.35 * chronic + np.where(fac == "X", 0.7, 0)
    y = rng.random(n) < 1 / (1 + np.exp(-logit))
    stays = pd.DataFrame({
        "facility_code": fac, "zone": "Z", "age_at_admit": age, "chronic_conditions": chronic,
        "prior_admissions": rng.poisson(0.5, n), "los_days": rng.gamma(2, 2.5, n), "sex": rng.choice(["F", "M"], n),
        "diagnosis_group": rng.choice(["Cardiac", "Respiratory", "Other medical"], n), "admit_source": "ED",
        "discharge_disposition": "Home", "discharged_fri_to_sun": rng.random(n) < 0.4, "is_readmitted_30d": y,
    })
    res = readmission.risk_adjust(stays)
    f = res["facility"].set_index("facility_code")
    assert f.loc["X", "signal"].startswith("Higher")
    assert f.loc["S", "crude_rate_pct"] > f.loc["A", "crude_rate_pct"]       # crude rate would wrongly blame S
    assert not f.loc["S", "signal"].startswith("Higher than expected")
    assert res["performance"].auc.max() > 0.65
    cal = res["calibration"]
    assert np.isclose(cal.predicted.mean(), cal.observed.mean(), atol=0.02)
