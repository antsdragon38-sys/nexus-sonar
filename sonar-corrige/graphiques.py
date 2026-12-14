"""Génère des graphiques matplotlib pour les alertes Telegram."""
import io
from typing import Dict
import matplotlib
matplotlib.use("Agg")  # Mode sans interface graphique
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import pandas as pd
import numpy as np


def graphique_signal(df: pd.DataFrame, symbol: str, direction: str) -> io.BytesIO:
    """
    Génère un graphique de la paire avec : prix, EMA50, EMA200, EMA9/21,
    marqueur du signal, et RSI en sous-graphique.
    """
    df_plot = df.tail(100).copy()  # 100 dernières bougies
    fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(10, 6), 
                                     gridspec_kw={"height_ratios": [3, 1]},
                                     sharex=True)
    
    # Couleurs selon direction
    couleur_signal = "#00d97e" if direction == "LONG" else "#ff3b30"
    
    # === GRAPHIQUE PRIX ===
    ax1.plot(df_plot["time"], df_plot["close"], color="#ffffff", 
             linewidth=1.5, label="Prix", zorder=3)
    ax1.plot(df_plot["time"], df_plot["ema9"], color="#ffd93d", 
             linewidth=0.8, alpha=0.7, label="EMA9")
    ax1.plot(df_plot["time"], df_plot["ema21"], color="#ff9f43", 
             linewidth=0.8, alpha=0.7, label="EMA21")
    ax1.plot(df_plot["time"], df_plot["ema50"], color="#4d96ff", 
             linewidth=1.2, label="EMA50")
    ax1.plot(df_plot["time"], df_plot["ema200"], color="#a55eea", 
             linewidth=1.5, label="EMA200")
    
    # Marqueur du signal
    last = df_plot.iloc[-1]
    ax1.scatter([last["time"]], [last["close"]], 
                color=couleur_signal, s=300, marker="^" if direction == "LONG" else "v",
                zorder=5, edgecolors="white", linewidths=2)
    
    ax1.set_title(f"{symbol} — Signal {direction}", 
                  color=couleur_signal, fontsize=16, fontweight="bold")
    ax1.set_facecolor("#1a1a2e")
    ax1.legend(loc="upper left", fontsize=8, facecolor="#1a1a2e", 
               labelcolor="white", framealpha=0.5)
    ax1.grid(True, alpha=0.15, color="white")
    ax1.tick_params(colors="white")
    
    # === GRAPHIQUE RSI ===
    ax2.plot(df_plot["time"], df_plot["rsi"], color="#ff9f43", linewidth=1.2)
    ax2.axhline(70, color="#ff3b30", linestyle="--", alpha=0.5, linewidth=0.8)
    ax2.axhline(30, color="#00d97e", linestyle="--", alpha=0.5, linewidth=0.8)
    ax2.fill_between(df_plot["time"], 30, 70, color="white", alpha=0.05)
    ax2.set_ylabel("RSI", color="white", fontsize=10)
    ax2.set_ylim(0, 100)
    ax2.set_facecolor("#1a1a2e")
    ax2.grid(True, alpha=0.15, color="white")
    ax2.tick_params(colors="white")
    
    fig.patch.set_facecolor("#0f0f1e")
    fig.autofmt_xdate()
    plt.tight_layout()
    
    buf = io.BytesIO()
    plt.savefig(buf, format="png", dpi=100, bbox_inches="tight", 
                facecolor="#0f0f1e")
    plt.close(fig)
    buf.seek(0)
    return buf


def courbe_capital(trades: list) -> io.BytesIO:
    """Génère la courbe d'évolution du capital sur les derniers trades."""
    if not trades:
        return None
    
    rendements = [t["rendement"] for t in trades]
    capital = np.cumprod([1 + r for r in rendements]) * 100
    
    fig, ax = plt.subplots(figsize=(10, 4))
    couleur = "#00d97e" if capital[-1] >= 100 else "#ff3b30"
    
    ax.plot(range(len(capital)), capital, color=couleur, linewidth=2)
    ax.fill_between(range(len(capital)), 100, capital, 
                     color=couleur, alpha=0.2)
    ax.axhline(100, color="white", linestyle="--", alpha=0.3, linewidth=0.8)
    
    ax.set_title(f"Évolution du capital — {len(trades)} trades", 
                  color="white", fontsize=14)
    ax.set_xlabel("Numéro du trade", color="white")
    ax.set_ylabel("Capital (base 100)", color="white")
    ax.set_facecolor("#1a1a2e")
    ax.grid(True, alpha=0.15, color="white")
    ax.tick_params(colors="white")
    
    fig.patch.set_facecolor("#0f0f1e")
    plt.tight_layout()
    
    buf = io.BytesIO()
    plt.savefig(buf, format="png", dpi=100, bbox_inches="tight",
                facecolor="#0f0f1e")
    plt.close(fig)
    buf.seek(0)
    return buf