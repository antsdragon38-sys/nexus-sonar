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
ETAT_SCAN = {
    "dernier_scan": "Jamais",
    "nb_cryptos": 0,
    "valides": 0,
    "wait": 0,
    "rejetes": 0,
    "erreurs": 0
}

def scanner_une_fois(deja_envoyes: Set[str]) -> int:
    try:
        symboles = get_symboles()
    except Exception:
        symboles = SYMBOLES_DEFAUT

    ETAT_SCAN["dernier_scan"] = datetime.now().strftime("%H:%M:%S")
    ETAT_SCAN["nb_cryptos"] = len(symboles)
    ETAT_SCAN["valides"] = 0
    ETAT_SCAN["wait"] = 0
    ETAT_SCAN["rejetes"] = 0
    ETAT_SCAN["erreurs"] = 0
    
    print(f"{datetime.now().strftime('%H:%M:%S')} - scan de {len(symboles)} cryptos...")
    signaux_envoyes = 0

    for s in symboles:
        try:
            df = fetch_klines(s, interval=TIMEFRAME, limit=250)
            if df.empty or len(df) < 210:
                continue
            
            df = ajouter_indicateurs(df)
            idx = len(df) - 2
            row = df.iloc[idx]
            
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
                ETAT_SCAN["valides"] += 1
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
                    print(f"  🚀 Signal {direction} envoyé pour {s}")
                    
                    dashboard.ajouter_signal({
                        "heure": datetime.now().strftime("%H:%M"),
                        "symbole": s,
                        "direction": direction,
                        "prix": f"{entry_price:.4f}",
                        "probabilite": result.probability,
                        "regime": result.regime,
                    })
            else:
                if result == "WAIT":
                    ETAT_SCAN["wait"] += 1
                else:
                    ETAT_SCAN["rejetes"] += 1
            
            time.sleep(0.2)
            
        except Exception as e:
            print(f"  ⚠️ Erreur sur {s}: {e}")
            ETAT_SCAN["erreurs"] += 1
            continue

    stats = CONSEILLER.stats_globaux() if hasattr(CONSEILLER, 'stats_globaux') else CONSEILLER.stats_globales()
    dashboard.mettre_a_jour_stats(stats, ETAT_SCAN)
    return signaux_envoyes


def lancer_live():
    print("=" * 60)
    print("🤖 SONAR 01 — PLATEFORME PREMIUM")
    print(f"📅 {datetime.now().strftime('%d/%m/%Y à %H:%M')}")
    print(f"⏱️  Timeframe : {TIMEFRAME}")
    print("=" * 60)
    
    deja_envoyes: Set[str] = set()
    dernier_rapport = time.time()
    
    while True:
        try:
            scanner_une_fois(deja_envoyes)
            
            if len(deja_envoyes) > 1000:
                deja_envoyes.clear()
            
            if time.time() - dernier_rapport > 86400:
                conseil = CONSEILLER.generer_conseil()
                telegram.envoyer_telegram(f"📋 <b>RAPPORT QUOTIDIEN SONAR 01</b>\n\n{conseil}")
                dernier_rapport = time.time()
                
        except KeyboardInterrupt:
            print("\nArrêt demandé.")
            break
        except Exception as e:
            print(f"⚠️ Erreur critique : {e}")
            telegram.envoyer_telegram(f"⚠️ <b>Sonar 01</b> : Erreur, redémarrage dans 1 min.\n<code>{e}</code>")
            time.sleep(60)
            continue
        
        time.sleep(300)