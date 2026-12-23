from __future__ import annotations

import json
import logging
import math
import threading
import time
import urllib.error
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

logger = logging.getLogger("nexus.data")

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


def _retry_delay_seconds(exc: Exception, attempt: int) -> float:
    base_delay = 0.5 * (attempt + 1)
    if isinstance(exc, urllib.error.HTTPError):
        if exc.code == 429:
            retry_after = exc.headers.get("Retry-After") if exc.headers else None
            if retry_after:
                try:
                    return min(max(float(retry_after), 1.0), 30.0)
                except ValueError:
                    pass
            return min(2.0 * (attempt + 1), 15.0)
        if exc.code in (400, 401, 403, 404):
            return 0.0
    return base_delay


def http_json(
    url: str,
    data: Optional[bytes] = None,
    timeout: int = TIMEOUT,
    essais: int = 3,
) -> Any:
    if not isinstance(url, str) or not url.startswith(("https://", "http://")):
        raise ValueError(f"URL HTTP invalide : {url!r}")

    derniere: Optional[Exception] = None
    attempts = max(1, int(essais))
    safe_timeout = max(1.0, float(timeout))

    for k in range(attempts):
        try:
            req = urllib.request.Request(
                url,
                data=data,
                headers={
                    "User-Agent": "NexusSonar/1.0",
                    "Accept": "application/json",
                },
            )
            with urllib.request.urlopen(req, timeout=safe_timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw)
        except urllib.error.HTTPError as exc:
            derniere = exc
            delay = _retry_delay_seconds(exc, k)
            if delay <= 0.0 or k >= attempts - 1:
                break
            time.sleep(delay)
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            derniere = exc
            if k < attempts - 1:
                time.sleep(_retry_delay_seconds(exc, k))

    raise derniere if derniere is not None else RuntimeError("Erreur réseau inconnue")


def _binance_get(chemin: str, timeout: int = TIMEOUT) -> Any:
    path = chemin if chemin.startswith("/") else f"/{chemin}"
    derniere: Optional[Exception] = None
    bases = [b.rstrip("/") for b in (BASE_URL, BASE_URL_SECOURS) if isinstance(b, str) and b.strip()]

    for base in bases:
        try:
            return http_json(f"{base}{path}", timeout=timeout, essais=2)
        except Exception as exc:
            derniere = exc
            logger.debug("Échec Binance sur %s%s : %s", base, path, exc)

    raise derniere if derniere is not None else RuntimeError("Binance injoignable")


def _paire_valide(d: Dict[str, Any]) -> bool:
    if not isinstance(d, dict):
        return False
    symbole = str(d.get("symbol") or "").strip().upper()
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
    if abs(prix - 1.0) < 0.02 and abs(variation) < 1.0:
        return False
    return quote_vol >= float(VOLUME_MIN_USDT)


def get_symboles() -> List[str]:
    vip = {str(s).strip().upper() for s in (VIP_WATCHLIST or ()) if str(s).strip()}
    try:
        data = _binance_get("/api/v3/ticker/24hr", timeout=max(20, int(TIMEOUT)))
    except Exception as exc:
        logger.warning("get_symboles en repli sur VIP_WATCHLIST : %s", exc)
        return sorted(vip)

    if not isinstance(data, list):
        return sorted(vip)

    maj_variations: Dict[str, float] = {}
    for d in data:
        if not isinstance(d, dict):
            continue
        sym = str(d.get("symbol") or "").strip().upper()
        if sym.endswith("USDT"):
            maj_variations[sym] = _safe_float(d.get("priceChangePercent"), default=0.0)

    with _VARIATIONS_LOCK:
        VARIATIONS_24H.clear()
        VARIATIONS_24H.update(maj_variations)

    paires = [d for d in data if _paire_valide(d)]
    champ = "priceChangePercent" if CLASSEMENT_UNIVERS == "hausse" else "quoteVolume"
    limit_top = max(0, int(NB_TOP))
    top = sorted(
        paires,
        key=lambda x: _safe_float(x.get(champ), default=float("-inf")),
        reverse=True,
    )[:limit_top]

    return sorted({str(d["symbol"]).strip().upper() for d in top} | vip)


def fetch_klines(
    symbol: str,
    interval: str = TIMEFRAME,
    limit: int = 100,
    start: Optional[float] = None,
    end: Optional[float] = None,
) -> pd.DataFrame:
    sym = str(symbol or "").strip().upper()
    if not sym:
        return pd.DataFrame(columns=COLONNES_KLINES)

    safe_limit = min(max(1, int(limit)), 1000)
    params: Dict[str, Any] = {"symbol": sym, "interval": str(interval), "limit": safe_limit}
    if start is not None and math.isfinite(float(start)):
        params["startTime"] = int(start)
    if end is not None and math.isfinite(float(end)):
        params["endTime"] = int(end)

    data = _binance_get("/api/v3/klines?" + urllib.parse.urlencode(params))
    if not isinstance(data, list) or not data:
        return pd.DataFrame(columns=COLONNES_KLINES)

    df = pd.DataFrame(data, columns=COLONNES_KLINES)
    for col in ("open", "high", "low", "close", "volume", "ct", "tb"):
        df[col] = pd.to_numeric(df[col], errors="coerce")

    ts_ms = pd.to_numeric(df["time"], errors="coerce")
    df["time"] = pd.to_datetime(ts_ms, unit="ms", utc=True, errors="coerce").dt.tz_localize(None)
    return df.dropna(subset=["time", "close"]).sort_values("time").reset_index(drop=True)


def fetch_funding_history(symbole: str, jours: int, max_pages: int = 20) -> Optional[pd.DataFrame]:
    sym = str(symbole or "").strip().upper()
    if not sym or not FAPI_URL:
        return None

    fin = time.time() * 1000.0
    debut = fin - max(1, int(jours)) * 86400.0 * 1000.0
    lignes: List[Dict[str, Any]] = []
    pages = 0

    while debut < fin and pages < max(1, int(max_pages)):
        pages += 1
        params = urllib.parse.urlencode({"symbol": sym, "limit": 1000, "startTime": int(debut)})
        try:
            data = http_json(f"{FAPI_URL.rstrip('/')}/fapi/v1/fundingRate?" + params, timeout=15, essais=2)
        except Exception as exc:
            logger.debug("Funding indisponible pour %s : %s", sym, exc)
            break

        if not isinstance(data, list) or not data:
            break

        lignes.extend(x for x in data if isinstance(x, dict) and "fundingTime" in x)
        last_ts = _safe_float(data[-1].get("fundingTime"), default=-1.0)
        if last_ts < debut:
            break
        debut = last_ts + 1.0
        time.sleep(0.15)

    if not lignes:
        return None

    f = pd.DataFrame(lignes)
    f["ftime"] = pd.to_datetime(
        pd.to_numeric(f["fundingTime"], errors="coerce"),
        unit="ms",
        utc=True,
        errors="coerce",
    ).dt.tz_localize(None)
    f["funding"] = pd.to_numeric(f.get("fundingRate"), errors="coerce")
    return (
        f[["ftime", "funding"]]
        .dropna(subset=["ftime"])
        .drop_duplicates(subset=["ftime"], keep="last")
        .sort_values("ftime")
        .reset_index(drop=True)
    )


def fetch_fear_and_greed() -> Optional[pd.DataFrame]:
    try:
        payload = http_json("https://api.alternative.me/fng/?limit=0&format=json", timeout=15, essais=2)
    except Exception as exc:
        logger.debug("Fear & Greed indisponible : %s", exc)
        return None

    data = payload.get("data", []) if isinstance(payload, dict) else []
    if not isinstance(data, list) or not data:
        return None

    f = pd.DataFrame(data)
    ts = pd.to_numeric(f.get("timestamp"), errors="coerce")
    f["ntime"] = pd.to_datetime(ts, unit="s", utc=True, errors="coerce").dt.tz_localize(None) + pd.Timedelta(days=1)
    f["fng"] = pd.to_numeric(f.get("value"), errors="coerce")
    return (
        f[["ntime", "fng"]]
        .dropna(subset=["ntime"])
        .drop_duplicates(subset=["ntime"], keep="last")
        .sort_values("ntime")
        .reset_index(drop=True)
    )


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

    out = df.copy()
    if "time" not in out.columns or "close" not in out.columns:
        return pd.DataFrame()

    out["time"] = _normalize_ts(out["time"])
    for col in ("open", "high", "low", "close", "volume", "tb"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")

    out = out.dropna(subset=["time", "close"]).sort_values("time").reset_index(drop=True)
    if out.empty:
        return out

    # --- INDICATEURS CLASSIQUES ---
    out["ema9"] = out["close"].ewm(span=9, adjust=False).mean()
    out["ema21"] = out["close"].ewm(span=21, adjust=False).mean()
    out["ema50"] = out["close"].ewm(span=50, adjust=False).mean()
    out["ema200"] = out["close"].ewm(span=200, adjust=False).mean()

    exp12 = out["close"].ewm(span=12, adjust=False).mean()
    exp26 = out["close"].ewm(span=26, adjust=False).mean()
    out["macd"] = exp12 - exp26
    out["signal"] = out["macd"].ewm(span=9, adjust=False).mean()

    delta = out["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    perte = (-delta.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    out["rsi"] = (100.0 - (100.0 / (1.0 + gain / perte.replace(0, np.nan)))).fillna(50.0)

    prev_close = out["close"].shift(1)
    high = out["high"] if "high" in out.columns else out["close"]
    low = out["low"] if "low" in out.columns else out["close"]
    tr = np.maximum(
        high - low,
        np.maximum((high - prev_close).abs(), (low - prev_close).abs()),
    )
    out["atr"] = tr.rolling(14).mean()
    close_safe = out["close"].replace(0, np.nan)
    out["atr_pct"] = (out["atr"] / close_safe) * 100.0

    vol = out["volume"] if "volume" in out.columns else pd.Series(np.nan, index=out.index)
    vol_moy20 = vol.shift(1).rolling(20).mean()
    vol_safe = vol.replace(0, np.nan)
    out["vol_ratio"] = vol / vol_moy20.replace(0, np.nan)

    if "tb" in out.columns:
        out["buy_pressure"] = np.where(vol > 0, (out["tb"] / vol_safe).clip(0.0, 1.0), 0.5)
    else:
        out["buy_pressure"] = 0.5

    # --- BANDES DE BOLLINGER (pour mean-reversion) ---
    out["bb_mid"] = out["close"].rolling(20).mean()
    out["bb_std"] = out["close"].rolling(20).std()
    out["bb_upper"] = out["bb_mid"] + 2.0 * out["bb_std"]
    out["bb_lower"] = out["bb_mid"] - 2.0 * out["bb_std"]

    pas = out["time"].diff().dropna().median()
    secondes = pas.total_seconds() if pd.notna(pas) and pas.total_seconds() > 0 else float(BOUGIE_SECONDES)
    lookback_24 = max(1, round(86400.0 / secondes))
    out["chute24"] = out["close"] / out["close"].shift(lookback_24) - 1.0

    out["_t_ns"] = out["time"].astype("datetime64[ns]")
    out = out.sort_values("_t_ns").reset_index(drop=True)

    if funding_df is not None and not funding_df.empty and {"ftime", "funding"}.issubset(funding_df.columns):
        f_clean = funding_df.copy()
        f_clean["ftime"] = _normalize_ts(f_clean["ftime"])
        f_clean = (
            f_clean[["ftime", "funding"]]
            .dropna(subset=["ftime"])
            .drop_duplicates(subset=["ftime"], keep="last")
            .sort_values("ftime")
            .reset_index(drop=True)
        )
        if not f_clean.empty:
            out = pd.merge_asof(out, f_clean, left_on="_t_ns", right_on="ftime", direction="backward")
        else:
            out["funding"] = np.nan
    else:
        out["funding"] = np.nan

    if fng_df is not None and not fng_df.empty and {"ntime", "fng"}.issubset(fng_df.columns):
        g_clean = fng_df.copy()
        g_clean["ntime"] = _normalize_ts(g_clean["ntime"])
        g_clean = (
            g_clean[["ntime", "fng"]]
            .dropna(subset=["ntime"])
            .drop_duplicates(subset=["ntime"], keep="last")
            .sort_values("ntime")
            .reset_index(drop=True)
        )
        if not g_clean.empty:
            out = pd.merge_asof(out, g_clean, left_on="_t_ns", right_on="ntime", direction="backward")
        else:
            out["fng"] = np.nan
    else:
        out["fng"] = np.nan

    out = out.drop(columns=["_t_ns", "ftime", "ntime"], errors="ignore").reset_index(drop=True)

    # === STRATÉGIE MEAN-REVERSION ===
    assez_volatil = out["atr_pct"] >= float(ATR_MIN_PCT)

    out["sig_long"] = (
        (out["rsi"] < 35.0)
        & (out["close"] < out["bb_lower"])
        & (out["vol_ratio"] < 3.0)
        & (out["close"] > out["ema200"])
        & assez_volatil
    ).fillna(False).astype(bool)

    out["sig_short"] = (
        (out["rsi"] > 65.0)
        & (out["close"] > out["bb_upper"])
        & (out["vol_ratio"] < 3.0)
        & (out["close"] < out["ema200"])
        & assez_volatil
    ).fillna(False).astype(bool)

    out["sig_tendance"] = out["sig_long"]
    out["sig_volume"] = False
    out["stop_long"] = out["close"] - float(STOP_ATR) * out["atr"]
    out["stop_short"] = out["close"] + float(STOP_ATR) * out["atr"]
    out["stop"] = np.select(
        [out["sig_short"], out["sig_long"]],
        [out["stop_short"], out["stop_long"]],
        default=np.nan,
    )
    return out
