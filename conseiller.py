"""Analyse les stats et génère des conseils en langage naturel."""
from typing import Dict, List
from collections import defaultdict


class Conseiller:
    """Analyse les performances et génère des conseils personnalisés."""
    
    def __init__(self):
        self.trades: List[Dict] = []
        self.signaux_envoyes = 0
    
    def enregistrer_trade(self, trade: Dict) -> None:
        """Enregistre un trade (résolu ou non) pour l'analyse."""
        self.trades.append(trade)
    
    def stats_globales(self) -> Dict:
        """Calcule les stats globales sur tous les trades enregistrés."""
        if not self.trades:
            return {"n": 0, "message": "Aucun trade enregistré pour l'instant."}
        
        gagnants = [t for t in self.trades if t.get("rendement", 0) > 0]
        perdants = [t for t in self.trades if t.get("rendement", 0) <= 0]
        
        gains_total = sum(t["rendement"] for t in gagnants)
        pertes_total = abs(sum(t["rendement"] for t in perdants))
        pf = gains_total / pertes_total if pertes_total > 0 else float("inf")
        
        winrate = len(gagnants) / len(self.trades) * 100
        
        # Drawdown
        cumul = []
        cap = 1.0
        for t in self.trades:
            cap *= (1 + t.get("rendement", 0))
            cumul.append(cap)
        peak = max(cumul) if cumul else 1.0
        max_dd = min([(c - peak) / peak for c in cumul]) * 100 if cumul else 0
        
        return {
            "n": len(self.trades),
            "winrate": winrate,
            "pf": pf,
            "max_dd": max_dd,
            "rendement_moyen": sum(t["rendement"] for t in self.trades) / len(self.trades) * 100,
            "gains": len(gagnants),
            "pertes": len(perdants),
        }
    
    def stats_par_symbole(self) -> Dict[str, Dict]:
        """Stats par paire."""
        par_symbole = defaultdict(list)
        for t in self.trades:
            par_symbole[t.get("symbole", "?")].append(t.get("rendement", 0))
        
        stats = {}
        for sym, rends in par_symbole.items():
            gagnants = sum(1 for r in rends if r > 0)
            stats[sym] = {
                "n": len(rends),
                "winrate": gagnants / len(rends) * 100 if rends else 0,
                "moyen": sum(rends) / len(rends) * 100 if rends else 0,
            }
        return stats
    
    def generer_conseil(self) -> str:
        """Génère un conseil en langage naturel basé sur les stats."""
        s = self.stats_globales()
        
        if s["n"] == 0:
            return "📊 Pas encore assez de trades pour générer un conseil."
        
        lignes = []
        
        # === DIAGNOSTIC GLOBAL ===
        if s["winrate"] >= 55:
            emoji = "🟢"
            verdict = "STRATÉGIE SOLIDE"
        elif s["winrate"] >= 45:
            emoji = "🟡"
            verdict = "STRATÉGIE NEUTRE"
        else:
            emoji = "🔴"
            verdict = "STRATÉGIE À RISQUE"
        
        lignes.append(f"{emoji} <b>{verdict}</b>")
        lignes.append(f"• {s['n']} trades | Winrate : <b>{s['winrate']:.1f}%</b>")
        lignes.append(f"• Profit Factor : <b>{s['pf']:.2f}</b>")
        lignes.append(f"• Rendement moyen : <b>{s['rendement_moyen']:+.2f}%</b>")
        lignes.append(f"• Drawdown max : <b>{s['max_dd']:.1f}%</b>")
        
        # === CONSEILS DYNAMIQUES ===
        lignes.append("")
        lignes.append("<b>💡 Recommandations :</b>")
        
        if s["winrate"] < 40:
            lignes.append("• ⚠️ Winrate bas : réduis la taille des positions de 50%")
        
        if s["max_dd"] < -30:
            lignes.append("• ⚠️ Drawdown élevé : envisage une pause de 48h")
        
        if s["pf"] < 1.0:
            lignes.append("• ⚠️ PF < 1 : stratégie perdante, re-teste les paramètres")
        
        # Meilleures / pires paires
        par_sym = self.stats_par_symbole()
        if len(par_sym) >= 3:
            tri = sorted(par_sym.items(), key=lambda x: x[1]["moyen"], reverse=True)
            meilleure = tri[0]
            pire = tri[-1]
            
            if meilleure[1]["moyen"] > 0.5:
                lignes.append(f"• ✅ Concentre-toi sur <b>{meilleure[0]}</b> ({meilleure[1]['moyen']:+.2f}%/trade)")
            
            if pire[1]["moyen"] < -0.5:
                lignes.append(f"• ❌ Évite <b>{pire[0]}</b> ({pire[1]['moyen']:+.2f}%/trade)")
        
        if s["winrate"] >= 50 and s["pf"] >= 1.2:
            lignes.append("• 🚀 Conditions favorables : tu peux augmenter la taille de 20%")
        
        return "\n".join(lignes)