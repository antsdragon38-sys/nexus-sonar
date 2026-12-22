"""Explorateur : teste plusieurs stratégies en 1h et 4h avec plusieurs stops/objectifs,
et ne retient que celles qui performent aussi sur une période de contrôle hors échantillon.

Lancement : python main.py --mode explorer --jours 365
"""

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
SORTIES: List[Tuple[float, float]] = [(1.0, 1.5), (1.5, 2.5), (2.0, 2.0)]


def _safe_bool_array(df: pd.DataFrame, mask: pd.Series) -> np.ndarray:
    return mask.fillna(False).to_numpy(dtype=bool)


# ---------- Stratégies : (signaux_long, signaux_short) ----------
def _donchian(df: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray]:
    if "sig_long" not in df.columns or "sig_short" not in df.columns:
        empty = np.zeros(len(df), dtype=bool)
        return empty, empty
    return _safe_bool_array(df, df["sig_long"]), _safe_bool_array(df, df["sig_short"])


def _donchian_inverse(df: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray]:
    sl, ss = _donchian(df)
    return ss, sl


def _rsi_extreme(df: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray]:
    ok = df["atr_pct"] >= ATR_MIN_PCT
    long_m = (df["rsi"] < 25) & ok
    short_m = (df["rsi"] > 75) & ok
    return _safe_bool_array(df, long_m), _safe_bool_array(df, short_m)


def _bollinger(df: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray]:
    close = df["close"]
    mean = close.rolling(20).mean()
    std = close.rolling(20).std().replace(0.0, np.nan)
    ok = df["atr_pct"] >= ATR_MIN_PCT
    long_m = (close < (mean - 2.0 * std)) & ok
    short_m = (close > (mean + 2.0 * std)) & ok
    return _safe_bool_array(df, long_m), _safe_bool_array(df, short_m)


def _repli_tendance(df: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray]:
    long_m = (df["ema50"] > df["ema200"]) & (df["close"] > df["ema200"]) & (df["rsi"] < 40)
    short_m = (df["ema50"] < df["ema200"]) & (df["close"] < df["ema200"]) & (df["rsi"] > 60)
    return _safe_bool_array(df, long_m), _safe_bool_array(df, short_m)


def _croisement_ema(df: pd.DataFrame) -> Tuple[np.ndarray, np.ndarray]:
    ema9, ema21 = df["ema9"], df["ema21"]
    haut = (ema9 > ema21) & (ema9.shift(1) <= ema21.shift(1))
    bas = (ema9 < ema21) & (ema9.shift(1) >= ema21.shift(1))
    long_m = haut & (df["close"] > df["ema200"])
    short_m = bas & (df["close"] < df["ema200"])
    return _safe_bool_array(df, long_m), _safe_bool_array(df, short_m)


STRATEGIES: Dict[str, Callable[[pd.DataFrame], Tuple[np.ndarray, np.ndarray]]] = {
    "cassure": _donchian,
    "cassure_inverse": _donchian_inverse,
    "rsi_extreme": _rsi_extreme,
    "bollinger": _bollinger,
    "repli_tendance": _repli_tendance,
    "croisement_ema": _croisement_ema,
}


def _idx(arr: np.ndarray) -> List[int]:
    n = len(arr)
    start = max(0, int(WARMUP))
    end = max(start, n - 1)
    if start >= end:
        return []
    return [int(i) for i in np.flatnonzero(arr) if start <= i < end]


def _charger(symboles: List[str], jours: int, interval: str) -> Dict[str, pd.DataFrame]:
    out: Dict[str, pd.DataFrame] = {}
    for s in symboles:
        sym = str(s).strip().upper()
        if not sym:
            continue
        try:
            df = backtest_labo.charger_historique(sym, jours, interval=interval)
            if df is None or len(df) < 250 or "time" not in df.columns:
                print(f"  {sym} ignoré (données insuffisantes)")
                continue
            df_ind = ajouter_indicateurs(df.copy())
            if df_ind is None or df_ind.empty:
                print(f"  {sym} ignoré (indicateurs vides)")
                continue
            df_ind = df_ind.sort_values("time").reset_index(drop=True)
            df_ind["symbole"] = sym
            out[sym] = df_ind
        except Exception as exc:
            print(f"  {sym} ignoré ({exc})")
    return out


def _decouper(trades: List[Dict[str, Any]], coupe: pd.Timestamp) -> Tuple[List[float], List[float]]:
    avant: List[float] = []
    apres: List[float] = []
    for t in trades:
        if not isinstance(t, dict):
            continue
        dt = t.get("date")
        rdt = t.get("rendement")
        if dt is None or rdt is None:
            continue
        val = float(rdt)
        if not math.isfinite(val):
            continue
        if pd.Timestamp(dt) < coupe:
            avant.append(val)
        else:
            apres.append(val)
    return avant, apres


def _metric(stats: Dict[str, Any] | None, key: str) -> float:
    if not isinstance(stats, dict):
        return float("nan")
    val = stats.get(key)
    if val is None:
        return float("nan")
    fval = float(val)
    return fval if math.isfinite(fval) else float("nan")


def _fmt_pct(val: float) -> str:
    return f"{val:+.2f}%" if math.isfinite(val) else "   n/a"


def _fmt_t(val: float) -> str:
    return f"{val:+.1f}" if math.isfinite(val) else " n/a"


def explorer(
    jours: int,
    symboles: List[str],
    frais_pct: float,
    glis_pct: float,
    duree: int,
    export_csv: str = "explorateur_resultats.csv",
) -> None:
    if jours <= 0 or duree <= 0 or not symboles:
        print("Paramètres invalides pour l'explorateur.")
        return

    frais = max(0.0, float(frais_pct)) / 100.0
    glis = max(0.0, float(glis_pct)) / 100.0
    rng = np.random.default_rng(7)
    lignes: List[Dict[str, Any]] = []
    nb_tests = 0

    for interval in INTERVALLES:
        print(f"\nTéléchargement {interval} ({jours} jours)...")
        donnees = _charger(symboles, jours, interval)
        if not donnees:
            print("  Aucune donnée : intervalle sauté.")
            continue

        tmin = min(pd.Timestamp(d["time"].min()) for d in donnees.values())
        tmax = max(pd.Timestamp(d["time"].max()) for d in donnees.values())
        if tmax <= tmin:
            print("  Plage temporelle nulle : intervalle sauté.")
            continue
        coupe = tmin + (tmax - tmin) * 0.7

        for stop_m, tp_m in SORTIES:
            hasard: List[Dict[str, Any]] = []
            for df in donnees.values():
                n = len(df)
                low_idx = max(0, int(WARMUP))
                high_idx = max(low_idx + 1, n - 1)
                if n <= low_idx + 2:
                    continue
                for direction in ("LONG", "SHORT"):
                    pool = np.arange(low_idx, high_idx - 1)
                    if len(pool) == 0:
                        continue
                    size = min(300, len(pool))
                    ids = sorted(int(i) for i in rng.choice(pool, size=size, replace=False))
                    hasard.extend(
                        backtest_labo.simuler_positions(
                            df, ids, ["h"] * len(ids), frais, glis, duree, direction, False, None, stop_m, tp_m
                        )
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
                        trades.extend(
                            backtest_labo.simuler_positions(
                                df, ids, [nom] * len(ids), frais, glis, duree, direction, False, None, stop_m, tp_m
                            )
                        )
                nb_tests += 1
                avant, apres = _decouper(trades, coupe)
                ra = backtest_labo.resume_stats(avant)
                rc = backtest_labo.resume_stats(apres)
                lignes.append({
                    "intervalle": interval,
                    "strategie": nom,
                    "stop": stop_m,
                    "tp": tp_m,
                    "n_reglage": len(avant),
                    "moy_reglage": _metric(ra, "moyen"),
                    "n_controle": len(apres),
                    "moy_controle": _metric(rc, "moyen"),
                    "t_controle": _metric(rc, "t"),
                    "hasard_controle": h_moy,
                })

    if not lignes:
        print("\nAucune donnée exploitable : rien à classer. Vérifie ta connexion.")
        return

    lignes.sort(
        key=lambda r: float("-inf") if not math.isfinite(r["t_controle"]) else r["t_controle"],
        reverse=True,
    )
    print(f"\n===== EXPLORATEUR : {nb_tests} variantes testées ({jours} j), classées sur la période de CONTRÔLE =====")
    for r in lignes[:12]:
        print(
            f"{r['intervalle']} {r['strategie']:<16} stop {r['stop']}/tp {r['tp']} | "
            f"réglage n={r['n_reglage']:>4} moy={_fmt_pct(r['moy_reglage'])} | "
            f"CONTRÔLE n={r['n_controle']:>4} moy={_fmt_pct(r['moy_controle'])} t={_fmt_t(r['t_controle'])} | "
            f"hasard {_fmt_pct(r['hasard_controle'])}"
        )

    retenues = [
        r
        for r in lignes
        if r["n_controle"] >= 30
        and math.isfinite(r["moy_reglage"])
        and math.isfinite(r["moy_controle"])
        and math.isfinite(r["t_controle"])
        and r["moy_reglage"] > 0
        and r["moy_controle"] > 0
        and r["t_controle"] > 2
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
                f"(contrôle {_fmt_pct(r['moy_controle'])} par trade, t={_fmt_t(r['t_controle'])})"
            )
        print(
            "Une seule retenue parmi beaucoup peut encore être de la chance : "
            "relance dans quelques semaines avec de NOUVELLES données avant de t'y fier."
        )

    out_path = Path(export_csv)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(lignes[0].keys()))
        writer.writeheader()
        writer.writerows(lignes)
    print(f"Export : {out_path}")
