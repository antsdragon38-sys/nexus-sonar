from __future__ import annotations

import argparse
import math
from pathlib import Path

import numpy as np
import pandas as pd

CSV_PATH = Path("trades_nexus_backtest.csv")
# Les rendements du backtest incluent DÉJÀ frais et glissement : ne pas les retirer deux fois
FRAIS_ROUND_TRIP = 0.0030  # 0.1% x2 + 0.05% slippage x2
MIN_TRADES_STAT = 30
MIN_AVG_NET_PCT = 0.05

REQUIRED_COLUMNS = {"date", "rendement", "direction", "raison", "type", "symbole"}


def sep(t: str = "") -> None:
    print("\n" + "=" * 78)
    if t:
        print(t)
        print("=" * 78)


def _compositing_path(rendements: pd.Series) -> tuple[float, float, bool]:
    cap = 1.0
    peak = 1.0
    max_dd = 0.0
    ruine = False
    for r in rendements:
        val = float(r)
        if not math.isfinite(val):
            continue
        if cap <= 0.0:
            ruine = True
            max_dd = -1.0
            cap = 0.0
            break
        cap = max(0.0, cap * (1.0 + val))
        if cap <= 0.0:
            ruine = True
        if cap > peak:
            peak = cap
        dd = (cap - peak) / peak if peak > 0.0 else -1.0
        if dd < max_dd:
            max_dd = dd
    return (cap - 1.0) * 100.0, max_dd * 100.0, ruine


def _max_drawdown_compose(rendements: pd.Series) -> tuple[float, bool]:
    _, max_dd_pct, ruine = _compositing_path(rendements)
    return max_dd_pct, ruine


def charger(csv_path: Path = CSV_PATH) -> pd.DataFrame:
    if not csv_path.is_file():
        raise FileNotFoundError(f"Fichier backtest introuvable : {csv_path}")

    df = pd.read_csv(csv_path)
    missing = REQUIRED_COLUMNS - set(df.columns)
    if missing:
        raise ValueError(f"Colonnes manquantes dans {csv_path} : {sorted(missing)}")

    df = df.copy()
    df["date"] = pd.to_datetime(df["date"], utc=True, errors="coerce").dt.tz_localize(None)
    df["rendement"] = pd.to_numeric(df["rendement"], errors="coerce")
    df = df.dropna(subset=["date", "rendement"])
    rend_arr = df["rendement"].to_numpy(dtype=float)
    df = df[np.isfinite(rend_arr)].copy()

    df["rendement_net"] = df["rendement"]
    df["win"] = df["rendement_net"] > 0.0
    df["direction_norm"] = df["direction"].astype(str).str.upper().str.strip()
    df["long_only"] = df["direction_norm"] == "LONG"
    df["raison_norm"] = df["raison"].astype(str).str.lower().str.strip()
    df["mois"] = df["date"].dt.to_period("M")
    df["heure"] = df["date"].dt.hour
    return df.sort_values("date").reset_index(drop=True)


def stats_globales(df: pd.DataFrame) -> None:
    sep("1. STATS GLOBALES")
    n = len(df)
    if n == 0:
        print("Aucun trade valide à analyser.")
        return

    rend = df["rendement_net"]
    winrate = float(df["win"].mean() * 100.0)
    avg = float(rend.mean() * 100.0)
    med = float(rend.median() * 100.0)
    std = float(rend.std(ddof=1) * 100.0) if n > 1 else 0.0
    pnl_cumule_pct, max_dd, ruine = _compositing_path(rend)

    gains_total = float(rend[rend > 0.0].sum())
    pertes_total = float(abs(rend[rend <= 0.0].sum()))
    if pertes_total > 0.0:
        pf_txt = f"{gains_total / pertes_total:.2f}"
    elif gains_total > 0.0:
        pf_txt = "∞"
    else:
        pf_txt = "0.00"

    print(f"Trades              : {n}")
    print(f"Winrate (net)       : {winrate:.1f}%")
    print(f"Profit Factor       : {pf_txt}")
    print(f"Rendement moyen net : {avg:+.3f}% / trade")
    print(f"Médiane             : {med:+.3f}%")
    print(f"Std                 : {std:.3f}%")
    print(f"PnL cumulé composé  : {pnl_cumule_pct:+.1f}%")
    print(f"Max Drawdown (comp.) : {max_dd:.1f}%{' (RUINE)' if ruine else ''}")
    print(f"Durée période       : {df['date'].min()} → {df['date'].max()}")

    if n > 1 and std > 0.0:
        t_stat = avg / (std / math.sqrt(n))
        if t_stat < -2.0:
            verdict = "négatif significatif"
        elif t_stat < 0.0:
            verdict = "négatif non significatif"
        elif t_stat > 2.0:
            verdict = "positif significatif"
        else:
            verdict = "positif non significatif"
        print(f"t-stat              : {t_stat:.2f} ({verdict})")
    else:
        print("t-stat              : N/A (variance nulle ou n <= 1)")

    if n < MIN_TRADES_STAT:
        print(f"⚠️  Échantillon faible : {n}/{MIN_TRADES_STAT} trades (interprétation prudente)")

    longs = int(df["long_only"].sum())
    shorts = int((df["direction_norm"] == "SHORT").sum())
    print(f"Directions          : LONG={longs}/{n} ({longs / n * 100.0:.1f}%) | SHORT={shorts}/{n}")
    if longs == n:
        print("   → CONFIRMÉ : stratégie LONG-ONLY, aucun SHORT")


def repartition(df: pd.DataFrame) -> None:
    sep("2. RÉPARTITION DES SORTIES")
    if df.empty:
        print("Aucune donnée.")
        return
    r = (
        df.groupby("raison_norm")
        .agg(
            n=("rendement", "size"),
            winrate=("win", lambda x: float(x.mean() * 100.0)),
            avg_net=("rendement_net", lambda x: float(x.mean() * 100.0)),
        )
        .round(2)
    )
    print(r.to_string())


def par_type(df: pd.DataFrame) -> None:
    sep("3. PERFORMANCE PAR TYPE DE SIGNAL")
    if df.empty:
        print("Aucune donnée.")
        return
    r = (
        df.groupby("type")
        .agg(
            n=("rendement", "size"),
            winrate=("win", lambda x: float(x.mean() * 100.0)),
            avg_net=("rendement_net", lambda x: float(x.mean() * 100.0)),
            total_net=("rendement_net", lambda x: _compositing_path(x)[0]),
        )
        .round(2)
        .sort_values("total_net", ascending=False)
    )
    print(r.to_string())
    print("\n💡 Le meilleur type :", r.index[0])


def par_symbole(df: pd.DataFrame) -> None:
    sep("4. PERFORMANCE PAR SYMBOLE")
    if df.empty:
        print("Aucune donnée.")
        return
    r = (
        df.groupby("symbole")
        .agg(
            n=("rendement", "size"),
            winrate=("win", lambda x: float(x.mean() * 100.0)),
            avg_net=("rendement_net", lambda x: float(x.mean() * 100.0)),
            total_net=("rendement_net", lambda x: _compositing_path(x)[0]),
        )
        .round(2)
        .sort_values("total_net", ascending=False)
    )
    print(r.to_string())


def temporel(df: pd.DataFrame) -> None:
    sep("5. ÉVOLUTION MENSUELLE")
    if df.empty:
        print("Aucune donnée.")
        return
    r = (
        df.groupby("mois")
        .agg(
            n=("rendement", "size"),
            winrate=("win", lambda x: float(x.mean() * 100.0)),
            avg_net=("rendement_net", lambda x: float(x.mean() * 100.0)),
            total_net=("rendement_net", lambda x: _compositing_path(x)[0]),
        )
        .round(2)
    )
    print(r.to_string())


def winrate_breakeven(df: pd.DataFrame) -> None:
    sep("6. WINRATE BREAKEVEN THÉORIQUE")
    tp_series = df.loc[df["raison_norm"] == "tp", "rendement"]
    sl_series = df.loc[df["raison_norm"] == "stop", "rendement"]
    if tp_series.empty or sl_series.empty:
        print("Données insuffisantes (trades 'tp' ou 'stop' absents).")
        return

    tp = float(tp_series.mean() * 100.0)
    sl = float(abs(sl_series.mean() * 100.0))
    frais = FRAIS_ROUND_TRIP * 100.0
    if tp > 0.0 and sl > 0.0:
        p_star = sl / (tp + sl) * 100.0
        p_reel = float(df["win"].mean() * 100.0)
        print(f"TP moyen            : +{tp:.2f}%")
        print(f"SL moyen            : -{sl:.2f}%")
        print(f"Frais round-trip    : {frais:.2f}% (déjà inclus dans le CSV)")
        print(f"R/R brut            : {tp / sl:.2f}:1")
        print(f"\nWinrate breakeven   : {p_star:.1f}%")
        print(f"Winrate réel        : {p_reel:.1f}%")
        print(f"Écart à combler     : {p_star - p_reel:+.1f} pts")
    else:
        print("TP ou SL moyen nul/négatif : breakeven indéfini.")


def test_inversion(df: pd.DataFrame, frais_additionnels_inversion: float = 0.0) -> None:
    sep("7. TEST D'INVERSION (Empirique)")
    if df.empty:
        print("Aucune donnée.")
        return

    rend_orig = df["rendement_net"]
    rend_inv_base = -rend_orig
    rend_inv_adj = rend_inv_base - frais_additionnels_inversion

    ev_orig = float(rend_orig.mean())
    ev_inv_base = float(rend_inv_base.mean())
    ev_inv_adj = float(rend_inv_adj.mean())
    winrate_orig = float((rend_orig > 0.0).mean())
    winrate_inv_base = float((rend_inv_base > 0.0).mean())

    print(f"Winrate original       : {winrate_orig * 100.0:.1f}%")
    print(f"Winrate inversé (emp.) : {winrate_inv_base * 100.0:.1f}%")
    print(f"EV original / trade    : {ev_orig * 100.0:+.3f}%")
    print(f"EV inversé (frais CSV)  : {ev_inv_base * 100.0:+.3f}%")
    if frais_additionnels_inversion > 0.0:
        print(f"EV inversé (+coûts)    : {ev_inv_adj * 100.0:+.3f}%")
    print()

    if ev_inv_base > 0.0:
        print("🎯 ANTI-EDGE EMPIRIQUE : inversion positive sur la série (à re-backtester avec spread/funding réels).")
    else:
        print("❌ L'inversion ne produit pas d'EV positive sur la distribution empirique.")


def verdict_final(df: pd.DataFrame) -> None:
    sep("🎯 VERDICT FINAL")
    if df.empty:
        print("⚪ Aucun trade valide.")
        return
    avg_net = float(df["rendement_net"].mean() * 100.0)
    pnl_cum_pct, _, ruine = _compositing_path(df["rendement_net"])
    if not ruine and avg_net >= MIN_AVG_NET_PCT and pnl_cum_pct > 0.0:
        print("✅ Stratégie profitable sur l'échantillon. Valider hors-échantillon (walk-forward).")
    else:
        print("🔴 Stratégie non profitable en l'état. Revoir le filtre de régime, le sizing ou l'horizon.")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Diagnostic de backtest Nexus")
    parser.add_argument("--csv", type=Path, default=CSV_PATH, help="Chemin du CSV de trades")
    parser.add_argument(
        "--frais-inversion",
        type=float,
        default=0.0,
        help="Coûts additionnels décimaux à soustraire au test d'inversion",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    print("\n" + "█" * 78)
    print("█  NEXUS — DIAGNOSTIC BACKTEST")
    print("█" * 78)
    try:
        df = charger(args.csv)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Erreur de chargement : {exc}")
        return
    stats_globales(df)
    repartition(df)
    par_type(df)
    par_symbole(df)
    temporel(df)
    winrate_breakeven(df)
    test_inversion(df, frais_additionnels_inversion=max(0.0, float(args.frais_inversion)))
    verdict_final(df)
    sep("FIN")


if __name__ == "__main__":
    main()
