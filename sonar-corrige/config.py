import os

try:
    from zoneinfo import ZoneInfo
    FUSEAU = ZoneInfo("Europe/Paris")
except Exception:
    FUSEAU = None

# Timeframe des bougies analysées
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

# Durée maximale d'une position, en bougies (utilisée par le backtest ET affichée dans l'alerte)
DUREE_MAX_BOUGIES = 12
PAUSE_SCAN_SECONDES = 300

# Univers scanné : "volume" (les plus liquides, par défaut) ou "hausse" (plus fortes hausses du jour)
CLASSEMENT_UNIVERS = os.environ.get("CLASSEMENT_UNIVERS", "volume")
# Produits qui ne sont pas de vraies cryptos (actions tokenisées, or, stablecoin) : exclus du scan
EXCLUS_BASES = {
    "XAUT", "PAXG", "RWUSD",
    "NVDAB", "MSTRB", "CRCLB", "SNDKB", "SOXLB", "SOXSB", "SPCXB",
}

# Stop et objectif en multiples d'ATR (stratégie en ligne : Bollinger + RSI, à valider par backtest)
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