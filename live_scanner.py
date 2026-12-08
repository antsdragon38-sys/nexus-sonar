import datetime
import os
import time
import urllib.error
from threading import Thread
from typing import Any, Dict, Optional

from flask import Flask

from config import BOUGIE_SECONDES, FUSEAU, TIMEFRAME, WARMUP
from data_client import (
    ajouter_indicateurs,
    envoyer_telegram,
    fetch_klines,
    get_symboles,
    taux_eur,
)
from validator import CandidateSignal, MarketContext, VerifiedSignal, nexus_validate

app = Flask(__name__)
derniers_signaux: Dict[str, datetime.datetime] = {}
etat: Dict[str, Any] = {
    "dernier_scan": None,
    "symboles": 0,
    "alertes": 0,
    "rejets": 0,
    "attentes": 0,
    "erreurs": 0,
}


@app.route("/")
def home() -> str:
    return (
        f"Nexus Sonar en ligne | dernier scan : {etat['dernier_scan']} | "
        f"{etat['symboles']} cryptos | {etat['alertes']} validés | "
        f"{etat['attentes']} wait | {etat['rejets']} rejetés | {etat['erreurs']} erreurs"
    )


def formater_message(v: VerifiedSignal, eur: Optional[float]) -> str:
    titre = "🚨 URGENCE VOLUME" if v.source_type == "volume" else "🟢 SIGNAL TENDANCE"
    prix, stop = v.entry_price, v.stop_price
    en_eur = (lambda x: f" (≈ {x / eur:.4f} €)") if eur else (lambda _: "")
    cloture = v.timestamp + datetime.timedelta(seconds=BOUGIE_SECONDES)
    heure = f"{cloture:%H:%M} UTC"
    if FUSEAU:
        heure += f" ({cloture.tz_localize('UTC').tz_convert(FUSEAU):%H:%M} Paris)"

    return (
        f"{titre} : <b>{v.symbole}</b> [{v.regime}]\n\n"
        f"💰 Prix : {prix:.4f} USDT{en_eur(prix)}\n"
        f"🛑 Stop-loss : {stop:.4f} USDT{en_eur(stop)} ({(stop / prix - 1) * 100:.1f} %)\n"
        f"🎯 Confiance Nexus : {v.probability * 100:.1f} %\n"
        f"📊 RSI : {v.rsi:.1f}\n"
        f"🔊 Volume : {v.vol_ratio:.1f}x la moyenne\n"
        f"🕒 Bougie close à {heure}"
    )


def scanner_une_fois() -> None:
    symboles = get_symboles()
    etat["symboles"] = len(symboles)
    print(f"{datetime.datetime.now():%H:%M:%S} - scan de {len(symboles)} cryptos...")
    maintenant_ms = time.time() * 1000
    eur = taux_eur()

    for symbole in symboles:
        try:
            df = fetch_klines(symbole, interval=TIMEFRAME, limit=100)
            df = df[df["ct"] < maintenant_ms]
            if len(df) < WARMUP:
                continue

            df = ajouter_indicateurs(df)
            last = df.iloc[-1]
            is_vol = bool(last["sig_volume"])
            is_trend = bool(last["sig_tendance"])
            if not (is_vol or is_trend):
                continue

            candidate = CandidateSignal(
                symbole=symbole,
                direction="LONG",
                source_type="volume" if is_vol else "tendance",
                entry_price=float(last["close"]),
                stop_price=float(last["stop"]),
                timestamp=last["time"],
            )
            ctx = MarketContext(symbole=symbole, df=df, now_ms=maintenant_ms)
            verdict = nexus_validate(candidate, ctx)

            if verdict == "REJECT":
                etat["rejets"] += 1
                continue
            if verdict == "WAIT":
                etat["attentes"] += 1
                continue

            maintenant = datetime.datetime.now()
            if symbole in derniers_signaux:
                heures = (maintenant - derniers_signaux[symbole]).total_seconds() / 3600.0
                if heures < (0.5 if is_vol else 1.0):
                    continue

            derniers_signaux[symbole] = maintenant
            if envoyer_telegram(formater_message(verdict, eur)):
                etat["alertes"] += 1
            else:
                etat["erreurs"] += 1
        except urllib.error.HTTPError as exc:
            etat["erreurs"] += 1
            if exc.code == 451:
                print("⛔ Erreur 451 : Binance bloque cette adresse.")
            elif exc.code in (418, 429):
                print("⏳ Rate-limit Binance. Pause 60 s.")
                time.sleep(60)
            else:
                print(f"⚠️ {symbole} : erreur HTTP {exc.code}")
        except Exception as exc:
            etat["erreurs"] += 1
            print(f"⚠️ {symbole} : {type(exc).__name__} {exc}")
        time.sleep(0.1)


def attendre_prochaine_bougie() -> None:
    maintenant = time.time()
    prochaine = (maintenant // BOUGIE_SECONDES + 1) * BOUGIE_SECONDES + 5
    time.sleep(max(1.0, prochaine - maintenant))


def boucle_live() -> None:
    print(f"📡 Nexus Sonar démarré (1 scan / bougie {TIMEFRAME} close).")
    while True:
        try:
            scanner_une_fois()
            etat["dernier_scan"] = datetime.datetime.now().strftime("%H:%M:%S")
        except Exception as exc:
            etat["erreurs"] += 1
            print(f"⚠️ Erreur boucle scan : {type(exc).__name__} {exc}")
        attendre_prochaine_bougie()


def lancer_live() -> None:
    Thread(target=boucle_live, daemon=True).start()
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port)