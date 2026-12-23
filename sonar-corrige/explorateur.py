"""Explorateur : teste plusieurs stratégies, en 1 h et en 4 h, avec plusieurs stops/objectifs,
et ne retient que celles qui gagnent AUSSI sur une période de contrôle jamais utilisée pour choisir.

Lancement : python main.py --mode explorer --jours 365
"""
from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Any, Callable, Dict, List, Tuple

import numpy as np
import pandas as pd

import backtest_labo
from config import ATR_MIN_PCT, WARMUP
from data_client import ajouter_indicateurs

INTERVALLES = ["1h", "4h"]
SORTIES = [(1.0, 1.5), (1.5, 2.5), (2.0, 2.0)]  # (stop, objectif) en multiples d'ATR
MIN_TRADES_REGLAGE = 30
MIN_TRADES_CONTROLE = 30

REQUIRED_INDICATOR_COLS = {
    "time",
    "close",
    "atr_pct",
    "rsi",
    "ema9",
    "ema21",
    "ema50",
    "ema200",
    "sig_long",
    "sig_short",
}


# ---------- les stratégies : chacune renvoie (signaux_long, signaux_short) ----------
def _signaux_live(df: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray]:
    return df["sig_long"].to_numpy(bool), df["sig_short"].to_numpy(bool)


def _signaux_live_inverse(df: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray]:
    return df["sig_short"].to_numpy(bool), df["sig_long"].to_numpy(bool)


def _rsi_extreme(df: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray]:
    ok = df["atr_pct"] >= ATR_MIN_PCT
    return ((df["rsi"] < 25) & ok).to_numpy(bool), ((df["rsi"] > 75) & ok).to_numpy(bool)


def _bollinger(df: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray]:
    m, sd = df["close"].rolling(20).mean(), df["close"].rolling(20).std()
    ok = df["atr_pct"] >= ATR_MIN_PCT
    return ((df["close"] < m - 2 * sd) & ok).to_numpy(bool), ((df["close"] > m + 2 * sd) & ok).to_numpy(bool)


def _repli_tendance(df: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray]:
    long_ = (df["ema50"] > df["ema200"]) & (df["close"] > df["ema200"]) & (df["rsi"] < 40)
    short = (df["ema50"] < df["ema200"]) & (df["close"] < df["ema200"]) & (df["rsi"] > 60)
    return long_.to_numpy(bool), short.to_numpy(bool)


def _croisement_ema(df: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray]:
    haut = (df["ema9"] > df["ema21"]) & (df["ema9"].shift(1) <= df["ema21"].shift(1))
    bas = (df["ema9"] < df["ema21"]) & (df["ema9"].shift(1) >= df["ema21"].shift(1))
    return (haut & (df["close"] > df["ema200"])).to_numpy(bool), (bas & (df["close"] < df["ema200"])).to_numpy(bool)


STRATEGIES: Dict[str, Callable[[pd.DataFrame], Tuple[np.ndarray, np.ndarray]]] = {
    "bollinger_rsi": _signaux_live,
    "bollinger_rsi_inverse": _signaux_live_inverse,
    "rsi_extreme": _rsi_extreme,
    "bollinger": _bollinger,
    "repli_tendance": _repli_tendance,
    "croisement_ema": _croisement_ema,
}


def _idx(arr: np.ndarray) -> List[int]:
    n = len(arr)
    start = max(0, int(WARMUP))
    return [int(i) for i in np.flatnonzero(arr) if start <= i < n - 1]


def _charger(symboles: List[str], jours: int, interval: str) -> Dict[str, pd.DataFrame]:
    out: Dict[str, pd.DataFrame] = {}
    for s in symboles:
        try:
            df = backtest_labo.charger_historique(s, jours, interval=interval)
            if df is None or len(df) < 250:
                n_len = 0 if df is None else len(df)
                print(f"  {s} ignoré ({n_len} bougies)")
                continue
            df = ajouter_indicateurs(df)
            if df is None or df.empty or not REQUIRED_INDICATOR_COLS.issubset(df.columns):
                print(f"  {s} ignoré (indicateurs incomplets)")
                continue
            df = df.copy()
            df["symbole"] = s
            out[s] = df
        except Exception as exc:
            print(f"  {s} ignoré ({exc})")
    return out


def _decouper(trades: List[Dict[str, Any]], coupe: pd.Timestamp) -> Tuple[List[float], List[float]]:
    avant: List[float] = []
    apres: List[float] = []
    for t in trades:
        if not isinstance(t, dict):
            continue
        dt = t.get("date")
        if dt is None or pd.isna(dt):
            continue
        try:
            ts = pd.Timestamp(dt)
            rend = float(t["rendement"])
        except (TypeError, ValueError):
            continue
        if not math.isfinite(rend):
            continue
        if ts < coupe:
            avant.append(rend)
        else:
            apres.append(rend)
    return avant, apres


def _safe_stat(res: Any, key: str, default: float = float("nan")) -> float:
    if not isinstance(res, dict):
        return default
    val = res.get(key, default)
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def explorer(
    jours: int,
    symboles: List[str],
    frais_pct: float,
    glis_pct: float,
    duree: int,
    output_csv: Path = Path("explorateur_resultats.csv"),
) -> None:
    frais, glis = float(frais_pct) / 100.0, float(glis_pct) / 100.0
    lignes: List[Dict[str, Any]] = []
    nb_tests = 0

    for interval_idx, interval in enumerate(INTERVALLES):
        print(f"\nTéléchargement {interval} ({jours} jours)...")
        donnees = _charger(symboles, jours, interval)
        if not donnees:
            print("  Aucune donnée : intervalle sauté.")
            continue
        tmin = min(d["time"].min() for d in donnees.values())
        tmax = max(d["time"].max() for d in donnees.values())
        if pd.isna(tmin) or pd.isna(tmax) or tmax <= tmin:
            print("  Plage temporelle invalide : intervalle sauté.")
            continue
        coupe = tmin + (tmax - tmin) * 0.7

        for sortie_idx, (stop_m, tp_m) in enumerate(SORTIES):
            # Témoin isolé par (intervalle, sortie) pour éviter tout couplage d'ordre
            seed = 7_000 + interval_idx * 100 + sortie_idx
            rng = np.random.default_rng(seed)

            hasard: List[Dict[str, Any]] = []
            for df in donnees.values():
                n = len(df)
                low = max(0, int(WARMUP))
                high = n - 1
                if high <= low:
                    continue
                for direction in ("LONG", "SHORT"):
                    ids = sorted(int(i) for i in rng.integers(low, high, size=300))
                    hasard += backtest_labo.simuler_positions(
                        df, ids, ["h"] * len(ids), frais, glis, duree, direction, False, None, stop_m, tp_m
                    )
            _, h_ctrl = _decouper(hasard, coupe)
            h_moy = float(np.mean(h_ctrl) * 100.0) if h_ctrl else float("nan")

            for nom, fonction in STRATEGIES.items():
                trades: List[Dict[str, Any]] = []
                for df in donnees.values():
                    sl, ss = fonction(df)
                    for direction, arr in (("LONG", sl), ("SHORT", ss)):
                        ids = _idx(arr)
                        if not ids:
                            continue
                        trades += backtest_labo.simuler_positions(
                            df, ids, [nom] * len(ids), frais, glis, duree, direction, False, None, stop_m, tp_m
                        )
                nb_tests += 1
                avant, apres = _decouper(trades, coupe)
                ra = backtest_labo.resume_stats(avant) if avant else None
                rc = backtest_labo.resume_stats(apres) if apres else None

                moy_reg = _safe_stat(ra, "moyen")
                moy_ctrl = _safe_stat(rc, "moyen")
                t_ctrl = _safe_stat(rc, "t")
                wr_ctrl = _safe_stat(rc, "winrate")

                lignes.append(
                    {
                        "intervalle": interval,
                        "strategie": nom,
                        "stop": stop_m,
                        "tp": tp_m,
                        "n_reglage": len(avant),
                        "moy_reglage": moy_reg,
                        "n_controle": len(apres),
                        "moy_controle": moy_ctrl,
                        "winrate_controle": wr_ctrl,
                        "t_controle": t_ctrl,
                        "hasard_controle": h_moy,
                    }
                )

    if not lignes:
        print("\nAucune donnée exploitable : rien à classer. Vérifie ta connexion.")
        return

    lignes.sort(
        key=lambda r: (math.isfinite(r["t_controle"]), r["t_controle"] if math.isfinite(r["t_controle"]) else float("-inf")),
        reverse=True,
    )
    print(f"\n===== EXPLORATEUR : {nb_tests} variantes testées ({jours} j), classées sur la période de CONTRÔLE =====")
    for r in lignes[:12]:
        print(
            f"{r['intervalle']} {r['strategie']:<22} stop {r['stop']}/tp {r['tp']} | "
            f"réglage n={r['n_reglage']:>4} moy={r['moy_reglage']:+.2f}% | "
            f"CONTRÔLE n={r['n_controle']:>4} moy={r['moy_controle']:+.2f}% t={r['t_controle']:+.1f} | "
            f"hasard {r['hasard_controle']:+.2f}%"
        )

    retenues = [
        r
        for r in lignes
        if r["n_reglage"] >= MIN_TRADES_REGLAGE
        and r["n_controle"] >= MIN_TRADES_CONTROLE
        and math.isfinite(r["moy_reglage"])
        and math.isfinite(r["moy_controle"])
        and math.isfinite(r["t_controle"])
        and r["moy_reglage"] > 0.0
        and r["moy_controle"] > 0.0
        and r["t_controle"] > 2.0
        and (not math.isfinite(r["hasard_controle"]) or r["moy_controle"] > r["hasard_controle"])
    ]
    faux_positifs = nb_tests * 0.023
    print(f"\nSur {nb_tests} variantes, environ {faux_positifs:.1f} passeraient 'par chance' le critère t > 2.")
    if not retenues:
        print("RÉSULTAT : aucune variante ne gagne à la fois sur le réglage ET sur le contrôle. Rien à exploiter ici.")
    else:
        print(f"RÉSULTAT : {len(retenues)} variante(s) retenue(s) :")
        for r in retenues:
            print(
                f"  -> {r['intervalle']} {r['strategie']} stop {r['stop']}/tp {r['tp']} "
                f"(contrôle {r['moy_controle']:+.2f}% par trade, t={r['t_controle']:+.1f})"
            )
        print(
            "Une seule retenue parmi beaucoup peut encore être de la chance : "
            "relance dans quelques semaines avec de NOUVELLES données avant de t'y fier."
        )

    output_path = Path(output_csv)
    if output_path.parent and str(output_path.parent) not in ("", "."):
        output_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = list(lignes[0].keys())
    with output_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(lignes)
    print(f"Export : {output_path}")
