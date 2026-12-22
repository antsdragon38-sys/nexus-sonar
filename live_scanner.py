import time
from datetime import datetime
from typing import Set

import dashboard
import telegram
from config import SYMBOLES_DEFAUT, TIMEFRAME
from conseiller import Conseiller
from data_client import ajouter_indicateurs, fetch_klines, get_symboles
from graphiques import graphique_signal
from validator import CandidateSignal, MarketContext, VerifiedSignal, nexus_validate

CONSEILLER = Conseiller()

def scanner_une_fois(deja_envoyes: set[str]) -> int:
    try:
        symboles = get_symboles()
    except Exception:
        symboles = SYMBOLES_DEFAUT

    dashboard.mettre_a_jour_scan_status(f"Scan démarré sur {len(symboles)} cryptos...", True)
    dashboard.ajouter_log(f"🔄 Début du scan sur {len(symboles)} paires...")
    
    signaux_envoyes = 0
    marche_data = []
    rejets = []

    for s in symboles:
        try:
            dashboard.mettre_a_jour_scan_status(f"Analyse de {s}...", True)
            df = fetch_klines(s, interval=TIMEFRAME, limit=250)
            if df.empty or len(df) < 210:
                continue
            
            df = ajouter_indicateurs(df)
            idx = len(df) - 2
            row = df.iloc[idx]
            
            marche_data.append({
                "symbole": s.replace("USDT", ""),
                "prix": float(row["close"]),
                "rsi": float(row["rsi"]),
                "tendance": "Haussier" if row["close"] > row["ema200"] else "Baissier",
                "variation": float(row["close"] / df.iloc[idx - 1]["close"] - 1) * 100
            })
            dashboard.mettre_a_jour_marche(marche_data)

            direction = None
            if row["sig_long"]:
                direction = "LONG"
            elif row["sig_short"]:
                direction = "SHORT"
            
            if direction is None:
                continue

            cle_unique = f"{s}_{direction}_{row['time']}"
            if cle_unique in deja_envoyes:
                continue

            dashboard.ajouter_log(f"🚀 Signal potentiel sur {s} ({direction}) - Validation...")
            
            entry_price = float(row["close"])
            atr_val = float(row["atr"])
            
            if direction == "LONG":
                stop_price = entry_price - (1.5 * atr_val)
                tp_price = entry_price + (2.5 * atr_val)
                validator_stop = stop_price
            else:
                stop_price = entry_price + (1.5 * atr_val)
                tp_price = entry_price - (2.5 * atr_val)
                validator_stop = stop_price

            cand = CandidateSignal(
                symbole=s, direction=direction, source_type="repli",
                entry_price=entry_price, stop_price=validator_stop, timestamp=row["time"]
            )
            now_ms = time.time() * 1000
            ctx = MarketContext(symbole=s, df=df, now_ms=now_ms)
            
            result = nexus_validate(cand, ctx)
            
            if isinstance(result, VerifiedSignal):
                graphique_bytes = graphique_signal(df, s, direction)
                emoji = "🟢" if direction == "LONG" else "🔴"
                msg = (
                    f"{emoji} <b>SIGNAL {direction} - {s}</b>\n\n"
                    f"💰 Entrée : <code>{entry_price:.4f}</code>\n"
                    f"🛑 Stop Loss : <code>{stop_price:.4f}</code>\n"
                    f"🎯 Take Profit : <code>{tp_price:.4f}</code>\n\n"
                    f"📊 Probabilité : <b>{result.probability:.1%}</b>\n"
                    f"📈 Régime : {result.regime}\n"
                    f"📉 RSI : {result.rsi:.1f}"
                )
                
                if telegram.envoyer_telegram_avec_image(msg, graphique_bytes):
                    signaux_envoyes += 1
                    deja_envoyes.add(cle_unique)
                    dashboard.ajouter_log(f"✅ ALERTE ENVOYÉE : {s} ({direction})")
                    dashboard.ajouter_signal({
                        "heure": datetime.now().strftime("%H:%M"),
                        "symbole": s,
                        "direction": direction,
                        "prix": f"{entry_price:.4f}",
                        "probabilite": result.probability,
                        "regime": result.regime,
                        "sl": stop_price,
                        "tp": tp_price
                    })
            else:
                motif = getattr(result, "reason", None) or getattr(result, "reject_reason", None) or "nexus_reject"
                score = getattr(result, "probability", getattr(result, "score", None))
                rejets.append({"symbole": s, "motif": str(motif), "score": score})
                dashboard.ajouter_log(f"❌ Signal {s} rejeté par Nexus ({result})")
            
            time.sleep(0.1)
            
        except Exception as e:
            rejets.append({"symbole": s, "motif": f"exception:{type(e).__name__}", "score": None})
            dashboard.ajouter_log(f"⚠️ Erreur sur {s}: {e}")
            continue

    dashboard.mettre_a_jour_scan_status(f"Scan terminé à {datetime.now().strftime('%H:%M:%S')} - En attente.", False)
    dashboard.ajouter_log(f"✅ Scan terminé. {signaux_envoyes} signal(s).")
    if signaux_envoyes == 0:
        motifs = {}
        meilleur = None
        for r in rejets:
            motifs[r["motif"]] = motifs.get(r["motif"], 0) + 1
            if r["score"] is not None and (meilleur is None or r["score"] > meilleur["score"]):
                meilleur = r
        if meilleur is not None:
            s_sym, s_sc, s_mot = meilleur["symbole"], meilleur["score"], meilleur["motif"]
            best_txt = f"{s_sym} ({s_sc:.1%}, {s_mot})"
        else:
            best_txt = "aucun score"
        dashboard.ajouter_log(f"[SONAR_DEBUG] 0 signal | best={best_txt} | motifs={motifs}")

    return signaux_envoyes


def lancer_live():
    dashboard.ajouter_log("🤖 Démarrage de Sonar 01 en mode H24...")
    dashboard.ajouter_log(f"⏱️ Timeframe : {TIMEFRAME} - Scan toutes les 5 minutes.")
    
    deja_envoyes: set[str] = set()
    dernier_rapport = time.time()
    
    while True:
        try:
            scanner_une_fois(deja_envoyes)
            if len(deja_envoyes) > 1000:
                deja_envoyes.clear()
            
            if time.time() - dernier_rapport > 86400:
                conseil = CONSEILLER.generer_conseil()
                telegram.envoyer_telegram(f"📋 <b>RAPPORT QUOTIDIEN</b>\n\n{conseil}")
                dernier_rapport = time.time()
                
        except KeyboardInterrupt:
            break
        except Exception as e:
            dashboard.ajouter_log(f"⚠️ Erreur critique : {e}")
            time.sleep(60)
            continue
        
        dashboard.ajouter_log("⏳ Attente de 5 minutes avant le prochain scan...")
        time.sleep(300)