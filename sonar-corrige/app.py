from __future__ import annotations

import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from flask import Flask, jsonify, send_from_directory

BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_FILE = BASE_DIR / "dashboard.html"

BINANCE_URL = os.getenv("BINANCE_URL", "https://api.binance.com").rstrip("/")
SONAR_AUTO_SCAN = os.getenv("SONAR_AUTO_SCAN", "1").strip() in ("1", "true", "yes", "on")
SONAR_INTERVAL_SEC = max(10.0, float(os.getenv("SONAR_INTERVAL_SEC", "35")))
SONAR_TIMEFRAME = os.getenv("SONAR_TIMEFRAME", "15m").strip()
SONAR_VOL_RATIO_MIN = float(os.getenv("SONAR_VOL_RATIO_MIN", "1.8"))
SONAR_RANGE_MAX_PCT = float(os.getenv("SONAR_RANGE_MAX_PCT", "4.5"))
SONAR_ECLOSION_PREVIEW = os.getenv("SONAR_ECLOSION_PREVIEW", "0").strip() in ("1", "true", "yes", "on")
_SYMBOL_COOLDOWN_SEC = max(60.0, float(os.getenv("SONAR_SYMBOL_COOLDOWN_SEC", "900")))
_ALERT_COOLDOWN_SEC = max(30.0, float(os.getenv("SONAR_ALERT_COOLDOWN_SEC", "120")))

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
_LAST_WARN_TS: dict[str, float] = {}
_LAST_ALERT_STATE: dict[str, tuple[str, float]] = {}

ETAT: dict[str, Any] = {
    "scan_status": "Initialisation",
    "regime": "NEUTRE",
    "score_norm": None,
    "age_sec": None,
    "last_scan_ts": None,
    "snapshot": {
        "status": "Initialisation",
        "symbol": SONAR_SYMBOLS[0],
        "timeframe": SONAR_TIMEFRAME,
        "regime": "NEUTRE",
        "score_norm": None,
        "age_sec": None,
        "last_scan_ts": None,
    },
    "eclosion": {},
    "eclosions": [],
    "logs": [],
    "marche": [],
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


def fetch_klines(symbol: str, interval: str = "15m", limit: int = 40) -> list[dict[str, float]]:
    now = time.time()
    with _STATE_LOCK:
        cooldown_until = _SYMBOL_COOLDOWNS.get(symbol, 0.0)
        if now < cooldown_until:
            return []

    url = f"{BINANCE_URL}/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
    req = urllib.request.Request(url, headers={"User-Agent": "nexus-sonar/1.0"})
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
    except Exception as exc:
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


def analyze_symbol(symbol: str, candles: list[dict[str, float]]) -> dict[str, Any]:
    closes = [c["close"] for c in candles]
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]
    vols = [c["volume"] for c in candles]

    last_close = closes[-1]
    prev_close = closes[-2] if len(closes) >= 2 else last_close
    delta_pct = ((last_close - prev_close) / prev_close * 100.0) if prev_close else 0.0

    window_high = max(highs[-20:])
    window_low = min(lows[-20:])
    range_pct = ((window_high - window_low) / window_low * 100.0) if window_low else 0.0

    avg_vol = (sum(vols[-21:-1]) / max(1, len(vols[-21:-1]))) if len(vols) > 1 else (vols[-1] or 1.0)
    vol_ratio = (vols[-1] / avg_vol) if avg_vol > 0 else 1.0

    base_slice = closes[-10:]
    mean_c = sum(base_slice) / len(base_slice)
    std_c = (sum((x - mean_c) ** 2 for x in base_slice) / len(base_slice)) ** 0.5
    score_norm = max(-1.0, min(1.0, (last_close - mean_c) / (std_c * 2.0))) if std_c > 1e-9 else 0.0

    vol_ok = vol_ratio >= SONAR_VOL_RATIO_MIN
    range_ok = range_pct <= SONAR_RANGE_MAX_PCT

    phase = "NEUTRE"
    risk_flag = "OK"
    if range_pct > SONAR_RANGE_MAX_PCT * 1.35:
        risk_flag = "EXTENSION"

    if vol_ok and delta_pct >= 0.4 and (range_ok or SONAR_ECLOSION_PREVIEW):
        phase = "ECLOSION_HAUSS"
    elif vol_ok and delta_pct <= -0.4 and (range_ok or SONAR_ECLOSION_PREVIEW):
        phase = "ECLOSION_BAISS"
    elif vol_ratio >= SONAR_VOL_RATIO_MIN * 0.8 and range_ok:
        phase = "PRE_ECLOSION"

    score_eclosion = round(min(100.0, max(0.0, (vol_ratio * 22.0) + abs(delta_pct) * 14.0)), 2)

    return {
        "symbol": symbol,
        "timeframe": SONAR_TIMEFRAME,
        "close": round(last_close, 6),
        "delta_pct": round(delta_pct, 3),
        "vol_ratio": round(vol_ratio, 2),
        "range_pct": round(range_pct, 2),
        "score_norm": round(score_norm, 4),
        "score_eclosion": score_eclosion,
        "phase": phase,
        "risk_flag": risk_flag,
    }


def run_scan_cycle() -> None:
    results: list[dict[str, Any]] = []
    for sym in SONAR_SYMBOLS:
        candles = fetch_klines(sym, interval=SONAR_TIMEFRAME, limit=40)
        if len(candles) < 12:
            continue
        item = analyze_symbol(sym, candles)
        results.append(item)

        if item["phase"].startswith("ECLOSION_") and should_emit_alert(sym, item["phase"]):
            append_log(
                f"ALERTE {item['phase']} sur {sym} "
                f"(vol_ratio={item['vol_ratio']}x, range={item['range_pct']}%)"
            )

    results.sort(key=lambda r: float(r.get("score_eclosion", 0.0)), reverse=True)
    now_ts = time.time()

    with _STATE_LOCK:
        leader = results[0] if results else {}
        primary = next((r for r in results if r["symbol"] == SONAR_SYMBOLS[0]), leader)
        score_norm = primary.get("score_norm") if primary else None
        regime = primary.get("phase", "NEUTRE") if primary else "NEUTRE"

        ETAT["scan_status"] = "Actif" if results else "Dégradé"
        ETAT["regime"] = regime
        ETAT["score_norm"] = score_norm
        ETAT["last_scan_ts"] = now_ts
        ETAT["age_sec"] = 0
        ETAT["eclosion"] = dict(leader) if leader else {}
        ETAT["eclosions"] = results
        ETAT["snapshot"] = {
            "status": ETAT["scan_status"],
            "symbol": primary.get("symbol", SONAR_SYMBOLS[0]) if primary else SONAR_SYMBOLS[0],
            "timeframe": SONAR_TIMEFRAME,
            "regime": regime,
            "score_norm": score_norm,
            "age_sec": 0,
            "last_scan_ts": now_ts,
        }
        if primary:
            series = list(ETAT.get("marche") or [])
            series.append({"ts": int(now_ts), "close": primary["close"], "score_norm": score_norm})
            ETAT["marche"] = series[-80:]

    if results:
        primary_item = next((r for r in results if r["symbol"] == SONAR_SYMBOLS[0]), results[0])
        append_log(
            f"{primary_item['symbol']} {primary_item['phase']} "
            f"({primary_item['score_norm'] if primary_item['score_norm'] is not None else '-'})"
        )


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
    regime = snap.get("regime") or leader.get("phase") or safe_etat.get("regime") or "NEUTRE"
    snap["score_norm"] = score_norm
    snap["age_sec"] = age_sec
    snap["regime"] = regime

    return {
        "scan_status": safe_etat.get("scan_status") or ("Actif" if eclosions or snap else "En attente"),
        "regime": regime,
        "score_norm": score_norm,
        "age_sec": age_sec,
        "snapshot": snap,
        "eclosion": leader,
        "eclosions": eclosions,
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


@app.route("/", methods=["GET", "HEAD"])
def index() -> Any:
    ensure_background_scanner()
    return send_from_directory(str(BASE_DIR), "dashboard.html")


@app.get("/api/etat")
def api_etat() -> Any:
    ensure_background_scanner()
    payload = build_etat_payload(ETAT)
    return jsonify(payload), 200


@app.get("/healthz")
def healthz() -> Any:
    return jsonify({"ok": True, "symbols": SONAR_SYMBOLS}), 200


ensure_background_scanner()

if __name__ == "__main__":
    port = int(os.getenv("PORT", "10000"))
    app.run(host="0.0.0.0", port=port, debug=False)
