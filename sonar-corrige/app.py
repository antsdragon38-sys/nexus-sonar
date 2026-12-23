from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

from flask import Response, jsonify

logger = logging.getLogger("nexus.app")

BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_CANDIDATES: tuple[Path, ...] = (
    BASE_DIR / "dashboard.html",
    BASE_DIR / "templates" / "dashboard.html",
)


def _fallback_resolve_dashboard_path() -> Path | None:
    for candidate in DASHBOARD_CANDIDATES:
        if candidate.is_file():
            return candidate
    return None


def _fallback_dashboard_html() -> str:
    path = _fallback_resolve_dashboard_path()
    if path is None:
        return (
            "<!doctype html><html lang='fr'><head><meta charset='utf-8'>"
            "<title>Nexus Sonar</title></head><body><h1>Nexus Sonar</h1>"
            "<p>dashboard.html introuvable dans sonar-corrige.</p></body></html>"
        )
    try:
        content = path.read_text(encoding="utf-8")
    except OSError:
        logger.exception("Impossible de lire %s", path)
        return (
            "<!doctype html><html lang='fr'><head><meta charset='utf-8'>"
            "<title>Nexus Sonar</title></head><body><h1>Nexus Sonar</h1>"
            "<p>Erreur de lecture du tableau de bord.</p></body></html>"
        )
    if not content.strip():
        return (
            "<!doctype html><html lang='fr'><head><meta charset='utf-8'>"
            "<title>Nexus Sonar</title></head><body><h1>Nexus Sonar</h1>"
            "<p>dashboard.html est vide.</p></body></html>"
        )
    return content


try:
    from dashboard import app as _dashboard_app
except ImportError as exc:
    raise RuntimeError("Impossible d'importer 'app' depuis dashboard.py") from exc

app = _dashboard_app

try:
    from dashboard import ETAT as _etat
except ImportError:
    _etat = {
        "signaux": [],
        "marche": [],
        "logs": [],
        "scan_status": "Initialisation...",
    }

ETAT: Any = _etat

try:
    from dashboard import _ETAT_LOCK as _state_lock
except ImportError:
    _state_lock = threading.RLock()

STATE_LOCK = _state_lock

try:
    from dashboard import resolve_dashboard_path as _resolve_dashboard_path
except ImportError:
    _resolve_dashboard_path = _fallback_resolve_dashboard_path

try:
    from dashboard import get_dashboard_html as _get_dashboard_html
except ImportError:
    _get_dashboard_html = _fallback_dashboard_html


def _sanitize_json_value(value: Any) -> Any:
    """Assure une sérialisation JSON sûre sans lever d'erreur sur types exotiques."""
    if value is None or isinstance(value, (bool, str, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, dict):
        return {str(k): _sanitize_json_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_json_value(item) for item in value]
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return str(value)


def _has_rule(rule_path: str) -> bool:
    return any(rule.rule == rule_path for rule in app.url_map.iter_rules())


if not _has_rule("/"):

    @app.get("/")
    def index() -> Response:
        return Response(_get_dashboard_html(), mimetype="text/html; charset=utf-8")


if not _has_rule("/healthz"):

    @app.get("/healthz")
    def healthz():
        resolved = _resolve_dashboard_path()
        return jsonify(
            {
                "status": "ok",
                "dashboard_present": resolved is not None,
                "dashboard_file": resolved.name if resolved else None,
            }
        ), 200


if not _has_rule("/favicon.ico"):

    @app.get("/favicon.ico")
    def favicon():
        return ("", 204)


if not _has_rule("/api/etat"):

    @app.get("/api/etat")
    def api_etat():
        with STATE_LOCK:
            payload = ETAT if isinstance(ETAT, dict) else {}
            snapshot = _sanitize_json_value(payload.get("snapshot"))
            signaux = _sanitize_json_value(list(payload.get("signaux", [])))
            marche = _sanitize_json_value(list(payload.get("marche", [])))
            logs = _sanitize_json_value(list(payload.get("logs", [])))
            status = str(payload.get("scan_status", "Initialisation..."))
            eclosion = _sanitize_json_value(payload.get("eclosion"))
            eclosions = _sanitize_json_value(list(payload.get("eclosions", [])))
        return jsonify(
            {
                "scan_status": status,
                "signaux": signaux,
                "marche": marche,
                "logs": logs,
                "snapshot": snapshot,
                "eclosion": eclosion,
                "eclosions": eclosions,
            }
        ), 200


def _parse_port(raw: str | None, default: int = 10000) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        port = int(raw.strip())
    except ValueError:
        return default
    return port if 1 <= port <= 65535 else default


def _parse_float_env(name: str, default: float, min_val: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        val = float(raw.strip())
    except ValueError:
        return default
    return val if math.isfinite(val) and val >= min_val else default


def _parse_bool_env(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _auto_scan_enabled() -> bool:
    return _parse_bool_env("SONAR_AUTO_SCAN", default=False)


def _to_finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _append_diag_log(message: str) -> None:
    with STATE_LOCK:
        if isinstance(ETAT, dict):
            logs = list(ETAT.get("logs", []))
            logs.append(message)
            ETAT["logs"] = logs[-100:]


_SYMBOL_COOLDOWN_SEC = 900.0
_symbol_cooldown_until: dict[str, float] = {}
_symbol_last_logged_at: dict[str, float] = {}
_symbol_guard_lock = threading.Lock()


def _is_symbol_in_cooldown(symbol: str, now: float) -> bool:
    with _symbol_guard_lock:
        until = _symbol_cooldown_until.get(symbol, 0.0)
        if now < until:
            return True
        _symbol_cooldown_until.pop(symbol, None)
        return False


def _set_symbol_cooldown(symbol: str, now: float, cooldown_sec: float = _SYMBOL_COOLDOWN_SEC) -> None:
    with _symbol_guard_lock:
        _symbol_cooldown_until[symbol] = now + cooldown_sec


def _log_symbol_warning_throttled(
    symbol: str, message: str, now: float, min_interval_sec: float = 900.0
) -> None:
    with _symbol_guard_lock:
        last_at = _symbol_last_logged_at.get(symbol, 0.0)
        if now - last_at < min_interval_sec:
            return
        _symbol_last_logged_at[symbol] = now
    logger.warning(message)


def _compute_ema(values: list[float], period: int) -> float:
    """Calcule une EMA sans dépendance externe."""
    alpha = 2.0 / (period + 1.0)
    ema = values[0]
    for v in values[1:]:
        ema = alpha * v + (1.0 - alpha) * ema
    return ema


def _compute_eclosion_metrics(
    series: list[dict[str, Any]],
    vol_ratio_min: float = 1.8,
    range_max_pct: float = 3.5,
) -> tuple[float | None, float | None, dict[str, Any]]:
    """
    Calcule trend_norm, momentum_norm et les métriques d'éclosion (squeeze, volume_ratio,
    breakout_pct, phase, risk_flag, score_eclosion) à partir d'une série OHLCV.
    """
    closes = [c for item in series if (c := _to_finite_float(item.get("close"))) is not None]
    highs = [h for item in series if (h := _to_finite_float(item.get("high"))) is not None]
    lows = [l for item in series if (l := _to_finite_float(item.get("low"))) is not None]
    volumes = [v for item in series if (v := _to_finite_float(item.get("volume"))) is not None]

    if len(closes) < 12:
        return None, None, {"phase": "INSUFFISANT", "risk_flag": "DATA_GAP"}

    last_close = closes[-1]
    if last_close <= 0.0:
        return None, None, {"phase": "INVALID_PRICE", "risk_flag": "DATA_GAP"}

    ema_fast = _compute_ema(closes[-min(len(closes), 12) :], period=12)
    ema_slow = _compute_ema(closes[-min(len(closes), 36) :], period=36)
    trend_raw = (ema_fast - ema_slow) / ema_slow if ema_slow > 0.0 else 0.0

    mom_lookback = min(len(closes) - 1, 6)
    mom_base = closes[-1 - mom_lookback]
    mom_raw = (last_close - mom_base) / mom_base if mom_base > 0.0 else 0.0

    window_highs = highs[-20:] if len(highs) >= 20 else highs
    window_lows = lows[-20:] if len(lows) >= 20 else lows
    range_pct = 0.0
    if window_highs and window_lows and len(window_highs) == len(window_lows):
        max_h = max(window_highs)
        min_l = min(window_lows)
        if min_l > 0.0:
            range_pct = (max_h - min_l) / min_l

    prior_high = max(closes[-21:-1]) if len(closes) > 20 else max(closes[:-1])
    prior_low = min(closes[-21:-1]) if len(closes) > 20 else min(closes[:-1])
    breakout_up = last_close > prior_high if prior_high > 0.0 else False
    breakdown_dn = last_close < prior_low if prior_low > 0.0 else False

    vol_ratio = 1.0
    if len(volumes) >= 20:
        vol_avg = sum(volumes[-21:-1]) / 20.0
        if vol_avg > 0.0:
            vol_ratio = volumes[-1] / vol_avg

    range_pct_display = round(range_pct * 100.0, 2)
    squeeze_active = range_pct_display < range_max_pct
    volume_spike = vol_ratio >= vol_ratio_min

    if breakout_up and volume_spike:
        phase = "ECLOSION_HAUSS"
    elif breakdown_dn and volume_spike:
        phase = "ECLOSION_BAISS"
    elif squeeze_active and vol_ratio >= 1.25:
        phase = "PRE_ECLOSION"
    elif squeeze_active:
        phase = "COMPRESSION"
    else:
        phase = "ACTIF"

    risk_flag = "OK"
    if len(volumes) >= 5 and sum(volumes[-5:]) <= 0.0:
        risk_flag = "LOW_LIQUIDITY"
    elif abs(mom_raw) > 0.15 and not volume_spike:
        risk_flag = "LOW_VOLUME_SPIKE"

    boost = 1.25 if volume_spike else 1.0
    trend_norm = max(-1.0, min(1.0, trend_raw * 40.0))
    momentum_norm = max(-1.0, min(1.0, mom_raw * 30.0 * boost))

    score_eclosion = min(1.0, max(0.0, (vol_ratio / max(vol_ratio_min, 0.1)) * 0.6 + (0.4 if squeeze_active else 0.0)))

    telemetry = {
        "phase": phase,
        "risk_flag": risk_flag,
        "range_pct": range_pct_display,
        "vol_ratio": round(vol_ratio, 2),
        "score_eclosion": round(score_eclosion, 3),
        "squeeze": squeeze_active,
        "breakout_up": breakout_up,
        "breakdown_dn": breakdown_dn,
    }
    return round(trend_norm, 4), round(momentum_norm, 4), telemetry


def _build_binance_endpoints(query: str) -> tuple[str, ...]:
    base_raw = os.environ.get("BINANCE_URL", "").strip().rstrip("/")
    endpoints: list[str] = []
    if base_raw:
        if base_raw.endswith("/api/v3/klines"):
            endpoints.append(f"{base_raw}?{query}")
        elif base_raw.endswith("/api/v3"):
            endpoints.append(f"{base_raw}/klines?{query}")
        else:
            endpoints.append(f"{base_raw}/api/v3/klines?{query}")
    for fallback_base in ("https://api.binance.com", "https://data-api.binance.vision"):
        candidate = f"{fallback_base}/api/v3/klines?{query}"
        if candidate not in endpoints:
            endpoints.append(candidate)
    return tuple(endpoints)


def _fetch_binance_klines(
    symbol: str,
    timeframe: str,
    limit: int = 80,
    timeout_sec: float = 8.0,
) -> list[dict[str, Any]]:
    """Récupère les bougies publiques Binance Spot avec cooldown sur 400 et repli réseau."""
    norm_symbol = symbol.strip().upper()
    if not norm_symbol:
        raise ValueError("Symbole Binance vide.")

    now = time.monotonic()
    if _is_symbol_in_cooldown(norm_symbol, now):
        raise RuntimeError(f"Symbole {norm_symbol} en cooldown après rejet 400.")

    query = urllib.parse.urlencode(
        {
            "symbol": norm_symbol,
            "interval": timeframe,
            "limit": max(20, min(limit, 200)),
        }
    )
    endpoints = _build_binance_endpoints(query)

    last_error: Exception | None = None
    all_http_400 = True

    for url in endpoints:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "NexusSonar/1.3 (+https://mon-sonar-1.onrender.com)"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                raw_body = resp.read().decode("utf-8")
            rows = json.loads(raw_body)
            if not isinstance(rows, list) or not rows:
                all_http_400 = False
                continue
            series: list[dict[str, Any]] = []
            for row in rows:
                if not isinstance(row, list) or len(row) < 6:
                    continue
                open_price = _to_finite_float(row[1])
                high_price = _to_finite_float(row[2])
                low_price = _to_finite_float(row[3])
                close_price = _to_finite_float(row[4])
                volume = _to_finite_float(row[5])
                if close_price is None:
                    continue
                series.append(
                    {
                        "timestamp": int(row[0]) if _to_finite_float(row[0]) is not None else 0,
                        "open": open_price,
                        "high": high_price,
                        "low": low_price,
                        "close": close_price,
                        "volume": volume if volume is not None else 0.0,
                    }
                )
            if series:
                return series
            all_http_400 = False
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code != 400:
                all_http_400 = False
            _log_symbol_warning_throttled(
                norm_symbol,
                f"Échec récupération klines sur {url} : HTTP {exc.code}",
                now,
            )
        except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            all_http_400 = False
            _log_symbol_warning_throttled(
                norm_symbol,
                f"Échec récupération klines sur {url} : {type(exc).__name__}",
                now,
            )

    if all_http_400 and last_error is not None:
        _set_symbol_cooldown(norm_symbol, now)
        _append_diag_log(
            f"eclosion: symbole {norm_symbol} ignoré {int(_SYMBOL_COOLDOWN_SEC)}s (HTTP 400 Binance)"
        )

    if last_error is not None:
        raise RuntimeError(f"Source Binance indisponible pour {norm_symbol}: {last_error}") from last_error
    return []


def _build_fetch_metrics() -> Callable[[], tuple[str, str, float | None, float | None, list[dict[str, Any]]]]:
    """Construit un fournisseur de métriques d'éclosion compatible avec LiveScanner.fetch_metrics."""
    raw_symbols = os.environ.get("SONAR_SYMBOLS", "").strip()
    if raw_symbols:
        symbols = [s.strip().upper() for s in raw_symbols.split(",") if s.strip()]
    else:
        single = (os.environ.get("SONAR_SYMBOL", "BTCUSDT").strip() or "BTCUSDT").upper()
        symbols = [single]

    timeframe = os.environ.get("SONAR_TIMEFRAME", "15m").strip() or "15m"
    timeout_sec = _parse_float_env("SONAR_HTTP_TIMEOUT_SEC", default=8.0, min_val=2.0)
    vol_ratio_min = _parse_float_env("SONAR_VOL_RATIO_MIN", default=1.8, min_val=1.0)
    range_max_pct = _parse_float_env("SONAR_RANGE_MAX_PCT", default=3.5, min_val=0.2)
    preview_mode = _parse_bool_env("SONAR_ECLOSION_PREVIEW", default=False)

    def _market_fetch_metrics() -> tuple[str, str, float | None, float | None, list[dict[str, Any]]]:
        candidates: list[tuple[float, str, float | None, float | None, list[dict[str, Any]], dict[str, Any]]] = []
        last_err: Exception | None = None
        now = time.monotonic()

        for symbol in symbols:
            if _is_symbol_in_cooldown(symbol, now):
                continue
            try:
                series = _fetch_binance_klines(
                    symbol=symbol,
                    timeframe=timeframe,
                    limit=80,
                    timeout_sec=timeout_sec,
                )
                trend_norm, momentum_norm, telemetry = _compute_eclosion_metrics(
                    series,
                    vol_ratio_min=vol_ratio_min,
                    range_max_pct=range_max_pct,
                )
                if trend_norm is None or momentum_norm is None:
                    _append_diag_log(f"eclosion: série insuffisante pour {symbol} ({telemetry.get('phase')})")
                    continue

                intensity = abs(trend_norm) * 0.4 + abs(momentum_norm) * 0.6
                phase = telemetry.get("phase")
                if phase in {"ECLOSION_HAUSS", "ECLOSION_BAISS"}:
                    intensity += 0.5
                elif phase == "PRE_ECLOSION":
                    intensity += 0.2
                if telemetry.get("risk_flag") == "LOW_LIQUIDITY":
                    intensity -= 0.5

                candidates.append((intensity, symbol, trend_norm, momentum_norm, series, telemetry))
            except Exception as exc:
                last_err = exc

        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            _, chosen_symbol, trend_norm, momentum_norm, series, telemetry = candidates[0]
            ranking = [
                {"symbol": sym, "timeframe": timeframe, **tel}
                for _, sym, _, _, _, tel in candidates
            ]
            with STATE_LOCK:
                if isinstance(ETAT, dict):
                    ETAT["eclosion"] = {"symbol": chosen_symbol, "timeframe": timeframe, **telemetry}
                    ETAT["eclosions"] = ranking

            phase = telemetry.get("phase")
            if phase in {"ECLOSION_HAUSS", "ECLOSION_BAISS"}:
                _append_diag_log(
                    f"ALERTE {phase} sur {chosen_symbol} "
                    f"(vol_ratio={telemetry['vol_ratio']}x, range={telemetry['range_pct']}%)"
                )
            elif preview_mode and phase == "PRE_ECLOSION":
                _append_diag_log(
                    f"RADAR PRE_ECLOSION sur {chosen_symbol} "
                    f"(vol_ratio={telemetry['vol_ratio']}x, range={telemetry['range_pct']}%)"
                )
            return (chosen_symbol, timeframe, trend_norm, momentum_norm, series)

        fallback_symbol = symbols[0]
        if last_err is not None:
            _log_symbol_warning_throttled(
                "__all__",
                f"eclosion: aucune source valide ({type(last_err).__name__})",
                now,
                min_interval_sec=300.0,
            )
        with STATE_LOCK:
            marche_raw = ETAT.get("marche", []) if isinstance(ETAT, dict) else []
            series_fallback = [dict(item) for item in marche_raw if isinstance(item, dict)][-120:]
            trend_val = _to_finite_float(ETAT.get("trend_norm") if isinstance(ETAT, dict) else None)
            mom_val = _to_finite_float(ETAT.get("momentum_norm") if isinstance(ETAT, dict) else None)
        return (fallback_symbol, timeframe, trend_val, mom_val, series_fallback)

    return _market_fetch_metrics


_scanner_instance: Any = None
_scanner_guard = threading.Lock()


def ensure_live_scanner_started() -> bool:
    """Démarre LiveScanner une seule fois en arrière-plan si SONAR_AUTO_SCAN est actif."""
    if not _auto_scan_enabled():
        logger.info("SONAR_AUTO_SCAN inactif ; démarrage automatique du scanner ignoré.")
        return False

    global _scanner_instance
    with _scanner_guard:
        if _scanner_instance is not None and getattr(_scanner_instance, "is_running", lambda: False)():
            return True

        try:
            from live_scanner import LiveScanner
        except ImportError:
            logger.warning("LiveScanner indisponible ; démarrage automatique ignoré.")
            return False

        interval_sec = _parse_float_env("SONAR_SCAN_INTERVAL_SEC", default=30.0, min_val=5.0)
        max_age_sec = _parse_float_env("SONAR_MAX_AGE_SEC", default=120.0, min_val=10.0)
        fetch_metrics = _build_fetch_metrics()

        scanner = LiveScanner(
            etat=ETAT,
            fetch_metrics=fetch_metrics,
            interval_sec=interval_sec,
            max_age_sec=max_age_sec,
            state_lock=STATE_LOCK,
        )
        scanner.start()
        _scanner_instance = scanner
        logger.info(
            "LiveScanner démarré (interval=%.1fs, max_age=%.1fs).",
            interval_sec,
            max_age_sec,
        )
        return True


def _ensure_dashboard_present() -> None:
    resolved = _resolve_dashboard_path()
    if resolved is None:
        msg = f"WARN: dashboard.html introuvable ({BASE_DIR / 'dashboard.html'})"
        with STATE_LOCK:
            if isinstance(ETAT, dict):
                logs = ETAT.get("logs")
                if hasattr(logs, "append"):
                    logs.append(msg)
                    return
        logger.warning(msg)


def get_app():
    return app


if __name__ == "__main__":
    _ensure_dashboard_present()
    ensure_live_scanner_started()
    port = _parse_port(os.environ.get("PORT"), default=10000)
    app.run(host="0.0.0.0", port=port, threaded=True, use_reloader=False)
