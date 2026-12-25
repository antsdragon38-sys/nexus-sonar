from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable
import numpy as np
import pandas as pd


@dataclass(frozen=True)
class RegimeConfig:
    horizon_days: int = 7
    move_threshold_pct: float = 8.0
    min_samples: int = 30
    vol_window: int = 20
    trend_window: int = 50


def compute_regime_features(df: pd.DataFrame, cfg: RegimeConfig) -> pd.DataFrame:
    out = df.copy()
    close = out["close"].astype(float)
    ret_1d = close.pct_change()
    ema_trend = close.ewm(span=cfg.trend_window, adjust=False).mean()
    vol_20 = ret_1d.rolling(cfg.vol_window).std() * np.sqrt(365.0)

    out["trend_state"] = np.where(close >= ema_trend, "UP", "DOWN")
    out["vol_bucket"] = pd.qcut(
        vol_20.rank(method="first"),
        q=3,
        labels=["LOW_VOL", "MID_VOL", "HIGH_VOL"],
    )

    future_ret = (close.shift(-cfg.horizon_days) / close - 1.0) * 100.0
    out["fwd_label"] = np.where(
        future_ret >= cfg.move_threshold_pct,
        "BULL_MOVE",
        np.where(future_ret <= -cfg.move_threshold_pct, "BEAR_MOVE", "FLAT"),
    )
    out["has_future"] = future_ret.notna()
    return out


def conditional_forecast(
    df: pd.DataFrame,
    cfg: RegimeConfig = RegimeConfig(),
) -> dict[str, object]:
    if len(df) < cfg.trend_window + cfg.horizon_days + 10:
        return {"status": "insufficient_history", "rows": len(df)}

    feat = compute_regime_features(df, cfg)
    current = feat.iloc[-1]
    hist = feat[feat["has_future"]].copy()

    mask = (hist["trend_state"] == current["trend_state"]) & (
        hist["vol_bucket"] == current["vol_bucket"]
    )
    cohort = hist[mask]
    n = int(len(cohort))

    if n < cfg.min_samples:
        return {
            "status": "low_sample",
            "samples": n,
            "trend_state": str(current["trend_state"]),
            "vol_bucket": str(current["vol_bucket"]),
        }

    bull_rate = float((cohort["fwd_label"] == "BULL_MOVE").mean())
    bear_rate = float((cohort["fwd_label"] == "BEAR_MOVE").mean())

    return {
        "status": "ok",
        "horizon_days": cfg.horizon_days,
        "move_threshold_pct": cfg.move_threshold_pct,
        "trend_state": str(current["trend_state"]),
        "vol_bucket": str(current["vol_bucket"]),
        "samples": n,
        "prob_up": round(bull_rate, 4),
        "prob_down": round(bear_rate, 4),
        "edge": round(bull_rate - bear_rate, 4),
    }
