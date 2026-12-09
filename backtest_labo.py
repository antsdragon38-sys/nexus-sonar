import time
from itertools import product
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from config import STOP_ATR, TIMEFRAME, TP_ATR, WARMUP
from data_client import ajouter_indicateurs, fetch_klines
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
        nouveau_debut = float(df["ct"].iloc[-1]) + 1.0
        if nouveau_debut <= debut:
            break
        debut = nouveau_debut
        time.sleep(0.15)
    if not morceaux:
        return pd.DataFrame()
    df = pd.concat(morceaux, ignore_index=True).drop_duplicates("time").reset_index(drop=True)
    return df[df["ct"] < fin].reset_index(drop=True)


def _indices(df: pd.DataFrame, col: str) -> List[int]:
    n = len(df)
    arr = df[col].to_numpy(dtype=bool)
    return [int(i) for i in np.flatnonzero(arr) if WARMUP <= i < n - 1]


def simuler_positions(
    df: pd.DataFrame,
    indices: List[int],
    types: List[str],
    frais: float,
    glissement: float,
    duree: int,
    direction: str,
    use_nexus: bool = True,
    rejection_stats: Optional[Dict[str, int]] = None,
    stop_mult: float = STOP_ATR,
    tp_mult: float = TP_ATR,
) -> List[Dict[str, Any]]:
    if rejection_stats is None:
        rejection_stats = {}
    duree = max(1, int(duree))
    o, h, l, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    ct_arr = df["ct"].to_numpy(dtype=float)
    atrs = df["atr"].to_numpy(dtype=float)
    n = len(df)
    trades: List[Dict[str, Any]] = []
    libre_a = 0

    for idx_i, type_ in zip(indices, types):
        if idx_i < libre_a or idx_i < WARMUP:
            continue
        e = idx_i + 1
        if e >= n or np.isnan(atrs[idx_i]):
            continue

        signal_close = float(c[idx_i])
        atr_val = float(atrs[idx_i])
        dist_stop = stop_mult * atr_val
        if dist_stop <= 0:
            continue

        if use_nexus:
            validator_stop = signal_close + dist_stop if direction == "SHORT" else signal_close - dist_stop
            sub_df = df.iloc[: idx_i + 1]
            symbole = str(df["symbole"].iloc[idx_i]) if "symbole" in df.columns else "ASSET"
            cand = CandidateSignal(
                symbole=symbole, direction=direction, source_type=type_,
                entry_price=signal_close, stop_price=validator_stop, timestamp=df["time"].iloc[idx_i],
            )
            ctx = MarketContext(symbole=symbole, df=sub_df, now_ms=float(ct_arr[idx_i]))
            result = nexus_validate(cand, ctx)
            if not isinstance(result, VerifiedSignal):
                key = str(result)
                rejection_stats[key] = rejection_stats.get(key, 0) + 1
                continue
            rejection_stats["VALIDATED"] = rejection_stats.get("VALIDATED", 0) + 1

        dernier = min(e + duree, n) - 1
        sortie, raison, j_sortie = None, "temps", dernier

        if direction == "SHORT":
            entree = float(o[e]) * (1.0 - glissement)
            stop_price = entree + dist_stop
            tp_price = entree - tp_mult * atr_val
            for j in range(e, dernier + 1):
                if h[j] >= stop_price:
                    sortie, raison, j_sortie = max(stop_price, o[j]) * (1.0 + glissement), "stop", j
                    break
                if l[j] <= tp_price:
                    sortie, raison, j_sortie = min(tp_price, o[j]) * (1.0 + glissement), "tp", j
                    break
            if sortie is None:
                sortie = float(c[dernier]) * (1.0 + glissement)
            rendement = ((entree - sortie) / entree) - 2.0 * frais
        else:
            entree = float(o[e]) * (1.0 + glissement)
            stop_price = entree - dist_stop
            tp_price = entree + tp_mult * atr_val
            for j in range(e, dernier + 1):
                if l[j] <= stop_price:
                    sortie, raison, j_sortie = min(stop_price, o[j]) * (1.0 - glissement), "stop", j
                    break
                if h[j] >= tp_price:
                    sortie, raison, j_sortie = max(tp_price, o[j]) * (1.0 - glissement), "tp", j
                    break
            if sortie is None:
                sortie = float(c[dernier]) * (1.0 - glissement)
            rendement = (sortie / entree) - 1.0 - 2.0 * frais

        trades.append({
            "date": df["time"].iloc[e], "type": type_, "direction": direction,
            "entree": entree, "sortie": sortie, "raison": raison, "rendement": rendement,
        })
        libre_a = j_sortie + 1

    return trades


def resume_stats(rend: List[float]) -> Optional[Dict[str, float]]:
    arr = np.array(rend, dtype=float)
    if arr.size == 0:
        return None
    gains, pertes = arr[arr > 0].sum(), -arr[arr < 0].sum()
    cumul = np.cumsum(arr)
    dd = (cumul - np.maximum.accumulate(np.maximum(cumul, 0.0))).min()
    ecart = arr.std(ddof=1) if len(arr) > 2 else 0.0
    t_stat = arr.mean() / (ecart / np.sqrt(len(arr))) if ecart > 0 else 0.0
    return {
        "n": float(len(arr)), "gagnants": float((arr > 0).mean() * 100.0),
        "moyen": float(arr.mean() * 100.0), "median": float(np.median(arr) * 100.0),
        "total": float(arr.sum() * 100.0),
        "pf": float(gains / pertes) if pertes > 0 else float("inf"),
        "dd": float(dd * 100.0), "t": float(t_stat),
    }


def preparer_donnees(symboles: List[str], jours: int) -> Dict[str, pd.DataFrame]:
    out: Dict[str, pd.DataFrame] = {}
    for s in symboles:
        try:
            df = charger_historique(s, jours, interval=TIMEFRAME)
            if len(df) < 250:
                print(f"{s:<10} ignoré (historique trop court : {len(df)} bougies)")
                continue
            df = ajouter_indicateurs(df)
            df["symbole"] = s
            out[s] = df
        except Exception as exc:
            print(f"{s:<10} ignoré (erreur : {exc})")
    return out


def _ligne(label: str, r: Optional[Dict[str, float]]) -> None:
    if r is None:
        print(f"{label:<30} aucun trade")
        return
    print(
        f"{label:<30} {int(r['n']):>5} trades | gagnants {r['gagnants']:>4.0f} % | "
        f"moyen {r['moyen']:>+6.2f} % | PF {r['pf']:>4.2f} | DD {r['dd']:>+7.1f} % | t={r['t']:+.1f}"
    )


def _aleatoires(df: pd.DataFrame, n: int, rng: np.random.Generator) -> List[int]:
    bas, haut = WARMUP, len(df) - 2
    if haut <= bas or n <= 0:
        return []
    return sorted(int(i) for i in rng.integers(bas, haut, size=n))


def run_backtest(jours: int, symboles: List[str], frais_pct: float, glis_pct: float, duree: int) -> None:
    frais, glis = frais_pct / 100.0, glis_pct / 100.0
    rng = np.random.default_rng(42)
    tous_nexus: List[Dict[str, Any]] = []
    tous_brut: List[Dict[str, Any]] = []
    tous_hasard: List[Dict[str, Any]] = []
    rejets: Dict[str, int] = {}

    donnees = preparer_donnees(symboles, jours)
    if not donnees:
        print("Aucune donnée téléchargée : vérifie la connexion internet puis relance.")
        return

    for s, df in donnees.items():
        idx_long, idx_short = _indices(df, "sig_long"), _indices(df, "sig_short")
        stats: Dict[str, int] = {}
        
        # MODIFICATION MEAN-REVERSION : on force une durée courte (max 12 bougies)
        duree_mr = min(duree, 12)
        
        nx_l = simuler_positions(df, idx_long, ["long"] * len(idx_long), frais, glis, duree_mr, "LONG", True, stats)
        br_l = simuler_positions(df, idx_long, ["long"] * len(idx_long), frais, glis, duree_mr, "LONG", False)
        nx_s = simuler_positions(df, idx_short, ["short"] * len(idx_short), frais, glis, duree_mr, "SHORT", True, stats)
        br_s = simuler_positions(df, idx_short, ["short"] * len(idx_short), frais, glis, duree_mr, "SHORT", False)

        n_h = max(10, 3 * (len(idx_long) + len(idx_short)))
        h_l = _aleatoires(df, n_h // 2, rng)
        h_s = _aleatoires(df, n_h // 2, rng)
        ha_l = simuler_positions(df, h_l, ["hasard"] * len(h_l), frais, glis, duree_mr, "LONG", False)
        ha_s = simuler_positions(df, h_s, ["hasard"] * len(h_s), frais, glis, duree_mr, "SHORT", False)

        for item in nx_l + nx_s:
            item["symbole"] = s
        tous_nexus.extend(nx_l + nx_s)
        tous_brut.extend(br_l + br_s)
        tous_hasard.extend(ha_l + ha_s)
        for k, v in stats.items():
            rejets[k] = rejets.get(k, 0) + v
        print(f"{s:<10} {len(df)} bougies | Nexus : {len(nx_l + nx_s)} trades (brut : {len(br_l + br_s)}) | {stats}")

    print(f"\n===== BACKTEST NEXUS SONAR - MEAN REVERSION ({jours} j, {TIMEFRAME}) =====")
    _ligne("Validés Nexus", resume_stats([x["rendement"] for x in tous_nexus]))
    _ligne("Signaux bruts (sans Nexus)", resume_stats([x["rendement"] for x in tous_brut]))
    _ligne("Entrées au hasard (témoin)", resume_stats([x["rendement"] for x in tous_hasard]))
    print(f"Décisions du validateur : {rejets}")

    if not tous_nexus:
        print("\nAucun trade validé par Nexus sur cette période.")
        return

    dates = sorted(x["date"] for x in tous_nexus)
    coupe = dates[int(len(dates) * 0.7)]
    avant = [x["rendement"] for x in tous_nexus if x["date"] < coupe]
    apres = [x["rendement"] for x in tous_nexus if x["date"] >= coupe]
    print("\n--- Même résultat sur deux périodes (70 % puis 30 %) ---")
    _ligne("Première partie", resume_stats(avant))
    _ligne("Dernière partie (contrôle)", resume_stats(apres))

    pd.DataFrame(tous_nexus).to_csv("trades_nexus_backtest.csv", index=False)
    print("\nExport : trades_nexus_backtest.csv")


def run_labo(jours: int, symboles: List[str], frais_pct: float, glis_pct: float) -> None:
    frais, glis = frais_pct / 100.0, glis_pct / 100.0
    donnees = preparer_donnees(symboles, jours)
    if not donnees:
        print("Aucune donnée disponible : le labo ne peut pas tourner.")
        return

    lignes = []
    for stop_m, tp_m, duree in product([1.0, 1.5, 2.0], [1.5, 2.5, 4.0], [8, 16, 32]):
        rend: List[float] = []
        for df in donnees.values():
            for direction, col in (("LONG", "sig_long"), ("SHORT", "sig_short")):
                idx = _indices(df, col)
                trades = simuler_positions(
                    df, idx, [direction.lower()] * len(idx), frais, glis, duree, direction,
                    use_nexus=False, stop_mult=stop_m, tp_mult=tp_m,
                )
                rend.extend(t["rendement"] for t in trades)
        r = resume_stats(rend)
        if r:
            lignes.append((stop_m, tp_m, duree, r))

    lignes.sort(key=lambda x: x[3]["moyen"], reverse=True)
    print(f"\n===== LABO ({jours} j, {TIMEFRAME}) : réglages classés par rendement moyen =====")
    for stop_m, tp_m, duree, r in lignes:
        _ligne(f"stop {stop_m}xATR / tp {tp_m}xATR / {duree}b", r)
    print("\nAttention : le meilleur réglage d'un test peut n'être que de la chance (surapprentissage).")