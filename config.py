import math
import os
from typing import Dict
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

try:
    FUSEAU: ZoneInfo | None = ZoneInfo("Europe/Paris")
except ZoneInfoNotFoundError:
    FUSEAU = None

INTERVAL_SECONDES: Dict[str, int] = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "1h": 3600,
    "4h": 14400,
    "1d": 86400,
}


def _env_str(name: str, default: str) -> str:
    raw = os.environ.get(name)
    if raw is None:
        return default
    cleaned = raw.strip()
    return cleaned if cleaned else default


def _env_int(name: str, default: int, *, minimum: int = 1) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = int(raw.strip())
    except (TypeError, ValueError):
        return default
    return value if value >= minimum else default


def _env_float(name: str, default: float, *, minimum: float = 0.0, allow_zero: bool = True) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        value = float(raw.strip())
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value):
        return default
    if value < minimum or (not allow_zero and value == 0.0):
        return default
    return value


# Timeframe : 4h (validé par l'explorateur — seule la 4h est rentable)
_raw_tf = _env_str("TIMEFRAME", "4h").lower()
TIMEFRAME = _raw_tf if _raw_tf in INTERVAL_SECONDES else "4h"
BOUGIE_SECONDES = INTERVAL_SECONDES[TIMEFRAME]

NB_TOP = _env_int("NB_TOP", 50, minimum=1)
VOLUME_MIN_USDT = _env_float("VOLUME_MIN_USDT", 10_000_000.0, minimum=0.0)

VIP_WATCHLIST = [
    "BTCUSDT",
    "ETHUSDT",
    "ALGOUSDT",
    "NEARUSDT",
    "ZECUSDT",
    "SOLUSDT",
    "XRPUSDT",
]
SYMBOLES_DEFAUT = VIP_WATCHLIST + [
    "BNBUSDT",
    "ADAUSDT",
    "DOGEUSDT",
    "AVAXUSDT",
    "LINKUSDT",
]
SUFFIXES_EXCLUS = ("UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT")
STABLES = {
    "USDC", "FDUSD", "TUSD", "USDP", "USD1", "RLUSD", "BUSD", "DAI", "USDE", "XUSD",
    "PYUSD", "BFUSD", "USDS", "UST", "AEUR", "EUR", "EURI", "EURC", "GBP", "USDG", "U",
}

ATR_MIN_PCT = _env_float("ATR_MIN_PCT", 0.08, minimum=0.0)
AGE_MAX_SECONDES = _env_int("AGE_MAX_SECONDES", 4 * 3600, minimum=1)  # 4h en secondes
WARMUP = _env_int("WARMUP", 50, minimum=1)

# Réglages de la stratégie gagnante (repli_tendance 4h, validée par l'explorateur)
STOP_ATR = _env_float("STOP_ATR", 1.5, minimum=0.0, allow_zero=False)
TP_ATR = _env_float("TP_ATR", 2.5, minimum=0.0, allow_zero=False)

# Paramètres Nexus Validate
CONFIDENCE_MIN = _env_float("CONFIDENCE_MIN", 0.30, minimum=0.0)
MAX_ATR_PCT_RISK = _env_float("MAX_ATR_PCT_RISK", 6.0, minimum=0.0, allow_zero=False)
MAX_STOP_DIST_PCT = _env_float("MAX_STOP_DIST_PCT", 8.0, minimum=0.0, allow_zero=False)

TELEGRAM_TOKEN = _env_str("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = _env_str("TELEGRAM_CHAT_ID", "")
BASE_URL = _env_str("BINANCE_URL", "https://api.binance.com").rstrip("/")
BASE_URL_SECOURS = _env_str("BINANCE_BACKUP_URL", "https://data-api.binance.vision").rstrip("/")
FAPI_URL = _env_str("BINANCE_FAPI_URL", "https://fapi.binance.com").rstrip("/")
TIMEOUT = _env_float("HTTP_TIMEOUT", 10.0, minimum=0.5, allow_zero=False)
