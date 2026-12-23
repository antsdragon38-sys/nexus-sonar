from __future__ import annotations

import logging
import os
from typing import Dict, List, Set, Tuple

try:
    from zoneinfo import ZoneInfo

    FUSEAU: ZoneInfo | None = ZoneInfo("Europe/Paris")
except Exception:
    FUSEAU = None

logger = logging.getLogger("nexus.config")


def _parse_str_env(name: str, default: str, allowed: Tuple[str, ...] | None = None) -> str:
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip()
    if not value:
        return default
    if allowed is not None and value not in allowed:
        logger.warning(
            "Valeur invalide pour %s=%r (attendu %s), repli sur %r",
            name,
            value,
            allowed,
            default,
        )
        return default
    return value


def _parse_int_env(
    name: str,
    default: int,
    min_value: int | None = None,
    max_value: int | None = None,
) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw.strip())
    except ValueError:
        logger.warning("Entier invalide pour %s=%r, repli sur %d", name, raw, default)
        return default
    if min_value is not None and value < min_value:
        logger.warning("%s=%d < min (%d), repli sur %d", name, value, min_value, default)
        return default
    if max_value is not None and value > max_value:
        logger.warning("%s=%d > max (%d), repli sur %d", name, value, max_value, default)
        return default
    return value


def _parse_float_env(
    name: str,
    default: float,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw.strip())
    except ValueError:
        logger.warning("Flottant invalide pour %s=%r, repli sur %.4f", name, raw, default)
        return default
    if value != value or value in (float("inf"), float("-inf")):
        logger.warning("Valeur non finie pour %s=%r, repli sur %.4f", name, raw, default)
        return default
    if min_value is not None and value < min_value:
        logger.warning("%s=%.4f < min (%.4f), repli sur %.4f", name, value, min_value, default)
        return default
    if max_value is not None and value > max_value:
        logger.warning("%s=%.4f > max (%.4f), repli sur %.4f", name, value, max_value, default)
        return default
    return value


def _parse_symbols_env(name: str, fallback: List[str]) -> List[str]:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return list(dict.fromkeys(fallback))
    cleaned: List[str] = []
    for part in raw.split(","):
        sym = "".join(ch for ch in part.upper().strip() if ch.isalnum())
        if sym and sym not in cleaned:
            cleaned.append(sym)
    return cleaned if cleaned else list(dict.fromkeys(fallback))


TIMEFRAME_SECONDS: Dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
    "4h": 14400,
    "1d": 86400,
}

TIMEFRAME: str = _parse_str_env("TIMEFRAME", "4h", allowed=tuple(TIMEFRAME_SECONDS.keys()))
BOUGIE_SECONDES: int = TIMEFRAME_SECONDS[TIMEFRAME]

NB_TOP: int = _parse_int_env("NB_TOP", 50, min_value=1, max_value=500)
VOLUME_MIN_USDT: float = _parse_float_env("VOLUME_MIN_USDT", 10_000_000.0, min_value=0.0)

VIP_WATCHLIST: List[str] = list(
    dict.fromkeys(
        [
            "BTCUSDT",
            "ETHUSDT",
            "ALGOUSDT",
            "NEARUSDT",
            "ZECUSDT",
            "SOLUSDT",
            "XRPUSDT",
        ]
    )
)

_FALLBACK_SYMBOLES_DEFAUT: List[str] = list(
    dict.fromkeys(
        VIP_WATCHLIST
        + [
            "BNBUSDT",
            "ADAUSDT",
            "DOGEUSDT",
            "AVAXUSDT",
            "LINKUSDT",
        ]
    )
)
SYMBOLES_DEFAUT: List[str] = _parse_symbols_env("SYMBOLES_DEFAUT", _FALLBACK_SYMBOLES_DEFAUT)

SUFFIXES_EXCLUS: Tuple[str, ...] = ("UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT")
STABLES: Set[str] = {
    "USDC",
    "FDUSD",
    "TUSD",
    "USDP",
    "USD1",
    "RLUSD",
    "BUSD",
    "DAI",
    "USDE",
    "XUSD",
    "PYUSD",
    "BFUSD",
    "USDS",
    "UST",
    "AEUR",
    "EUR",
    "EURI",
    "EURC",
    "GBP",
    "USDG",
    "U",
}

ATR_MIN_PCT: float = _parse_float_env("ATR_MIN_PCT", 0.08, min_value=0.0)
# Un signal n'est accepté que dans les 30 minutes qui suivent la clôture de sa bougie
AGE_MAX_SECONDES: int = _parse_int_env("AGE_MAX_SECONDES", 30 * 60, min_value=1)
WARMUP: int = _parse_int_env("WARMUP", 50, min_value=1)

# Durée maximale d'une position, en bougies (utilisée par le backtest ET affichée dans l'alerte)
DUREE_MAX_BOUGIES: int = _parse_int_env("DUREE_MAX_BOUGIES", 12, min_value=1)
PAUSE_SCAN_SECONDES: int = _parse_int_env("PAUSE_SCAN_SECONDES", 300, min_value=5)

# Univers scanné : "volume" (les plus liquides, par défaut) ou "hausse" (plus fortes hausses du jour)
CLASSEMENT_UNIVERS: str = _parse_str_env(
    "CLASSEMENT_UNIVERS", "volume", allowed=("volume", "hausse")
)

# Produits qui ne sont pas de vraies cryptos (actions tokenisées, or, stablecoin) : exclus du scan
EXCLUS_BASES: Set[str] = {
    "XAUT",
    "PAXG",
    "RWUSD",
    "NVDAB",
    "MSTRB",
    "CRCLB",
    "SNDKB",
    "SOXLB",
    "SOXSB",
    "SPCXB",
}

# Stop et objectif en multiples d'ATR (stratégie en ligne : Bollinger + RSI, à valider par backtest)
STOP_ATR: float = _parse_float_env("STOP_ATR", 1.5, min_value=0.05, max_value=20.0)
TP_ATR: float = _parse_float_env("TP_ATR", 2.5, min_value=0.05, max_value=50.0)

# Paramètres Nexus Validate
CONFIDENCE_MIN: float = _parse_float_env("CONFIDENCE_MIN", 0.30, min_value=0.0, max_value=1.0)
MAX_ATR_PCT_RISK: float = _parse_float_env("MAX_ATR_PCT_RISK", 6.0, min_value=0.1, max_value=100.0)
MAX_STOP_DIST_PCT: float = _parse_float_env("MAX_STOP_DIST_PCT", 8.0, min_value=0.1, max_value=100.0)

TELEGRAM_TOKEN: str = os.environ.get("TELEGRAM_TOKEN", "").strip()
TELEGRAM_CHAT_ID: str = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
BASE_URL: str = _parse_str_env("BINANCE_URL", "https://data-api.binance.vision").rstrip("/")
BASE_URL_SECOURS: str = _parse_str_env(
    "BINANCE_BACKUP_URL", "https://data-api.binance.vision"
).rstrip("/")
FAPI_URL: str = _parse_str_env("BINANCE_FAPI_URL", "https://fapi.binance.com").rstrip("/")
TIMEOUT: int = _parse_int_env("BINANCE_TIMEOUT", 10, min_value=1, max_value=120)
