import time
from datetime import datetime
from typing import Set

from config import FUSEAU, STOP_ATR, SYMBOLES_DEFAUT, TIMEFRAME, TP_ATR
from data_client import ajouter_indicateurs, fetch_klines, get_symboles
from validator import CandidateSignal, MarketContext, VerifiedSignal, nexus_validate
from graphiques import graphique_signal
import dashboard
import telegram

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
            dashboard.mettre_a_jour_scan_status(f"Analyse de {s}...", True)
            df = fetch_klines(s, interval=TIMEFRAME, limit=250)
            if df.empty or len(df) < 210:
                continue
            
            df = ajouter_indicateurs(df)
            # On ne travaille que sur les bougies CLÔTURÉES (la dernière est en cours)
            df = df[df["ct"] < time.time() * 1000]
            row = df.iloc[-1]
            
            marche_data.append({
                "symbole": s.replace("USDT", ""),
                "prix": float(row["close"]),
                "rsi": float(row["rsi"]),
                "tendance": "Haussier" if row["close"] > row["ema200"] else "Baissier",
                "variation": float(row["chute24"]) * 100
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
                stop_price = entry_price - (STOP_ATR * atr_val)
                tp_price = entry_price + (TP_ATR * atr_val)
                validator_stop = stop_price
            else:
                stop_price = entry_price + (STOP_ATR * atr_val)
                tp_price = entry_price - (TP_ATR * atr_val)
                validator_stop = stop_price

            cand = CandidateSignal(
                symbole=s, direction=direction, source_type="mean_reversion",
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
                    f"📊 Score (indicatif) : <b>{result.probability:.0%}</b>\n"
                    f"📈 Régime : {result.regime}\n"
                    f"📉 RSI : {result.rsi:.1f}"
                )
                
                if telegram.envoyer_telegram_avec_image(msg, graphique_bytes):
                    signaux_envoyes += 1
                    deja_envoyes.add(cle_unique)
                    dashboard.ajouter_log(f"✅ ALERTE ENVOYÉE : {s} ({direction})")
                    dashboard.ajouter_signal({
                        "heure": datetime.now(FUSEAU).strftime("%H:%M"),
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
            
            time.sleep(0.1)
            
        except Exception as e:
            dashboard.ajouter_log(f"⚠️ Erreur sur {s}: {e}")
            continue

    dashboard.mettre_a_jour_scan_status(f"Scan terminé à {datetime.now(FUSEAU).strftime('%H:%M:%S')} - En attente.", False)
    dashboard.ajouter_log(f"✅ Scan terminé. {signaux_envoyes} signal(s).")
    return signaux_envoyes


def lancer_live():
    dashboard.ajouter_log("🤖 Démarrage de Sonar 01 en mode H24...")
    dashboard.ajouter_log(f"⏱️ Timeframe : {TIMEFRAME} - Scan toutes les 5 minutes.")
    
    deja_envoyes: Set[str] = set()
    dernier_rapport = time.time()
    signaux_du_jour = 0
    
    while True:
        try:
            signaux_du_jour += scanner_une_fois(deja_envoyes)
            if len(deja_envoyes) > 1000:
                deja_envoyes.clear()
            
            if time.time() - dernier_rapport > 86400:
                telegram.envoyer_telegram(
                    f"📋 <b>RAPPORT QUOTIDIEN</b>\n\nSonar actif. Signaux envoyés : {signaux_du_jour}"
                )
                signaux_du_jour = 0
                dernier_rapport = time.time()
                
        except KeyboardInterrupt:
            break
        except Exception as e:
            dashboard.ajouter_log(f"⚠️ Erreur critique : {e}")
            time.sleep(60)
            continue
        
        dashboard.ajouter_log("⏳ Attente de 5 minutes avant le prochain scan...")
        time.sleep(300)