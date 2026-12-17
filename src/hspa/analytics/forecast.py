"""Daily ED arrival forecasting with rolling-origin backtesting.

Three candidate models, compared out-of-sample on the same folds:

* seasonal naive  - same weekday last week (the baseline any model must beat)
* ETS             - Holt-Winters exponential smoothing, damped trend, weekly seasonality
* Poisson GLM     - log-linear regression on trend, day-of-week and annual Fourier terms

Accuracy is reported as MAE, MAPE and MASE (MAE scaled by the in-sample seasonal-naive
MAE; MASE < 1 means better than the naive baseline). The best model by MASE produces
the forward forecast with 80 % and 95 % prediction intervals from backtest residuals.
"""
from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from sklearn.linear_model import PoissonRegressor
from statsmodels.tsa.holtwinters import ExponentialSmoothing

H = 28   # forecast horizon (days)


def _design(dates: pd.DatetimeIndex, t0: pd.Timestamp) -> np.ndarray:
    t = (dates - t0).days.values / 365.25
    doy = dates.day_of_year.values
    dow = np.eye(7)[dates.day_of_week.values][:, 1:]
    four = np.column_stack([f(2 * np.pi * k * doy / 365.25) for k in (1, 2) for f in (np.sin, np.cos)])
    return np.column_stack([t, dow, four])


def fit_predict(name: str, train: pd.Series, horizon: int) -> np.ndarray:
    future = pd.date_range(train.index[-1] + pd.Timedelta(days=1), periods=horizon, freq="D")
    if name == "seasonal_naive":
        last_week = train.iloc[-7:].to_numpy()
        return np.resize(last_week, horizon)
    if name == "ets":
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            m = ExponentialSmoothing(train.to_numpy(), trend="add", damped_trend=True, seasonal="add",
                                     seasonal_periods=7, initialization_method="estimated").fit()
        return m.forecast(horizon)
    if name == "poisson_glm":
        t0 = train.index[0]
        m = PoissonRegressor(alpha=1e-6, max_iter=1000).fit(_design(train.index, t0), train.to_numpy())
        return m.predict(_design(future, t0))
    raise ValueError(name)


MODELS = ["seasonal_naive", "ets", "poisson_glm"]


def backtest(y: pd.Series, folds: int = 8, horizon: int = H, step: int = 14) -> pd.DataFrame:
    """Rolling-origin evaluation: each fold trains on everything before its origin."""
    scale = np.mean(np.abs(y.to_numpy()[7:] - y.to_numpy()[:-7]))   # in-sample seasonal-naive MAE
    rows = []
    for k in range(folds):
        origin = len(y) - horizon - (folds - 1 - k) * step
        train, test = y.iloc[:origin], y.iloc[origin:origin + horizon]
        for name in MODELS:
            pred = fit_predict(name, train, len(test))
            err = test.to_numpy() - pred
            rows.append({"fold": k, "origin": test.index[0], "model": name,
                         "mae": np.mean(np.abs(err)), "mape": 100 * np.mean(np.abs(err) / test.to_numpy()),
                         "mase": np.mean(np.abs(err)) / scale, "_resid": err})
    return pd.DataFrame(rows)


def forecast(y: pd.Series, horizon: int = 90) -> dict:
    bt = backtest(y)
    summary = bt.groupby("model")[["mae", "mape", "mase"]].mean().sort_values("mase")
    best = summary.index[0]
    resid = np.concatenate(bt[bt.model == best]._resid.to_numpy())
    pred = fit_predict(best, y, horizon)
    q = np.quantile(resid, [0.025, 0.10, 0.90, 0.975])
    future = pd.date_range(y.index[-1] + pd.Timedelta(days=1), periods=horizon, freq="D")
    fc = pd.DataFrame({"date": future, "forecast": pred, "lo95": pred + q[0], "lo80": pred + q[1],
                       "hi80": pred + q[2], "hi95": pred + q[3]})
    return {"best_model": best, "backtest": summary.reset_index(), "forecast": fc,
            "folds": bt.drop(columns="_resid")}
