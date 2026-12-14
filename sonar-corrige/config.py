import os

try:
    from zoneinfo import ZoneInfo
    FUSEAU = ZoneInfo("Europe/Paris")
except Exception:
    FUSEAU = None

# Timeframe : 4h (validé par l'explorateur — seule la 4h est rentable)
TIMEFRAME = os.environ.get("TIMEFRAME", "4h")
BOUGIE_SECONDES = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400}.get(TIMEFRAME, 14400)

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
# Un signal n'est accepté que dans les 30 minutes qui suivent la clôture de sa bougie
AGE_MAX_SECONDES = 30 * 60
WARMUP = 50

# Réglages de la stratégie gagnante (repli_tendance 4h, validée par l'explorateur)
STOP_ATR = 1.5
TP_ATR = 2.5

# Paramètres Nexus Validate
CONFIDENCE_MIN = 0.30
MAX_ATR_PCT_RISK = 6.0
MAX_STOP_DIST_PCT = 8.0

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
BASE_URL = os.environ.get("BINANCE_URL", "https://api.binance.com")
BASE_URL_SECOURS = "https://data-api.binance.vision"
FAPI_URL = os.environ.get("BINANCE_FAPI_URL", "https://fapi.binance.com")
TIMEOUT = 10