"""Test hors ligne : fait tourner le pipeline sur des données simulées.
Lancement : python main.py --mode test   (aucune connexion internet nécessaire)
"""

from contextlib import contextmanager
import os
import time
from typing import Callable, Iterator
import zlib

import numpy as np
import pandas as pd

import backtest_labo
import live_scanner


@contextmanager
def _patch_attrs(target: object, replacements: dict[str, object]) -> Iterator[None]:
    originals = {name: getattr(target, name) for name in replacements if hasattr(target, name)}
    missing = [name for name in replacements if not hasattr(target, name)]
    for name, value in replacements.items():
        setattr(target, name, value)
    try:
        yield
    finally:
        for name, orig in originals.items():
            setattr(target, name, orig)
        for name in missing:
            delattr(target, name)


def faux_marche(n: int = 2500, seed: int = 1, fin_ms: float | None = None) -> pd.DataFrame:
    if n < 20:
        raise ValueError("n doit être >= 20 pour générer un marché simulé valide")

    rng = np.random.default_rng(seed)
    end_ms = float(time.time() * 1000.0 if fin_ms is None else fin_ms)
    pas = 3600 * 1000
    ts = end_ms - n * pas + pas * np.arange(n, dtype=np.float64)

    returns = np.clip(rng.normal(0.0, 0.01, n), -0.08, 0.08)
    close = 100.0 * np.exp(np.cumsum(returns))
    open_ = np.r_[close[0], close[:-1]]
    spread_hi = rng.uniform(0.0, 0.005, n)
    spread_lo = rng.uniform(0.0, 0.005, n)
    high = np.maximum(open_, close) * (1.0 + spread_hi)
    low = np.minimum(open_, close) * (1.0 - spread_lo)
    vol = rng.uniform(100.0, 1000.0, n)

    return pd.DataFrame({
        "time": pd.to_datetime(ts, unit="ms"),
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
        "volume": vol,
        "ct": ts + pas - 1.0,
        "qav": vol * close,
        "nt": rng.integers(10, 500, n),
        "tb": vol * rng.uniform(0.3, 0.7, n),
        "tq": 0.0,
        "i": 0,
    })


def _charger_simule(symbole: str, _jours: int, interval: str = "4h") -> pd.DataFrame:
    del interval
    seed = zlib.crc32(symbole.encode("utf-8")) % 1000
    return faux_marche(n=2500, seed=seed)


def lancer_test() -> None:
    os.environ.setdefault("SONAR_DISABLE_AUTOSCAN", "1")
    print("=== TEST HORS LIGNE (données simulées) ===\n")

    symboles = ["AAAUSDT", "BBBUSDT"]
    historique_patches = {"charger_historique": _charger_simule}
    if hasattr(backtest_labo, "fetch_klines"):
        historique_patches["fetch_klines"] = lambda s, interval="4h", limit=250, start=None, end=None: faux_marche(
            n=max(20, int(limit)),
            seed=zlib.crc32(s.encode("utf-8")) % 1000,
            fin_ms=end if end is not None else time.time() * 1000.0 - 5000.0,
        )

    with _patch_attrs(backtest_labo, historique_patches):
        print("--- Backtest ---")
        backtest_labo.run_backtest(90, symboles, 0.10, 0.05, 16)

        print("\n--- Labo ---")
        backtest_labo.run_labo(90, symboles[:1], 0.10, 0.05)

        print("\n--- Explorateur ---")
        from explorateur import explorer
        explorer(90, symboles, 0.10, 0.05, 16)

    live_patches: dict[str, Callable[..., object]] = {
        "get_symboles": lambda: ["AAAUSDT"],
        "taux_eur": lambda: 1.08,
        "fetch_klines": lambda s, interval="4h", limit=250, start=None, end=None: faux_marche(
            n=max(20, int(limit)),
            seed=3,
            fin_ms=time.time() * 1000.0 - 5000.0,
        ),
    }
    with _patch_attrs(live_scanner, live_patches):
        print("\n--- Scanner Live ---")
        live_scanner.scanner_une_fois()

    print("\n✅ TEST TERMINÉ SANS ERREUR : le programme est correctement installé.")
