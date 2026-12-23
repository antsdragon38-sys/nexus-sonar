"""Test hors ligne : fait tourner tout le programme sur des données simulées.
Lancement : python main.py --mode test   (aucune connexion internet nécessaire)"""
from __future__ import annotations

import inspect
import math
import time
import zlib
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pandas as pd

import backtest_labo
import live_scanner


def faux_marche(n: int = 2500, seed: int = 1, fin_ms: float | None = None) -> pd.DataFrame:
    if n < 2:
        raise ValueError("n doit être supérieur ou égal à 2 pour générer une série OHLCV.")

    rng = np.random.default_rng(int(seed))
    fin = float(time.time() * 1000.0) if fin_ms is None else float(fin_ms)
    if not math.isfinite(fin):
        raise ValueError("fin_ms doit être un nombre fini.")

    pas = 3600 * 1000
    ts = fin - n * pas + pas * np.arange(n, dtype=np.float64)
    close = 100.0 * np.exp(np.cumsum(rng.normal(0.0, 0.01, n)))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) * (1.0 + rng.uniform(0.0, 0.005, n))
    low = np.minimum(open_, close) * (1.0 - rng.uniform(0.0, 0.005, n))
    vol = rng.uniform(100.0, 1000.0, n)
    return pd.DataFrame(
        {
            "time": pd.to_datetime(ts, unit="ms"),
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": vol,
            "ct": ts + pas - 1,
            "qav": 0.0,
            "nt": 0,
            "tb": vol * rng.uniform(0.3, 0.7, n),
            "tq": 0.0,
            "i": 0,
        }
    )


def _patch_attr(
    target: Any,
    name: str,
    replacement: Any,
    saved: list[tuple[Any, str, bool, Any]],
) -> None:
    had_attr = hasattr(target, name)
    old_val = getattr(target, name, None)
    saved.append((target, name, had_attr, old_val))
    setattr(target, name, replacement)


def _appeler_explorateur(
    explorer_fn: Callable[..., Any],
    symboles: list[str],
    output_csv: Path | None = None,
) -> None:
    if output_csv is None:
        explorer_fn(90, symboles, 0.10, 0.05, 16)
        return
    sig = inspect.signature(explorer_fn)
    if "output_csv" in sig.parameters:
        explorer_fn(90, symboles, 0.10, 0.05, 16, output_csv=output_csv)
    else:
        explorer_fn(90, symboles, 0.10, 0.05, 16)


def lancer_test(output_csv: Path | None = None) -> bool:
    print("=== TEST HORS LIGNE (données simulées) ===\n")
    saved_patches: list[tuple[Any, str, bool, Any]] = []

    def _charger_simule(s: str, j: int, interval: str = "4h") -> pd.DataFrame:
        seed = int(zlib.crc32(str(s).encode("utf-8")) % 1000)
        return faux_marche(n=2500, seed=seed)

    def _fetch_klines_simule(
        s: str,
        interval: str = "4h",
        limit: int = 250,
        start: Any = None,
        end: Any = None,
    ) -> pd.DataFrame:
        try:
            raw_limit = 250 if limit is None else int(limit)
        except (TypeError, ValueError):
            raw_limit = 250
        taille = max(2, min(raw_limit, 2500))
        return faux_marche(n=taille, seed=3, fin_ms=time.time() * 1000.0 - 5000.0)

    try:
        _patch_attr(backtest_labo, "charger_historique", _charger_simule, saved_patches)

        symboles = ["AAAUSDT", "BBBUSDT"]
        print("--- Backtest ---")
        backtest_labo.run_backtest(90, symboles, 0.10, 0.05, 16)

        print("\n--- Labo ---")
        backtest_labo.run_labo(90, symboles[:1], 0.10, 0.05)

        print("\n--- Explorateur ---")
        from explorateur import explorer

        _appeler_explorateur(explorer, symboles, output_csv=output_csv)

        print("\n--- Scanner Live ---")
        if hasattr(live_scanner, "get_symboles"):
            _patch_attr(live_scanner, "get_symboles", lambda: ["AAAUSDT"], saved_patches)
        if hasattr(live_scanner, "fetch_klines"):
            _patch_attr(live_scanner, "fetch_klines", _fetch_klines_simule, saved_patches)

        telegram_mod: Any = getattr(live_scanner, "telegram", None)
        if telegram_mod is not None and hasattr(telegram_mod, "envoyer_telegram_avec_image"):
            _patch_attr(telegram_mod, "envoyer_telegram_avec_image", lambda msg, img: True, saved_patches)

        scanner_fn = getattr(live_scanner, "scanner_une_fois", None)
        if callable(scanner_fn):
            scanner_fn(set())
        else:
            print("  (scanner_une_fois absent : vérifier l'API de live_scanner)")
    finally:
        for target, name, had_attr, old_val in reversed(saved_patches):
            if had_attr:
                setattr(target, name, old_val)
            else:
                try:
                    delattr(target, name)
                except AttributeError:
                    pass

    print("\n✅ TEST TERMINÉ SANS ERREUR : le programme est correctement installé.")
    return True
