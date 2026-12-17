"""Risk-adjusted 30-day readmission: patient-level model, facility O/E ratios and funnel plot.

A facility's crude readmission rate partly reflects its patients (older, more chronic
conditions, more mental health admissions). Risk adjustment removes that:

1. Fit a patient-level model of readmission on case-mix only (age, sex, chronic conditions,
   prior admissions, diagnosis group, admission source, length of stay, disposition).
   The facility is deliberately *not* a feature.
2. Expected readmissions per facility = sum of out-of-fold predicted probabilities.
3. Observed / expected (O/E) ratio, with exact Poisson control limits that depend on the
   facility's size: a funnel plot. Points beyond the 99.8 % limit are statistical outliers.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import chi2
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

NUMERIC = ["age_at_admit", "chronic_conditions", "prior_admissions", "log_los"]
CATEGORICAL = ["sex", "diagnosis_group", "admit_source", "discharge_disposition", "discharged_fri_to_sun"]


def features(df: pd.DataFrame) -> pd.DataFrame:
    X = df.copy()
    X["log_los"] = np.log1p(X.los_days.clip(lower=0))
    X["prior_admissions"] = X.prior_admissions.clip(upper=10)
    X["discharged_fri_to_sun"] = X.discharged_fri_to_sun.astype(str)
    return X[NUMERIC + CATEGORICAL]


def models() -> dict:
    pre = ColumnTransformer([("num", StandardScaler(), NUMERIC),
                             ("cat", OneHotEncoder(handle_unknown="ignore"), CATEGORICAL)])
    return {
        "logistic": Pipeline([("pre", pre), ("clf", LogisticRegression(max_iter=2000))]),
        "gradient_boosting": Pipeline([("pre", ColumnTransformer([
            ("num", "passthrough", NUMERIC),
            ("cat", OneHotEncoder(handle_unknown="ignore", sparse_output=False), CATEGORICAL)])),
            ("clf", HistGradientBoostingClassifier(max_iter=200, learning_rate=0.08, max_leaf_nodes=31,
                                                   random_state=0))]),
    }


def poisson_limits(expected: np.ndarray, p: float) -> tuple[np.ndarray, np.ndarray]:
    """Exact Poisson limits for O/E when the true ratio is 1."""
    lo = chi2.ppf((1 - p) / 2, 2 * expected) / 2 / expected
    hi = chi2.ppf(1 - (1 - p) / 2, 2 * (expected + 1)) / 2 / expected
    return lo, hi


def calibration(y: np.ndarray, p: np.ndarray, bins: int = 10) -> pd.DataFrame:
    q = pd.qcut(p, bins, labels=False, duplicates="drop")
    return (pd.DataFrame({"bin": q, "y": y, "p": p}).groupby("bin")
            .agg(predicted=("p", "mean"), observed=("y", "mean"), n=("y", "size")).reset_index())


def risk_adjust(stays: pd.DataFrame, seed: int = 0) -> dict:
    """stays: fct_admissions rows where is_index_stay."""
    X, y = features(stays), stays.is_readmitted_30d.astype(int).to_numpy()
    cv = StratifiedKFold(n_splits=5, shuffle=True, random_state=seed)
    perf, preds = [], {}
    for name, model in models().items():
        p = cross_val_predict(model, X, y, cv=cv, method="predict_proba")[:, 1]
        preds[name] = p
        perf.append({"model": name, "auc": roc_auc_score(y, p), "brier": brier_score_loss(y, p),
                     "mean_predicted": p.mean(), "observed_rate": y.mean()})
    perf = pd.DataFrame(perf).sort_values("auc", ascending=False)
    best = perf.model.iloc[0]
    p = preds[best]
    df = stays.assign(expected=p, observed=y)
    fac = df.groupby(["facility_code", "zone"]).agg(index_stays=("observed", "size"),
                                                    observed=("observed", "sum"),
                                                    expected=("expected", "sum")).reset_index()
    fac["crude_rate_pct"] = 100 * fac.observed / fac.index_stays
    fac["oe_ratio"] = fac.observed / fac.expected
    fac["risk_adjusted_rate_pct"] = fac.oe_ratio * 100 * y.mean()
    for level, tag in ((0.95, "95"), (0.998, "998")):
        lo, hi = poisson_limits(fac.expected.to_numpy(), level)
        fac[f"lo{tag}"], fac[f"hi{tag}"] = lo, hi
    fac["signal"] = np.select([fac.oe_ratio > fac.hi998, fac.oe_ratio < fac.lo998,
                               fac.oe_ratio > fac.hi95, fac.oe_ratio < fac.lo95],
                              ["Higher than expected (99.8%)", "Lower than expected (99.8%)",
                               "Higher (95%)", "Lower (95%)"], "As expected")
    # funnel curves across the range of expected counts, for plotting
    e = np.linspace(max(5, fac.expected.min() * 0.5), fac.expected.max() * 1.15, 120)
    funnel = pd.DataFrame({"expected": e})
    for level, tag in ((0.95, "95"), (0.998, "998")):
        funnel[f"lo{tag}"], funnel[f"hi{tag}"] = poisson_limits(e, level)
    # logistic coefficients (interpretable odds ratios)
    lr = models()["logistic"].fit(X, y)
    names = lr.named_steps["pre"].get_feature_names_out()
    odds = pd.DataFrame({"feature": names, "odds_ratio": np.exp(lr.named_steps["clf"].coef_[0])}).sort_values(
        "odds_ratio", ascending=False)
    return {"performance": perf, "best_model": best, "facility": fac, "funnel": funnel,
            "calibration": calibration(y, p), "odds_ratios": odds}
