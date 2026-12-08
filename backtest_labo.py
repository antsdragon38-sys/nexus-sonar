import time
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from config import TIMEFRAME, WARMUP
from data_client import (
    ajouter_indicateurs,
    fetch_fear_and_greed,
    fetch_funding_history,
    fetch_klines,
)
from validator import CandidateSignal, MarketContext, VerifiedSignal, nexus_validate


def charger_historique(symbole: str, jours: int, interval: str = TIMEFRAME) -> pd.DataFrame:
    fin = time.time() * 1000
    debut = fin - jours * 86400 * 1000
    morceaux: List[pd.DataFrame] = []
    while debut < fin:
        df = fetch_klines(symbole, interval=interval, limit=1000, start=debut)
        if df.empty:
            break
        morceaux.append(df)
        debut = float(df["ct"].iloc[-1]) + 1.0
        time.sleep(0.15)
    if not morceaux:
        return pd.DataFrame()
    df = pd.concat(morceaux, ignore_index=True).drop_duplicates("time").reset_index(drop=True)
    return df[df["ct"] < fin].reset_index(drop=True)


def simuler_positions(
    df: pd.DataFrame,
    indices: List[int],
    types: List[str],
    frais: float,
    glissement: float,
    duree: int,
    use_nexus: bool = True,
) -> List[Dict[str, Any]]:
    o, h, l, c = (
        df["open"].to_numpy(),
        df["high"].to_numpy(),
        df["low"].to_numpy(),
        df["close"].to_numpy(),
    )
    ct_arr = df["ct"].to_numpy()
    stops = df["stop"].to_numpy()
    atrs = df["atr"].to_numpy() if "atr" in df.columns else np.full(len(df), np.nan)
    n = len(df)
    trades: List[Dict[str, Any]] = []
    libre_a = 0

    for idx_i, type_ in zip(indices, types):
        if idx_i < libre_a or idx_i < WARMUP:
            continue
        e = idx_i + 1
        if e >= n or np.isnan(stops[idx_i]):
            continue

        if use_nexus:
            sub_df = df.iloc[: idx_i + 1]
            cand = CandidateSignal(
                symbole=str(df.iloc[idx_i].get("symbole", "ASSET")),
                direction="LONG",
                source_type=type_,
                entry_price=float(c[idx_i]),
                stop_price=float(stops[idx_i]),
                timestamp=df["time"].iloc[idx_i],
            )
            ctx = MarketContext(symbole=cand.symbole, df=sub_df, now_ms=float(ct_arr[idx_i]))
            if not isinstance(nexus_validate(cand, ctx), VerifiedSignal):
                continue

        entree = float(o[e]) * (1.0 + glissement)
        if stops[idx_i] >= entree:
            continue

        atr_val = float(atrs[idx_i]) if not np.isnan(atrs[idx_i]) else 0.0
        tp_price = entree + 3.5 * atr_val if atr_val > 0 else None

        sortie, raison, j_sortie = None, "temps", None
        dernier = min(e + duree, n) - 1
        for j in range(e, dernier + 1):
            if l[j] <= stops[idx_i]:
                sortie = min(float(stops[idx_i]), float(o[j])) * (1.0 - glissement)
                raison, j_sortie = "stop", j
                break
            if tp_price is not None and float(h[j]) >= tp_price:
                sortie = max(tp_price, float(o[j])) * (1.0 - glissement)
                raison, j_sortie = "tp", j
                break
        if sortie is None:
            sortie, j_sortie = float(c[dernier]) * (1.0 - glissement), dernier

        rendement = (sortie / entree) - 1.0 - 2.0 * frais
        trades.append({
            "date": df["time"].iloc[e],
            "type": type_,
            "entree": entree,
            "sortie": sortie,
            "raison": raison,
            "rendement": rendement,
        })
        libre_a = j_sortie + 1

    return trades


def resume_stats(rend: List[float]) -> Optional[Dict[str, float]]:
    arr = np.array(rend, dtype=float)
    if arr.size == 0:
        return None
    gains = arr[arr > 0].sum()
    pertes = -arr[arr < 0].sum()
    cumul = np.cumsum(arr)
    dd = (cumul - np.maximum.accumulate(np.maximum(cumul, 0.0))).min()
    t_stat = (
        arr.mean() / (arr.std(ddof=1) / np.sqrt(len(arr)))
        if len(arr) > 2 and arr.std() > 0
        else 0.0
    )
    return {
        "n": float(len(arr)),
        "gagnants": float((arr > 0).mean() * 100.0),
        "moyen": float(arr.mean() * 100.0),
        "median": float(np.median(arr) * 100.0),
        "total": float(arr.sum() * 100.0),
        "pf": float(gains / pertes) if pertes > 0 else float("inf"),
        "dd": float(dd * 100.0),
        "t": float(t_stat),
    }


def run_backtest(jours: int, symboles: List[str], frais_pct: float, glis_pct: float, duree: int) -> None:
    frais, glis = frais_pct / 100.0, glis_pct / 100.0
    tous_nexus, tous_brut, base_tous = [], [], []

    for s in symboles:
        df = charger_historique(s, jours, interval=TIMEFRAME)
        if len(df) < 200:
            print(f"{s}: pas assez de données, ignoré")
            continue
        df = ajouter_indicateurs(df)
        df["symbole"] = s
        n = len(df)
        sig_v = df["sig_volume"].to_numpy()
        sig_t = df["sig_tendance"].to_numpy()
        idx = [i for i in range(WARMUP, n - 1) if sig_v[i] or sig_t[i]]
        types = ["volume" if sig_v[i] else "tendance" for i in idx]
        base = list(range(WARMUP, n - 1, 8))

        t_nx = simuler_positions(df, idx, types, frais, glis, duree, use_nexus=True)
        t_br = simuler_positions(df, idx, types, frais, glis, duree, use_nexus=False)
        t_ba = simuler_positions(df, base, ["hasard"] * len(base), frais, glis, duree, use_nexus=False)
        for item in t_nx:
            item["symbole"] = s
        tous_nexus.extend(t_nx)
        tous_brut.extend(t_br)
        base_tous.extend(t_ba)
        print(f"{s:<10} {len(df)} bougies | Nexus: {len(t_nx)} trades (brut: {len(t_br)})")

    if not tous_nexus:
        print("Aucun trade validé par Nexus sur cette période.")
        return

    def ligne(label: str, r: Optional[Dict[str, float]]) -> None:
        if r is None:
            print(f"{label:<26} aucun trade")
            return
        print(
            f"{label:<26} {int(r['n']):>5} trades | gagnants {r['gagnants']:>4.0f} % | "
            f"moyen {r['moyen']:>+6.2f} % | PF {r['pf']:>4.2f} | DD {r['dd']:>+7.1f} % | t={r['t']:+.1f}"
        )

    print(f"\n===== BACKTEST NEXUS SONAR ({jours}j, {TIMEFRAME}, frais {frais_pct}% + glis {glis_pct}%) =====")
    ligne("Validés Nexus", resume_stats([x["rendement"] for x in tous_nexus]))
    ligne("Signaux bruts (sans Nexus)", resume_stats([x["rendement"] for x in tous_brut]))
    ligne("Entrées au hasard", resume_stats([x["rendement"] for x in base_tous]))
    pd.DataFrame(tous_nexus).to_csv("trades_nexus_backtest.csv", index=False)
    print("\nExport : trades_nexus_backtest.csv")


EXPERIENCES_LABO = {
    "Funding <= -0,01%": lambda d: d["funding"] <= -0.0001,
    "Funding >= +0,05%": lambda d: d["funding"] >= 0.0005,
    "Fear & Greed <= 20": lambda d: d["fng"] <= 20,
    "Fear & Greed >= 80": lambda d: d["fng"] >= 80,
    "Chute 24h <= -8%": lambda d: d["chute24"] <= -0.08,
}


def run_labo(jours: int, symboles: List[str], frais_pct: float, glis_pct: float) -> None:
    frais, glis = frais_pct / 100.0, glis_pct / 100.0
    fng_df = None
    try:
        fng_df = fetch_fear_and_greed()
    except Exception as exc:
        print(f"Fear & Greed indisponible : {exc}")

    datasets: List[pd.DataFrame] = []
    for s in symboles:
        df = charger_historique(s, jours, interval="1h")
        if len(df) < 500:
            continue
        try:
            f_df = fetch_funding_history(s, jours)
        except Exception:
            f_df = None
        prep = ajouter_indicateurs(df, funding_df=f_df, fng_df=fng_df)
        prep["symbole"] = s
        datasets.append(prep)
        print(f"{s:<10} {len(prep)} bougies 1h chargées")

    if not datasets:
        print("Aucune donnée chargée pour le labo.")
        return

    t0 = min(d["time"].iloc[0] for d in datasets)
    t1 = max(d["time"].iloc[-1] for d in datasets)
    coupure = t0 + (t1 - t0) / 2

    for horizon in (24, 72):
        print(f"\n===== LABO HORIZON {horizon}h (filtre Nexus actif) =====")
        for nom, fn in EXPERIENCES_LABO.items():
            trades_all: List[Dict[str, Any]] = []
            for d in datasets:
                masque = np.asarray(fn(d).fillna(False))
                indices = list(np.flatnonzero(masque))
                trades_all.extend(simuler_positions(d, indices, ["labo"] * len(indices), frais, glis, horizon, use_nexus=True))

            if not trades_all:
                print(f"{nom:<26} 0 trade validé")
                continue
            tdf = pd.DataFrame(trades_all)
            par_jour = tdf.groupby(tdf["date"].dt.date)["rendement"].mean()
            t_stat = (
                par_jour.mean() / (par_jour.std(ddof=1) / np.sqrt(len(par_jour)))
                if len(par_jour) > 2 and par_jour.std() > 0
                else 0.0
            )
            h1 = tdf.loc[tdf["date"] < coupure, "rendement"].mean() * 100.0
            h2 = tdf.loc[tdf["date"] >= coupure, "rendement"].mean() * 100.0
            print(
                f"{nom:<26} {len(tdf):>4} trades / {len(par_jour):>3}j | "
                f"moy {tdf['rendement'].mean() * 100:>+6.2f}% | t={t_stat:>+5.1f} | "
                f"moitiés {h1:>+6.2f}% / {h2:>+6.2f}%"
            )