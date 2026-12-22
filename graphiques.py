"""Génère des graphiques Matplotlib pour les alertes Telegram."""

import io
from typing import Any, Dict, List, Optional

import matplotlib

matplotlib.use("Agg")  # Mode sans interface graphique (requis sous Gunicorn)

import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

PALETTE = {
    "bg": "#0b0f17",
    "panel": "#111827",
    "grid": "#1f2937",
    "text": "#e5e7eb",
    "muted": "#9ca3af",
    "price": "#f9fafb",
    "ema9": "#facc15",
    "ema21": "#fb923c",
    "ema50": "#38bdf8",
    "ema200": "#c084fc",
    "long": "#10b981",
    "short": "#ef4444",
    "entry": "#60a5fa",
    "stop": "#f87171",
    "tp": "#34d399",
}


def _verifier_colonnes(df: pd.DataFrame, requises: List[str]) -> bool:
    return df is not None and not df.empty and set(requises).issubset(df.columns)


def _nettoyer_serie_temps(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["time"] = pd.to_datetime(out["time"], errors="coerce")
    out = out.dropna(subset=["time", "close"]).sort_values("time")
    return out


def graphique_signal(
    df: pd.DataFrame,
    symbol: str,
    direction: str,
    entry_price: Optional[float] = None,
    stop_price: Optional[float] = None,
    tp_price: Optional[float] = None,
    confidence: Optional[float] = None,
    bars: int = 100,
) -> Optional[io.BytesIO]:
    """
    Génère un graphique propre (prix, EMAs, niveaux optionnels, RSI)
    prêt pour l'envoi Telegram.
    """
    if not _verifier_colonnes(df, ["time", "close", "rsi"]):
        return None

    df_plot = _nettoyer_serie_temps(df).tail(max(20, bars))
    if df_plot.empty:
        return None

    direction_norm = direction.upper()
    is_long = direction_norm == "LONG"
    accent = PALETTE["long"] if is_long else PALETTE["short"]
    marker = "^" if is_long else "v"

    fig, (ax1, ax2) = plt.subplots(
        2,
        1,
        figsize=(11, 6.5),
        gridspec_kw={"height_ratios": [3.2, 1.1]},
        sharex=True,
        dpi=130,
    )
    fig.patch.set_facecolor(PALETTE["bg"])

    try:
        # === PANNEAU PRIX ===
        ax1.set_facecolor(PALETTE["panel"])
        ax1.plot(df_plot["time"], df_plot["close"], color=PALETTE["price"], linewidth=1.8, label="Close", zorder=4)

        ema_specs = [
            ("ema9", "EMA 9", PALETTE["ema9"], 0.9, 0.75),
            ("ema21", "EMA 21", PALETTE["ema21"], 1.0, 0.80),
            ("ema50", "EMA 50", PALETTE["ema50"], 1.3, 0.90),
            ("ema200", "EMA 200", PALETTE["ema200"], 1.5, 0.95),
        ]
        for col, label, color, lw, alpha in ema_specs:
            if col in df_plot.columns and df_plot[col].notna().any():
                ax1.plot(df_plot["time"], df_plot[col], color=color, linewidth=lw, alpha=alpha, label=label, zorder=3)

        last = df_plot.iloc[-1]
        last_close = float(last["close"])
        ax1.scatter(
            [last["time"]],
            [last_close],
            color=accent,
            s=180,
            marker=marker,
            zorder=6,
            edgecolors=PALETTE["bg"],
            linewidths=1.5,
        )

        # Niveaux optionnels (entrée / stop / TP)
        levels = [
            (entry_price, "Entrée", PALETTE["entry"], "-."),
            (stop_price, "Stop", PALETTE["stop"], "--"),
            (tp_price, "TP", PALETTE["tp"], ":"),
        ]
        for val, label, color, style in levels:
            if val is not None and np.isfinite(val) and val > 0:
                ax1.axhline(float(val), color=color, linestyle=style, linewidth=1.1, alpha=0.85)
                ax1.text(
                    df_plot["time"].iloc[-1],
                    float(val),
                    f" {label} {float(val):.4f}",
                    color=color,
                    fontsize=8,
                    va="center",
                    ha="left",
                    bbox=dict(boxstyle="round,pad=0.15", facecolor=PALETTE["bg"], edgecolor="none", alpha=0.75),
                )

        titre = f"{symbol}  •  {direction_norm}"
        if confidence is not None and np.isfinite(confidence):
            pct = confidence * 100.0 if confidence <= 1.0 else confidence
            titre += f"  ({pct:.1f}%)"

        ax1.set_title(titre, color=accent, fontsize=14, fontweight="bold", loc="left", pad=10)
        ax1.set_ylabel("Prix", color=PALETTE["text"], fontsize=10)
        ax1.grid(True, which="major", color=PALETTE["grid"], linestyle="-", linewidth=0.6, alpha=0.7)
        ax1.tick_params(colors=PALETTE["text"], labelsize=9)
        ax1.spines["top"].set_visible(False)
        ax1.spines["right"].set_visible(False)
        ax1.spines["left"].set_color(PALETTE["grid"])
        ax1.spines["bottom"].set_color(PALETTE["grid"])

        leg = ax1.legend(
            loc="upper left",
            ncol=3,
            fontsize=8,
            facecolor=PALETTE["bg"],
            edgecolor=PALETTE["grid"],
            labelcolor=PALETTE["text"],
            framealpha=0.85,
        )
        if leg:
            leg.get_frame().set_linewidth(0.6)

        # === PANNEAU RSI ===
        ax2.set_facecolor(PALETTE["panel"])
        rsi = pd.to_numeric(df_plot["rsi"], errors="coerce").clip(0, 100)
        ax2.plot(df_plot["time"], rsi, color=PALETTE["ema21"], linewidth=1.4, label="RSI 14")
        ax2.axhline(70, color=PALETTE["short"], linestyle="--", linewidth=0.9, alpha=0.7)
        ax2.axhline(30, color=PALETTE["long"], linestyle="--", linewidth=0.9, alpha=0.7)
        ax2.axhspan(30, 70, color=PALETTE["grid"], alpha=0.18)
        ax2.set_ylim(0, 100)
        ax2.set_ylabel("RSI", color=PALETTE["text"], fontsize=10)
        ax2.grid(True, which="major", color=PALETTE["grid"], linestyle="-", linewidth=0.6, alpha=0.7)
        ax2.tick_params(colors=PALETTE["text"], labelsize=9)
        ax2.spines["top"].set_visible(False)
        ax2.spines["right"].set_visible(False)
        ax2.spines["left"].set_color(PALETTE["grid"])
        ax2.spines["bottom"].set_color(PALETTE["grid"])

        locator = mdates.AutoDateLocator(minticks=4, maxticks=8)
        ax2.xaxis.set_major_locator(locator)
        ax2.xaxis.set_major_formatter(mdates.ConciseDateFormatter(locator))

        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=130, bbox_inches="tight", facecolor=PALETTE["bg"])
        buf.seek(0)
        return buf
    finally:
        plt.close(fig)


def courbe_capital(trades: List[Dict[str, Any]], capital_initial: float = 100.0) -> Optional[io.BytesIO]:
    """Génère la courbe d'équité et le drawdown sur l'historique des trades."""
    if not trades:
        return None

    rendements = []
    for t in trades:
        val = t.get("rendement") if isinstance(t, dict) else None
        if val is not None and np.isfinite(val):
            rendements.append(float(val))
    if not rendements:
        return None

    equity = np.concatenate([[capital_initial], capital_initial * np.cumprod(1.0 + np.array(rendements))])
    peak = np.maximum.accumulate(equity)
    drawdown_pct = np.where(peak > 0, ((equity - peak) / peak) * 100.0, 0.0)

    final_color = PALETTE["long"] if equity[-1] >= capital_initial else PALETTE["short"]
    x = np.arange(len(equity))

    fig, (ax1, ax2) = plt.subplots(
        2,
        1,
        figsize=(11, 5.5),
        gridspec_kw={"height_ratios": [3, 1]},
        sharex=True,
        dpi=130,
    )
    fig.patch.set_facecolor(PALETTE["bg"])

    try:
        ax1.set_facecolor(PALETTE["panel"])
        ax1.plot(x, equity, color=final_color, linewidth=2.0, label="Capital")
        ax1.fill_between(x, capital_initial, equity, color=final_color, alpha=0.16)
        ax1.axhline(capital_initial, color=PALETTE["muted"], linestyle="--", linewidth=0.9, alpha=0.7)
        ax1.set_title(
            f"Évolution du capital — {len(rendements)} trades  (Final: {equity[-1]:.2f})",
            color=PALETTE["text"],
            fontsize=13,
            fontweight="bold",
            loc="left",
        )
        ax1.set_ylabel("Capital", color=PALETTE["text"], fontsize=10)
        ax1.grid(True, color=PALETTE["grid"], linewidth=0.6, alpha=0.7)
        ax1.tick_params(colors=PALETTE["text"], labelsize=9)
        ax1.spines["top"].set_visible(False)
        ax1.spines["right"].set_visible(False)

        ax2.set_facecolor(PALETTE["panel"])
        ax2.fill_between(x, drawdown_pct, 0, color=PALETTE["short"], alpha=0.35)
        ax2.plot(x, drawdown_pct, color=PALETTE["short"], linewidth=1.1)
        ax2.set_xlabel("Trade #", color=PALETTE["text"], fontsize=10)
        ax2.set_ylabel("DD %", color=PALETTE["text"], fontsize=10)
        ax2.grid(True, color=PALETTE["grid"], linewidth=0.6, alpha=0.7)
        ax2.tick_params(colors=PALETTE["text"], labelsize=9)
        ax2.spines["top"].set_visible(False)
        ax2.spines["right"].set_visible(False)

        fig.tight_layout()
        buf = io.BytesIO()
        fig.savefig(buf, format="png", dpi=130, bbox_inches="tight", facecolor=PALETTE["bg"])
        buf.seek(0)
        return buf
    finally:
        plt.close(fig)
