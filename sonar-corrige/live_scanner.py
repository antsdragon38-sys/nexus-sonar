import math
import time
from datetime import datetime
from typing import Any, Set

from config import (
    BOUGIE_SECONDES, DUREE_MAX_BOUGIES, FUSEAU, PAUSE_SCAN_SECONDES, STOP_ATR, SYMBOLES_DEFAUT,
    TIMEFRAME, TP_ATR,
)
from data_client import VARIATIONS_24H, ajouter_indicateurs, fetch_klines, get_symboles
from validator import CandidateSignal, MarketContext, VerifiedSignal, nexus_validate
from graphiques import graphique_signal
import dashboard
import telegram

MOTIFS = {"WAIT": "score trop faible", "REJECT": "données périmées ou risque trop élevé"}
MAX_ECHECS_RESEAU = 3


def fmt_prix(p: float) -> str:
    """Prix lisible quelle que soit sa taille (0.00000123 pour PEPE, 44574.74 pour BTC)."""
    p = float(p)
    if p >= 100:
        decimales = 2
    elif p >= 1:
        decimales = 4
    elif p >= 0.01:
        decimales = 5
    elif p >= 0.0001:
        decimales = 7
    else:
        decimales = 10
    return f"{p:.{decimales}f}"


def _fini(x: Any, defaut: float = 0.0) -> float:
    """Convertit en nombre fini (un NaN casserait le JSON du tableau de bord)."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return defaut
    return x if math.isfinite(x) else defaut


def scanner_une_fois(deja_envoyes: Set[str]) -> int:
    try:
        symboles = get_symboles()
    except Exception as e:
        symboles = SYMBOLES_DEFAUT
        dashboard.ajouter_log(f"⚠️ Liste des paires indisponible ({e}) : liste de secours utilisée.")

    dashboard.mettre_a_jour_scan_status(f"Scan démarré sur {len(symboles)} cryptos...", True)
    dashboard.ajouter_log(f"🔄 Début du scan sur {len(symboles)} paires...")

    signaux_envoyes = 0
    marche_data = []
    echecs = 0

    for s in symboles:
        try:
            dashboard.mettre_a_jour_scan_status(f"Analyse de {s}...", True)
            df = fetch_klines(s, interval=TIMEFRAME, limit=250)
            echecs = 0
            if df.empty or len(df) < 210:
                continue

            df = ajouter_indicateurs(df)
            prix_live = _fini(df["close"].iloc[-1])
            # Les signaux ne se décident que sur les bougies CLÔTURÉES (la dernière est en cours)
            df = df[df["ct"] < time.time() * 1000]
            if len(df) < 200:
                continue
            row = df.iloc[-1]

            marche_data.append({
                "symbole": s.replace("USDT", ""),
                "prix": prix_live,
                "rsi": _fini(row["rsi"], 50.0),
                "tendance": "Haussier" if row["close"] > row["ema200"] else "Baissier",
                "variation": _fini(VARIATIONS_24H.get(s, _fini(row["chute24"]) * 100.0)),
            })
            dashboard.mettre_a_jour_marche(list(marche_data))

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
            else:
                stop_price = entry_price + (STOP_ATR * atr_val)
                tp_price = entry_price - (TP_ATR * atr_val)

            cand = CandidateSignal(
                symbole=s, direction=direction, source_type="mean_reversion",
                entry_price=entry_price, stop_price=stop_price, timestamp=row["time"]
            )
            ctx = MarketContext(symbole=s, df=df, now_ms=time.time() * 1000)

            result = nexus_validate(cand, ctx)

            if not isinstance(result, VerifiedSignal):
                # Même bougie = même verdict : on ne la revalide pas à chaque scan
                deja_envoyes.add(cle_unique)
                dashboard.ajouter_log(f"❌ Signal {s} ({direction}) écarté : {MOTIFS.get(str(result), str(result))}")
                continue

            try:
                graphique_bytes = graphique_signal(df, s, direction)
            except Exception as e:
                graphique_bytes = None
                dashboard.ajouter_log(f"⚠️ Graphique indisponible pour {s} ({e}) : alerte envoyée sans image.")

            emoji = "🟢" if direction == "LONG" else "🔴"
            duree_h = DUREE_MAX_BOUGIES * BOUGIE_SECONDES // 3600
            msg = (
                f"{emoji} <b>SIGNAL {direction} - {s}</b>\n\n"
                f"💰 Entrée (clôture) : <code>{fmt_prix(entry_price)}</code>\n"
                f"🛑 Stop Loss : <code>{fmt_prix(stop_price)}</code>\n"
                f"🎯 Take Profit : <code>{fmt_prix(tp_price)}</code>\n"
                f"⏱️ Sortie au plus tard après {DUREE_MAX_BOUGIES} bougies ({duree_h} h)\n\n"
                f"📊 Score (indicatif) : <b>{result.probability:.0%}</b>\n"
                f"📈 Régime : {result.regime}\n"
                f"📉 RSI : {result.rsi:.1f}"
            )

            if telegram.envoyer_telegram_avec_image(msg, graphique_bytes):
                signaux_envoyes += 1
                deja_envoyes.add(cle_unique)
                dashboard.ajouter_log(f"✅ ALERTE ENVOYÉE : {s} ({direction})")
                dashboard.ajouter_signal({
                    "jour": datetime.now(FUSEAU).strftime("%d/%m %H:%M"),
                    "symbole": s.replace("USDT", ""),
                    "direction": direction,
                    "prix": fmt_prix(entry_price),
                    "sl": fmt_prix(stop_price),
                    "tp": fmt_prix(tp_price),
                    "score": f"{result.probability:.0%}",
                })
            else:
                dashboard.ajouter_log(f"⚠️ Envoi Telegram échoué pour {s} : nouvel essai au prochain scan.")

            time.sleep(0.1)

        except Exception as e:
            dashboard.ajouter_log(f"⚠️ Erreur sur {s}: {e}")
            echecs += 1
            if echecs >= MAX_ECHECS_RESEAU:
                dashboard.ajouter_log("⛔ Trop d'échecs d'affilée : scan interrompu, nouvel essai au prochain cycle.")
                break
            continue

    dashboard.mettre_a_jour_scan_status(f"Scan terminé à {datetime.now(FUSEAU).strftime('%H:%M:%S')} - En attente.", False)
    dashboard.ajouter_log(f"✅ Scan terminé. {signaux_envoyes} signal(s).")
    return signaux_envoyes


def lancer_live(une_fois: bool = False):
    if une_fois:
        scanner_une_fois(set())
        return
    dashboard.ajouter_log("🤖 Démarrage de Sonar 01 en mode H24...")
    dashboard.ajouter_log(f"⏱️ Timeframe : {TIMEFRAME} - Scan toutes les {PAUSE_SCAN_SECONDES // 60} minutes.")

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

        dashboard.ajouter_log(f"⏳ Attente de {PAUSE_SCAN_SECONDES // 60} minutes avant le prochain scan...")
        time.sleep(PAUSE_SCAN_SECONDES)
