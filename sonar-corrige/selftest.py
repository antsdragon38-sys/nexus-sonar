"""Test hors ligne : fait tourner tout le programme sur des données simulées.
Lancement : python main.py --mode test   (aucune connexion internet nécessaire)"""
import time
import zlib

import numpy as np
import pandas as pd

import backtest_labo
import live_scanner


def faux_marche(n: int = 2500, seed: int = 1, fin_ms: float = None) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    fin_ms = fin_ms or time.time() * 1000
    pas = 3600 * 1000
    ts = fin_ms - n * pas + pas * np.arange(n)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.01, n)))
    open_ = np.r_[close[0], close[:-1]]
    high = np.maximum(open_, close) * (1 + rng.uniform(0, 0.005, n))
    low = np.minimum(open_, close) * (1 - rng.uniform(0, 0.005, n))
    vol = rng.uniform(100, 1000, n)
    return pd.DataFrame({
        "time": pd.to_datetime(ts, unit="ms"), "open": open_, "high": high, "low": low,
        "close": close, "volume": vol, "ct": ts + pas - 1, "qav": 0, "nt": 0,
        "tb": vol * rng.uniform(0.3, 0.7, n), "tq": 0, "i": 0,
    })


def lancer_test() -> None:
    print("=== TEST HORS LIGNE (données simulées) ===\n")

    vrai_charger = backtest_labo.charger_historique
    backtest_labo.charger_historique = lambda s, j, interval="4h": faux_marche(seed=zlib.crc32(s.encode()) % 1000)

    try:
        symboles = ["AAAUSDT", "BBBUSDT"]
        print("--- Backtest ---")
        backtest_labo.run_backtest(90, symboles, 0.10, 0.05, 16)

        print("\n--- Labo ---")
        backtest_labo.run_labo(90, symboles[:1], 0.10, 0.05)

        print("\n--- Explorateur ---")
        from explorateur import explorer
        explorer(90, symboles, 0.10, 0.05, 16)
    finally:
        backtest_labo.charger_historique = vrai_charger

    print("\n--- Scanner Live ---")
    live_scanner.get_symboles = lambda: ["AAAUSDT"]
    live_scanner.taux_eur = lambda: 1.08
    live_scanner.fetch_klines = lambda s, interval="4h", limit=250, start=None, end=None: faux_marche(250, 3, time.time() * 1000 - 5000)
    live_scanner.telegram.envoyer_telegram_avec_image = lambda msg, img: True
    live_scanner.scanner_une_fois(set())

    print("\n✅ TEST TERMINÉ SANS ERREUR : le programme est correctement installé.")