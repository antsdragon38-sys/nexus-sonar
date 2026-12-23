from __future__ import annotations

import json
import math
import threading
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from config import (
    ATR_MIN_PCT,
    BASE_URL,
    BASE_URL_SECOURS,
    BOUGIE_SECONDES,
    CLASSEMENT_UNIVERS,
    EXCLUS_BASES,
    FAPI_URL,
    NB_TOP,
    STABLES,
    STOP_ATR,
    SUFFIXES_EXCLUS,
    TIMEFRAME,
    TIMEOUT,
    VIP_WATCHLIST,
    VOLUME_MIN_USDT,
)

COLONNES_KLINES = ["time", "open", "high", "low", "close", "volume", "ct", "qav", "nt", "tb", "tq", "i"]

_VARIATIONS_LOCK = threading.Lock()
# Variation sur 24 h (en %) de chaque paire, remplie par get_symboles()
VARIATIONS_24H: Dict[str, float] = {}


def _to_suffix_tuple(raw: Any) -> Tuple[str, ...]:
    if isinstance(raw, str):
        return (raw,) if raw else ()
    if isinstance(raw, (tuple, list, set, frozenset)):
        return tuple(str(x) for x in raw if x)
    return ()


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def http_json(url: str, data: Optional[bytes] = None, timeout: int = TIMEOUT, essais: int = 3) -> Any:
    derniere: Optional[Exception] = None
    attempts = max(1, int(essais))
    for k in range(attempts):
        try:
            req = urllib.request.Request(url, data=data, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            derniere = exc
            if k < attempts - 1:
                time.sleep(0.5 * (k + 1))
    raise derniere if derniere else RuntimeError("Erreur réseau inconnue")


def _binance_get(chemin: str, timeout: int = TIMEOUT) -> Any:
    derniere: Optional[Exception] = None
    for base in (BASE_URL, BASE_URL_SECOURS):
        if not base:
            continue
        try:
            return http_json(f"{base.rstrip('/')}{chemin}", timeout=timeout, essais=2)
        except Exception as exc:
            derniere = exc
    raise derniere if derniere else RuntimeError("Binance injoignable")


def _paire_valide(d: Dict[str, Any]) -> bool:
    if not isinstance(d, dict):
        return False
    symbole = str(d.get("symbol") or "")
    suffixes = _to_suffix_tuple(SUFFIXES_EXCLUS)
    if not symbole.endswith("USDT") or (suffixes and symbole.endswith(suffixes)):
        return False
    base = symbole[:-4]
    if base in STABLES or base in EXCLUS_BASES:
        return False
    prix = _safe_float(d.get("lastPrice"), default=-1.0)
    variation = _safe_float(d.get("priceChangePercent"), default=0.0)
    quote_vol = _safe_float(d.get("quoteVolume"), default=0.0)
    if prix <= 0.0:
        return False
    if abs(prix - 1.0) < 0.02 and abs(variation) < 1.0:  # stablecoin non listé
        return False
    return quote_vol >= VOLUME_MIN_USDT


def get_symboles() -> List[str]:
    data = _binance_get("/api/v3/ticker/24hr", timeout=20)
    if not isinstance(data, list):
        return sorted(set(VIP_WATCHLIST))

    maj_variations: Dict[str, float] = {}
    for d in data:
        if not isinstance(d, dict):
            continue
        sym = str(d.get("symbol") or "")
        if sym.endswith("USDT"):
            maj_variations[sym] = _safe_float(d.get("priceChangePercent"), default=0.0)

    with _VARIATIONS_LOCK:
        VARIATIONS_24H.clear()
        VARIATIONS_24H.update(maj_variations)

    paires = [d for d in data if _paire_valide(d)]
    champ = "priceChangePercent" if CLASSEMENT_UNIVERS == "hausse" else "quoteVolume"
    top = sorted(paires, key=lambda x: _safe_float(x.get(champ), default=float("-inf")), reverse=True)[:NB_TOP]
    return sorted({str(d["symbol"]) for d in top} | set(VIP_WATCHLIST))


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
    data = _binance_get("/api/v3/klines?" + urllib.parse.urlencode(params))
    if not isinstance(data, list) or not data:
        return pd.DataFrame(columns=COLONNES_KLINES)
    df = pd.DataFrame(data, columns=COLONNES_KLINES)
    for col in ["open", "high", "low", "close", "volume", "ct", "tb"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    df["time"] = pd.to_datetime(pd.to_numeric(df["time"], errors="coerce"), unit="ms", utc=True).dt.tz_localize(None)
    return df.dropna(subset=["time", "close"]).reset_index(drop=True)


def fetch_funding_history(symbole: str, jours: int) -> Optional[pd.DataFrame]:
    fin = time.time() * 1000
    debut = fin - max(1, jours) * 86400 * 1000
    lignes: List[Dict[str, Any]] = []
    while debut < fin:
        params = urllib.parse.urlencode({"symbol": symbole, "limit": 1000, "startTime": int(debut)})
        data = http_json(f"{FAPI_URL.rstrip('/')}/fapi/v1/fundingRate?" + params, timeout=15)
        if not isinstance(data, list) or not data:
            break
        lignes.extend(x for x in data if isinstance(x, dict) and "fundingTime" in x)
        last_ts = _safe_float(data[-1].get("fundingTime"), default=-1.0)
        if last_ts < debut:
            break
        debut = last_ts + 1
        time.sleep(0.15)
    if not lignes:
        return None
    f = pd.DataFrame(lignes)
    f["ftime"] = pd.to_datetime(pd.to_numeric(f["fundingTime"], errors="coerce"), unit="ms", utc=True).dt.tz_localize(None)
    f["funding"] = pd.to_numeric(f["fundingRate"], errors="coerce")
    return f[["ftime", "funding"]].dropna(subset=["ftime"]).sort_values("ftime").reset_index(drop=True)


def fetch_fear_and_greed() -> Optional[pd.DataFrame]:
    payload = http_json("https://api.alternative.me/fng/?limit=0&format=json", timeout=15)
    data = payload.get("data", []) if isinstance(payload, dict) else []
    if not isinstance(data, list) or not data:
        return None
    f = pd.DataFrame(data)
    ts = pd.to_numeric(f.get("timestamp"), errors="coerce")
    f["ntime"] = (pd.to_datetime(ts, unit="s", utc=True).dt.tz_localize(None) + pd.Timedelta(days=1))
    f["fng"] = pd.to_numeric(f.get("value"), errors="coerce")
    return f[["ntime", "fng"]].dropna(subset=["ntime"]).sort_values("ntime").reset_index(drop=True)


def _normalize_ts(series: pd.Series) -> pd.Series:
    dt = pd.to_datetime(series, utc=True, errors="coerce")
    return dt.dt.tz_localize(None).astype("datetime64[ns]")


def ajouter_indicateurs(
    df: pd.DataFrame,
    funding_df: Optional[pd.DataFrame] = None,
    fng_df: Optional[pd.DataFrame] = None,
) -> pd.DataFrame:
    if df is None or df.empty:
        return pd.DataFrame()

    df = df.copy()
    df["time"] = _normalize_ts(df["time"])
    for col in ("open", "high", "low", "close", "volume", "tb"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
    df = df.dropna(subset=["time", "close"]).sort_values("time").reset_index(drop=True)
    if df.empty:
        return df

    # --- INDICATEURS CLASSIQUES ---
    df["ema9"] = df["close"].ewm(span=9, adjust=False).mean()
    df["ema21"] = df["close"].ewm(span=21, adjust=False).mean()
    df["ema50"] = df["close"].ewm(span=50, adjust=False).mean()
    df["ema200"] = df["close"].ewm(span=200, adjust=False).mean()

    exp12 = df["close"].ewm(span=12, adjust=False).mean()
    exp26 = df["close"].ewm(span=26, adjust=False).mean()
    df["macd"] = exp12 - exp26
    df["signal"] = df["macd"].ewm(span=9, adjust=False).mean()

    delta = df["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    perte = -delta.clip(upper=0).ewm(alpha=1 / 14, adjust=False).mean()
    df["rsi"] = (100 - (100 / (1 + gain / perte.replace(0, np.nan)))).fillna(50.0)

    prev_close = df["close"].shift(1)
    tr = np.maximum(
        df["high"] - df["low"],
        np.maximum((df["high"] - prev_close).abs(), (df["low"] - prev_close).abs()),
    )
    df["atr"] = tr.rolling(14).mean()
    close_safe = df["close"].replace(0, np.nan)
    df["atr_pct"] = (df["atr"] / close_safe) * 100.0

    vol_moy20 = df["volume"].shift(1).rolling(20).mean()
    vol_safe = df["volume"].replace(0, np.nan)
    df["vol_ratio"] = df["volume"] / vol_moy20.replace(0, np.nan)
    df["buy_pressure"] = np.where(df["volume"] > 0, (df["tb"] / vol_safe).clip(0.0, 1.0), 0.5)

    # --- BANDES DE BOLLINGER (pour mean-reversion) ---
    df["bb_mid"] = df["close"].rolling(20).mean()
    df["bb_std"] = df["close"].rolling(20).std()
    df["bb_upper"] = df["bb_mid"] + 2.0 * df["bb_std"]
    df["bb_lower"] = df["bb_mid"] - 2.0 * df["bb_std"]

    pas = df["time"].diff().dropna().median()
    secondes = pas.total_seconds() if pd.notna(pas) and pas.total_seconds() > 0 else BOUGIE_SECONDES
    lookback_24 = max(1, round(86400 / secondes))
    df["chute24"] = df["close"] / df["close"].shift(lookback_24) - 1.0

    df["_t_ns"] = df["time"].astype("datetime64[ns]")
    if funding_df is not None and not funding_df.empty and {"ftime", "funding"}.issubset(funding_df.columns):
        f_clean = funding_df.copy()
        f_clean["ftime"] = _normalize_ts(f_clean["ftime"])
        f_clean = f_clean.dropna(subset=["ftime"]).sort_values("ftime")
        df = pd.merge_asof(df.sort_values("_t_ns"), f_clean, left_on="_t_ns", right_on="ftime", direction="backward")
    else:
        df["funding"] = np.nan

    if fng_df is not None and not fng_df.empty and {"ntime", "fng"}.issubset(fng_df.columns):
        g_clean = fng_df.copy()
        g_clean["ntime"] = _normalize_ts(g_clean["ntime"])
        g_clean = g_clean.dropna(subset=["ntime"]).sort_values("ntime")
        df = pd.merge_asof(df.sort_values("_t_ns"), g_clean, left_on="_t_ns", right_on="ntime", direction="backward")
    else:
        df["fng"] = np.nan

    df = df.drop(columns=["_t_ns", "ftime", "ntime"], errors="ignore").reset_index(drop=True)

    # === STRATÉGIE MEAN-REVERSION ===
    assez_volatil = df["atr_pct"] >= ATR_MIN_PCT

    df["sig_long"] = (
        (df["rsi"] < 35)
        & (df["close"] < df["bb_lower"])
        & (df["vol_ratio"] < 3.0)
        & (df["close"] > df["ema200"])
        & assez_volatil
    ).fillna(False).astype(bool)

    df["sig_short"] = (
        (df["rsi"] > 65)
        & (df["close"] > df["bb_upper"])
        & (df["vol_ratio"] < 3.0)
        & (df["close"] < df["ema200"])
        & assez_volatil
    ).fillna(False).astype(bool)

    df["sig_tendance"] = df["sig_long"]
    df["sig_volume"] = False
    df["stop_long"] = df["close"] - STOP_ATR * df["atr"]
    df["stop_short"] = df["close"] + STOP_ATR * df["atr"]
    df["stop"] = np.where(df["sig_short"], df["stop_short"], df["stop_long"])
    return df
