from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import threading
from typing import Any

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
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        if isinstance(value, dict):
            return {str(k): _sanitize_json_value(v) for k, v in value.items()}
        if isinstance(value, (list, tuple)):
            return [_sanitize_json_value(item) for item in value]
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


def _auto_scan_enabled() -> bool:
    raw = os.environ.get("SONAR_AUTO_SCAN", "0").strip().lower()
    return raw in {"1", "true", "yes", "on"}


_scanner_thread: threading.Thread | None = None
_scanner_guard = threading.Lock()


def ensure_live_scanner_started() -> bool:
    """Démarre LiveScanner une seule fois en arrière-plan si SONAR_AUTO_SCAN est actif."""
    if not _auto_scan_enabled():
        return False

    global _scanner_thread
    with _scanner_guard:
        if _scanner_thread is not None and _scanner_thread.is_alive():
            return True

        try:
            from live_scanner import LiveScanner
        except ImportError:
            logger.warning("LiveScanner indisponible ; démarrage automatique ignoré.")
            return False

        def _worker() -> None:
            try:
                scanner = LiveScanner(state_lock=STATE_LOCK)
                if hasattr(scanner, "run_once"):
                    scanner.run_once()
                if hasattr(scanner, "run_forever"):
                    scanner.run_forever()
            except Exception:
                logger.exception("Erreur dans le thread LiveScanner.")

        thread = threading.Thread(target=_worker, name="nexus-live-scanner", daemon=True)
        thread.start()
        _scanner_thread = thread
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
