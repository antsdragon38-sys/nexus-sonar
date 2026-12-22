"""Analyse les stats et génère des conseils en langage naturel."""

from collections import defaultdict
import html
import math
from typing import Any, Dict, List


MIN_TRADES_CONSEIL = 20


def _safe_float(value: Any, default: float = 0.0) -> float:
    if value is None or isinstance(value, bool):
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if math.isfinite(parsed) else default


def _safe_symbol(value: Any) -> str:
    if not isinstance(value, str):
        return "?"
    cleaned = value.strip().upper()
    return cleaned or "?"


class Conseiller:
    """Analyse les performances et génère des conseils personnalisés."""

    def __init__(self, min_trades_conseil: int = MIN_TRADES_CONSEIL) -> None:
        self.min_trades_conseil = max(1, int(min_trades_conseil))
        self.trades: List[Dict[str, Any]] = []
        self.signaux_envoyes: int = 0

    def enregistrer_trade(self, trade: Dict[str, Any]) -> None:
        """Enregistre un trade (résolu ou non) pour l'analyse."""
        if not isinstance(trade, dict):
            raise TypeError("trade doit être un dictionnaire")
        rendement = _safe_float(trade.get("rendement"), default=float("nan"))
        if not math.isfinite(rendement):
            raise ValueError("trade['rendement'] doit être un nombre fini")
        normalized = dict(trade)
        normalized["symbole"] = _safe_symbol(trade.get("symbole"))
        normalized["rendement"] = max(-0.9999, rendement)
        self.trades.append(normalized)

    def stats_globales(self) -> Dict[str, Any]:
        """Calcule les stats globales sur tous les trades enregistrés."""
        if not self.trades:
            return {"n": 0, "message": "Aucun trade enregistré pour l'instant."}

        rendements = [_safe_float(t.get("rendement"), 0.0) for t in self.trades]
        gagnants = [r for r in rendements if r > 0.0]
        perdants = [r for r in rendements if r <= 0.0]

        gains_total = sum(gagnants)
        pertes_total = abs(sum(perdants))
        if pertes_total > 0.0:
            pf = gains_total / pertes_total
        else:
            pf = float("inf") if gains_total > 0.0 else 0.0

        n = len(rendements)
        winrate = (len(gagnants) / n) * 100.0

        # Drawdown glissant (pic courant -> creux suivant)
        cap = 1.0
        peak = 1.0
        max_dd = 0.0
        for r in rendements:
            cap *= (1.0 + max(-0.9999, r))
            if cap > peak:
                peak = cap
            dd = (cap - peak) / peak
            if dd < max_dd:
                max_dd = dd

        return {
            "n": n,
            "winrate": winrate,
            "pf": pf,
            "max_dd": max_dd * 100.0,
            "rendement_moyen": (sum(rendements) / n) * 100.0,
            "gains": len(gagnants),
            "pertes": len(perdants),
        }

    def stats_par_symbole(self) -> Dict[str, Dict[str, Any]]:
        """Stats par paire."""
        par_symbole: Dict[str, List[float]] = defaultdict(list)
        for t in self.trades:
            sym = _safe_symbol(t.get("symbole"))
            par_symbole[sym].append(_safe_float(t.get("rendement"), 0.0))

        stats: Dict[str, Dict[str, Any]] = {}
        for sym, rends in par_symbole.items():
            if not rends:
                continue
            gagnants = sum(1 for r in rends if r > 0.0)
            stats[sym] = {
                "n": len(rends),
                "winrate": (gagnants / len(rends)) * 100.0,
                "moyen": (sum(rends) / len(rends)) * 100.0,
            }
        return stats

    def generer_conseil(self) -> str:
        """Génère un conseil en langage naturel (HTML Telegram) basé sur les stats."""
        s = self.stats_globales()
        if s["n"] == 0:
            return "📊 Pas encore assez de trades pour générer un conseil."

        if s["winrate"] >= 55.0:
            emoji, verdict = "🟢", "STRATÉGIE SOLIDE"
        elif s["winrate"] >= 45.0:
            emoji, verdict = "🟡", "STRATÉGIE NEUTRE"
        else:
            emoji, verdict = "🔴", "STRATÉGIE À RISQUE"

        pf_label = "∞" if math.isinf(s["pf"]) else f"{s['pf']:.2f}"

        lignes = [
            f"{emoji} <b>{verdict}</b>",
            f"• {s['n']} trades | Winrate : <b>{s['winrate']:.1f}%</b>",
            f"• Profit Factor : <b>{pf_label}</b>",
            f"• Rendement moyen : <b>{s['rendement_moyen']:+.2f}%</b>",
            f"• Drawdown max : <b>{s['max_dd']:.1f}%</b>",
            "",
            "<b>💡 Recommandations :</b>",
        ]

        if s["n"] < self.min_trades_conseil:
            lignes.append(
                f"• ⏳ Échantillon faible ({s['n']}/{self.min_trades_conseil} trades) : "
                "évite tout ajustement de taille."
            )
            return "\n".join(lignes)

        if s["winrate"] < 40.0:
            lignes.append("• ⚠️ Winrate bas : réduis la taille des positions de 50%")
        if s["max_dd"] < -30.0:
            lignes.append("• ⚠️ Drawdown élevé : envisage une pause de 48h")
        if s["pf"] < 1.0:
            lignes.append("• ⚠️ PF < 1 : stratégie perdante, re-teste les paramètres")

        par_sym = self.stats_par_symbole()
        if len(par_sym) >= 3:
            tri = sorted(par_sym.items(), key=lambda x: x[1]["moyen"], reverse=True)
            meilleure_sym, meilleure_stats = tri[0]
            pire_sym, pire_stats = tri[-1]

            if meilleure_stats["moyen"] > 0.5 and meilleure_stats["n"] >= 5:
                lignes.append(
                    f"• ✅ Concentre-toi sur <b>{html.escape(meilleure_sym)}</b> "
                    f"({meilleure_stats['moyen']:+.2f}%/trade)"
                )
            if pire_stats["moyen"] < -0.5 and pire_stats["n"] >= 5:
                lignes.append(
                    f"• ❌ Évite <b>{html.escape(pire_sym)}</b> "
                    f"({pire_stats['moyen']:+.2f}%/trade)"
                )

        if s["winrate"] >= 50.0 and s["pf"] >= 1.2:
            lignes.append("• 🚀 Conditions favorables : tu peux augmenter la taille de 20%")

        return "\n".join(lignes)
