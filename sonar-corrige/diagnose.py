import pandas as pd
import numpy as np
from pathlib import Path

CSV_PATH = Path("trades_nexus_backtest.csv")
# Les rendements du backtest incluent DÉJÀ frais et glissement : ne pas les retirer deux fois
FRAIS_ROUND_TRIP = 0.0030  # 0.1% x2 + 0.05% slippage x2

def sep(t=""):
    print("\n" + "=" * 78)
    if t:
        print(t)
        print("=" * 78)

def charger():
    df = pd.read_csv(CSV_PATH, parse_dates=["date"])
    df["rendement_net"] = df["rendement"]
    df["win"] = df["rendement_net"] > 0
    df["long_only"] = df.apply(lambda r: r["sortie"] > r["entree"], axis=1)
    df["mois"] = df["date"].dt.to_period("M")
    df["heure"] = df["date"].dt.hour
    return df.sort_values("date").reset_index(drop=True)

def stats_globales(df):
    sep("1. STATS GLOBALES")
    n = len(df)
    winrate = df["win"].mean() * 100
    avg = df["rendement_net"].mean() * 100
    med = df["rendement_net"].median() * 100
    std = df["rendement_net"].std() * 100
    pnl_cumule = (1 + df["rendement_net"]).prod() - 1
    print(f"Trades              : {n}")
    print(f"Winrate (net)       : {winrate:.1f}%")
    print(f"Rendement moyen net : {avg:+.3f}% / trade")
    print(f"Médiane             : {med:+.3f}%")
    print(f"Std                 : {std:.3f}%")
    print(f"PnL cumulé composé  : {pnl_cumule*100:+.1f}%")
    print(f"Durée période       : {df['date'].min()} → {df['date'].max()}")

    t = avg / (std / np.sqrt(n)) if std > 0 else 0
    verdict = "négatif significatif" if t < -2 else "négatif non significatif" if t < 0 else "positif"
    print(f"t-stat              : {t:.2f} ({verdict})")

    longs = df["long_only"].sum()
    print(f"\n⚠️  Longs détectés   : {longs}/{n} ({longs/n*100:.1f}%)")
    if longs == n:
        print("   → CONFIRMÉ : stratégie LONG-ONLY, aucun SHORT")

def repartition(df):
    sep("2. RÉPARTITION DES SORTIES")
    r = df.groupby("raison").agg(
        n=("rendement", "size"),
        winrate=("win", lambda x: x.mean() * 100),
        avg_net=("rendement_net", lambda x: x.mean() * 100),
    ).round(2)
    print(r.to_string())

def par_type(df):
    sep("3. PERFORMANCE PAR TYPE DE SIGNAL")
    r = df.groupby("type").agg(
        n=("rendement", "size"),
        winrate=("win", lambda x: x.mean() * 100),
        avg_net=("rendement_net", lambda x: x.mean() * 100),
        total_net=("rendement_net", lambda x: ((1 + x).prod() - 1) * 100),
    ).round(2).sort_values("total_net", ascending=False)
    print(r.to_string())
    print("\n💡 Le meilleur type :", r.index[0])

def par_symbole(df):
    sep("4. PERFORMANCE PAR SYMBOLE")
    r = df.groupby("symbole").agg(
        n=("rendement", "size"),
        winrate=("win", lambda x: x.mean() * 100),
        avg_net=("rendement_net", lambda x: x.mean() * 100),
        total_net=("rendement_net", lambda x: ((1 + x).prod() - 1) * 100),
    ).round(2).sort_values("total_net", ascending=False)
    print(r.to_string())

def temporel(df):
    sep("5. ÉVOLUTION MENSUELLE")
    r = df.groupby("mois").agg(
        n=("rendement", "size"),
        winrate=("win", lambda x: x.mean() * 100),
        avg_net=("rendement_net", lambda x: x.mean() * 100),
    ).round(2)
    print(r.to_string())

def winrate_breakeven(df):
    sep("6. WINRATE BREAKEVEN THÉORIQUE")
    tp = df.loc[df["raison"] == "tp", "rendement"].mean() * 100
    sl = abs(df.loc[df["raison"] == "stop", "rendement"].mean() * 100)
    frais = FRAIS_ROUND_TRIP * 100
    if tp > 0 and sl > 0:
        p_star = sl / (tp + sl) * 100
        p_reel = df["win"].mean() * 100
        print(f"TP moyen            : +{tp:.2f}%")
        print(f"SL moyen            : -{sl:.2f}%")
        print(f"Frais round-trip    : {frais:.2f}% (déjà inclus)")
        print(f"R/R brut            : {tp/sl:.2f}:1")
        print(f"\nWinrate breakeven   : {p_star:.1f}%")
        print(f"Winrate réel        : {p_reel:.1f}%")
        print(f"Écart à combler     : {p_star - p_reel:+.1f} pts")

def test_inversion(df):
    sep("7. TEST D'INVERSION (Corrigé)")
    winrate_orig = df["win"].mean()
    winrate_inv = 1 - winrate_orig

    tp = df.loc[df["raison"] == "tp", "rendement"].mean()
    sl = abs(df.loc[df["raison"] == "stop", "rendement"].mean())

    # En inversé : Les anciens SL deviennent des gains (positifs), les anciens TP des pertes (négatifs)
    avg_win_inv = sl       
    avg_loss_inv = -tp     
    
    ev_inv = (winrate_inv * avg_win_inv) + ((1 - winrate_inv) * avg_loss_inv) - 2 * FRAIS_ROUND_TRIP
    ev_orig = df["rendement_net"].mean()

    print(f"Winrate original    : {winrate_orig*100:.1f}%")
    print(f"Winrate inversé     : {winrate_inv*100:.1f}%")
    print(f"EV original / trade : {ev_orig*100:+.3f}%")
    print(f"EV inversé / trade  : {ev_inv*100:+.3f}%")
    print()
    
    if ev_inv > 0:
        print("🎯 ANTI-EDGE CONFIRMÉ : Si tu inverses tes signaux, la stratégie est PROFITABLE.")
        print(f"   (Gain théorique de {ev_inv*100:+.3f}% par trade après frais)")
    else:
        print("❌ L'inversion ne sauve pas la stratégie (les frais sont trop lourds).")

def verdict_final(df):
    sep("🎯 VERDICT FINAL")
    winrate = df["win"].mean() * 100
    avg_net = df["rendement_net"].mean() * 100
    
    if avg_net >= 0.001:
        print("✅ Stratégie profitable. Focus sur la robustesse.")
    else:
        print("🔴 Stratégie perdante en l'état. Pivot nécessaire (voir analyse).")

def main():
    print("\n" + "█" * 78)
    print("█  NEXUS — DIAGNOSTIC BACKTEST")
    print("█" * 78)
    df = charger()
    stats_globales(df)
    repartition(df)
    par_type(df)
    par_symbole(df)
    temporel(df)
    winrate_breakeven(df)
    test_inversion(df)
    verdict_final(df)
    sep("FIN")

if __name__ == "__main__":
    main()