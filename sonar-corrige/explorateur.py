"""Explorateur : teste plusieurs stratégies, en 1 h et en 4 h, avec plusieurs stops/objectifs,
et ne retient que celles qui gagnent AUSSI sur une période de contrôle jamais utilisée pour choisir.

Lancement : python main.py --mode explorer --jours 365
"""
import csv
from itertools import product
from typing import Any, Callable, Dict, List, Tuple

import numpy as np
import pandas as pd

import backtest_labo
from config import ATR_MIN_PCT, WARMUP
from data_client import ajouter_indicateurs

INTERVALLES = ["1h", "4h"]
SORTIES = [(1.0, 1.5), (1.5, 2.5), (2.0, 2.0)]  # (stop, objectif) en multiples d'ATR


# ---------- les stratégies : chacune renvoie (signaux_long, signaux_short) ----------
def _donchian(df):
    return df["sig_long"].to_numpy(bool), df["sig_short"].to_numpy(bool)


def _donchian_inverse(df):
    return df["sig_short"].to_numpy(bool), df["sig_long"].to_numpy(bool)


def _rsi_extreme(df):
    ok = df["atr_pct"] >= ATR_MIN_PCT
    return ((df["rsi"] < 25) & ok).to_numpy(bool), ((df["rsi"] > 75) & ok).to_numpy(bool)


def _bollinger(df):
    m, sd = df["close"].rolling(20).mean(), df["close"].rolling(20).std()
    ok = df["atr_pct"] >= ATR_MIN_PCT
    return ((df["close"] < m - 2 * sd) & ok).to_numpy(bool), ((df["close"] > m + 2 * sd) & ok).to_numpy(bool)


def _repli_tendance(df):
    long_ = (df["ema50"] > df["ema200"]) & (df["close"] > df["ema200"]) & (df["rsi"] < 40)
    short = (df["ema50"] < df["ema200"]) & (df["close"] < df["ema200"]) & (df["rsi"] > 60)
    return long_.to_numpy(bool), short.to_numpy(bool)


def _croisement_ema(df):
    haut = (df["ema9"] > df["ema21"]) & (df["ema9"].shift(1) <= df["ema21"].shift(1))
    bas = (df["ema9"] < df["ema21"]) & (df["ema9"].shift(1) >= df["ema21"].shift(1))
    return (haut & (df["close"] > df["ema200"])).to_numpy(bool), (bas & (df["close"] < df["ema200"])).to_numpy(bool)


STRATEGIES: Dict[str, Callable] = {
    "cassure": _donchian,
    "cassure_inverse": _donchian_inverse,
    "rsi_extreme": _rsi_extreme,
    "bollinger": _bollinger,
    "repli_tendance": _repli_tendance,
    "croisement_ema": _croisement_ema,
}


def _idx(arr: np.ndarray) -> List[int]:
    n = len(arr)
    return [int(i) for i in np.flatnonzero(arr) if WARMUP <= i < n - 1]


def _charger(symboles: List[str], jours: int, interval: str) -> Dict[str, pd.DataFrame]:
    out: Dict[str, pd.DataFrame] = {}
    for s in symboles:
        try:
            df = backtest_labo.charger_historique(s, jours, interval=interval)
            if len(df) < 250:
                print(f"  {s} ignoré ({len(df)} bougies)")
                continue
            df = ajouter_indicateurs(df)
            df["symbole"] = s
            out[s] = df
        except Exception as exc:
            print(f"  {s} ignoré ({exc})")
    return out


def _decouper(trades: List[Dict[str, Any]], coupe: pd.Timestamp) -> Tuple[List[float], List[float]]:
    avant = [t["rendement"] for t in trades if t["date"] < coupe]
    apres = [t["rendement"] for t in trades if t["date"] >= coupe]
    return avant, apres


def explorer(jours: int, symboles: List[str], frais_pct: float, glis_pct: float, duree: int) -> None:
    frais, glis = frais_pct / 100.0, glis_pct / 100.0
    rng = np.random.default_rng(7)
    lignes: List[Dict[str, Any]] = []
    nb_tests = 0

    for interval in INTERVALLES:
        print(f"\nTéléchargement {interval} ({jours} jours)...")
        donnees = _charger(symboles, jours, interval)
        if not donnees:
            print("  Aucune donnée : intervalle sauté.")
            continue
        tmin = min(d["time"].min() for d in donnees.values())
        tmax = max(d["time"].max() for d in donnees.values())
        coupe = tmin + (tmax - tmin) * 0.7

        for (stop_m, tp_m) in SORTIES:
            # Témoin : entrées au hasard avec les mêmes sorties
            hasard: List[Dict[str, Any]] = []
            for df in donnees.values():
                n = len(df)
                for direction in ("LONG", "SHORT"):
                    ids = sorted(int(i) for i in rng.integers(WARMUP, max(WARMUP + 1, n - 2), size=300))
                    hasard += backtest_labo.simuler_positions(
                        df, ids, ["h"] * len(ids), frais, glis, duree, direction, False, None, stop_m, tp_m)
            _, h_ctrl = _decouper(hasard, coupe)
            h_moy = float(np.mean(h_ctrl) * 100) if h_ctrl else float("nan")

            for nom, fonction in STRATEGIES.items():
                trades: List[Dict[str, Any]] = []
                for df in donnees.values():
                    sl, ss = fonction(df)
                    for direction, arr in (("LONG", sl), ("SHORT", ss)):
                        ids = _idx(arr)
                        trades += backtest_labo.simuler_positions(
                            df, ids, [nom] * len(ids), frais, glis, duree, direction, False, None, stop_m, tp_m)
                nb_tests += 1
                avant, apres = _decouper(trades, coupe)
                ra, rc = backtest_labo.resume_stats(avant), backtest_labo.resume_stats(apres)
                lignes.append({
                    "intervalle": interval, "strategie": nom, "stop": stop_m, "tp": tp_m,
                    "n_reglage": len(avant), "moy_reglage": ra["moyen"] if ra else float("nan"),
                    "n_controle": len(apres), "moy_controle": rc["moyen"] if rc else float("nan"),
                    "t_controle": rc["t"] if rc else float("nan"), "hasard_controle": h_moy,
                })

    if not lignes:
        print("\nAucune donnée exploitable : rien à classer. Vérifie ta connexion.")
        return

    lignes.sort(key=lambda r: (-9e9 if np.isnan(r["t_controle"]) else r["t_controle"]), reverse=True)
    print(f"\n===== EXPLORATEUR : {nb_tests} variantes testées ({jours} j), classées sur la période de CONTRÔLE =====")
    for r in lignes[:12]:
        print(f"{r['intervalle']} {r['strategie']:<16} stop {r['stop']}/tp {r['tp']} | "
              f"réglage n={r['n_reglage']:>4} moy={r['moy_reglage']:+.2f}% | "
              f"CONTRÔLE n={r['n_controle']:>4} moy={r['moy_controle']:+.2f}% t={r['t_controle']:+.1f} | "
              f"hasard {r['hasard_controle']:+.2f}%")

    retenues = [r for r in lignes
                if r["n_controle"] >= 30 and r["moy_reglage"] > 0 and r["moy_controle"] > 0
                and r["t_controle"] > 2 and r["moy_controle"] > r["hasard_controle"]]
    faux_positifs = nb_tests * 0.023
    print(f"\nSur {nb_tests} variantes, environ {faux_positifs:.1f} passeraient 'par chance' le critère t > 2.")
    if not retenues:
        print("RÉSULTAT : aucune variante ne gagne à la fois sur le réglage ET sur le contrôle. Rien à exploiter ici.")
    else:
        print(f"RÉSULTAT : {len(retenues)} variante(s) retenue(s) :")
        for r in retenues:
            print(f"  -> {r['intervalle']} {r['strategie']} stop {r['stop']}/tp {r['tp']} "
                  f"(contrôle {r['moy_controle']:+.2f}% par trade, t={r['t_controle']:+.1f})")
        print("Une seule retenue parmi beaucoup peut encore être de la chance : "
              "relance dans quelques semaines avec de NOUVELLES données avant de t'y fier.")

    with open("explorateur_resultats.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(lignes[0].keys()))
        w.writeheader()
        w.writerows(lignes)
    print("Export : explorateur_resultats.csv")