from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
from typing import Any
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET

from flask import Flask, Response, jsonify, send_from_directory

BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_FILE = BASE_DIR / "dashboard.html"


def _env_float(name: str, default: float, min_val: float | None = None) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        val = default
    else:
        try:
            val = float(raw.strip())
        except ValueError:
            val = default
    if min_val is not None:
        val = max(min_val, val)
    return val


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


BINANCE_URL = os.getenv("BINANCE_URL", "https://data-api.binance.vision").rstrip("/")
SONAR_AUTO_SCAN = _env_bool("SONAR_AUTO_SCAN", True)
SONAR_INTERVAL_SEC = _env_float("SONAR_INTERVAL_SEC", 35.0, min_val=10.0)
SONAR_TIMEFRAME = (os.getenv("SONAR_TIMEFRAME", "15m") or "15m").strip()
SONAR_VOL_RATIO_MIN = _env_float("SONAR_VOL_RATIO_MIN", 1.8, min_val=0.0)
SONAR_RANGE_MAX_PCT = _env_float("SONAR_RANGE_MAX_PCT", 4.5, min_val=0.0)
SONAR_ECLOSION_PREVIEW = _env_bool("SONAR_ECLOSION_PREVIEW", False)
_SYMBOL_COOLDOWN_SEC = _env_float("SONAR_SYMBOL_COOLDOWN_SEC", 900.0, min_val=60.0)
_ALERT_COOLDOWN_SEC = _env_float("SONAR_ALERT_COOLDOWN_SEC", 120.0, min_val=30.0)

# Seuils d'avertissement majeur (haute conviction, anti-FOMO)
MAJOR_VOL_RATIO_MIN = _env_float("SONAR_MAJOR_VOL_RATIO_MIN", 2.5, min_val=0.0)
MAJOR_DELTA_MIN_PCT = _env_float("SONAR_MAJOR_DELTA_MIN_PCT", 1.2, min_val=0.0)
MAJOR_RANGE_MAX_PCT = _env_float("SONAR_MAJOR_RANGE_MAX_PCT", 5.5, min_val=0.0)
MAJOR_SCORE_MIN = _env_float("SONAR_MAJOR_SCORE_MIN", 75.0, min_val=0.0)
MAJOR_NEWS_SENT_MIN = _env_float("SONAR_MAJOR_NEWS_SENT_MIN", -0.15)
MAJOR_COOLDOWN_SEC = _env_float("SONAR_MAJOR_COOLDOWN_SEC", 1800.0, min_val=300.0)

SONAR_NEWS_ENABLED = _env_bool("SONAR_NEWS_ENABLED", True)
SONAR_NEWS_CACHE_SEC = _env_float("SONAR_NEWS_CACHE_SEC", 300.0, min_val=60.0)
SONAR_NEWS_429_COOLDOWN_SEC = _env_float("SONAR_NEWS_429_COOLDOWN_SEC", 3600.0, min_val=300.0)
SONAR_CALM_VOL_THRESHOLD = _env_float("SONAR_CALM_VOL_THRESHOLD", 0.6, min_val=0.0)
SONAR_CALM_SCORE_CAP = _env_float("SONAR_CALM_SCORE_CAP", 35.0, min_val=0.0)

DEFAULT_NEWS_FEEDS = [
    "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "https://cointelegraph.com/rss",
    "https://decrypt.co/feed",
    "https://www.dlnews.com/arc/outboundfeeds/rss/",
    "https://blockworks.co/feed",
]
NEWS_FEEDS = [
    u.strip()
    for u in os.getenv("SONAR_NEWS_FEEDS", ",".join(DEFAULT_NEWS_FEEDS)).split(",")
    if u.strip()
]

USER_AGENTS = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/537.15",
    "nexus-sonar-rss/1.3 (+https://mon-sonar-1.onrender.com)",
]

DEFAULT_SYMBOLS = ["BTCUSDT", "ETHUSDT", "SOLUSDT"]


def parse_symbols(raw: str | None) -> list[str]:
    if not raw:
        return list(DEFAULT_SYMBOLS)
    cleaned: list[str] = []
    for item in raw.split(","):
        sym = "".join(ch for ch in item.upper().strip() if ch.isalnum())
        if sym and sym not in cleaned:
            cleaned.append(sym)
    return cleaned or list(DEFAULT_SYMBOLS)


SONAR_SYMBOLS = parse_symbols(os.getenv("SONAR_SYMBOLS"))

_STATE_LOCK = threading.Lock()
_SYMBOL_COOLDOWNS: dict[str, float] = {}
_FEED_COOLDOWNS: dict[str, float] = {}
_LAST_WARN_TS: dict[str, float] = {}
_LAST_ALERT_STATE: dict[str, tuple[str, float]] = {}
_LAST_MAJOR_ALERT: dict[str, tuple[str, float]] = {}
_NEWS_CACHE: dict[str, Any] = {"ts": 0.0, "items": [], "sentiment": 0.0, "sources_ok": 0}
_STARTUP_LOGGED = False

ETAT: dict[str, Any] = {
    "scan_status": "Initialisation",
    "regime": "NEUTRE",
    "score_norm": None,
    "score_global": None,
    "age_sec": None,
    "last_scan_ts": None,
    "snapshot": {
        "status": "Initialisation",
        "symbol": SONAR_SYMBOLS[0],
        "timeframe": SONAR_TIMEFRAME,
        "regime": "NEUTRE",
        "score_norm": None,
        "score_global": None,
        "age_sec": None,
        "last_scan_ts": None,
    },
    "eclosion": {},
    "eclosions": [],
    "major_alerts": [],
    "major_alert_active": None,
    "news_items": [],
    "news_sentiment": 0.0,
    "news_sources_ok": 0,
    "logs": [],
    "marche": [],
}

POSITIVE_WORDS = {
    "approval", "approved", "etf", "adoption", "surge", "rally", "bullish", "inflow",
    "inflows", "launch", "launches", "partnership", "upgrade", "record", "accumulate",
    "buy", "buying", "gain", "gains", "cut", "rate cut", "stimulus", "institutional",
}
NEGATIVE_WORDS = {
    "hack", "hacked", "exploit", "exploited", "lawsuit", "sec", "ban", "banned",
    "crackdown", "outflow", "outflows", "dump", "crash", "bearish", "fraud", "insolvency",
    "liquidation", "liquidations", "halt", "paused", "fine", "fined", "delay", "theft",
    "stolen", "drain", "drained", "probe", "probes", "subpoena", "investigation",
}
HIGH_RISK_WORDS = {
    "hack", "hacked", "exploit", "exploited", "insolvency", "halt", "paused", "ban",
    "banned", "theft", "stolen", "drain", "drained", "probe", "probes", "subpoena",
    "investigation", "bankruptcy",
}


def append_log(message: str) -> None:
    stamp = time.strftime("%H:%M:%S UTC", time.gmtime())
    line = f"[{stamp}] {message}"
    with _STATE_LOCK:
        logs = ETAT.setdefault("logs", [])
        logs.append(line)
        if len(logs) > 200:
            del logs[:-200]


def throttled_warning(key: str, message: str, min_interval_sec: float = 300.0) -> None:
    now = time.time()
    with _STATE_LOCK:
        prev = _LAST_WARN_TS.get(key, 0.0)
        if (now - prev) < min_interval_sec:
            return
        _LAST_WARN_TS[key] = now
    append_log(f"WARN {message}")


def should_emit_alert(symbol: str, phase: str, now_ts: float | None = None) -> bool:
    now = time.time() if now_ts is None else now_ts
    sym = (symbol or "").upper().strip()
    ph = (phase or "NEUTRE").upper().strip()
    if not sym or ph == "NEUTRE":
        return False

    with _STATE_LOCK:
        prev = _LAST_ALERT_STATE.get(sym)
        if prev is None:
            _LAST_ALERT_STATE[sym] = (ph, now)
            return True
        prev_phase, prev_ts = prev
        if ph != prev_phase or (now - prev_ts) >= _ALERT_COOLDOWN_SEC:
            _LAST_ALERT_STATE[sym] = (ph, now)
            return True
        return False


def should_emit_major_alert(symbol: str, major_type: str, now_ts: float | None = None) -> bool:
    now = time.time() if now_ts is None else now_ts
    sym = (symbol or "").upper().strip()
    mtype = (major_type or "").upper().strip()
    if not sym or not mtype:
        return False
    key = f"{sym}:{mtype}"
    with _STATE_LOCK:
        prev = _LAST_MAJOR_ALERT.get(key)
        if prev is None or (now - prev[1]) >= MAJOR_COOLDOWN_SEC:
            _LAST_MAJOR_ALERT[key] = (mtype, now)
            return True
        return False


def _parse_pub_date(raw: str) -> float:
    if not raw:
        return time.time()
    text = raw.strip()
    try:
        dt = parsedate_to_datetime(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except (TypeError, ValueError):
        pass
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return time.time()


def _extract_symbols_from_text(text: str) -> list[str]:
    low = text.lower()
    found: list[str] = []
    mapping = {
        "BTCUSDT": ("bitcoin", "btc"),
        "ETHUSDT": ("ethereum", "eth"),
        "SOLUSDT": ("solana", "sol"),
        "BNBUSDT": ("bnb", "binance coin"),
        "XRPUSDT": ("xrp", "ripple"),
    }
    for sym, tokens in mapping.items():
        if any(re.search(rf"\b{re.escape(tok)}\b", low) for tok in tokens):
            found.append(sym)
    return found or ["GLOBAL"]


def _score_headline(title: str) -> tuple[float, str]:
    low = title.lower()
    pos = sum(1 for w in POSITIVE_WORDS if re.search(rf"\b{re.escape(w)}\b", low))
    neg = sum(1 for w in NEGATIVE_WORDS if re.search(rf"\b{re.escape(w)}\b", low))
    risk = (
        "NEWS_CRITICAL"
        if any(re.search(rf"\b{re.escape(w)}\b", low) for w in HIGH_RISK_WORDS)
        else "OK"
    )
    if risk == "NEWS_CRITICAL" and neg == 0:
        neg = 1
    if pos == 0 and neg == 0:
        return 0.0, risk
    raw = (pos - neg) / float(pos + neg)
    return round(max(-1.0, min(1.0, raw)), 3), risk


def _parse_feed_xml(xml_bytes: bytes, source_url: str) -> list[dict[str, Any]]:
    source_name = source_url.split("/")[2] if "://" in source_url else source_url
    text_probe = xml_bytes.lstrip()[:256].decode("utf-8", errors="ignore").lower()
    if text_probe.startswith("<!doctype html") or "<html" in text_probe:
        raise ValueError("Réponse HTML reçue au lieu d'un flux RSS/Atom")

    root = ET.fromstring(xml_bytes)
    entries: list[dict[str, Any]] = []

    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        if not title:
            continue
        ts = _parse_pub_date(pub)
        sentiment, risk = _score_headline(title)
        uid = hashlib.sha1(f"{title}|{link}".encode("utf-8")).hexdigest()[:12]
        entries.append(
            {
                "id": uid,
                "source": source_name,
                "title": title,
                "url": link,
                "published_ts": ts,
                "published_utc": time.strftime("%H:%M UTC", time.gmtime(ts)),
                "symbols": _extract_symbols_from_text(title),
                "sentiment": sentiment,
                "risk": risk,
            }
        )

    if entries:
        return entries

    atom_ns = {"a": "http://www.w3.org/2005/Atom"}
    for entry in root.findall(".//a:entry", atom_ns):
        title = (entry.findtext("a:title", default="", namespaces=atom_ns) or "").strip()
        updated = (
            entry.findtext("a:updated", default="", namespaces=atom_ns)
            or entry.findtext("a:published", default="", namespaces=atom_ns)
            or ""
        ).strip()
        link_el = entry.find("a:link", atom_ns)
        link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
        if not title:
            continue
        ts = _parse_pub_date(updated)
        sentiment, risk = _score_headline(title)
        uid = hashlib.sha1(f"{title}|{link}".encode("utf-8")).hexdigest()[:12]
        entries.append(
            {
                "id": uid,
                "source": source_name,
                "title": title,
                "url": link,
                "published_ts": ts,
                "published_utc": time.strftime("%H:%M UTC", time.gmtime(ts)),
                "symbols": _extract_symbols_from_text(title),
                "sentiment": sentiment,
                "risk": risk,
            }
        )
    return entries


def _fetch_single_feed(
    idx: int,
    feed_url: str,
) -> tuple[str, list[dict[str, Any]] | None, int | None, str | None]:
    ua = USER_AGENTS[idx % len(USER_AGENTS)]
    req = urllib.request.Request(
        feed_url,
        headers={
            "User-Agent": ua,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=4) as resp:
            body = resp.read()
        parsed = _parse_feed_xml(body, feed_url)
        return feed_url, parsed, None, None
    except urllib.error.HTTPError as exc:
        return feed_url, None, exc.code, f"HTTP {exc.code}"
    except (urllib.error.URLError, TimeoutError, ET.ParseError, ValueError, UnicodeDecodeError) as exc:
        return feed_url, None, None, str(exc)


def fetch_news_bundle(force: bool = False) -> tuple[list[dict[str, Any]], float, int]:
    if not SONAR_NEWS_ENABLED:
        return [], 0.0, 0

    now = time.time()
    with _STATE_LOCK:
        if not force and (now - float(_NEWS_CACHE.get("ts", 0.0))) < SONAR_NEWS_CACHE_SEC:
            return (
                list(_NEWS_CACHE.get("items") or []),
                float(_NEWS_CACHE.get("sentiment") or 0.0),
                int(_NEWS_CACHE.get("sources_ok") or 0),
            )

    eligible: list[tuple[int, str]] = []
    with _STATE_LOCK:
        for idx, feed_url in enumerate(NEWS_FEEDS):
            if now >= _FEED_COOLDOWNS.get(feed_url, 0.0):
                eligible.append((idx, feed_url))

    dedup: dict[str, dict[str, Any]] = {}
    sources_ok = 0

    if eligible:
        max_workers = min(4, len(eligible))
        with ThreadPoolExecutor(max_workers=max_workers) as pool:
            futures = [pool.submit(_fetch_single_feed, idx, url) for idx, url in eligible]
            for fut in as_completed(futures):
                feed_url, parsed, http_code, err = fut.result()
                feed_key = hashlib.md5(feed_url.encode()).hexdigest()[:8]
                if parsed is not None:
                    sources_ok += 1
                    for item in parsed:
                        key = re.sub(r"[^a-z0-9]+", "", item["title"].lower())[:80]
                        if key and key not in dedup:
                            dedup[key] = item
                    continue
                if http_code == 429:
                    with _STATE_LOCK:
                        _FEED_COOLDOWNS[feed_url] = now + SONAR_NEWS_429_COOLDOWN_SEC
                    throttled_warning(
                        f"news429_{feed_key}",
                        f"Flux presse 429 ({feed_url}) — backoff {int(SONAR_NEWS_429_COOLDOWN_SEC)}s",
                        min_interval_sec=SONAR_NEWS_429_COOLDOWN_SEC,
                    )
                else:
                    throttled_warning(
                        f"news_{feed_key}",
                        f"Flux presse indisponible ({feed_url}): {err}",
                        min_interval_sec=900.0,
                    )

    items = sorted(dedup.values(), key=lambda x: float(x.get("published_ts", 0.0)), reverse=True)[:30]
    if items:
        recent = items[:15]
        weights = [
            1.0 / (1.0 + max(0.1, (now - float(it.get("published_ts", now))) / 3600.0) / 6.0)
            for it in recent
        ]
        denom = sum(weights)
        weighted = sum(float(it.get("sentiment", 0.0)) * w for it, w in zip(recent, weights))
        sentiment = round(weighted / denom, 4) if denom else 0.0
    else:
        with _STATE_LOCK:
            cached_items = list(_NEWS_CACHE.get("items") or [])
            cached_sent = float(_NEWS_CACHE.get("sentiment") or 0.0)
        if cached_items:
            return cached_items, cached_sent, 0
        sentiment = 0.0

    with _STATE_LOCK:
        _NEWS_CACHE["ts"] = now
        _NEWS_CACHE["items"] = items
        _NEWS_CACHE["sentiment"] = sentiment
        _NEWS_CACHE["sources_ok"] = sources_ok

    return items, sentiment, sources_ok


def fetch_klines(symbol: str, interval: str = "15m", limit: int = 40) -> list[dict[str, float]]:
    now = time.time()
    with _STATE_LOCK:
        cooldown_until = _SYMBOL_COOLDOWNS.get(symbol, 0.0)
        if now < cooldown_until:
            return []

    url = f"{BINANCE_URL}/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
    req = urllib.request.Request(url, headers={"User-Agent": "nexus-sonar/1.3"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code == 400:
            with _STATE_LOCK:
                _SYMBOL_COOLDOWNS[symbol] = now + _SYMBOL_COOLDOWN_SEC
            throttled_warning(
                f"400_{symbol}",
                f"Binance HTTP 400 sur {symbol} (cooldown {int(_SYMBOL_COOLDOWN_SEC)}s)",
                min_interval_sec=_SYMBOL_COOLDOWN_SEC,
            )
            return []
        throttled_warning(f"http_{symbol}_{exc.code}", f"Binance HTTP {exc.code} sur {symbol}", 120.0)
        return []
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        throttled_warning(f"net_{symbol}", f"Erreur réseau Binance sur {symbol}: {exc}", 120.0)
        return []

    candles: list[dict[str, float]] = []
    if not isinstance(raw, list):
        return candles
    for row in raw:
        if not isinstance(row, list) or len(row) < 6:
            continue
        try:
            candles.append(
                {
                    "open": float(row[1]),
                    "high": float(row[2]),
                    "low": float(row[3]),
                    "close": float(row[4]),
                    "volume": float(row[5]),
                }
            )
        except (TypeError, ValueError):
            continue
    return candles


def analyze_symbol(
    symbol: str,
    candles: list[dict[str, float]],
    news_items: list[dict[str, Any]],
    global_news_sentiment: float,
    now_ts: float | None = None,
) -> dict[str, Any]:
    now = time.time() if now_ts is None else now_ts
    closes = [c["close"] for c in candles]
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]
    vols = [c["volume"] for c in candles]

    last_close = closes[-1]
    prev_close = closes[-2] if len(closes) >= 2 else last_close
    prev2_close = closes[-3] if len(closes) >= 3 else prev_close

    delta_pct = ((last_close - prev_close) / prev_close * 100.0) if prev_close else 0.0
    prev_delta_pct = ((prev_close - prev2_close) / prev2_close * 100.0) if prev2_close else 0.0

    prior_highs = highs[-21:-1] if len(highs) >= 21 else highs[:-1]
    prior_lows = lows[-21:-1] if len(lows) >= 21 else lows[:-1]
    breakout_high = max(prior_highs) if prior_highs else max(highs)
    breakout_low = min(prior_lows) if prior_lows else min(lows)

    window_high = max(highs[-20:])
    window_low = min(lows[-20:])
    range_pct = ((window_high - window_low) / window_low * 100.0) if window_low else 0.0

    avg_vol = (sum(vols[-21:-1]) / max(1, len(vols[-21:-1]))) if len(vols) > 1 else (vols[-1] or 1.0)
    vol_ratio = (vols[-1] / avg_vol) if avg_vol > 0 else 1.0

    base_slice = closes[-10:]
    mean_c = sum(base_slice) / len(base_slice)
    std_c = (sum((x - mean_c) ** 2 for x in base_slice) / len(base_slice)) ** 0.5
    score_norm = max(-1.0, min(1.0, (last_close - mean_c) / (std_c * 2.0))) if std_c > 1e-9 else 0.0

    sym_news = [n for n in news_items if symbol in (n.get("symbols") or [])]
    recent_critical_global = [
        n
        for n in news_items[:12]
        if n.get("risk") == "NEWS_CRITICAL"
        and "GLOBAL" in (n.get("symbols") or [])
        and (now - float(n.get("published_ts", 0.0))) <= 6 * 3600
    ]

    if sym_news:
        sym_news_sent = sum(float(n.get("sentiment", 0.0)) for n in sym_news[:8]) / len(sym_news[:8])
        sym_critical = any(
            n.get("risk") == "NEWS_CRITICAL" and (now - float(n.get("published_ts", 0.0))) <= 6 * 3600
            for n in sym_news[:6]
        )
    else:
        sym_news_sent = global_news_sentiment * 0.5
        sym_critical = False

    has_critical_news = sym_critical or bool(recent_critical_global)

    vol_ok = vol_ratio >= SONAR_VOL_RATIO_MIN
    range_ok = range_pct <= SONAR_RANGE_MAX_PCT

    phase = "NEUTRE"
    risk_parts: list[str] = []
    if sym_critical:
        risk_parts.append("NEWS_CRITICAL")
    if recent_critical_global:
        risk_parts.append("GLOBAL_RISK")
    if range_pct > SONAR_RANGE_MAX_PCT * 1.35:
        risk_parts.append("EXTENSION")
    risk_flag = "+".join(risk_parts) if risk_parts else "OK"

    if vol_ok and delta_pct >= 0.4 and (range_ok or SONAR_ECLOSION_PREVIEW):
        phase = "ECLOSION_HAUSS"
    elif vol_ok and delta_pct <= -0.4 and (range_ok or SONAR_ECLOSION_PREVIEW):
        phase = "ECLOSION_BAISS"
    elif vol_ratio >= SONAR_VOL_RATIO_MIN * 0.8 and range_ok:
        phase = "PRE_ECLOSION"

    two_candle_up = delta_pct >= MAJOR_DELTA_MIN_PCT and prev_delta_pct > 0.0
    two_candle_down = delta_pct <= -MAJOR_DELTA_MIN_PCT and prev_delta_pct < 0.0
    breakout_up = last_close > breakout_high
    breakout_down = last_close < breakout_low
    range_major_ok = range_pct <= MAJOR_RANGE_MAX_PCT
    vol_major_ok = vol_ratio >= MAJOR_VOL_RATIO_MIN

    major_type = "NONE"
    major_reasons: list[str] = []
    if not has_critical_news and range_major_ok and vol_major_ok:
        if two_candle_up and breakout_up and sym_news_sent >= MAJOR_NEWS_SENT_MIN:
            major_type = "ALERTE_MAJEURE_HAUSS"
            major_reasons = [
                f"vol={vol_ratio:.2f}x",
                f"delta={delta_pct:+.2f}%",
                "breakout_20_high",
                "news_ok",
            ]
        elif two_candle_down and breakout_down:
            major_type = "ALERTE_MAJEURE_BAISS"
            major_reasons = [
                f"vol={vol_ratio:.2f}x",
                f"delta={delta_pct:+.2f}%",
                "breakout_20_low",
            ]

    score_marche = min(100.0, max(0.0, (vol_ratio * 22.0) + abs(delta_pct) * 14.0))
    if major_type != "NONE":
        score_marche = max(score_marche, 80.0)
    news_bonus = sym_news_sent * 15.0
    score_global = min(100.0, max(0.0, score_marche * 0.8 + (50.0 + news_bonus) * 0.2))
    if has_critical_news:
        score_global *= 0.85
    if vol_ratio < SONAR_CALM_VOL_THRESHOLD:
        score_global = min(score_global, SONAR_CALM_SCORE_CAP)
    score_global = round(score_global, 2)

    if major_type != "NONE" and score_global < MAJOR_SCORE_MIN:
        major_type = "NONE"
        major_reasons = []

    return {
        "symbol": symbol,
        "timeframe": SONAR_TIMEFRAME,
        "close": round(last_close, 6),
        "delta_pct": round(delta_pct, 3),
        "vol_ratio": round(vol_ratio, 2),
        "range_pct": round(range_pct, 2),
        "score_norm": round(score_norm, 4),
        "news_sentiment": round(sym_news_sent, 3),
        "score_eclosion": round(score_marche, 2),
        "score_global": score_global,
        "phase": phase,
        "risk_flag": risk_flag,
        "major_alert": major_type,
        "major_reasons": major_reasons,
    }


def run_scan_cycle() -> None:
    global _STARTUP_LOGGED
    with _STATE_LOCK:
        if not _STARTUP_LOGGED:
            _STARTUP_LOGGED = True
            should_log_src = True
        else:
            should_log_src = False
    if should_log_src:
        append_log(f"SRC BINANCE_URL={BINANCE_URL} symbols={','.join(SONAR_SYMBOLS)}")

    news_items, news_sentiment, sources_ok = fetch_news_bundle()
    results: list[dict[str, Any]] = []
    major_alerts: list[dict[str, Any]] = []
    now_ts = time.time()

    for sym in SONAR_SYMBOLS:
        candles = fetch_klines(sym, interval=SONAR_TIMEFRAME, limit=40)
        if len(candles) < 12:
            continue
        item = analyze_symbol(sym, candles, news_items, news_sentiment, now_ts=now_ts)
        results.append(item)

        if item["phase"].startswith("ECLOSION_") and should_emit_alert(sym, item["phase"], now_ts=now_ts):
            append_log(
                f"ALERTE {item['phase']} sur {sym} "
                f"(vol_ratio={item['vol_ratio']}x, range={item['range_pct']}%, news={item['news_sentiment']})"
            )

        mtype = item.get("major_alert", "NONE")
        if mtype != "NONE":
            window_bucket = int(now_ts // MAJOR_COOLDOWN_SEC)
            alert_id = hashlib.sha1(f"{sym}:{mtype}:{window_bucket}".encode()).hexdigest()[:10]
            alert_obj = {
                "id": alert_id,
                "symbol": sym,
                "timeframe": SONAR_TIMEFRAME,
                "type": mtype,
                "close": item["close"],
                "delta_pct": item["delta_pct"],
                "vol_ratio": item["vol_ratio"],
                "range_pct": item["range_pct"],
                "score_global": item["score_global"],
                "risk_flag": item["risk_flag"],
                "reasons": item["major_reasons"],
                "ts": int(now_ts),
                "utc": time.strftime("%H:%M:%S UTC", time.gmtime(now_ts)),
            }
            major_alerts.append(alert_obj)
            if should_emit_major_alert(sym, mtype, now_ts=now_ts):
                append_log(
                    f"MAJEUR {mtype} sur {sym} close={item['close']} "
                    f"vol={item['vol_ratio']}x delta={item['delta_pct']:+.2f}% score={item['score_global']}"
                )

    results.sort(key=lambda r: float(r.get("score_global", r.get("score_eclosion", 0.0))), reverse=True)
    major_alerts.sort(key=lambda a: float(a.get("score_global", 0.0)), reverse=True)

    with _STATE_LOCK:
        leader = results[0] if results else {}
        primary = next((r for r in results if r["symbol"] == SONAR_SYMBOLS[0]), leader)
        score_norm = primary.get("score_norm") if primary else None
        score_global = primary.get("score_global") if primary else None
        regime = primary.get("phase", "NEUTRE") if primary else "NEUTRE"

        ETAT["scan_status"] = "Actif" if results else "Dégradé"
        ETAT["regime"] = regime
        ETAT["score_norm"] = score_norm
        ETAT["score_global"] = score_global
        ETAT["last_scan_ts"] = now_ts
        ETAT["age_sec"] = 0
        ETAT["eclosion"] = dict(leader) if leader else {}
        ETAT["eclosions"] = results
        ETAT["major_alerts"] = major_alerts
        ETAT["major_alert_active"] = major_alerts[0] if major_alerts else None
        ETAT["news_items"] = news_items
        ETAT["news_sentiment"] = news_sentiment
        ETAT["news_sources_ok"] = sources_ok
        ETAT["snapshot"] = {
            "status": ETAT["scan_status"],
            "symbol": primary.get("symbol", SONAR_SYMBOLS[0]) if primary else SONAR_SYMBOLS[0],
            "timeframe": SONAR_TIMEFRAME,
            "regime": regime,
            "score_norm": score_norm,
            "score_global": score_global,
            "age_sec": 0,
            "last_scan_ts": now_ts,
        }
        if primary:
            close_val = float(primary["close"])
            series = list(ETAT.get("marche") or [])
            if series:
                prev_close = float(series[-1].get("close", close_val))
                if prev_close > 0 and abs(close_val - prev_close) / prev_close > 0.25:
                    append_log(f"WARN Purge marche: saut >25% ({prev_close} -> {close_val})")
                    series = []
            series.append({"ts": int(now_ts), "close": close_val, "score_norm": score_norm})
            ETAT["marche"] = series[-80:]

    if results:
        primary_item = next((r for r in results if r["symbol"] == SONAR_SYMBOLS[0]), results[0])
        append_log(
            f"{primary_item['symbol']} {primary_item['phase']} "
            f"({primary_item['score_norm'] if primary_item['score_norm'] is not None else '-'}) "
            f"close={primary_item['close']} [news={news_sentiment:+.2f}, srcs={sources_ok}]"
        )
    else:
        append_log("WARN Aucun symbole exploitable retourné par Binance sur ce cycle.")


def build_etat_payload(etat: dict[str, Any], now_ts: float | None = None) -> dict[str, Any]:
    now = time.time() if now_ts is None else now_ts
    with _STATE_LOCK:
        safe_etat = dict(etat)
        snap = dict(safe_etat.get("snapshot") or {})
        eclosions_raw = safe_etat.get("eclosions")
        eclosions = (
            [dict(item) for item in eclosions_raw if isinstance(item, dict)]
            if isinstance(eclosions_raw, list)
            else []
        )
        major_raw = safe_etat.get("major_alerts")
        major_alerts = (
            [dict(item) for item in major_raw if isinstance(item, dict)]
            if isinstance(major_raw, list)
            else []
        )
        major_active = (
            dict(safe_etat["major_alert_active"])
            if isinstance(safe_etat.get("major_alert_active"), dict)
            else None
        )
        news_raw = safe_etat.get("news_items")
        news_items = (
            [dict(item) for item in news_raw[:20] if isinstance(item, dict)]
            if isinstance(news_raw, list)
            else []
        )
        logs_raw = safe_etat.get("logs")
        logs = [str(line) for line in logs_raw[-60:]] if isinstance(logs_raw, list) else []
        marche_raw = safe_etat.get("marche")
        marche = list(marche_raw) if isinstance(marche_raw, list) else []

    leader = safe_etat.get("eclosion")
    if not isinstance(leader, dict) or not leader.get("symbol"):
        leader = eclosions[0] if eclosions else {}

    last_scan_ts = safe_etat.get("last_scan_ts") or snap.get("last_scan_ts")
    if isinstance(last_scan_ts, (int, float)) and last_scan_ts > 0:
        age_sec = max(0, int(now - last_scan_ts))
    else:
        raw_age = snap.get("age_sec", safe_etat.get("age_sec"))
        age_sec = int(raw_age) if isinstance(raw_age, (int, float)) else None

    score_norm = (
        snap.get("score_norm")
        if snap.get("score_norm") is not None
        else safe_etat.get("score_norm", safe_etat.get("trend_norm"))
    )
    score_global = (
        snap.get("score_global")
        if snap.get("score_global") is not None
        else safe_etat.get("score_global")
    )
    regime = snap.get("regime") or leader.get("phase") or safe_etat.get("regime") or "NEUTRE"
    snap["score_norm"] = score_norm
    snap["score_global"] = score_global
    snap["age_sec"] = age_sec
    snap["regime"] = regime

    return {
        "scan_status": safe_etat.get("scan_status") or ("Actif" if eclosions or snap else "En attente"),
        "regime": regime,
        "score_norm": score_norm,
        "score_global": score_global,
        "age_sec": age_sec,
        "snapshot": snap,
        "eclosion": leader,
        "eclosions": eclosions,
        "major_alerts": major_alerts,
        "major_alert_active": major_active,
        "news_items": news_items,
        "news_sentiment": safe_etat.get("news_sentiment", 0.0),
        "news_sources_ok": safe_etat.get("news_sources_ok", 0),
        "logs": logs,
        "marche": marche,
    }


def _scanner_loop() -> None:
    while True:
        try:
            run_scan_cycle()
        except Exception as exc:
            throttled_warning("loop_err", f"Erreur boucle scan: {exc}", 60.0)
        time.sleep(SONAR_INTERVAL_SEC)


_THREAD_STARTED = False
_THREAD_LOCK = threading.Lock()


def ensure_background_scanner() -> None:
    global _THREAD_STARTED
    if not SONAR_AUTO_SCAN:
        return
    with _THREAD_LOCK:
        if _THREAD_STARTED:
            return
        worker = threading.Thread(target=_scanner_loop, name="sonar-scanner", daemon=True)
        worker.start()
        _THREAD_STARTED = True


app = Flask(__name__, static_folder=str(BASE_DIR))


@app.route("/favicon.ico", methods=["GET", "HEAD"])
def favicon() -> Response:
    return Response(status=204)


@app.route("/", methods=["GET", "HEAD"])
def index() -> Response:
    ensure_background_scanner()
    if not DASHBOARD_FILE.is_file():
        return Response("dashboard.html introuvable", status=404, mimetype="text/plain; charset=utf-8")
    return send_from_directory(str(BASE_DIR), "dashboard.html")


@app.get("/api/etat")
def api_etat() -> tuple[Response, int]:
    ensure_background_scanner()
    payload = build_etat_payload(ETAT)
    return jsonify(payload), 200


@app.get("/healthz")
def healthz() -> tuple[Response, int]:
    ensure_background_scanner()
    now = time.time()
    with _STATE_LOCK:
        cooldowns_active = sum(1 for _, until in _FEED_COOLDOWNS.items() if now < until)
        sym_cooldowns_active = sum(1 for _, until in _SYMBOL_COOLDOWNS.items() if now < until)
        last_scan_ts = ETAT.get("last_scan_ts")
        age_sec = max(0, int(now - last_scan_ts)) if isinstance(last_scan_ts, (int, float)) and last_scan_ts > 0 else None
        status = str(ETAT.get("scan_status") or "Initialisation")
        points = len(ETAT.get("marche") or [])

    return (
        jsonify(
            {
                "ok": True,
                "scan_status": status,
                "age_sec": age_sec,
                "points": points,
                "symbols": SONAR_SYMBOLS,
                "feed_cooldowns_active": cooldowns_active,
                "symbol_cooldowns_active": sym_cooldowns_active,
            }
        ),
        200,
    )
