from __future__ import annotations

import json
import logging
import math
import os
import threading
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


# Importation du socle Flask et de l'état partagé depuis dashboard.py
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
        return jsonify(
            {
                "scan_status": status,
                "signaux": signaux,
                "marche": marche,
                "logs": logs,
                "snapshot": snapshot,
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


def _auto_scan_enabled() -> bool:
    raw = os.environ.get("SONAR_AUTO_SCAN", "0").strip().lower()
    return raw in {"1", "true", "yes", "on"}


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


def _compute_metrics_from_closes(closes: list[float]) -> tuple[float | None, float | None]:
    """Calcule trend_norm et momentum_norm bornés dans [-1, 1] à partir de clôtures."""
    if len(closes) < 5:
        return None, None
    last_close = closes[-1]
    if last_close <= 0:
        return None, None

    fast_window = closes[-min(len(closes), 10) :]
    slow_window = closes[-min(len(closes), 30) :]
    ema_fast = sum(fast_window) / len(fast_window)
    ema_slow = sum(slow_window) / len(slow_window)

    trend_raw = (ema_fast - ema_slow) / ema_slow if ema_slow > 0 else 0.0
    mom_base = closes[-min(len(closes), 6)]
    mom_raw = (last_close - mom_base) / mom_base if mom_base > 0 else 0.0

    trend_norm = max(-1.0, min(1.0, trend_raw * 40.0))
    momentum_norm = max(-1.0, min(1.0, mom_raw * 30.0))
    return round(trend_norm, 4), round(momentum_norm, 4)


def _fetch_binance_klines(
    symbol: str,
    timeframe: str,
    limit: int = 60,
    timeout_sec: float = 8.0,
) -> list[dict[str, Any]]:
    """Récupère les bougies publiques Binance Spot (avec repli sur data-api.binance.vision)."""
    query = urllib.parse.urlencode(
        {
            "symbol": symbol.upper(),
            "interval": timeframe,
            "limit": max(10, min(limit, 200)),
        }
    )
    endpoints = (
        f"https://api.binance.com/api/v3/klines?{query}",
        f"https://data-api.binance.vision/api/v3/klines?{query}",
    )

    last_error: Exception | None = None
    for url in endpoints:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "NexusSonar/1.0 (+https://mon-sonar-1.onrender.com)"},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                raw_body = resp.read().decode("utf-8")
            rows = json.loads(raw_body)
            if not isinstance(rows, list) or not rows:
                continue
            series: list[dict[str, Any]] = []
            for row in rows:
                if not isinstance(row, list) or len(row) < 5:
                    continue
                open_price = _to_finite_float(row[1])
                high_price = _to_finite_float(row[2])
                low_price = _to_finite_float(row[3])
                close_price = _to_finite_float(row[4])
                if close_price is None:
                    continue
                series.append(
                    {
                        "timestamp": int(row[0]) if _to_finite_float(row[0]) is not None else 0,
                        "open": open_price,
                        "high": high_price,
                        "low": low_price,
                        "close": close_price,
                    }
                )
            if series:
                return series
        except (urllib.error.URLError, TimeoutError, ValueError, json.JSONDecodeError) as exc:
            last_error = exc
            logger.warning("Échec récupération klines sur %s : %s", url, exc)

    if last_error is not None:
        raise RuntimeError(f"Source Binance indisponible: {last_error}") from last_error
    return []


def _build_fetch_metrics() -> Callable[[], tuple[str, str, float | None, float | None, list[dict[str, Any]]]]:
    """Construit un fournisseur de métriques compatible avec LiveScanner.fetch_metrics."""
    try:
        import dashboard as _dash_mod

        for attr in ("fetch_metrics", "get_scanner_metrics", "collect_metrics"):
            fn = getattr(_dash_mod, attr, None)
            if callable(fn):
                return fn
    except Exception:
        logger.debug("Aucun fournisseur de métriques natif dans dashboard.py", exc_info=True)

    symbol = (os.environ.get("SONAR_SYMBOL", "BTCUSDT").strip() or "BTCUSDT").upper()
    timeframe = os.environ.get("SONAR_TIMEFRAME", "15m").strip() or "15m"
    timeout_sec = _parse_float_env("SONAR_HTTP_TIMEOUT_SEC", default=8.0, min_val=2.0)

    def _market_fetch_metrics() -> tuple[str, str, float | None, float | None, list[dict[str, Any]]]:
        try:
            series = _fetch_binance_klines(
                symbol=symbol,
                timeframe=timeframe,
                limit=60,
                timeout_sec=timeout_sec,
            )
            closes = [
                c
                for item in series
                if (c := _to_finite_float(item.get("close"))) is not None
            ]
            trend_norm, momentum_norm = _compute_metrics_from_closes(closes)
            if trend_norm is None or momentum_norm is None:
                _append_diag_log(f"fetch_metrics: série insuffisante ({len(closes)} points) pour {symbol}")
                return (symbol, timeframe, None, None, series)
            return (symbol, timeframe, trend_norm, momentum_norm, series)
        except Exception as exc:
            _append_diag_log(f"fetch_metrics fallback ({symbol} {timeframe}): {exc}")
            with STATE_LOCK:
                marche_raw = ETAT.get("marche", []) if isinstance(ETAT, dict) else []
                series_fallback = [dict(item) for item in marche_raw if isinstance(item, dict)][-120:]
                trend_val = _to_finite_float(ETAT.get("trend_norm") if isinstance(ETAT, dict) else None)
                mom_val = _to_finite_float(ETAT.get("momentum_norm") if isinstance(ETAT, dict) else None)
            return (symbol, timeframe, trend_val, mom_val, series_fallback)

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
