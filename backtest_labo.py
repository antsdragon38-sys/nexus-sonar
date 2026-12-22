from itertools import product
import math
from pathlib import Path
import time
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from config import STOP_ATR, TIMEFRAME, TP_ATR, WARMUP
from data_client import ajouter_indicateurs, fetch_klines
from validator import CandidateSignal, MarketContext, VerifiedSignal, nexus_validate

REQUIRED_OHLC_COLS = ("open", "high", "low", "close", "ct", "atr")


def _norm_symbol(symbole: str) -> str:
    return str(symbole).strip().upper()


def charger_historique(symbole: str, jours: int, interval: str = TIMEFRAME) -> pd.DataFrame:
    sym = _norm_symbol(symbole)
    if not sym or jours <= 0:
        return pd.DataFrame()

    fin = time.time() * 1000.0
    debut = fin - float(jours) * 86_400_000.0
    morceaux: List[pd.DataFrame] = []

    while debut < fin:
        df = fetch_klines(sym, interval=interval, limit=1000, start=debut)
        if df is None or df.empty or "ct" not in df.columns:
            break
        morceaux.append(df)
        last_ct = float(df["ct"].iloc[-1])
        if not math.isfinite(last_ct):
            break
        nouveau_debut = last_ct + 1.0
        if nouveau_debut <= debut:
            break
        debut = nouveau_debut
        time.sleep(0.15)

    if not morceaux:
        return pd.DataFrame()

    merged = pd.concat(morceaux, ignore_index=True)
    if "time" in merged.columns:
        merged = merged.drop_duplicates("time")
    merged = merged.reset_index(drop=True)
    if "ct" in merged.columns:
        merged = merged[merged["ct"] < fin].reset_index(drop=True)
    return merged


def _indices(df: pd.DataFrame, col: str) -> List[int]:
    if df is None or df.empty or col not in df.columns:
        return []
    n = len(df)
    start = max(0, int(WARMUP))
    if n <= start + 1:
        return []
    arr = df[col].fillna(False).to_numpy(dtype=bool)
    return [int(i) for i in np.flatnonzero(arr) if start <= i < n - 1]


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
    if df is None or df.empty or not indices:
        return []
    if any(col not in df.columns for col in REQUIRED_OHLC_COLS):
        return []

    dir_norm = str(direction).strip().upper()
    if dir_norm not in ("LONG", "SHORT"):
        raise ValueError(f"Direction invalide : {direction!r}")

    frais_safe = max(0.0, float(frais))
    glis_safe = max(0.0, float(glissement))
    stop_m = float(stop_mult)
    tp_m = float(tp_mult)
    if not (math.isfinite(stop_m) and math.isfinite(tp_m)) or stop_m <= 0.0 or tp_m <= 0.0:
        return []

    if rejection_stats is None:
        rejection_stats = {}

    duree_safe = max(1, int(duree))
    o, h, l, c = (df[k].to_numpy(dtype=float) for k in ("open", "high", "low", "close"))
    ct_arr = df["ct"].to_numpy(dtype=float)
    atrs = df["atr"].to_numpy(dtype=float)
    n = len(df)
    warmup_idx = max(0, int(WARMUP))

    trades: List[Dict[str, Any]] = []
    libre_a = 0
    default_sym = _norm_symbol(df["symbole"].iloc[0]) if "symbole" in df.columns and len(df) else "ASSET"

    for idx_i, type_ in zip(indices, types):
        if idx_i < libre_a or idx_i < warmup_idx:
            continue
        e = idx_i + 1
        if e >= n:
            continue

        signal_close = float(c[idx_i])
        atr_val = float(atrs[idx_i])
        open_next = float(o[e])
        if not (
            math.isfinite(signal_close)
            and math.isfinite(atr_val)
            and math.isfinite(open_next)
            and open_next > 0.0
            and atr_val > 0.0
        ):
            continue

        dist_stop = stop_m * atr_val
        if dist_stop <= 0.0:
            continue

        symbole = _norm_symbol(df["symbole"].iloc[idx_i]) if "symbole" in df.columns else default_sym

        if use_nexus:
            validator_stop = signal_close + dist_stop if dir_norm == "SHORT" else signal_close - dist_stop
            sub_df = df.iloc[: idx_i + 1]
            cand = CandidateSignal(
                symbole=symbole,
                direction=dir_norm,
                source_type=type_,
                entry_price=signal_close,
                stop_price=validator_stop,
                timestamp=df["time"].iloc[idx_i] if "time" in df.columns else idx_i,
            )
            ct_val = float(ct_arr[idx_i]) if math.isfinite(float(ct_arr[idx_i])) else 0.0
            ctx = MarketContext(symbole=symbole, df=sub_df, now_ms=ct_val)
            result = nexus_validate(cand, ctx)
            if not isinstance(result, VerifiedSignal):
                key = str(result)
                rejection_stats[key] = rejection_stats.get(key, 0) + 1
                continue
            rejection_stats["VALIDATED"] = rejection_stats.get("VALIDATED", 0) + 1

        dernier = min(e + duree_safe, n) - 1
        sortie: Optional[float] = None
        raison = "temps"
        j_sortie = dernier

        if dir_norm == "SHORT":
            entree = open_next * (1.0 - glis_safe)
            if entree <= 0.0:
                continue
            stop_price = entree + dist_stop
            tp_price = entree - tp_m * atr_val
            for j in range(e, dernier + 1):
                if math.isfinite(h[j]) and h[j] >= stop_price:
                    sortie = max(stop_price, float(o[j])) * (1.0 + glis_safe)
                    raison, j_sortie = "stop", j
                    break
                if math.isfinite(l[j]) and l[j] <= tp_price:
                    sortie = min(tp_price, float(o[j])) * (1.0 + glis_safe)
                    raison, j_sortie = "tp", j
                    break
            if sortie is None:
                close_last = float(c[dernier])
                if not math.isfinite(close_last):
                    continue
                sortie = close_last * (1.0 + glis_safe)
            rendement = ((entree - sortie) / entree) - 2.0 * frais_safe
        else:
            entree = open_next * (1.0 + glis_safe)
            if entree <= 0.0:
                continue
            stop_price = entree - dist_stop
            tp_price = entree + tp_m * atr_val
            for j in range(e, dernier + 1):
                if math.isfinite(l[j]) and l[j] <= stop_price:
                    sortie = min(stop_price, float(o[j])) * (1.0 - glis_safe)
                    raison, j_sortie = "stop", j
                    break
                if math.isfinite(h[j]) and h[j] >= tp_price:
                    sortie = max(tp_price, float(o[j])) * (1.0 - glis_safe)
                    raison, j_sortie = "tp", j
                    break
            if sortie is None:
                close_last = float(c[dernier])
                if not math.isfinite(close_last):
                    continue
                sortie = close_last * (1.0 - glis_safe)
            rendement = (sortie / entree) - 1.0 - 2.0 * frais_safe

        if not math.isfinite(rendement):
            continue

        trades.append({
            "date": df["time"].iloc[e] if "time" in df.columns else e,
            "symbole": symbole,
            "type": type_,
            "direction": dir_norm,
            "entree": entree,
            "sortie": sortie,
            "raison": raison,
            "rendement": rendement,
        })
        libre_a = j_sortie + 1

    return trades


def resume_stats(rend: List[float]) -> Optional[Dict[str, float]]:
    if not rend:
        return None
    raw = np.asarray(rend, dtype=float)
    arr = raw[np.isfinite(raw)]
    if arr.size == 0:
        return None

    gains = float(arr[arr > 0.0].sum())
    pertes = float(-arr[arr < 0.0].sum())
    cumul = np.cumsum(arr)
    dd = float((cumul - np.maximum.accumulate(np.maximum(cumul, 0.0))).min())

    if arr.size > 1:
        ecart = float(arr.std(ddof=1))
        t_stat = float(arr.mean() / (ecart / math.sqrt(arr.size))) if ecart > 0.0 else 0.0
    else:
        t_stat = 0.0

    if pertes > 0.0:
        pf = gains / pertes
    else:
        pf = float("inf") if gains > 0.0 else 0.0

    return {
        "n": float(arr.size),
        "gagnants": float((arr > 0.0).mean() * 100.0),
        "moyen": float(arr.mean() * 100.0),
        "median": float(np.median(arr) * 100.0),
        "total": float(arr.sum() * 100.0),
        "pf": pf,
        "dd": dd * 100.0,
        "t": t_stat,
    }


def preparer_donnees(symboles: List[str], jours: int) -> Dict[str, pd.DataFrame]:
    out: Dict[str, pd.DataFrame] = {}
    for s in symboles:
        sym = _norm_symbol(s)
        if not sym:
            continue
        try:
            df = charger_historique(sym, jours, interval=TIMEFRAME)
            if df is None or len(df) < 250:
                print(f"{sym:<10} ignoré (historique trop court : {0 if df is None else len(df)} bougies)")
                continue
            df_ind = ajouter_indicateurs(df.copy())
            if df_ind is None or df_ind.empty:
                print(f"{sym:<10} ignoré (indicateurs vides)")
                continue
            df_ind["symbole"] = sym
            out[sym] = df_ind
        except Exception as exc:
            print(f"{sym:<10} ignoré (erreur : {exc})")
    return out


def _ligne(label: str, r: Optional[Dict[str, float]]) -> None:
    if r is None:
        print(f"{label:<30} aucun trade")
        return
    pf_str = "inf" if math.isinf(r["pf"]) else f"{r['pf']:>4.2f}"
    print(
        f"{label:<30} {int(r['n']):>5} trades | gagnants {r['gagnants']:>4.0f} % | "
        f"moyen {r['moyen']:>+6.2f} % | PF {pf_str} | DD {r['dd']:>+7.1f} % | t={r['t']:+.1f}"
    )


def _aleatoires(df: pd.DataFrame, n: int, rng: np.random.Generator) -> List[int]:
    bas = max(0, int(WARMUP))
    haut = len(df) - 2
    if haut <= bas or n <= 0:
        return []
    return sorted(int(i) for i in rng.integers(bas, haut, size=n))


def run_backtest(
    jours: int,
    symboles: List[str],
    frais_pct: float,
    glis_pct: float,
    duree: int,
    export_csv: str = "trades_nexus_backtest.csv",
) -> None:
    if jours <= 0 or duree <= 0 or not symboles:
        print("Paramètres de backtest invalides.")
        return

    frais = max(0.0, float(frais_pct)) / 100.0
    glis = max(0.0, float(glis_pct)) / 100.0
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
        idx_long = _indices(df, "sig_long")
        idx_short = _indices(df, "sig_short")
        stats: Dict[str, int] = {}

        duree_mr = min(int(duree), 12)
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

    out_path = Path(export_csv)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(tous_nexus).to_csv(out_path, index=False)
    print(f"\nExport : {out_path}")


def run_labo(jours: int, symboles: List[str], frais_pct: float, glis_pct: float) -> None:
    if jours <= 0 or not symboles:
        print("Paramètres du labo invalides.")
        return

    frais = max(0.0, float(frais_pct)) / 100.0
    glis = max(0.0, float(glis_pct)) / 100.0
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
                if not idx:
                    continue
                trades = simuler_positions(
                    df,
                    idx,
                    [direction.lower()] * len(idx),
                    frais,
                    glis,
                    duree,
                    direction,
                    use_nexus=False,
                    stop_mult=stop_m,
                    tp_mult=tp_m,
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
