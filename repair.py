data_client_code = '''import json
import time
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from config import (
    ATR_MIN_PCT, BASE_URL, BOUGIE_SECONDES, FAPI_URL, NB_TOP, STABLES,
    SUFFIXES_EXCLUS, TELEGRAM_CHAT_ID, TELEGRAM_TOKEN, TIMEFRAME, TIMEOUT,
    VIP_WATCHLIST, VOLUME_MIN_USDT,
)

def http_json(url: str, data: Optional[bytes] = None, timeout: int = TIMEOUT) -> Any:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))

def envoyer_telegram(message: str) -> bool:
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        print("[Telegram non configuré]\\n" + message.replace("<b>", "").replace("</b>", ""))
        return True
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = urllib.parse.urlencode({"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "HTML"}).encode("utf-8")
    try:
        http_json(url, data=payload)
        return True
    except Exception as exc:
        print(f"⚠️ Envoi Telegram échoué : {exc}")
        return False

def get_symboles() -> List[str]:
    data = http_json(f"{BASE_URL}/api/v3/ticker/24hr")
    paires = [d for d in data if d["symbol"].endswith("USDT") and not d["symbol"].endswith(SUFFIXES_EXCLUS) and d["symbol"][:-4] not in STABLES and float(d["quoteVolume"]) >= VOLUME_MIN_USDT]
    top = sorted(paires, key=lambda x: float(x["priceChangePercent"]), reverse=True)[:NB_TOP]
    return sorted({d["symbol"] for d in top} | set(VIP_WATCHLIST))

def taux_eur() -> Optional[float]:
    try: return float(http_json(f"{BASE_URL}/api/v3/ticker/price?symbol=EURUSDT")["price"])
    except Exception: return None

def fetch_klines(symbol: str, interval: str = TIMEFRAME, limit: int = 100, start: Optional[float] = None, end: Optional[float] = None) -> pd.DataFrame:
    params: Dict[str, Any] = {"symbol": symbol, "interval": interval, "limit": limit}
    if start is not None: params["startTime"] = int(start)
    if end is not None: params["endTime"] = int(end)
    data = http_json(f"{BASE_URL}/api/v3/klines?" + urllib.parse.urlencode(params))
    cols = ["time", "open", "high", "low", "close", "volume", "ct", "qav", "nt", "tb", "tq", "i"]
    if not data: return pd.DataFrame(columns=cols)
    df = pd.DataFrame(data, columns=cols)
    for col in ["open", "high", "low", "close", "volume", "ct", "tb"]: df[col] = pd.to_numeric(df[col])
    df["time"] = pd.to_datetime(df["time"], unit="ms")
    return df

def fetch_funding_history(symbole: str, jours: int) -> Optional[pd.DataFrame]:
    fin = time.time() * 1000
    debut = fin - jours * 86400 * 1000
    lignes: List[Dict[str, Any]] = []
    while debut < fin:
        params = urllib.parse.urlencode({"symbol": symbole, "limit": 1000, "startTime": int(debut)})
        data = http_json(f"{FAPI_URL}/fapi/v1/fundingRate?" + params, timeout=15)
        if not data: break
        lignes.extend(data)
        debut = data[-1]["fundingTime"] + 1
        time.sleep(0.15)
    if not lignes: return None
    f = pd.DataFrame(lignes)
    f["ftime"] = pd.to_datetime(f["fundingTime"], unit="ms").astype("datetime64[ns]")
    f["funding"] = pd.to_numeric(f["fundingRate"])
    return f[["ftime", "funding"]].sort_values("ftime")

def fetch_fear_and_greed() -> Optional[pd.DataFrame]:
    data = http_json("https://api.alternative.me/fng/?limit=0&format=json", timeout=15).get("data", [])
    if not data: return None
    f = pd.DataFrame(data)
    f["ntime"] = (pd.to_datetime(pd.to_numeric(f["timestamp"]), unit="s") + pd.Timedelta(days=1)).astype("datetime64[ns]")
    f["fng"] = pd.to_numeric(f["value"])
    return f[["ntime", "fng"]].sort_values("ntime")

def ajouter_indicateurs(df: pd.DataFrame, funding_df: Optional[pd.DataFrame] = None, fng_df: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    df = df.copy().sort_values("time").reset_index(drop=True)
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
    tr = np.maximum(df["high"] - df["low"], np.maximum((df["high"] - prev_close).abs(), (df["low"] - prev_close).abs()))
    df["atr"] = tr.rolling(14).mean()
    df["atr_pct"] = (df["atr"] / df["close"].replace(0, np.nan)) * 100.0
    vol_moy20 = df["volume"].shift(1).rolling(20).mean()
    df["vol_ratio"] = df["volume"] / vol_moy20.replace(0, np.nan)
    df["buy_pressure"] = np.where(df["volume"] > 0, (df["tb"] / df["volume"].replace(0, np.nan)).clip(0.0, 1.0), 0.5)
    lookback_24 = max(1, (24 * 3600) // max(1, BOUGIE_SECONDES))
    df["chute24"] = df["close"] / df["close"].shift(lookback_24) - 1.0
    df["_t_ns"] = df["time"].astype("datetime64[ns]")
    if funding_df is not None and not funding_df.empty:
        df = pd.merge_asof(df.sort_values("_t_ns"), funding_df.sort_values("ftime"), left_on="_t_ns", right_on="ftime", direction="backward")
    else: df["funding"] = np.nan
    if fng_df is not None and not fng_df.empty:
        df = pd.merge_asof(df.sort_values("_t_ns"), fng_df.sort_values("ntime"), left_on="_t_ns", right_on="ntime", direction="backward")
    else: df["fng"] = np.nan
    df = df.drop(columns=["_t_ns", "ftime", "ntime"], errors="ignore")
    df["high_20"] = df["high"].rolling(20).max()
    df["low_20"] = df["low"].rolling(20).min()
    assez_volatil = df["atr_pct"] >= ATR_MIN_PCT
    df["sig_long"] = (df["close"] > df["high_20"].shift(1)) & (df["close"] > df["ema50"]) & (df["rsi"] > 50) & (df["rsi"] < 75) & assez_volatil
    df["sig_short"] = (df["close"] < df["low_20"].shift(1)) & (df["close"] < df["ema50"]) & (df["rsi"] < 50) & (df["rsi"] > 25) & assez_volatil
    df["sig_tendance"] = df["sig_long"]
    df["sig_volume"] = False
    df["stop"] = df["close"] - 1.5 * df["atr"]
    return df
'''

backtest_code = '''import time
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

from config import TIMEFRAME, WARMUP
from data_client import ajouter_indicateurs, fetch_fear_and_greed, fetch_funding_history, fetch_klines
from validator import CandidateSignal, MarketContext, VerifiedSignal, nexus_validate

def charger_historique(symbole: str, jours: int, interval: str = TIMEFRAME) -> pd.DataFrame:
    fin = time.time() * 1000
    debut = fin - jours * 86400 * 1000
    morceaux: List[pd.DataFrame] = []
    while debut < fin:
        df = fetch_klines(symbole, interval=interval, limit=1000, start=debut)
        if df.empty: break
        morceaux.append(df)
        debut = float(df["ct"].iloc[-1]) + 1.0
        time.sleep(0.15)
    if not morceaux: return pd.DataFrame()
    df = pd.concat(morceaux, ignore_index=True).drop_duplicates("time").reset_index(drop=True)
    return df[df["ct"] < fin].reset_index(drop=True)

def simuler_positions(df: pd.DataFrame, indices: List[int], types: List[str], frais: float, glissement: float, duree: int, direction: str, use_nexus: bool = True, rejection_stats: Optional[Dict[str, int]] = None) -> List[Dict[str, Any]]:
    if rejection_stats is None: rejection_stats = {}
    o, h, l, c = df["open"].to_numpy(), df["high"].to_numpy(), df["low"].to_numpy(), df["close"].to_numpy()
    ct_arr = df["ct"].to_numpy()
    atrs = df["atr"].to_numpy()
    n = len(df)
    trades = []
    libre_a = 0

    for idx_i, type_ in zip(indices, types):
        if idx_i < libre_a or idx_i < WARMUP: continue
        e = idx_i + 1
        if e >= n or np.isnan(atrs[idx_i]): continue

        signal_close = float(c[idx_i])
        atr_val = float(atrs[idx_i])
        dist_stop = 1.5 * atr_val
        if dist_stop <= 0: continue
            
        validator_stop = signal_close + dist_stop if direction == "SHORT" else signal_close - dist_stop

        if use_nexus:
            sub_df = df.iloc[: idx_i + 1]
            cand = CandidateSignal(symbole=str(df.iloc[idx_i].get("symbole", "ASSET")), direction=direction, source_type=type_, entry_price=signal_close, stop_price=validator_stop, timestamp=df["time"].iloc[idx_i])
            ctx = MarketContext(symbole=cand.symbole, df=sub_df, now_ms=float(ct_arr[idx_i]))
            result = nexus_validate(cand, ctx)
            if not isinstance(result, VerifiedSignal):
                key = str(result)
                rejection_stats[key] = rejection_stats.get(key, 0) + 1
                continue
            rejection_stats["VALIDATED"] = rejection_stats.get("VALIDATED", 0) + 1

        if direction == "SHORT":
            entree = float(o[e]) * (1.0 - glissement)
            stop_price = entree + dist_stop
            tp_price = entree - 2.5 * atr_val
            sortie, raison, j_sortie = None, "temps", None
            dernier = min(e + duree, n) - 1
            for j in range(e, dernier + 1):
                if float(h[j]) >= stop_price:
                    sortie, raison, j_sortie = max(stop_price, float(o[j])) * (1.0 + glissement), "stop", j; break
                if float(l[j]) <= tp_price:
                    sortie, raison, j_sortie = min(tp_price, float(o[j])) * (1.0 + glissement), "tp", j; break
            if sortie is None: sortie, j_sortie = float(c[dernier]) * (1.0 + glissement), dernier
            rendement = ((entree - sortie) / entree) - 2.0 * frais
        else:
            entree = float(o[e]) * (1.0 + glissement)
            stop_price = entree - dist_stop
            tp_price = entree + 2.5 * atr_val
            sortie, raison, j_sortie = None, "temps", None
            dernier = min(e + duree, n) - 1
            for j in range(e, dernier + 1):
                if float(l[j]) <= stop_price:
                    sortie, raison, j_sortie = min(stop_price, float(o[j])) * (1.0 - glissement), "stop", j; break
                if float(h[j]) >= tp_price:
                    sortie, raison, j_sortie = max(tp_price, float(o[j])) * (1.0 - glissement), "tp", j; break
            if sortie is None: sortie, j_sortie = float(c[dernier]) * (1.0 - glissement), dernier
            rendement = (sortie / entree) - 1.0 - 2.0 * frais

        trades.append({"date": df["time"].iloc[e], "type": type_, "direction": direction, "entree": entree, "sortie": sortie, "raison": raison, "rendement": rendement})
        libre_a = j_sortie + 1

    return trades

def resume_stats(rend: List[float]) -> Optional[Dict[str, float]]:
    arr = np.array(rend, dtype=float)
    if arr.size == 0: return None
    gains, pertes = arr[arr > 0].sum(), -arr[arr < 0].sum()
    cumul = np.cumsum(arr)
    dd = (cumul - np.maximum.accumulate(np.maximum(cumul, 0.0))).min()
    t_stat = arr.mean() / (arr.std(ddof=1) / np.sqrt(len(arr))) if len(arr) > 2 and arr.std() > 0 else 0.0
    return {"n": float(len(arr)), "gagnants": float((arr > 0).mean() * 100.0), "moyen": float(arr.mean() * 100.0), "median": float(np.median(arr) * 100.0), "total": float(arr.sum() * 100.0), "pf": float(gains / pertes) if pertes > 0 else float("inf"), "dd": float(dd * 100.0), "t": float(t_stat)}

def run_backtest(jours: int, symboles: List[str], frais_pct: float, glis_pct: float, duree: int) -> None:
    frais, glis = frais_pct / 100.0, glis_pct / 100.0
    tous_nexus, tous_brut = [], []

    for s in symboles:
        df = charger_historique(s, jours, interval=TIMEFRAME)
        if len(df) < 250: continue
        df = ajouter_indicateurs(df)
        df["symbole"] = s
        n = len(df)
        
        idx_long = [i for i in range(WARMUP, n - 1) if df["sig_long"].iloc[i]]
        idx_short = [i for i in range(WARMUP, n - 1) if df["sig_short"].iloc[i]]
        
        stats_symbole = {}
        t_nx_long = simuler_positions(df, idx_long, ["long"]*len(idx_long), frais, glis, duree, "LONG", use_nexus=True, rejection_stats=stats_symbole)
        t_br_long = simuler_positions(df, idx_long, ["long"]*len(idx_long), frais, glis, duree, "LONG", use_nexus=False)
        t_nx_short = simuler_positions(df, idx_short, ["short"]*len(idx_short), frais, glis, duree, "SHORT", use_nexus=True, rejection_stats=stats_symbole)
        t_br_short = simuler_positions(df, idx_short, ["short"]*len(idx_short), frais, glis, duree, "SHORT", use_nexus=False)

        for item in t_nx_long + t_nx_short: item["symbole"] = s
        tous_nexus.extend(t_nx_long + t_nx_short)
        tous_brut.extend(t_br_long + t_br_short)
        
        print(f"{s:<10} {len(df)} bougies | Nexus: {len(t_nx_long + t_nx_short)} trades (brut: {len(t_br_long + t_br_short)}) | Stats: {stats_symbole}")

    def ligne(label: str, r: Optional[Dict[str, float]]) -> None:
        if r is None: 
            print(f"{label:<26} aucun trade")
            return
        print(f"{label:<26} {int(r['n']):>5} trades | gagnants {r['gagnants']:>4.0f} % | moyen {r['moyen']:>+6.2f} % | PF {r['pf']:>4.2f} | DD {r['dd']:>+7.1f} % | t={r['t']:+.1f}")

    print(f"\\n===== BACKTEST NEXUS SONAR - BIDIRECTIONNEL ({jours}j, {TIMEFRAME}) =====")
    ligne("Validés Nexus", resume_stats([x["rendement"] for x in tous_nexus]))
    ligne("Signaux bruts", resume_stats([x["rendement"] for x in tous_brut]))
    
    if tous_nexus:
        pd.DataFrame(tous_nexus).to_csv("trades_nexus_backtest.csv", index=False)
        print("\\nExport : trades_nexus_backtest.csv")
'''

with open("data_client.py", "w", encoding="utf-8") as f:
    f.write(data_client_code)
with open("backtest_labo.py", "w", encoding="utf-8") as f:
    f.write(backtest_code)

print("✅ Les fichiers data_client.py et backtest_labo.py ont été écrits avec succès !")