from __future__ import annotations

import json
import math
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any


DEFAULT_UNIVERSE = (
    "BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,ADAUSDT,XRPUSDT,DOGEUSDT,AVAXUSDT,"
    "LINKUSDT,DOTUSDT,NEARUSDT,SUIUSDT,APTUSDT,ARBUSDT,OPUSDT,INJUSDT,"
    "TIAUSDT,SEIUSDT,ATOMUSDT,LTCUSDT"
)


def _to_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _clamp01(value: float) -> float:
    if value <= 0.0:
        return 0.0
    if value >= 1.0:
        return 1.0
    return value


def _ema(values: list[float], period: int) -> list[float]:
    if not values:
        return []
    alpha = 2.0 / (period + 1.0)
    out = [values[0]]
    for price in values[1:]:
        out.append(alpha * price + (1.0 - alpha) * out[-1])
    return out


def _rsi(closes: list[float], period: int = 14) -> list[float | None]:
    n = len(closes)
    result: list[float | None] = [None] * n
    if n <= period:
        return result

    gains: list[float] = []
    losses: list[float] = []
    for i in range(1, n):
        diff = closes[i] - closes[i - 1]
        gains.append(max(diff, 0.0))
        losses.append(max(-diff, 0.0))

    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period

    def _calc(g: float, l: float) -> float:
        if l == 0.0:
            return 100.0 if g > 0.0 else 50.0
        rs = g / l
        return 100.0 - (100.0 / (1.0 + rs))

    result[period] = _calc(avg_gain, avg_loss)
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
        result[i + 1] = _calc(avg_gain, avg_loss)
    return result


def compute_indicators(raw_klines: list[list[Any]]) -> list[dict[str, Any]]:
    if not isinstance(raw_klines, list):
        return []

    candles: list[dict[str, Any]] = []
    closes: list[float] = []
    highs: list[float] = []
    lows: list[float] = []
    volumes: list[float] = []

    for row in raw_klines:
        if not isinstance(row, list) or len(row) < 7:
            continue
        open_p = _to_float(row[1])
        high_p = _to_float(row[2])
        low_p = _to_float(row[3])
        close_p = _to_float(row[4])
        vol = _to_float(row[5])
        close_time = int(_to_float(row[6]) or 0)
        qav = _to_float(row[7]) if len(row) > 7 else None
        nt = int(_to_float(row[8]) or 0) if len(row) > 8 else 0
        tb = _to_float(row[9]) if len(row) > 9 else None
        tq = _to_float(row[10]) if len(row) > 10 else None

        if None in (open_p, high_p, low_p, close_p, vol):
            continue

        ts_iso = datetime.fromtimestamp(close_time / 1000.0, tz=timezone.utc).isoformat() if close_time else ""
        buy_pressure = (tb / vol) if (tb is not None and vol > 0.0) else None

        candles.append(
            {
                "time": ts_iso,
                "ct": close_time,
                "open": open_p,
                "high": high_p,
                "low": low_p,
                "close": close_p,
                "volume": vol,
                "qav": f"{qav:.8f}" if qav is not None else None,
                "nt": nt,
                "tb": tb,
                "tq": f"{tq:.8f}" if tq is not None else None,
                "buy_pressure": buy_pressure,
                "i": "0",
            }
        )
        closes.append(close_p)
        highs.append(high_p)
        lows.append(low_p)
        volumes.append(vol)

    if not candles:
        return []

    n = len(closes)
    ema9 = _ema(closes, 9)
    ema21 = _ema(closes, 21)
    ema50 = _ema(closes, 50)
    ema200 = _ema(closes, 200) if n >= 200 else [None] * n
    ema12 = _ema(closes, 12)
    ema26 = _ema(closes, 26)
    macd_line = [a - b for a, b in zip(ema12, ema26)]
    signal_line = _ema(macd_line, 9)
    rsi_vals = _rsi(closes, 14)

    for idx, c in enumerate(candles):
        close_p = closes[idx]
        e200_val = ema200[idx]
        c["ema9"] = ema9[idx]
        c["ema21"] = ema21[idx]
        c["ema50"] = ema50[idx] if n >= 50 else None
        c["ema200"] = e200_val
        c["macd"] = macd_line[idx]
        c["signal"] = signal_line[idx]
        c["rsi"] = rsi_vals[idx]

        if idx >= 13:
            tr_list: list[float] = []
            for j in range(idx - 13, idx + 1):
                prev_c = closes[j - 1] if j > 0 else closes[j]
                tr = max(highs[j] - lows[j], abs(highs[j] - prev_c), abs(lows[j] - prev_c))
                tr_list.append(tr)
            atr = sum(tr_list) / len(tr_list)
            c["atr"] = atr
            c["atr_pct"] = (atr / close_p * 100.0) if close_p > 0 else None
        else:
            c["atr"] = None
            c["atr_pct"] = None

        if idx >= 19:
            win = closes[idx - 19 : idx + 1]
            mid = sum(win) / 20.0
            var = sum((x - mid) ** 2 for x in win) / 20.0
            std = math.sqrt(var)
            c["bb_mid"] = mid
            c["bb_std"] = std
            c["bb_upper"] = mid + 2.0 * std
            c["bb_lower"] = mid - 2.0 * std
        else:
            c["bb_mid"] = None
            c["bb_std"] = None
            c["bb_upper"] = None
            c["bb_lower"] = None

        if idx >= 20:
            vol_base = sum(volumes[idx - 20 : idx]) / 20.0
            c["vol_ratio"] = (volumes[idx] / vol_base) if vol_base > 0 else None
        else:
            c["vol_ratio"] = None

        if idx >= 6 and closes[idx - 6] > 0:
            c["chute24"] = (close_p - closes[idx - 6]) / closes[idx - 6]
        else:
            c["chute24"] = None

        rsi_cur = rsi_vals[idx] if rsi_vals[idx] is not None else 50.0
        c["sig_long"] = bool(e200_val is not None and close_p > ema21[idx] > e200_val and rsi_cur > 50.0)
        c["sig_short"] = bool(e200_val is not None and close_p < ema21[idx] < e200_val and rsi_cur < 45.0)
        c["sig_tendance"] = bool(e200_val is not None and ema21[idx] > ema50[idx] and ema50[idx] > e200_val)
        c["sig_volume"] = bool((c["vol_ratio"] or 0.0) >= 1.4)

    return candles


def score_eclosion(
    symbol: str,
    candles: list[dict[str, Any]],
    conviction_threshold: float = 0.55,
    low_liq_vol_ratio: float = 0.20,
) -> dict[str, Any]:
    if len(candles) < 22:
        return {
            "symbol": symbol,
            "phase": "INSUFFISANT",
            "close": candles[-1]["close"] if candles else None,
            "delta_pct": 0.0,
            "vol_ratio": None,
            "range_pct": None,
            "atr_pct": None,
            "score_global": 0.0,
            "risk_flag": "DATA_GAP",
            "reason": "Historique insuffisant",
        }

    last = candles[-1]
    prev = candles[-2]
    prev6 = candles[-7] if len(candles) >= 7 else candles[0]

    close_p = _to_float(last.get("close")) or 0.0
    prev_close = _to_float(prev.get("close")) or close_p
    base6_close = _to_float(prev6.get("close")) or close_p
    delta_pct = ((close_p - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
    delta_24h = ((close_p - base6_close) / base6_close * 100.0) if base6_close > 0 else 0.0

    ema21 = _to_float(last.get("ema21")) or close_p
    ema200 = _to_float(last.get("ema200"))
    rsi = _to_float(last.get("rsi"))
    macd = _to_float(last.get("macd")) or 0.0
    signal = _to_float(last.get("signal")) or 0.0
    vol_ratio = _to_float(last.get("vol_ratio"))
    buy_pressure = _to_float(last.get("buy_pressure"))
    atr_pct = _to_float(last.get("atr_pct"))

    recent_highs = [_to_float(c.get("high")) for c in candles[-14:]]
    recent_lows = [_to_float(c.get("low")) for c in candles[-14:]]
    valid_h = [x for x in recent_highs if x is not None]
    valid_l = [x for x in recent_lows if x is not None]
    range_pct = (
        ((max(valid_h) - min(valid_l)) / min(valid_l)) * 100.0
        if (valid_h and valid_l and min(valid_l) > 0)
        else None
    )

    trend_score = 0.0
    if close_p > ema21:
        trend_score += 0.45
    if ema200 is not None and ema200 > 0:
        if ema21 > ema200:
            trend_score += 0.35
        trend_score += _clamp01(((ema21 - ema200) / ema200) * 8.0 + 0.20) * 0.20
    else:
        trend_score += 0.25
    trend_score = _clamp01(trend_score)

    rsi_score = 0.5
    if rsi is not None:
        if 52.0 <= rsi <= 74.0:
            rsi_score = 1.0
        elif 45.0 <= rsi < 52.0:
            rsi_score = 0.65
        elif rsi > 74.0:
            rsi_score = _clamp01(1.0 - (rsi - 74.0) / 20.0)
        else:
            rsi_score = _clamp01(rsi / 45.0)
    macd_hist = macd - signal
    macd_score = _clamp01(0.5 + (macd_hist / max(close_p * 0.01, 1e-9)) * 0.5)
    momentum_score = _clamp01(0.65 * rsi_score + 0.35 * macd_score)

    vr_norm = _clamp01(((vol_ratio if vol_ratio is not None else 1.0) - 0.8) / 2.2)
    bp_norm = _clamp01(((buy_pressure if buy_pressure is not None else 0.5) - 0.45) / 0.30)
    volume_score = _clamp01(0.65 * vr_norm + 0.35 * bp_norm)

    breakout_score = 0.0
    if valid_h and close_p >= max(valid_h) * 0.995:
        breakout_score += 0.55
    if delta_pct > 0.0:
        breakout_score += _clamp01(delta_pct / 6.0) * 0.30
    if atr_pct is not None and 1.2 <= atr_pct <= 8.0:
        breakout_score += 0.15
    breakout_score = _clamp01(breakout_score)

    score_global = round(
        0.30 * trend_score + 0.25 * momentum_score + 0.25 * volume_score + 0.20 * breakout_score,
        4,
    )

    risk_flag = "OK"
    if vol_ratio is not None and vol_ratio < low_liq_vol_ratio:
        risk_flag = "LOW_LIQ"
    elif delta_24h > 25.0 or (rsi is not None and rsi > 82.0):
        risk_flag = "EXTENDED"

    if risk_flag == "OK" and score_global >= conviction_threshold and delta_pct > 0.0:
        phase = "ECLOSION"
        reason = "Cassure + volume + alignement EMA"
    elif score_global >= 0.45:
        phase = "RADAR"
        reason = "Pré-éclosion sous seuil"
    else:
        phase = "NEUTRE"
        reason = "Sous le seuil de conviction"

    return {
        "symbol": symbol,
        "phase": phase,
        "close": round(close_p, 6),
        "delta_pct": round(delta_pct, 2),
        "delta_24h_pct": round(delta_24h, 2),
        "vol_ratio": round(vol_ratio, 2) if vol_ratio is not None else None,
        "range_pct": round(range_pct, 2) if range_pct is not None else None,
        "atr_pct": round(atr_pct, 2) if atr_pct is not None else None,
        "score_global": score_global,
        "risk_flag": risk_flag,
        "reason": reason,
    }


@dataclass
class RotationScanner:
    interval: str = "4h"
    limit: int = 220
    batch_size: int = 5
    cycle_sleep_sec: float = 20.0
    max_cache_symbols: int = 60
    conviction_threshold: float = 0.55
    low_liq_vol_ratio: float = 0.20
    pinned_symbols: list[str] = field(default_factory=lambda: ["ADAUSDT"])
    universe: list[str] = field(default_factory=list)

    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)
    _stop_event: threading.Event = field(default_factory=threading.Event, repr=False)
    _thread: threading.Thread | None = field(default_factory=lambda: None, repr=False)

    _candles_by_symbol: dict[str, list[dict[str, Any]]] = field(default_factory=dict, repr=False)
    _scores_by_symbol: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False)
    _logs: list[str] = field(default_factory=list, repr=False)
    _batch_index: int = 0
    _cycles: int = 0
    _consecutive_errors: int = 0
    _last_ok_at: str | None = None
    _last_error: str | None = None
    _scan_status: str = "INIT"
    _last_cycle_ms: float = 0.0
    _total_cycle_ms: float = 0.0

    def __post_init__(self) -> None:
        if not self.universe:
            raw = os.getenv("SONAR_UNIVERSE", DEFAULT_UNIVERSE)
            parsed = [s.strip().upper() for s in raw.split(",") if s.strip()]
            self.universe = list(dict.fromkeys(parsed)) or ["ADAUSDT"]
        self.pinned_symbols = [s.strip().upper() for s in self.pinned_symbols if s.strip()]
        env_low_liq = _to_float(os.getenv("SONAR_LOW_LIQ_VOL_RATIO"))
        if env_low_liq is not None:
            self.low_liq_vol_ratio = max(0.0, env_low_liq)

    def _fetch_klines(self, symbol: str) -> list[list[Any]]:
        query = urllib.parse.urlencode({"symbol": symbol, "interval": self.interval, "limit": self.limit})
        url = f"https://api.binance.com/api/v3/klines?{query}"
        req = urllib.request.Request(url, headers={"User-Agent": "NexusSonar/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Fetch klines failed for {symbol}: {exc}") from exc
        if not isinstance(payload, list):
            raise RuntimeError(f"Unexpected klines payload for {symbol}")
        return payload

    def _append_log_locked(self, msg: str) -> None:
        now_str = datetime.now(timezone.utc).strftime("%H:%M:%S UTC")
        self._logs.append(f"[{now_str}] {msg}")
        if len(self._logs) > 120:
            self._logs = self._logs[-120:]

    def run_once(self) -> None:
        started_at = time.perf_counter()
        with self._lock:
            universe = list(self.universe)
            pinned = list(self.pinned_symbols)
            start_idx = self._batch_index % max(1, len(universe))
            batch = [universe[(start_idx + i) % len(universe)] for i in range(min(self.batch_size, len(universe)))]
            targets = list(dict.fromkeys(pinned + batch))

        cycle_ok = 0
        cycle_err = 0

        for sym in targets:
            try:
                raw = self._fetch_klines(sym)
                candles = compute_indicators(raw)
                if not candles:
                    raise RuntimeError(f"Empty candles for {sym}")
                entry = score_eclosion(
                    sym,
                    candles,
                    conviction_threshold=self.conviction_threshold,
                    low_liq_vol_ratio=self.low_liq_vol_ratio,
                )

                with self._lock:
                    self._candles_by_symbol[sym] = candles
                    self._scores_by_symbol[sym] = entry
                    if len(self._candles_by_symbol) > self.max_cache_symbols:
                        evict = [k for k in self._candles_by_symbol if k not in pinned and k != sym]
                        if evict:
                            oldest = evict[0]
                            self._candles_by_symbol.pop(oldest, None)
                            self._scores_by_symbol.pop(oldest, None)
                cycle_ok += 1
            except Exception as exc:
                cycle_err += 1
                with self._lock:
                    self._last_error = str(exc)

        duration_ms = round((time.perf_counter() - started_at) * 1000.0, 1)
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            batch_total = max(1, math.ceil(len(universe) / max(1, self.batch_size)))
            self._batch_index = (start_idx + len(batch)) % max(1, len(universe))
            self._cycles += 1
            self._last_cycle_ms = duration_ms
            self._total_cycle_ms += duration_ms
            if cycle_ok > 0:
                self._consecutive_errors = 0
                self._last_ok_at = now_iso
                self._scan_status = "Actif"
            else:
                self._consecutive_errors += 1
                self._scan_status = "Dégradé"

            ranking = sorted(
                self._scores_by_symbol.values(),
                key=lambda r: (r.get("risk_flag") == "OK", _to_float(r.get("score_global")) or 0.0),
                reverse=True,
            )
            top = ranking[0] if ranking else None
            if top:
                self._append_log_locked(
                    f"{top['symbol']} {top['phase']} ({top['score_global']}) · lot {start_idx // max(1, self.batch_size) + 1}/{batch_total}"
                )
            elif cycle_err:
                self._append_log_locked(f"Erreur lot ({cycle_err} échecs)")

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(target=self._loop, name="nexus-rotation-scanner", daemon=True)
            self._thread.start()

    def stop(self, join_timeout: float = 2.0) -> None:
        self._stop_event.set()
        with self._lock:
            thread = self._thread
        if thread is not None and thread.is_alive() and threading.current_thread() is not thread:
            thread.join(timeout=max(0.0, join_timeout))

    def is_running(self) -> bool:
        with self._lock:
            return self._thread is not None and self._thread.is_alive()

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.run_once()
            except Exception as exc:
                with self._lock:
                    self._consecutive_errors += 1
                    self._last_error = str(exc)
                    self._scan_status = "Erreur"
                    self._append_log_locked(f"Erreur boucle: {exc}")
            self._stop_event.wait(self.cycle_sleep_sec)

    def get_etat(self, requested_symbol: str | None = None) -> dict[str, Any]:
        with self._lock:
            ranking = sorted(
                self._scores_by_symbol.values(),
                key=lambda r: (r.get("risk_flag") == "OK", _to_float(r.get("score_global")) or 0.0),
                reverse=True,
            )
            pepites = [r for r in ranking if r.get("phase") == "ECLOSION" and r.get("risk_flag") == "OK"]
            sym = (requested_symbol or "").strip().upper()
            if not sym or sym not in self._candles_by_symbol:
                sym = ranking[0]["symbol"] if ranking else (self.pinned_symbols[0] if self.pinned_symbols else "ADAUSDT")

            candles = list(self._candles_by_symbol.get(sym, []))
            top_score = self._scores_by_symbol.get(sym, {})
            now_dt = datetime.now(timezone.utc)
            age_sec: float | None = None
            if self._last_ok_at:
                try:
                    age_sec = round(max(0.0, (now_dt - datetime.fromisoformat(self._last_ok_at)).total_seconds()), 2)
                except ValueError:
                    age_sec = None

            batch_total = max(1, math.ceil(len(self.universe) / max(1, self.batch_size)))
            batch_idx = self._batch_index // max(1, self.batch_size)
            regime = top_score.get("phase", "NEUTRE")
            score_val = _to_float(top_score.get("score_global")) or 0.0
            avg_cycle_ms = round(self._total_cycle_ms / self._cycles, 1) if self._cycles > 0 else 0.0

            return {
                "status": "ok" if self._consecutive_errors == 0 else "degraded",
                "scan_status": self._scan_status,
                "regime": regime,
                "age_sec": age_sec,
                "consecutive_errors": self._consecutive_errors,
                "last_ok_at": self._last_ok_at,
                "last_error": self._last_error,
                "scanner_stats": {
                    "cycles": self._cycles,
                    "cached_symbols": len(self._candles_by_symbol),
                    "universe_size": len(self.universe),
                    "last_cycle_ms": self._last_cycle_ms,
                    "avg_cycle_ms": avg_cycle_ms,
                },
                "rotation": {
                    "last_batch_index": batch_idx,
                    "last_batch_total": batch_total,
                    "universe_size": len(self.universe),
                    "pinned_symbols": list(self.pinned_symbols),
                },
                "snapshot": {
                    "symbol": sym,
                    "timeframe": self.interval,
                    "regime": regime,
                    "score": score_val,
                    "reason": top_score.get("reason", "En attente"),
                    "source_ok": self._consecutive_errors == 0 and bool(candles),
                    "updated_at": self._last_ok_at or now_dt.isoformat(),
                    "age_sec": age_sec,
                },
                "eclosions": ranking,
                "pepites": pepites,
                "marche": candles,
                "logs": list(self._logs),
            }
