import os

try:
    from zoneinfo import ZoneInfo
    FUSEAU = ZoneInfo("Europe/Paris")
except Exception:
    FUSEAU = None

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