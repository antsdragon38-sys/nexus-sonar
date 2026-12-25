from __future__ import annotations

from typing import Iterable
import numpy as np
import pandas as pd

from sonar_regime_3y_backtest import WalkForwardConfig, fetch_klines_3y_binance, run_walk_forward


def audit_symbol(symbol: str, cfg: WalkForwardConfig = WalkForwardConfig()) -> None:
    df = fetch_klines_3y_binance(symbol=symbol, interval="1d", days=1095)
    trades_df, summary = run_walk_forward(df, cfg)

    # Référence buy & hold sur la période couverte par les signaux
    start_close = float(df["close"].iloc[cfg.train_days])
    end_close = float(df["close"].iloc[-1])
    bh_ret_pct = (end_close / start_close - 1.0) * 100.0

    print(f"=== {symbol} | Buy&Hold OOS: {bh_ret_pct:.2f}% | Résumé: {summary} ===")
    if trades_df.empty:
        return

    by_fold = (
        trades_df.groupby("fold")
        .agg(
            signals=("strategy_ret_pct", "count"),
            win_rate=("win", "mean"),
            avg_ret_pct=("strategy_ret_pct", "mean"),
            sum_ret_pct=("strategy_ret_pct", "sum"),
        )
        .round(4)
    )
    print(by_fold.to_string())

    by_regime = (
        trades_df.groupby(["trend_state", "vol_bucket", "direction"])
        .agg(
            signals=("strategy_ret_pct", "count"),
            win_rate=("win", "mean"),
            avg_ret_pct=("strategy_ret_pct", "mean"),
        )
        .round(4)
    )
    print(by_regime.to_string())


def main(symbols: Iterable[str] = ("BTCUSDT", "AVAXUSDT")) -> None:
    cfg = WalkForwardConfig()
    for sym in symbols:
        audit_symbol(sym, cfg)


if __name__ == "__main__":
    main()
