from __future__ import annotations

from collections import deque
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
import html
import logging
import os
from pathlib import Path
import threading
from typing import Any

from flask import Flask, Response, jsonify

logger = logging.getLogger("nexus.dashboard")

BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_PATH = BASE_DIR / "dashboard.html"
TEMPLATE_DASHBOARD_PATH = BASE_DIR / "templates" / "dashboard.html"

app = Flask(__name__)

_ETAT_LOCK = threading.Lock()

ETAT: dict[str, Any] = {
    "signaux": deque(maxlen=50),
    "marche": [],
    "logs": deque(maxlen=100),
    "scan_status": "Initialisation...",
    "snapshot": None,
}


def _to_json_safe(value: Any, depth: int = 0) -> Any:
    """Convertit récursivement un objet en structure sérialisable JSON."""
    if depth > 8:
        return str(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        return dt.isoformat()
    if is_dataclass(value) and not isinstance(value, type):
        return _to_json_safe(asdict(value), depth + 1)
    if isinstance(value, dict):
        return {str(k): _to_json_safe(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, deque, set)):
        return [_to_json_safe(item, depth + 1) for item in value]
    if hasattr(value, "to_dict") and callable(value.to_dict):
        try:
            return _to_json_safe(value.to_dict(), depth + 1)
        except Exception:
            return str(value)
    return str(value)


def _resolve_dashboard_path() -> Path | None:
    for candidate in (DASHBOARD_PATH, TEMPLATE_DASHBOARD_PATH):
        if candidate.is_file():
            return candidate
    return None


def _render_fallback_html(title: str, message: str) -> str:
    safe_title = html.escape(title, quote=True)
    safe_message = html.escape(message, quote=True)
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{safe_title}</title></head>"
        f"<body><h1>{safe_title}</h1><p>{safe_message}</p></body></html>"
    )


def get_dashboard_html() -> str:
    path = _resolve_dashboard_path()
    if path is None:
        return _render_fallback_html("Nexus Sonar", "dashboard.html manquant.")
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.exception("Lecture impossible de %s", path)
        return _render_fallback_html(
            "Nexus Sonar",
            "Erreur interne lors du chargement de l'interface.",
        )


def _get_snapshot() -> Any:
    try:
        import sonar_state

        if hasattr(sonar_state, "get_snapshot") and callable(sonar_state.get_snapshot):
            snap = sonar_state.get_snapshot()
            if snap is not None:
                return _to_json_safe(snap)
        if hasattr(sonar_state, "get_etat_payload") and callable(sonar_state.get_etat_payload):
            payload = sonar_state.get_etat_payload()
            if isinstance(payload, dict) and payload.get("snapshot") is not None:
                return _to_json_safe(payload.get("snapshot"))
        snap = getattr(sonar_state, "SNAPSHOT", None)
        if snap is not None:
            return _to_json_safe(snap)
    except ImportError as exc:
        logger.debug("Module sonar_state absent : %s", exc)
    except Exception as exc:
        logger.warning("Lecture snapshot sonar_state en échec : %s", exc)

    with _ETAT_LOCK:
        return _to_json_safe(ETAT.get("snapshot"))


def _parse_port(raw: str | None, default: int = 10000) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        port = int(raw.strip())
    except ValueError:
        logger.warning("PORT invalide (%r), repli sur %d", raw, default)
        return default
    if not (1 <= port <= 65535):
        logger.warning("PORT hors plage (%d), repli sur %d", port, default)
        return default
    return port


@app.get("/")
def index() -> Response:
    return Response(get_dashboard_html(), mimetype="text/html; charset=utf-8")


@app.get("/healthz")
def healthz():
    return jsonify({"status": "ok", "dashboard_present": _resolve_dashboard_path() is not None}), 200


@app.get("/favicon.ico")
def favicon():
    return ("", 204)


@app.get("/api/etat")
def api_etat():
    snapshot = _get_snapshot()
    with _ETAT_LOCK:
        payload = {
            "scan_status": _to_json_safe(ETAT.get("scan_status", "Initialisation...")),
            "signaux": _to_json_safe(list(ETAT.get("signaux", ()))),
            "marche": _to_json_safe(list(ETAT.get("marche", ()))),
            "logs": _to_json_safe(list(ETAT.get("logs", ()))),
            "snapshot": snapshot,
        }
    return jsonify(payload), 200


if __name__ == "__main__":
    port = _parse_port(os.environ.get("PORT"), default=10000)
    app.run(host="0.0.0.0", port=port, threaded=True, use_reloader=False)
