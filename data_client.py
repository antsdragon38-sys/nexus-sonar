import json
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from config import (
    ATR_MIN_PCT,
    BASE_URL,
    BOUGIE_SECONDES,
    FAPI_URL,
    NB_TOP,
    STABLES,
    SUFFIXES_EXCLUS,
    TELEGRAM_CHAT_ID,
    TELEGRAM_TOKEN,
    TIMEFRAME,
    TIMEOUT,
    VIP_WATCHLIST,
    VOLUME_MIN_USDT,
)


def http_json(url: str, data: Optional[bytes] = None, timeout: int = TIMEOUT) -> Any:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def envoyer_telegram(message: str) -> bool:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("[Telegram non configuré]\n" + message.replace("<b>", "").replace("</b>", ""))
        return True
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
    }).encode("utf-8")
    try:
        http_json(url, data=payload)
        return True
    except Exception as exc:
        print(f"⚠️ Envoi Telegram échoué : {exc}")
        return False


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


def taux_eur() -> Optional[float]:
    try:
        return float(http_json(f"{BASE_URL}/api/v3/ticker/price?symbol=EURUSDT")["price"])
    except Exception:
        return None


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
    cols = ["time", "open", "high", "low", "close", "volume", "ct", "qav", "nt", "tb", "tq", "i"]
    if not data:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(data, columns=cols)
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
    df["rsi"] = (100 - (100 / (1 + gain / perte.replace(0, np.nan)))).fillna(50.0)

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

    df["_t_ns"] = df["time"].astype("datetime64[ns]")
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
    df["sig_tendance"] = (
        (df["close"] > df["ema50"])
        & (df["ema9"] > df["ema21"])
        & (df["rsi"] > 50)
        & (df["rsi"] < 72)
        & croisement
        & assez_volatil
    )
    df["sig_volume"] = (df["vol_ratio"] > 4.0) & (df["close"] > df["open"]) & assez_volatil
    df["stop"] = df["close"] - 2.0 * df["atr"]
    return df