"""
Nexus Sonar — Symbiose Scanner Live (Flask + Telegram), Backtest & Labo d'Hypothèses.

Lancement :
    pip install flask pandas numpy tzdata
    python nexus_sonar.py --mode live
    python nexus_sonar.py --mode backtest --jours 90
    python nexus_sonar.py --mode labo --jours 365
"""

import argparse
import datetime
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from threading import Thread
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd
from flask import Flask

try:
    from zoneinfo import ZoneInfo
    FUSEAU = ZoneInfo("Europe/Paris")
except Exception:
    FUSEAU = None

# ==============================================================================
# CONFIGURATION
# ==============================================================================
TIMEFRAME = os.environ.get("TIMEFRAME", "15m")
BOUGIE_SECONDES = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}.get(TIMEFRAME, 900)

NB_TOP = 50
VOLUME_MIN_USDT = 10_000_000
VIP_WATCHLIST = ["BTCUSDT", "ETHUSDT", "ALGOUSDT", "NEARUSDT", "ZECUSDT", "SOLUSDT", "XRPUSDT"]
SYMBOLES_DEFAUT = VIP_WATCHLIST + ["BNBUSDT", "ADAUSDT", "DOGEUSDT", "AVAXUSDT", "LINKUSDT"]
SUFFIXES_EXCLUS = ("UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT")
STABLES = {
    "USDC", "FDUSD", "TUSD", "USDP", "USD1", "RLUSD", "BUSD", "DAI", "USDE", "XUSD",
    "PYUSD", "BFUSD", "USDS", "UST", "AEUR", "EUR", "EURI", "EURC", "GBP", "USDG", "U",
}

ATR_MIN_PCT = 0.08
AGE_MAX_SECONDES = 180
WARMUP = 50

# Paramètres Nexus Validate
CONFIDENCE_MIN = 0.65
MAX_ATR_PCT_RISK = 6.0
MAX_STOP_DIST_PCT = 8.0

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
BASE_URL = os.environ.get("BINANCE_URL", "https://api.binance.com")
FAPI_URL = os.environ.get("BINANCE_FAPI_URL", "https://fapi.binance.com")
TIMEOUT = 10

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


# ==============================================================================
# STRUCTURES DE DONNÉES NEXUS
# ==============================================================================
@dataclass
class CandidateSignal:
    symbole: str
    direction: str
    source_type: str
    entry_price: float
    stop_price: float
    timestamp: pd.Timestamp


@dataclass
class MarketContext:
    symbole: str
    df: pd.DataFrame
    now_ms: float
    funding_rate: Optional[float] = None
    fng_value: Optional[float] = None


@dataclass
class DataIntegrityReport:
    is_reliable: bool
    reason: str = ""


@dataclass
class RegimeInfo:
    name: str
    volatility_score: float


@dataclass
class VolumeFlowInfo:
    vol_ratio: float
    buy_pressure: float
    is_healthy: bool


@dataclass
class TrendInfo:
    is_bullish: bool
    strength: float
    rsi: float
    macd_diff: float


@dataclass
class FalseBreakoutInfo:
    has_false_breakout: bool
    penalty: float


@dataclass
class CalibratedPrediction:
    raw_prob: float
    calibrated_prob: float
    confidence_is_insufficient: bool
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ExecutionRiskReport:
    is_acceptable: bool
    stop_distance_pct: float
    atr_pct: float
    reason: str = ""


@dataclass
class VerifiedSignal:
    symbole: str
    direction: str
    source_type: str
    entry_price: float
    stop_price: float
    probability: float
    regime: str
    vol_ratio: float
    rsi: float
    timestamp: pd.Timestamp


# ==============================================================================
# RÉSEAU & DONNÉES (SPOT + FUNDING + FEAR & GREED)
# ==============================================================================
def http_json(url: str, data: Optional[bytes] = None, timeout: int = TIMEOUT) -> Any:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def envoyer_telegram(message: str) -> None:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("[Telegram non configuré]\n" + message.replace("<b>", "").replace("</b>", ""))
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
    }).encode("utf-8")
    try:
        http_json(url, data=payload)
    except Exception as exc:
        etat["erreurs"] += 1
        print(f"⚠️ Envoi Telegram échoué : {exc}")


def get_symboles() -> List[str]:
    data = http_json(f"{BASE_URL}/api/v3/ticker/24hr")
    paires = [
        d for d in data
        if d["symbol"].endswith("USDT")
        and not d["symbol"].endswith(SUFFIXES_EXCLUS)
        and d["symbol"][:-4] not in STABLES
        and float(d["quoteVolume"]) >= VOLUME_MIN_USDT
    ]
    top = sorted(paires, key=lambda x: float(x["priceChangePercent"]), reverse=True)[:NB_TOP]
    return sorted({d["symbol"] for d in top} | set(VIP_WATCHLIST))


def fetch_klines(
    symbol: str,
    interval: str = TIMEFRAME,
    limit: int = 100,
    start: Optional[float] = None,
    end: Optional[float] = None,
) -> pd.DataFrame:
    params: Dict[str, Any] = {"symbol": symbol, "interval": interval, "limit": limit}
    if start is not None:
        params["startTime"] = int(start)
    if end is not None:
        params["endTime"] = int(end)
    data = http_json(f"{BASE_URL}/api/v3/klines?" + urllib.parse.urlencode(params))
    if not data:
        return pd.DataFrame(columns=["time", "open", "high", "low", "close", "volume", "ct", "qav", "nt", "tb", "tq", "i"])
    df = pd.DataFrame(
        data,
        columns=["time", "open", "high", "low", "close", "volume", "ct", "qav", "nt", "tb", "tq", "i"],
    )
    for col in ["open", "high", "low", "close", "volume", "ct", "tb"]:
        df[col] = pd.to_numeric(df[col])
    df["time"] = pd.to_datetime(df["time"], unit="ms")
    return df


def fetch_funding_history(symbole: str, jours: int) -> Optional[pd.DataFrame]:
    fin = time.time() * 1000
    debut = fin - jours * 86400 * 1000
    lignes: List[Dict[str, Any]] = []
    while debut < fin:
        params = urllib.parse.urlencode({"symbol": symbole, "limit": 1000, "startTime": int(debut)})
        data = http_json(f"{FAPI_URL}/fapi/v1/fundingRate?" + params, timeout=15)
        if not data:
            break
        lignes.extend(data)
        debut = data[-1]["fundingTime"] + 1
        time.sleep(0.15)
    if not lignes:
        return None
    f = pd.DataFrame(lignes)
    f["ftime"] = pd.to_datetime(f["fundingTime"], unit="ms").astype("datetime64[ns]")
    f["funding"] = pd.to_numeric(f["fundingRate"])
    return f[["ftime", "funding"]].sort_values("ftime")


def fetch_fear_and_greed() -> Optional[pd.DataFrame]:
    data = http_json("https://api.alternative.me/fng/?limit=0&format=json", timeout=15).get("data", [])
    if not data:
        return None
    f = pd.DataFrame(data)
    f["ntime"] = (
        pd.to_datetime(pd.to_numeric(f["timestamp"]), unit="s") + pd.Timedelta(days=1)
    ).astype("datetime64[ns]")
    f["fng"] = pd.to_numeric(f["value"])
    return f[["ntime", "fng"]].sort_values("ntime")


# ==============================================================================
# INDICATEURS PARTAGÉS (LIVE + BACKTEST + LABO)
# ==============================================================================
def ajouter_indicateurs(
    df: pd.DataFrame,
    funding_df: Optional[pd.DataFrame] = None,
    fng_df: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    df = df.copy().sort_values("time").reset_index(drop=True)

    df["ema9"] = df["close"].ewm(span=9, adjust=False).mean()
    df["ema21"] = df["close"].ewm(span=21, adjust=False).mean()
    df["ema50"] = df["close"].ewm(span=50, adjust=False).mean()

    delta = df["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    perte = -delta.clip(upper=0).ewm(alpha=1 / 14, adjust=False).mean()
    df["rsi"] = 100 - (100 / (1 + gain / perte.replace(0, np.nan)))
    df["rsi"] = df["rsi"].fillna(50.0)

    exp12 = df["close"].ewm(span=12, adjust=False).mean()
    exp26 = df["close"].ewm(span=26, adjust=False).mean()
    df["macd"] = exp12 - exp26
    df["signal"] = df["macd"].ewm(span=9, adjust=False).mean()

    prev_close = df["close"].shift(1)
    tr = np.maximum(
        df["high"] - df["low"],
        np.maximum((df["high"] - prev_close).abs(), (df["low"] - prev_close).abs()),
    )
    df["atr"] = tr.rolling(14).mean()
    df["atr_pct"] = (df["atr"] / df["close"].replace(0, np.nan)) * 100.0

    vol_moy20 = df["volume"].shift(1).rolling(20).mean()
    df["vol_ratio"] = df["volume"] / vol_moy20.replace(0, np.nan)
    df["buy_pressure"] = np.where(
        df["volume"] > 0,
        (df["tb"] / df["volume"].replace(0, np.nan)).clip(0.0, 1.0),
        0.5,
    )

    lookback_24 = max(1, (24 * 3600) // max(1, BOUGIE_SECONDES))
    df["chute24"] = df["close"] / df["close"].shift(lookback_24) - 1.0

    t_col = df["time"].astype("datetime64[ns]")
    df["_t_ns"] = t_col
    if funding_df is not None and not funding_df.empty:
        df = pd.merge_asof(
            df.sort_values("_t_ns"),
            funding_df.sort_values("ftime"),
            left_on="_t_ns",
            right_on="ftime",
            direction="backward",
        )
    else:
        df["funding"] = np.nan

    if fng_df is not None and not fng_df.empty:
        df = pd.merge_asof(
            df.sort_values("_t_ns"),
            fng_df.sort_values("ntime"),
            left_on="_t_ns",
            right_on="ntime",
            direction="backward",
        )
    else:
        df["fng"] = np.nan

    df = df.drop(columns=["_t_ns", "ftime", "ntime"], errors="ignore")

    croisement = (df["macd"] > df["signal"]) & (df["macd"].shift(1) <= df["signal"].shift(1))
    assez_volatil = df["atr_pct"] >= ATR_MIN_PCT
    df["sig_tendance"] = (df["close"] > df["ema50"]) & (df["ema9"] > df["ema21"]) & (df["rsi"] > 50) & (df["rsi"] < 72) & croisement & assez_volatil
    df["sig_volume"] = (df["vol_ratio"] > 4.0) & (df["close"] > df["open"]) & assez_volatil
    df["stop"] = df["close"] - 2.0 * df["atr"]
    return df


# ==============================================================================
# PIPELINE NEXUS_VALIDATE
# ==============================================================================
def verify_data_integrity(market: MarketContext) -> DataIntegrityReport:
    df = market.df
    if df is None or df.empty or len(df) < WARMUP:
        return DataIntegrityReport(False, "Historique insuffisant")

    last = df.iloc[-1]
    if market.now_ms - float(last["ct"]) > AGE_MAX_SECONDES * 1000:
        return DataIntegrityReport(False, "Bougie trop ancienne / périmée")

    cols = ["open", "high", "low", "close", "volume", "atr", "stop"]
    if df[cols].tail(5).isna().any().any():
        return DataIntegrityReport(False, "Valeurs manquantes (NaN) sur indicateurs clés")

    if (df["close"].tail(20) <= 0).any() or (df["high"].tail(5) < df["low"].tail(5)).any():
        return DataIntegrityReport(False, "Prix ou bornes high/low incohérentes")

    return DataIntegrityReport(True, "OK")


def detect_market_regime(market: MarketContext) -> RegimeInfo:
    last = market.df.iloc[-1]
    atr_pct = float(last.get("atr_pct", 0.0) or 0.0)
    ema_spread_pct = ((float(last["ema9"]) - float(last["ema50"])) / float(last["close"])) * 100.0

    if abs(ema_spread_pct) >= 1.5 and atr_pct >= ATR_MIN_PCT:
        return RegimeInfo("TREND_BULL" if ema_spread_pct > 0 else "TREND_BEAR", atr_pct)
    if atr_pct >= 2.5:
        return RegimeInfo("HIGH_VOL_EXPANSION", atr_pct)
    if atr_pct < ATR_MIN_PCT * 1.5:
        return RegimeInfo("RANGE_LOW_VOL", atr_pct)
    return RegimeInfo("CHOP", atr_pct)


def analyze_volume_flow(market: MarketContext) -> VolumeFlowInfo:
    last = market.df.iloc[-1]
    vol_ratio = float(last.get("vol_ratio", 1.0) or 1.0)
    if np.isnan(vol_ratio):
        vol_ratio = 1.0
    buy_pressure = float(last.get("buy_pressure", 0.5) or 0.5)
    is_healthy = (vol_ratio >= 1.2) and (buy_pressure >= 0.48)
    return VolumeFlowInfo(vol_ratio=vol_ratio, buy_pressure=buy_pressure, is_healthy=is_healthy)


def analyze_market_trend(market: MarketContext) -> TrendInfo:
    last = market.df.iloc[-1]
    ema9 = float(last["ema9"])
    ema21 = float(last["ema21"])
    ema50 = float(last["ema50"])
    rsi = float(last.get("rsi", 50.0) or 50.0)
    macd_diff = float(last["macd"] - last["signal"])

    is_bullish = (ema9 > ema21) and (ema21 >= ema50 * 0.995) and (rsi >= 48.0)
    strength = np.clip(
        0.5
        + 0.15 * np.sign(ema9 - ema21)
        + 0.15 * np.sign(macd_diff)
        + ((rsi - 50.0) / 100.0),
        0.0,
        1.0,
    )
    return TrendInfo(is_bullish=bool(is_bullish), strength=float(strength), rsi=rsi, macd_diff=macd_diff)


def detect_false_breakouts(market: MarketContext) -> FalseBreakoutInfo:
    df = market.df
    last = df.iloc[-1]
    prev_high_20 = float(df["high"].iloc[-21:-1].max()) if len(df) >= 21 else float(last["high"])

    candle_range = max(float(last["high"] - last["low"]), 1e-9)
    upper_wick_ratio = float(last["high"] - max(float(last["open"]), float(last["close"]))) / candle_range
    broke_above_closed_below = (float(last["high"]) > prev_high_20) and (float(last["close"]) < prev_high_20)

    if broke_above_closed_below and upper_wick_ratio > 0.45:
        return FalseBreakoutInfo(has_false_breakout=True, penalty=0.22)
    if upper_wick_ratio > 0.60 and float(last["close"]) < float(last["open"]):
        return FalseBreakoutInfo(has_false_breakout=True, penalty=0.12)
    return FalseBreakoutInfo(has_false_breakout=False, penalty=0.0)


def ensemble_prediction(
    market: MarketContext,
    regime: RegimeInfo,
    volume: VolumeFlowInfo,
    trend: TrendInfo,
    pattern: FalseBreakoutInfo,
) -> float:
    last = market.df.iloc[-1]

    score_trend = trend.strength if trend.is_bullish else max(0.15, trend.strength * 0.5)
    score_vol = np.clip(0.35 + 0.12 * min(volume.vol_ratio, 5.0) + 0.25 * (volume.buy_pressure - 0.5), 0.0, 1.0)

    score_regime = {
        "TREND_BULL": 0.78,
        "HIGH_VOL_EXPANSION": 0.62,
        "CHOP": 0.45,
        "RANGE_LOW_VOL": 0.25,
        "TREND_BEAR": 0.15,
    }.get(regime.name, 0.50)

    funding = last.get("funding", market.funding_rate)
    if funding is not None and not pd.isna(funding):
        if float(funding) <= -0.0001:
            score_regime += 0.08
        elif float(funding) >= 0.0005:
            score_regime -= 0.08

    fng = last.get("fng", market.fng_value)
    if fng is not None and not pd.isna(fng):
        if float(fng) <= 20:
            score_regime -= 0.08
        elif float(fng) >= 85:
            score_regime -= 0.08

    chute24 = last.get("chute24", np.nan)
    if chute24 is not None and not pd.isna(chute24) and float(chute24) <= -0.05:
        score_regime -= 0.12

    score_regime = float(np.clip(score_regime, 0.05, 0.95))

    raw_prob = (0.40 * score_trend) + (0.35 * score_vol) + (0.25 * score_regime) - pattern.penalty
    return float(np.clip(raw_prob, 0.01, 0.99))


def calibrate_probabilities(raw_prob: float) -> CalibratedPrediction:
    logit = np.log(raw_prob / (1.0 - raw_prob))
    calibrated = 1.0 / (1.0 + np.exp(-0.85 * logit))
    calibrated = float(np.clip(calibrated, 0.01, 0.99))
    insufficient = calibrated < CONFIDENCE_MIN
    return CalibratedPrediction(
        raw_prob=raw_prob,
        calibrated_prob=calibrated,
        confidence_is_insufficient=insufficient,
        metadata={"threshold": CONFIDENCE_MIN},
    )


def evaluate_execution_risk(
    signal: CandidateSignal,
    market: MarketContext,
    calibrated: CalibratedPrediction,
) -> ExecutionRiskReport:
    last = market.df.iloc[-1]
    atr_pct = float(last.get("atr_pct", 0.0) or 0.0)
    entry = float(signal.entry_price)
    stop = float(signal.stop_price)

    if entry <= 0 or stop <= 0 or stop >= entry:
        return ExecutionRiskReport(False, 0.0, atr_pct, "Stop-loss invalide ou >= prix d'entrée")

    stop_dist_pct = ((entry - stop) / entry) * 100.0
    if atr_pct > MAX_ATR_PCT_RISK:
        return ExecutionRiskReport(False, stop_dist_pct, atr_pct, f"Volatilité excessive ({atr_pct:.2f}%)")
    if stop_dist_pct > MAX_STOP_DIST_PCT:
        return ExecutionRiskReport(False, stop_dist_pct, atr_pct, f"Stop trop éloigné ({stop_dist_pct:.2f}%)")

    return ExecutionRiskReport(True, stop_dist_pct, atr_pct, "OK")


def generate_verified_signal(
    signal: CandidateSignal,
    market: MarketContext,
    regime: RegimeInfo,
    volume: VolumeFlowInfo,
    trend: TrendInfo,
    calibrated: CalibratedPrediction,
    risk: ExecutionRiskReport,
) -> VerifiedSignal:
    return VerifiedSignal(
        symbole=signal.symbole,
        direction=signal.direction,
        source_type=signal.source_type,
        entry_price=signal.entry_price,
        stop_price=signal.stop_price,
        probability=calibrated.calibrated_prob,
        regime=regime.name,
        vol_ratio=volume.vol_ratio,
        rsi=trend.rsi,
        timestamp=signal.timestamp,
    )


def nexus_validate(signal: CandidateSignal, market: MarketContext) -> Any:
    data = verify_data_integrity(market)
    if not data.is_reliable:
        return "REJECT"

    regime = detect_market_regime(market)
    volume = analyze_volume_flow(market)
    trend = analyze_market_trend(market)
    pattern = detect_false_breakouts(market)

    raw_probabilities = ensemble_prediction(
        market=market,
        regime=regime,
        volume=volume,
        trend=trend,
        pattern=pattern,
    )
    calibrated = calibrate_probabilities(raw_probabilities)

    risk = evaluate_execution_risk(signal, market, calibrated)
    if not risk.is_acceptable:
        return "REJECT"

    if calibrated.confidence_is_insufficient:
        return "WAIT"

    return generate_verified_signal(
        signal=signal,
        market=market,
        regime=regime,
        volume=volume,
        trend=trend,
        calibrated=calibrated,
        risk=risk,
    )


# ==============================================================================
# MODE LIVE (SCANNER + FLASK + TELEGRAM)
# ==============================================================================
def taux_eur() -> Optional[float]:
    try:
        return float(http_json(f"{BASE_URL}/api/v3/ticker/price?symbol=EURUSDT")["price"])
    except Exception:
        return None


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
            etat["alertes"] += 1
            envoyer_telegram(formater_message(verdict, eur))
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


# ==============================================================================
# MODE BACKTEST & LABO D'HYPOTHÈSES
# ==============================================================================
def charger_historique(symbole: str, jours: int, interval: str = TIMEFRAME) -> pd.DataFrame:
    fin = time.time() * 1000
    debut = fin - jours * 86400 * 1000
    morceaux: List[pd.DataFrame] = []
    while debut < fin:
        df = fetch_klines(symbole, interval=interval, limit=1000, start=debut)
        if df.empty:
            break
        morceaux.append(df)
        debut = float(df["ct"].iloc[-1]) + 1.0
        time.sleep(0.15)
    if not morceaux:
        return pd.DataFrame()
    df = pd.concat(morceaux, ignore_index=True).drop_duplicates("time").reset_index(drop=True)
    return df[df["ct"] < fin].reset_index(drop=True)


def simuler_positions(
    df: pd.DataFrame,
    indices: List[int],
    types: List[str],
    frais: float,
    glissement: float,
    duree: int,
    use_nexus: bool = True,
) -> List[Dict[str, Any]]:
    o, l, c = df["open"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy()
    ct_arr = df["ct"].to_numpy()
    stops = df["stop"].to_numpy()
    n = len(df)
    trades: List[Dict[str, Any]] = []
    libre_a = 0

    for idx_i, type_ in zip(indices, types):
        if idx_i < libre_a or idx_i < WARMUP:
            continue
        e = idx_i + 1
        if e >= n or np.isnan(stops[idx_i]):
            continue

        if use_nexus:
            sub_df = df.iloc[: idx_i + 1]
            cand = CandidateSignal(
                symbole=str(df.iloc[idx_i].get("symbole", "ASSET")),
                direction="LONG",
                source_type=type_,
                entry_price=float(c[idx_i]),
                stop_price=float(stops[idx_i]),
                timestamp=df["time"].iloc[idx_i],
            )
            ctx = MarketContext(symbole=cand.symbole, df=sub_df, now_ms=float(ct_arr[idx_i]))
            if not isinstance(nexus_validate(cand, ctx), VerifiedSignal):
                continue

        entree = float(o[e]) * (1.0 + glissement)
        if stops[idx_i] >= entree:
            continue
        atr_val = float(df["atr"].iloc[idx_i]) if "atr" in df.columns and not np.isnan(df["atr"].iloc[idx_i]) else 0.0
        tp_price = entree + 3.5 * atr_val if atr_val > 0 else None

        sortie, raison, j_sortie = None, "temps", None
        dernier = min(e + duree, n) - 1
        for j in range(e, dernier + 1):
            if l[j] <= stops[idx_i]:
                sortie = min(float(stops[idx_i]), float(o[j])) * (1.0 - glissement)
                raison, j_sortie = "stop", j
                break
            if tp_price is not None and float(df["high"].iloc[j]) >= tp_price:
                sortie = max(tp_price, float(o[j])) * (1.0 - glissement)
                raison, j_sortie = "tp", j
                break
        if sortie is None:
            sortie, j_sortie = float(c[dernier]) * (1.0 - glissement), dernier

        rendement = (sortie / entree) - 1.0 - 2.0 * frais
        trades.append({
            "date": df["time"].iloc[e],
            "type": type_,
            "entree": entree,
            "sortie": sortie,
            "raison": raison,
            "rendement": rendement,
        })
        libre_a = j_sortie + 1

    return trades


def resume_stats(rend: List[float]) -> Optional[Dict[str, float]]:
    arr = np.array(rend, dtype=float)
    if arr.size == 0:
        return None
    gains = arr[arr > 0].sum()
    pertes = -arr[arr < 0].sum()
    cumul = np.cumsum(arr)
    dd = (cumul - np.maximum.accumulate(np.maximum(cumul, 0.0))).min()
    t_stat = (
        arr.mean() / (arr.std(ddof=1) / np.sqrt(len(arr)))
        if len(arr) > 2 and arr.std() > 0
        else 0.0
    )
    return {
        "n": float(len(arr)),
        "gagnants": float((arr > 0).mean() * 100.0),
        "moyen": float(arr.mean() * 100.0),
        "median": float(np.median(arr) * 100.0),
        "total": float(arr.sum() * 100.0),
        "pf": float(gains / pertes) if pertes > 0 else float("inf"),
        "dd": float(dd * 100.0),
        "t": float(t_stat),
    }


def run_backtest(jours: int, symboles: List[str], frais_pct: float, glis_pct: float, duree: int) -> None:
    frais, glis = frais_pct / 100.0, glis_pct / 100.0
    tous_nexus, tous_brut, base_tous = [], [], []

    for s in symboles:
        df = charger_historique(s, jours, interval=TIMEFRAME)
        if len(df) < 200:
            print(f"{s}: pas assez de données, ignoré")
            continue
        df = ajouter_indicateurs(df)
        df["symbole"] = s
        n = len(df)
        sig_v = df["sig_volume"].to_numpy()
        sig_t = df["sig_tendance"].to_numpy()
        idx = [i for i in range(WARMUP, n - 1) if sig_v[i] or sig_t[i]]
        types = ["volume" if sig_v[i] else "tendance" for i in idx]
        base = list(range(WARMUP, n - 1, 8))

        t_nx = simuler_positions(df, idx, types, frais, glis, duree, use_nexus=True)
        t_br = simuler_positions(df, idx, types, frais, glis, duree, use_nexus=False)
        t_ba = simuler_positions(df, base, ["hasard"] * len(base), frais, glis, duree, use_nexus=False)
        for item in t_nx:
            item["symbole"] = s
        tous_nexus.extend(t_nx)
        tous_brut.extend(t_br)
        base_tous.extend(t_ba)
        print(f"{s:<10} {len(df)} bougies | Nexus: {len(t_nx)} trades (brut: {len(t_br)})")

    if not tous_nexus:
        print("Aucun trade validé par Nexus sur cette période.")
        return

    def ligne(label: str, r: Optional[Dict[str, float]]) -> None:
        if r is None:
            print(f"{label:<26} aucun trade")
            return
        print(
            f"{label:<26} {int(r['n']):>5} trades | gagnants {r['gagnants']:>4.0f} % | "
            f"moyen {r['moyen']:>+6.2f} % | PF {r['pf']:>4.2f} | DD {r['dd']:>+7.1f} % | t={r['t']:+.1f}"
        )

    print(f"\n===== BACKTEST NEXUS SONAR ({jours}j, {TIMEFRAME}, frais {frais_pct}% + glis {glis_pct}%) =====")
    ligne("Validés Nexus", resume_stats([x["rendement"] for x in tous_nexus]))
    ligne("Signaux bruts (sans Nexus)", resume_stats([x["rendement"] for x in tous_brut]))
    ligne("Entrées au hasard", resume_stats([x["rendement"] for x in base_tous]))
    pd.DataFrame(tous_nexus).to_csv("trades_nexus_backtest.csv", index=False)
    print("\nExport : trades_nexus_backtest.csv")


EXPERIENCES_LABO = {
    "Funding <= -0,01%": lambda d: d["funding"] <= -0.0001,
    "Funding >= +0,05%": lambda d: d["funding"] >= 0.0005,
    "Fear & Greed <= 20": lambda d: d["fng"] <= 20,
    "Fear & Greed >= 80": lambda d: d["fng"] >= 80,
    "Chute 24h <= -8%": lambda d: d["chute24"] <= -0.08,
}


def run_labo(jours: int, symboles: List[str], frais_pct: float, glis_pct: float) -> None:
    frais, glis = frais_pct / 100.0, glis_pct / 100.0
    fng_df = None
    try:
        fng_df = fetch_fear_and_greed()
    except Exception as exc:
        print(f"Fear & Greed indisponible : {exc}")

    datasets: List[pd.DataFrame] = []
    for s in symboles:
        df = charger_historique(s, jours, interval="1h")
        if len(df) < 500:
            continue
        try:
            f_df = fetch_funding_history(s, jours)
        except Exception:
            f_df = None
        prep = ajouter_indicateurs(df, funding_df=f_df, fng_df=fng_df)
        prep["symbole"] = s
        datasets.append(prep)
        print(f"{s:<10} {len(prep)} bougies 1h chargées")

    if not datasets:
        print("Aucune donnée chargée pour le labo.")
        return

    t0 = min(d["time"].iloc[0] for d in datasets)
    t1 = max(d["time"].iloc[-1] for d in datasets)
    coupure = t0 + (t1 - t0) / 2

    for horizon in (24, 72):
        print(f"\n===== LABO HORIZON {horizon}h (filtre Nexus actif) =====")
        for nom, fn in EXPERIENCES_LABO.items():
            trades_all: List[Dict[str, Any]] = []
            for d in datasets:
                masque = np.asarray(fn(d).fillna(False))
                indices = list(np.flatnonzero(masque))
                trades_all.extend(simuler_positions(d, indices, ["labo"] * len(indices), frais, glis, horizon, use_nexus=True))

            if not trades_all:
                print(f"{nom:<26} 0 trade validé")
                continue
            tdf = pd.DataFrame(trades_all)
            par_jour = tdf.groupby(tdf["date"].dt.date)["rendement"].mean()
            t_stat = (
                par_jour.mean() / (par_jour.std(ddof=1) / np.sqrt(len(par_jour)))
                if len(par_jour) > 2 and par_jour.std() > 0
                else 0.0
            )
            h1 = tdf.loc[tdf["date"] < coupure, "rendement"].mean() * 100.0
            h2 = tdf.loc[tdf["date"] >= coupure, "rendement"].mean() * 100.0
            print(
                f"{nom:<26} {len(tdf):>4} trades / {len(par_jour):>3}j | "
                f"moy {tdf['rendement'].mean() * 100:>+6.2f}% | t={t_stat:>+5.1f} | "
                f"moitiés {h1:>+6.2f}% / {h2:>+6.2f}%"
            )


def main() -> None:
    parser = argparse.ArgumentParser(description="Nexus Sonar unifié")
    parser.add_argument("--mode", choices=["live", "backtest", "labo"], default="live")
    parser.add_argument("--jours", type=int, default=90)
    parser.add_argument("--symboles", nargs="+", default=SYMBOLES_DEFAUT)
    parser.add_argument("--frais", type=float, default=0.10)
    parser.add_argument("--glissement", type=float, default=0.05)
    parser.add_argument("--duree", type=int, default=16)
    args = parser.parse_args()

    if args.mode == "live":
        lancer_live()
    elif args.mode == "backtest":
        run_backtest(args.jours, args.symboles, args.frais, args.glissement, args.duree)
    elif args.mode == "labo":
        run_labo(args.jours, args.symboles, args.frais, args.glissement)


if __name__ == "__main__":
    main()