"""Hybrid ARIMA + XGBoost on weekly revenue.

ARIMA models each series. One XGBoost model, shared by all series, learns the ARIMA residuals
from recent growth features. Residuals are divided by the series level so cheap and expensive
items can be pooled. Each series then uses whichever of NAIVE, ARIMA or HYBRID had the lowest
error on a holdout, so the more complex model is only used when it actually helps.
"""

import logging
import warnings
from dataclasses import dataclass

import numpy as np
from statsmodels.tsa.arima.model import ARIMA
from xgboost import XGBRegressor

logger = logging.getLogger(__name__)

MIN_WEEKS = 12
NAIVE_WINDOW = 4
BURN_IN = 8
MIN_TRAIN_ROWS = 50
MAX_CORRECTION = 0.2
CORRECTION_DECAY = 0.8
CANDIDATES = [(order, trend) for order in [(0, 1, 0), (0, 1, 1), (1, 1, 0)] for trend in "nt"]


@dataclass
class SeriesForecast:
    values: np.ndarray
    model: str
    wape: float | None


@dataclass
class _ArimaFit:
    forecast: np.ndarray
    residuals: np.ndarray


def _naive(values: np.ndarray, steps: int) -> np.ndarray:
    return np.full(steps, values[-NAIVE_WINDOW:].mean())


def _fit_arima(values: np.ndarray, steps: int) -> _ArimaFit | None:
    scale = values.mean()
    if scale <= 0:
        return None
    best = None
    for order, trend in CANDIDATES:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                # trend="t" with d=1 is a drift term, i.e. a steady rise or fall
                fit = ARIMA(values / scale, order=order, trend=trend).fit()
        except (ValueError, np.linalg.LinAlgError):
            logger.debug("ARIMA %s trend=%s failed", order, trend, exc_info=True)
            continue
        if np.isfinite(fit.aicc) and (best is None or fit.aicc < best.aicc):
            best = fit
    if best is None:
        return None
    return _ArimaFit(
        forecast=np.clip(best.forecast(steps) * scale, 0, None),
        residuals=values - best.fittedvalues * scale,
    )


def _features(values: np.ndarray, residuals: np.ndarray) -> list[float]:
    """Growth features known before the week being predicted."""
    level = max(values.mean(), 1.0)
    recent, previous = values[-4:].mean(), values[-8:-4].mean()
    return [
        (values[-1] - values[-2]) / level,
        (recent - previous) / level,
        residuals[-1] / level,
        residuals[-4:].mean() / level,
    ]


def _train_residual_model(
    series: list[np.ndarray], fits: list[_ArimaFit | None]
) -> XGBRegressor | None:
    rows, targets = [], []
    for values, fit in zip(series, fits, strict=True):
        if fit is None:
            continue
        level = max(values.mean(), 1.0)
        for t in range(BURN_IN, len(values)):
            rows.append(_features(values[:t], fit.residuals[:t]))
            targets.append(fit.residuals[t] / level)
    if len(rows) < MIN_TRAIN_ROWS:
        return None
    model = XGBRegressor(
        n_estimators=100,
        max_depth=2,
        learning_rate=0.05,
        subsample=0.8,
        min_child_weight=5,
        random_state=42,
        n_jobs=2,
    )
    model.fit(np.array(rows), np.array(targets))
    return model


def _hybrid(values: np.ndarray, fit: _ArimaFit, model: XGBRegressor) -> np.ndarray:
    """Walk forward week by week, adding a capped and decaying correction to ARIMA."""
    level = max(values.mean(), 1.0)
    history, residuals = values.copy(), fit.residuals.copy()
    out = np.empty(len(fit.forecast))
    for step, base in enumerate(fit.forecast):
        raw = float(model.predict(np.array([_features(history, residuals)]))[0])
        correction = np.clip(raw, -MAX_CORRECTION, MAX_CORRECTION) * level
        correction *= CORRECTION_DECAY**step
        out[step] = max(base + correction, 0.0)
        history = np.append(history, out[step])
        residuals = np.append(residuals, correction)
    return out


def _candidates(series: list[np.ndarray], steps: int) -> list[dict[str, np.ndarray]]:
    fits = [_fit_arima(v, steps) if len(v) >= MIN_WEEKS else None for v in series]
    residual_model = _train_residual_model(series, fits)
    results = []
    for values, fit in zip(series, fits, strict=True):
        options = {"NAIVE": _naive(values, steps)}
        if fit is not None:
            options["ARIMA"] = fit.forecast
            if residual_model is not None:
                options["HYBRID"] = _hybrid(values, fit, residual_model)
        results.append(options)
    return results


def _wape(actual: np.ndarray, predicted: np.ndarray) -> float | None:
    total = np.abs(actual).sum()
    return None if total == 0 else float(np.abs(actual - predicted).sum() / total)


def _holdout_size(length: int) -> int:
    return 8 if length >= 20 else 4


def forecast_all(series: list[np.ndarray], steps: int) -> list[SeriesForecast]:
    """Forecast every non-empty weekly series `steps` weeks ahead."""
    if not series:
        return []

    # 1. Backtest: hide the most recent weeks and score every candidate model on them
    scored = [i for i, v in enumerate(series) if len(v) - _holdout_size(len(v)) >= MIN_WEEKS]
    train = [series[i][: -_holdout_size(len(series[i]))] for i in scored]
    backtests = _candidates(train, 8) if train else []

    chosen: dict[int, tuple[str, float | None]] = {}
    for i, options in zip(scored, backtests, strict=True):
        size = _holdout_size(len(series[i]))
        actual = series[i][-size:]
        errors = {name: _wape(actual, pred[:size]) for name, pred in options.items()}
        errors = {name: error for name, error in errors.items() if error is not None}
        if errors:
            name = min(errors, key=errors.get)
            chosen[i] = (name, errors[name])

    # 2. Refit on the full history and keep the model that won the backtest
    results = []
    for i, options in enumerate(_candidates(series, steps)):
        if len(series[i]) < MIN_WEEKS:
            results.append(SeriesForecast(options["NAIVE"], "MEAN", None))
            continue
        name, error = chosen.get(i, ("ARIMA", None))
        if name not in options:
            name, error = "NAIVE", None
        results.append(SeriesForecast(options[name], name, error))
    return results
