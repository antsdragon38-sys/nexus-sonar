import time
from datetime import datetime
from typing import Set

from config import TIMEFRAME, SYMBOLES_DEFAUT
from data_client import ajouter_indicateurs, fetch_klines, get_symboles
from validator import CandidateSignal, MarketContext, VerifiedSignal, nexus_validate
from graphiques import graphique_signal
from conseiller import Conseiller
import dashboard
import telegram

CONSEILLER = Conseiller()

def scanner_une_fois(deja_envoyes: Set[str]) -> int:
    try:
        symboles = get_symboles()
    except Exception:
        symboles = SYMBOLES_DEFAUT

    dashboard.mettre_a_jour_scan_status(f"Scan démarré sur {len(symboles)} cryptos...", True)
    dashboard.ajouter_log(f"🔄 Début du scan sur {len(symboles)} paires...")
    
    signaux_envoyes = 0
    marche_data = []

    for s in symboles:
        try:
            # AJOUT : On prévient le dashboard qu'on analyse cette crypto
            dashboard.mettre_a_jour_scan_status(f"Analyse de {s}...", True)
            
            df = fetch_klines(s, interval=TIMEFRAME, limit=250)
            if df.empty or len(df) < 210:
                continue
            
            df = ajouter_indicateurs(df)
            idx = len(df) - 2
            row = df.iloc[idx]
            
            # Mise à jour des données du marché pour le Dashboard
            marche_data.append({
                "symbole": s.replace("USDT", ""),
                "prix": float(row["close"]),
                "rsi": float(row["rsi"]),
                "tendance": "Haussier" if row["close"] > row["ema200"] else "Baissier",
                "variation": float(row["close"] / df.iloc[idx - 1]["close"] - 1) * 100
            })
            
            # AJOUT : On met à jour le tableau IMMÉDIATEMENT, crypto par crypto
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
                    f"📉 RSI : {result.rsi:.1f}\n"
                    f"⏱️ Timeframe : {TIMEFRAME}"
                )
                
                if telegram.envoyer_telegram_avec_image(msg, graphique_bytes):
                    signaux_envoyes += 1
                    deja_envoyes.add(cle_unique)
                    dashboard.ajouter_log(f"✅ ALERTE ENVOYÉE : {s} ({direction}) à {entry_price:.4f}")
                    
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
                dashboard.ajouter_log(f"❌ Signal {s} rejeté par Nexus ({result})")
            
            time.sleep(0.1) # Petite pause pour ne pas surcharger Binance
            
        except Exception as e:
            dashboard.ajouter_log(f"⚠️ Erreur sur {s}: {e}")
            continue

    dashboard.mettre_a_jour_scan_status(f"Scan terminé à {datetime.now().strftime('%H:%M:%S')} - En attente.", False)
    dashboard.ajouter_log(f"✅ Scan terminé. {signaux_envoyes} signal(s) envoyé(s).")
    return signaux_envoyes


def lancer_live():
    dashboard.ajouter_log("🤖 Démarrage de Sonar 01 en mode H24...")
    dashboard.ajouter_log(f"⏱️ Timeframe : {TIMEFRAME} - Scan toutes les 5 minutes.")
    
    deja_envoyes: Set[str] = set()
    dernier_rapport = time.time()
    
    while True:
        try:
            scanner_une_fois(deja_envoyes)
            
            if len(deja_envoyes) > 1000:
                deja_envoyes.clear()
            
            if time.time() - dernier_rapport > 86400:
                conseil = CONSEILLER.generer_conseil()
                telegram.envoyer_telegram(f"📋 <b>RAPPORT QUOTIDIEN</b>\n\n{conseil}")
                dashboard.ajouter_log("📋 Rapport quotidien envoyé.")
                dernier_rapport = time.time()
                
        except KeyboardInterrupt:
            break
        except Exception as e:
            dashboard.ajouter_log(f"⚠️ Erreur critique : {e}")
            time.sleep(60)
            continue
        
        dashboard.ajouter_log("⏳ Attente de 5 minutes avant le prochain scan...")
        time.sleep(300)