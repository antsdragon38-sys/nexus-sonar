import argparse
import math
from pathlib import Path
import sys
import numpy as np
import pandas as pd

DEFAULT_CSV_PATH = Path("trades_nexus_backtest.csv")
DEFAULT_FRAIS_ROUND_TRIP = 0.0030  # 0.10% x2 + 0.05% slippage x2

REQUIRED_COLUMNS = {"date", "rendement", "entree", "sortie", "raison", "type", "symbole"}


def sep(title: str = "") -> None:
    print("\n" + "=" * 78)
    if title:
        print(title)
        print("=" * 78)


def _safe_float(val: object) -> float:
    try:
        out = float(val)
    except (TypeError, ValueError):
        return float("nan")
    return out if math.isfinite(out) else float("nan")


def _detect_direction(df: pd.DataFrame) -> pd.Series:
    for col in ("direction", "cote", "sens", "side"):
        if col in df.columns:
            norm = df[col].astype(str).str.strip().str.upper()
            mapped = norm.map({
                "LONG": "LONG",
                "BUY": "LONG",
                "ACHAT": "LONG",
                "SHORT": "SHORT",
                "SELL": "SHORT",
                "VENTE": "SHORT",
            })
            if mapped.notna().any():
                return mapped.fillna("INCONNU")
    fallback = np.where(df["sortie"] > df["entree"], "LONG", "SHORT")
    return pd.Series(fallback, index=df.index)


def charger(csv_path: Path, frais_round_trip: float) -> pd.DataFrame:
    if not csv_path.exists():
        raise FileNotFoundError(f"Fichier introuvable : {csv_path}")

    df = pd.read_csv(csv_path)
    if df.empty:
        raise ValueError(f"Le fichier CSV est vide : {csv_path}")

    missing = sorted(REQUIRED_COLUMNS - set(df.columns))
    if missing:
        raise ValueError(f"Colonnes manquantes dans {csv_path} : {', '.join(missing)}")

    df = df.copy()
    df["date"] = pd.to_datetime(df["date"], errors="coerce")
    for col in ("rendement", "entree", "sortie"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    df = df.dropna(subset=["date", "rendement", "entree", "sortie"])
    if df.empty:
        raise ValueError("Aucune ligne valide après nettoyage des types numériques/dates.")

    df["direction_detectee"] = _detect_direction(df)
    df["rendement_net"] = df["rendement"] - frais_round_trip
    df["win"] = df["rendement_net"] > 0.0
    df["mois"] = df["date"].dt.to_period("M")
    df["heure"] = df["date"].dt.hour
    return df.sort_values("date").reset_index(drop=True)


def stats_globales(df: pd.DataFrame) -> None:
    sep("1. STATS GLOBALES")
    n = len(df)
    winrate = float(df["win"].mean() * 100.0)
    avg = float(df["rendement_net"].mean() * 100.0)
    med = float(df["rendement_net"].median() * 100.0)
    std = float(df["rendement_net"].std(ddof=1) * 100.0) if n > 1 else 0.0
    pnl_cumule = float((1.0 + df["rendement_net"].clip(lower=-0.9999)).prod() - 1.0)

    print(f"Trades              : {n}")
    print(f"Winrate (net)       : {winrate:.1f}%")
    print(f"Rendement moyen net : {avg:+.3f}% / trade")
    print(f"Médiane             : {med:+.3f}%")
    print(f"Std                 : {std:.3f}%")
    print(f"PnL cumulé composé  : {pnl_cumule * 100.0:+.1f}%")
    print(f"Durée période       : {df['date'].min()} -> {df['date'].max()}")

    if std > 0.0 and n > 1:
        t_stat = avg / (std / math.sqrt(n))
        if t_stat < -2.0:
            verdict = "négatif significatif"
        elif t_stat < 0.0:
            verdict = "négatif non significatif"
        else:
            verdict = "positif"
        print(f"t-stat              : {t_stat:.2f} ({verdict})")
    else:
        print("t-stat              : n/a (variance nulle ou échantillon <= 1)")

    counts = df["direction_detectee"].value_counts()
    longs = int(counts.get("LONG", 0))
    shorts = int(counts.get("SHORT", 0))
    print(f"\nDirections détectées : LONG={longs}/{n} ({longs / n * 100.0:.1f}%), SHORT={shorts}/{n} ({shorts / n * 100.0:.1f}%)")
    if longs == n:
        print("   -> Stratégie LONG-ONLY (aucun SHORT)")


def repartition(df: pd.DataFrame) -> None:
    sep("2. RÉPARTITION DES SORTIES")
    grouped = (
        df.groupby("raison", dropna=False)
        .agg(
            n=("rendement", "size"),
            winrate=("win", lambda x: float(x.mean() * 100.0)),
            avg_net=("rendement_net", lambda x: float(x.mean() * 100.0)),
        )
        .round(2)
    )
    print(grouped.to_string())


def par_type(df: pd.DataFrame) -> None:
    sep("3. PERFORMANCE PAR TYPE DE SIGNAL")
    grouped = (
        df.groupby("type", dropna=False)
        .agg(
            n=("rendement", "size"),
            winrate=("win", lambda x: float(x.mean() * 100.0)),
            avg_net=("rendement_net", lambda x: float(x.mean() * 100.0)),
            total_net=("rendement_net", lambda x: float(((1.0 + x.clip(lower=-0.9999)).prod() - 1.0) * 100.0)),
        )
        .round(2)
        .sort_values("total_net", ascending=False)
    )
    print(grouped.to_string())
    if not grouped.empty:
        print(f"\nMeilleur type : {grouped.index[0]}")


def par_symbole(df: pd.DataFrame) -> None:
    sep("4. PERFORMANCE PAR SYMBOLE")
    grouped = (
        df.groupby("symbole", dropna=False)
        .agg(
            n=("rendement", "size"),
            winrate=("win", lambda x: float(x.mean() * 100.0)),
            avg_net=("rendement_net", lambda x: float(x.mean() * 100.0)),
            total_net=("rendement_net", lambda x: float(((1.0 + x.clip(lower=-0.9999)).prod() - 1.0) * 100.0)),
        )
        .round(2)
        .sort_values("total_net", ascending=False)
    )
    print(grouped.to_string())


def temporel(df: pd.DataFrame) -> None:
    sep("5. ÉVOLUTION MENSUELLE")
    grouped = (
        df.groupby("mois", dropna=False)
        .agg(
            n=("rendement", "size"),
            winrate=("win", lambda x: float(x.mean() * 100.0)),
            avg_net=("rendement_net", lambda x: float(x.mean() * 100.0)),
        )
        .round(2)
    )
    print(grouped.to_string())


def winrate_breakeven(df: pd.DataFrame, frais_round_trip: float) -> None:
    sep("6. WINRATE BREAKEVEN THÉORIQUE")
    tp_series = df.loc[df["raison"] == "tp", "rendement"]
    sl_series = df.loc[df["raison"] == "stop", "rendement"]
    if tp_series.empty or sl_series.empty:
        print("Données TP ou STOP insuffisantes pour calculer le breakeven.")
        return

    tp = _safe_float(tp_series.mean()) * 100.0
    sl = abs(_safe_float(sl_series.mean())) * 100.0
    frais = frais_round_trip * 100.0

    if not (math.isfinite(tp) and math.isfinite(sl)) or tp <= 0.0 or sl <= 0.0:
        print("Moyennes TP/SL invalides ou nulles.")
        return

    p_star = (sl + frais) / (tp + sl) * 100.0
    p_reel = float(df["win"].mean() * 100.0)
    print(f"TP moyen            : +{tp:.2f}%")
    print(f"SL moyen            : -{sl:.2f}%")
    print(f"Frais round-trip    : -{frais:.2f}%")
    print(f"R/R brut            : {tp / sl:.2f}:1")
    print(f"\nWinrate breakeven   : {p_star:.1f}%")
    print(f"Winrate réel        : {p_reel:.1f}%")
    print(f"Écart à combler     : {p_star - p_reel:+.1f} pts")


def test_inversion(df: pd.DataFrame, frais_round_trip: float) -> None:
    sep("7. TEST D'INVERSION (Corrigé)")
    tp_series = df.loc[df["raison"] == "tp", "rendement"]
    sl_series = df.loc[df["raison"] == "stop", "rendement"]
    if tp_series.empty or sl_series.empty:
        print("Test d'inversion ignoré : absence de trades TP ou STOP.")
        return

    winrate_orig = float(df["win"].mean())
    winrate_inv = 1.0 - winrate_orig

    tp = _safe_float(tp_series.mean())
    sl = abs(_safe_float(sl_series.mean()))
    if not (math.isfinite(tp) and math.isfinite(sl)):
        print("Test d'inversion ignoré : valeurs TP/SL non finies.")
        return

    avg_win_inv = sl
    avg_loss_inv = -tp
    ev_inv = (winrate_inv * avg_win_inv) + ((1.0 - winrate_inv) * avg_loss_inv) - frais_round_trip
    ev_orig = float(df["rendement_net"].mean())

    print(f"Winrate original    : {winrate_orig * 100.0:.1f}%")
    print(f"Winrate inversé     : {winrate_inv * 100.0:.1f}%")
    print(f"EV original / trade : {ev_orig * 100.0:+.3f}%")
    print(f"EV inversé / trade  : {ev_inv * 100.0:+.3f}%\n")

    if ev_inv > 0.0:
        print(f"ANTI-EDGE CONFIRMÉ : gain théorique de {ev_inv * 100.0:+.3f}% par trade après frais.")
    else:
        print("L'inversion ne sauve pas la stratégie (EV inversée <= 0).")


def verdict_final(df: pd.DataFrame) -> None:
    sep("VERDICT FINAL")
    avg_net = float(df["rendement_net"].mean() * 100.0)
    if avg_net >= 0.001:
        print("Stratégie profitable. Focus sur la robustesse.")
    else:
        print("Stratégie perdante en l'état. Pivot nécessaire.")


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Nexus — Diagnostic backtest")
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV_PATH, help="Chemin du CSV de trades")
    parser.add_argument(
        "--frais",
        type=float,
        default=DEFAULT_FRAIS_ROUND_TRIP,
        help="Frais round-trip en ratio décimal (ex. 0.0030 = 0.30%)",
    )
    args = parser.parse_args(argv)
    if not math.isfinite(args.frais) or args.frais < 0.0:
        parser.error("--frais doit être un nombre fini >= 0")
    return args


def main(argv: list[str] | None = None) -> None:
    args = _parse_args(argv)
    print("\n" + "#" * 78)
    print("#  NEXUS — DIAGNOSTIC BACKTEST")
    print("#" * 78)
    try:
        df = charger(args.csv, args.frais)
    except (FileNotFoundError, ValueError, pd.errors.EmptyDataError) as exc:
        print(f"Erreur de chargement : {exc}", file=sys.stderr)
        sys.exit(1)

    stats_globales(df)
    repartition(df)
    par_type(df)
    par_symbole(df)
    temporel(df)
    winrate_breakeven(df, args.frais)
    test_inversion(df, args.frais)
    verdict_final(df)
    sep("FIN")


if __name__ == "__main__":
    main()
