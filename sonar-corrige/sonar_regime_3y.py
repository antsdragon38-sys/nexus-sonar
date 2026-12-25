from __future__ import annotations

import json
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable
from urllib.parse import urlencode
from urllib.request import urlopen

import numpy as np
import pandas as pd

from sonar_regime_3y import RegimeConfig


BINANCE_KLINES_URL = "https://api.binance.com/api/v3/klines"


@dataclass(frozen=True)
class WalkForwardConfig:
    train_days: int = 540          # ~18 mois d'historique initial
    test_days: int = 90            # fenêtres de test de 3 mois
    step_days: int = 90            # pas d'avancement (walk-forward)
    horizon_days: int = 7
    move_threshold_pct: float = 8.0
    min_samples: int = 20
    vol_window: int = 20
    trend_window: int = 50
    edge_threshold: float = 0.05   # signal si |prob_up - prob_down| >= seuil


def fetch_klines_3y_binance(
    symbol: str = "BTCUSDT",
    interval: str = "1d",
    days: int = 1095,
    cache_dir: Path | str = Path("data/history_3y"),
    force_refresh: bool = False,
    pause_sec: float = 0.2,
) -> pd.DataFrame:
    """Télécharge ~3 ans de klines Binance en paginant par lots de 1000 bougies."""
    cache_path = Path(cache_dir)
    cache_path.mkdir(parents=True, exist_ok=True)
    csv_file = cache_path / f"{symbol.upper()}_{interval}_{days}d.csv"

    if csv_file.exists() and not force_refresh:
        df = pd.read_csv(csv_file)
        df["open_time"] = pd.to_datetime(df["open_time"], utc=True)
        return df.sort_values("open_time").drop_duplicates("open_time").reset_index(drop=True)

    now_ms = int(time.time() * 1000)
    start_ms = now_ms - days * 86_400_000
    cursor_ms = start_ms
    rows: list[list[object]] = []

    while cursor_ms < now_ms:
        params = urlencode(
            {
                "symbol": symbol.upper(),
                "interval": interval,
                "startTime": cursor_ms,
                "endTime": now_ms,
                "limit": 1000,
            }
        )
        with urlopen(f"{BINANCE_KLINES_URL}?{params}", timeout=20) as resp:
            batch = json.loads(resp.read().decode("utf-8"))

        if not batch:
            break

        rows.extend(batch)
        last_open_ms = int(batch[-1][0])
        next_cursor = last_open_ms + 86_400_000
        if next_cursor <= cursor_ms:
            break
        cursor_ms = next_cursor

        if len(batch) < 1000:
            break
        time.sleep(pause_sec)

    if not rows:
        raise RuntimeError(f"Aucune donnée reçue pour {symbol} ({interval})")

    cols = [
        "open_time_ms", "open", "high", "low", "close", "volume",
        "close_time_ms", "quote_volume", "trades", "taker_base", "taker_quote", "ignore",
    ]
    raw = pd.DataFrame(rows, columns=cols)
    df = pd.DataFrame(
        {
            "open_time": pd.to_datetime(raw["open_time_ms"].astype("int64"), unit="ms", utc=True),
            "open": raw["open"].astype(float),
            "high": raw["high"].astype(float),
            "low": raw["low"].astype(float),
            "close": raw["close"].astype(float),
            "volume": raw["volume"].astype(float),
        }
    )
    df = (
        df[df["open_time"] >= pd.Timestamp.fromtimestamp(start_ms / 1000.0, tz="UTC")]
        .sort_values("open_time")
        .drop_duplicates("open_time")
        .reset_index(drop=True)
    )
    df.to_csv(csv_file, index=False)
    return df


def _build_leak_free_features(
    df: pd.DataFrame,
    cfg: WalkForwardConfig,
) -> pd.DataFrame:
    """Calcule trend_state, vol_20 et forward return sans fuite sur les quantiles."""
    out = df[["open_time", "close", "volume"]].copy()
    out["close"] = out["close"].astype(float)
    ret_1d = out["close"].pct_change()
    ema_trend = out["close"].ewm(span=cfg.trend_window, adjust=False).mean()

    out["trend_state"] = np.where(out["close"] >= ema_trend, "UP", "DOWN")
    out["vol_20"] = ret_1d.rolling(cfg.vol_window).std() * np.sqrt(365.0)
    out["fwd_ret_pct"] = (out["close"].shift(-cfg.horizon_days) / out["close"] - 1.0) * 100.0
    return out


def _fit_vol_edges(train_vol: pd.Series) -> tuple[float, float]:
    clean = train_vol.dropna()
    if len(clean) < 30:
        return (-np.inf, np.inf)
    q1, q2 = np.quantile(clean, [1 / 3, 2 / 3])
    return (float(q1), float(q2))


def _assign_vol_bucket(vol_series: pd.Series, edges: tuple[float, float]) -> pd.Series:
    q1, q2 = edges
    return pd.Series(
        np.where(vol_series <= q1, "LOW_VOL", np.where(vol_series <= q2, "MID_VOL", "HIGH_VOL")),
        index=vol_series.index,
    )


def run_walk_forward(
    df: pd.DataFrame,
    cfg: WalkForwardConfig = WalkForwardConfig(),
) -> tuple[pd.DataFrame, dict[str, object]]:
    feat = _build_leak_free_features(df, cfg)
    n_total = len(feat)
    min_needed = cfg.train_days + cfg.test_days + cfg.horizon_days
    if n_total < min_needed:
        raise ValueError(f"Historique insuffisant: {n_total} lignes (< {min_needed})")

    trade_records: list[dict[str, object]] = []
    fold = 0

    for start_test in range(cfg.train_days, n_total - cfg.horizon_days, cfg.step_days):
        end_test = min(start_test + cfg.test_days, n_total - cfg.horizon_days)
        if end_test <= start_test:
            break

        fold += 1
        # Entraînement strictement antérieur à start_test (zéro fuite du futur)
        train_slice = feat.iloc[:start_test].dropna(subset=["vol_20", "fwd_ret_pct"]).copy()
        edges = _fit_vol_edges(train_slice["vol_20"])
        train_slice["vol_bucket"] = _assign_vol_bucket(train_slice["vol_20"], edges)
        train_slice["label"] = np.where(
            train_slice["fwd_ret_pct"] >= cfg.move_threshold_pct,
            "BULL",
            np.where(train_slice["fwd_ret_pct"] <= -cfg.move_threshold_pct, "BEAR", "FLAT"),
        )

        test_slice = feat.iloc[start_test:end_test].dropna(subset=["vol_20", "fwd_ret_pct"]).copy()
        test_slice["vol_bucket"] = _assign_vol_bucket(test_slice["vol_20"], edges)

        for _, row in test_slice.iterrows():
            cohort = train_slice[
                (train_slice["trend_state"] == row["trend_state"])
                & (train_slice["vol_bucket"] == row["vol_bucket"])
            ]
            if len(cohort) < cfg.min_samples:
                continue

            prob_up = float((cohort["label"] == "BULL").mean())
            prob_down = float((cohort["label"] == "BEAR").mean())
            edge = prob_up - prob_down

            if edge >= cfg.edge_threshold:
                direction = "LONG"
                realized_ret = float(row["fwd_ret_pct"])
            elif edge <= -cfg.edge_threshold:
                direction = "SHORT"
                realized_ret = float(-row["fwd_ret_pct"])
            else:
                continue

            trade_records.append(
                {
                    "fold": fold,
                    "open_time": row["open_time"],
                    "trend_state": row["trend_state"],
                    "vol_bucket": row["vol_bucket"],
                    "direction": direction,
                    "prob_up": round(prob_up, 4),
                    "prob_down": round(prob_down, 4),
                    "edge": round(edge, 4),
                    "fwd_ret_pct": round(float(row["fwd_ret_pct"]), 4),
                    "strategy_ret_pct": round(realized_ret, 4),
                    "win": int(realized_ret > 0),
                }
            )

    trades_df = pd.DataFrame(trade_records)
    if trades_df.empty:
        summary: dict[str, object] = {
            "folds": fold,
            "signals": 0,
            "win_rate": None,
            "avg_ret_pct": None,
            "cum_ret_pct": None,
        }
        return trades_df, summary

    rets = trades_df["strategy_ret_pct"].to_numpy(dtype=float) / 100.0
    cum_ret_pct = float((np.prod(1.0 + rets) - 1.0) * 100.0)

    summary = {
        "folds": fold,
        "signals": int(len(trades_df)),
        "win_rate": round(float(trades_df["win"].mean()), 4),
        "avg_ret_pct": round(float(trades_df["strategy_ret_pct"].mean()), 4),
        "median_ret_pct": round(float(trades_df["strategy_ret_pct"].median()), 4),
        "cum_ret_pct": round(cum_ret_pct, 2),
        "long_count": int((trades_df["direction"] == "LONG").sum()),
        "short_count": int((trades_df["direction"] == "SHORT").sum()),
    }
    return trades_df, summary


def main(symbols: Iterable[str] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "AVAXUSDT")) -> None:
    cfg = WalkForwardConfig()
    for sym in symbols:
        try:
            df = fetch_klines_3y_binance(symbol=sym, interval="1d", days=1095)
            trades_df, summary = run_walk_forward(df, cfg)
            print(f"{sym} ({len(df)}j) -> {summary}")
            if not trades_df.empty:
                by_dir = trades_df.groupby("direction")["strategy_ret_pct"].agg(["count", "mean"])
                print(by_dir.to_string())
        except Exception as exc:
            print(f"{sym} -> ERREUR: {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    main()
