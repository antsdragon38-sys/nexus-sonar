from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Any

from flask import Response, jsonify

logger = logging.getLogger("nexus.app")

BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_CANDIDATES: tuple[Path, ...] = (
    BASE_DIR / "dashboard.html",
    BASE_DIR / "templates" / "dashboard.html",
)

_SCANNER_LOCK = threading.Lock()
_SCANNER_STARTED = False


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
    except OSError as exc:
        logger.exception("Impossible de lire %s", path)
        return (
            "<!doctype html><html lang='fr'><head><meta charset='utf-8'>"
            "<title>Nexus Sonar</title></head><body><h1>Nexus Sonar</h1>"
            f"<p>Erreur de lecture HTML : {exc}</p></body></html>"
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
        "snapshot": None,
    }

ETAT: Any = _etat

try:
    from dashboard import resolve_dashboard_path as _resolve_dashboard_path
except ImportError:
    _resolve_dashboard_path = _fallback_resolve_dashboard_path

try:
    from dashboard import get_dashboard_html as _get_dashboard_html
except ImportError:
    _get_dashboard_html = _fallback_dashboard_html


def _append_log(message: str) -> None:
    if isinstance(ETAT, dict):
        logs = ETAT.get("logs")
        if hasattr(logs, "append"):
            logs.append(message)
            return
    logger.warning(message)


def _sync_snapshot() -> Any:
    if isinstance(ETAT, dict) and ETAT.get("snapshot") is not None:
        return ETAT.get("snapshot")
    try:
        import dashboard as _dashboard_mod

        sonar_state = getattr(_dashboard_mod, "sonar_state", None)
        if sonar_state is not None:
            if hasattr(sonar_state, "get_etat_payload"):
                payload = sonar_state.get_etat_payload()
                if isinstance(payload, dict) and payload.get("snapshot") is not None:
                    return payload.get("snapshot")
            snap = getattr(sonar_state, "SNAPSHOT", None)
            if snap is not None:
                return snap
    except Exception as exc:
        logger.debug("Lecture snapshot secondaire impossible : %s", exc)
    return ETAT.get("snapshot") if isinstance(ETAT, dict) else None


def _start_scanner_once() -> None:
    global _SCANNER_STARTED
    if os.environ.get("SONAR_DISABLE_AUTOSCAN", "").strip().lower() in {"1", "true", "yes"}:
        logger.info("Autoscan désactivé via SONAR_DISABLE_AUTOSCAN")
        return

    with _SCANNER_LOCK:
        if _SCANNER_STARTED:
            return
        try:
            from live_scanner import LiveScanner
        except ImportError as exc:
            _append_log(f"WARN: LiveScanner indisponible ({exc})")
            return

        try:
            scanner = LiveScanner()
            if hasattr(scanner, "start"):
                scanner.start()
            elif hasattr(scanner, "demarrer"):
                scanner.demarrer()
            else:
                thread = threading.Thread(target=scanner.run, name="nexus-live-scanner", daemon=True)
                thread.start()
            _SCANNER_STARTED = True
            _append_log("INFO: LiveScanner démarré depuis app.py")
        except Exception as exc:
            logger.exception("Échec du démarrage de LiveScanner")
            _append_log(f"ERROR: LiveScanner non démarré ({exc})")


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
                "scanner_started": _SCANNER_STARTED,
            }
        ), 200


if not _has_rule("/favicon.ico"):

    @app.get("/favicon.ico")
    def favicon():
        return ("", 204)


if not _has_rule("/api/etat"):

    @app.get("/api/etat")
    def api_etat():
        payload = ETAT if isinstance(ETAT, dict) else {}
        return jsonify(
            {
                "scan_status": payload.get("scan_status", "Initialisation..."),
                "signaux": list(payload.get("signaux", [])),
                "marche": list(payload.get("marche", [])),
                "logs": list(payload.get("logs", [])),
                "snapshot": _sync_snapshot(),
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


def _ensure_dashboard_present() -> None:
    resolved = _resolve_dashboard_path()
    if resolved is None:
        _append_log(f"WARN: dashboard.html introuvable ({BASE_DIR / 'dashboard.html'})")


def get_app():
    _ensure_dashboard_present()
    _start_scanner_once()
    return app


if __name__ == "__main__":
    _ensure_dashboard_present()
    _start_scanner_once()
    port = _parse_port(os.environ.get("PORT"), default=10000)
    app.run(host="0.0.0.0", port=port, threaded=True, use_reloader=False)
