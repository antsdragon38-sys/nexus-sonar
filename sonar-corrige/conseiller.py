"""Analyse les stats et génère des conseils en langage naturel."""
from __future__ import annotations

from collections import defaultdict
import html
import math
from typing import Any, Dict, List

MIN_TRADES_CONSEIL = 30
MIN_TRADES_PAR_SYMBOLE = 10


def _rendement_valide(trade: Dict[str, Any]) -> float | None:
    if not isinstance(trade, dict):
        return None
    raw = trade.get("rendement", 0.0)
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val):
        return None
    return val


class Conseiller:
    """Analyse les performances et génère des conseils personnalisés."""

    def __init__(self) -> None:
        self.trades: List[Dict[str, Any]] = []
        self.signaux_envoyes: int = 0

    def enregistrer_trade(self, trade: Dict[str, Any]) -> None:
        """Enregistre un trade valide (rendement fini) pour l'analyse."""
        if _rendement_valide(trade) is None:
            return
        self.trades.append(trade)

    def stats_globales(self) -> Dict[str, Any]:
        """Calcule les stats globales sur tous les trades enregistrés."""
        rendements = [r for t in self.trades if (r := _rendement_valide(t)) is not None]
        n = len(rendements)
        if n == 0:
            return {"n": 0, "message": "Aucun trade enregistré pour l'instant."}

        gagnants = [r for r in rendements if r > 0.0]
        perdants = [r for r in rendements if r <= 0.0]

        gains_total = sum(gagnants)
        pertes_total = abs(sum(perdants))
        if pertes_total > 0.0:
            pf: float | None = gains_total / pertes_total
        elif gains_total > 0.0:
            pf = float("inf")
        else:
            pf = 0.0

        winrate = (len(gagnants) / n) * 100.0

        # Courbe composée démarrant à 1.0 avec garde contre la ruine (<= -100 %)
        cap = 1.0
        peak = 1.0
        max_dd = 0.0
        ruine = False
        for r in rendements:
            if cap <= 0.0:
                ruine = True
                max_dd = -100.0
                break
            cap *= max(0.0, 1.0 + r)
            if cap <= 0.0:
                ruine = True
                cap = 0.0
            if cap > peak:
                peak = cap
            dd = ((cap - peak) / peak) * 100.0
            if dd < max_dd:
                max_dd = dd

        return {
            "n": n,
            "winrate": winrate,
            "pf": pf,
            "max_dd": max_dd,
            "ruine": ruine,
            "rendement_moyen": (sum(rendements) / n) * 100.0,
            "gains": len(gagnants),
            "pertes": len(perdants),
        }

    def stats_par_symbole(self) -> Dict[str, Dict[str, Any]]:
        """Stats par paire."""
        par_symbole: Dict[str, List[float]] = defaultdict(list)
        for t in self.trades:
            r = _rendement_valide(t)
            if r is None:
                continue
            sym = str(t.get("symbole") or "?")
            par_symbole[sym].append(r)

        stats: Dict[str, Dict[str, Any]] = {}
        for sym, rends in par_symbole.items():
            n = len(rends)
            if n == 0:
                continue
            gagnants = sum(1 for r in rends if r > 0.0)
            stats[sym] = {
                "n": n,
                "winrate": (gagnants / n) * 100.0,
                "moyen": (sum(rends) / n) * 100.0,
            }
        return stats

    def generer_conseil(self) -> str:
        """Génère un conseil en langage naturel basé sur les stats."""
        s = self.stats_globales()
        n = s["n"]
        if n == 0:
            return "📊 Pas encore assez de trades pour générer un conseil."

        pf_val = s["pf"]
        pf_txt = "∞" if (isinstance(pf_val, float) and math.isinf(pf_val)) else f"{pf_val:.2f}"

        if s["winrate"] >= 55.0:
            emoji, verdict = "🟢", "STRATÉGIE SOLIDE"
        elif s["winrate"] >= 45.0:
            emoji, verdict = "🟡", "STRATÉGIE NEUTRE"
        else:
            emoji, verdict = "🔴", "STRATÉGIE À RISQUE"

        lignes = [
            f"{emoji} <b>{verdict}</b>",
            f"• {n} trades | Winrate : <b>{s['winrate']:.1f}%</b>",
            f"• Profit Factor : <b>{pf_txt}</b>",
            f"• Rendement moyen : <b>{s['rendement_moyen']:+.2f}%</b>",
            f"• Drawdown max : <b>{s['max_dd']:.1f}%</b>",
        ]

        lignes.append("")
        lignes.append("<b>💡 Recommandations :</b>")

        if n < MIN_TRADES_CONSEIL:
            lignes.append(
                f"• ℹ️ Échantillon limité ({n}/{MIN_TRADES_CONSEIL} trades) : "
                "évite de modifier la taille de position sur ces chiffres."
            )
            return "\n".join(lignes)

        if s["ruine"]:
            lignes.append("• 🛑 Ruine atteinte sur la série : arrêt immédiat et revue complète du risque.")
        elif s["max_dd"] < -30.0:
            lignes.append("• ⚠️ Drawdown élevé : envisage une pause de 48h")

        if s["winrate"] < 40.0:
            lignes.append("• ⚠️ Winrate bas : réduis la taille des positions de 50%")

        if isinstance(pf_val, float) and not math.isinf(pf_val) and pf_val < 1.0:
            lignes.append("• ⚠️ PF < 1 : stratégie perdante, re-teste les paramètres")

        par_sym = {
            sym: st for sym, st in self.stats_par_symbole().items() if st["n"] >= MIN_TRADES_PAR_SYMBOLE
        }
        if len(par_sym) >= 3:
            tri = sorted(par_sym.items(), key=lambda x: x[1]["moyen"], reverse=True)
            meilleure_sym, meilleure_st = tri[0]
            pire_sym, pire_st = tri[-1]

            if meilleure_st["moyen"] > 0.5:
                lignes.append(
                    f"• ✅ Concentre-toi sur <b>{html.escape(meilleure_sym)}</b> "
                    f"({meilleure_st['moyen']:+.2f}%/trade)"
                )
            if pire_st["moyen"] < -0.5:
                lignes.append(
                    f"• ❌ Évite <b>{html.escape(pire_sym)}</b> "
                    f"({pire_st['moyen']:+.2f}%/trade)"
                )

        if (
            s["winrate"] >= 50.0
            and isinstance(pf_val, float)
            and (math.isinf(pf_val) or pf_val >= 1.2)
            and not s["ruine"]
        ):
            lignes.append("• 🚀 Conditions favorables : tu peux augmenter la taille de 20%")

        return "\n".join(lignes)
