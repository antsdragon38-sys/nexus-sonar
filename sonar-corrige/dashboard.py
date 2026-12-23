from __future__ import annotations

import logging
import os
import threading
from collections import deque
from pathlib import Path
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


def _resolve_dashboard_path() -> Path | None:
    for candidate in (DASHBOARD_PATH, TEMPLATE_DASHBOARD_PATH):
        if candidate.is_file():
            return candidate
    return None


def get_dashboard_html() -> str:
    path = _resolve_dashboard_path()
    if path is None:
        return (
            "<!doctype html><html><head><meta charset='utf-8'><title>Nexus Sonar</title></head>"
            "<body><h1>Nexus Sonar</h1><p>dashboard.html manquant.</p></body></html>"
        )
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.exception("Lecture impossible de %s", path)
        return (
            "<!doctype html><html><head><meta charset='utf-8'><title>Nexus Sonar</title></head>"
            f"<body><h1>Nexus Sonar</h1><p>Erreur de lecture HTML : {exc}</p></body></html>"
        )


def _get_snapshot() -> Any:
    try:
        import sonar_state

        if hasattr(sonar_state, "get_snapshot"):
            snap = sonar_state.get_snapshot()
            if snap is not None:
                return snap
        if hasattr(sonar_state, "get_etat_payload"):
            payload = sonar_state.get_etat_payload()
            if isinstance(payload, dict) and payload.get("snapshot") is not None:
                return payload.get("snapshot")
        snap = getattr(sonar_state, "SNAPSHOT", None)
        if snap is not None:
            return snap
    except ImportError as exc:
        logger.debug("Module sonar_state absent : %s", exc)
    except Exception as exc:
        logger.warning("Lecture snapshot sonar_state en échec : %s", exc)

    with _ETAT_LOCK:
        return ETAT.get("snapshot")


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
            "scan_status": ETAT.get("scan_status", "Initialisation..."),
            "signaux": list(ETAT.get("signaux", ())),
            "marche": list(ETAT.get("marche", ())),
            "logs": list(ETAT.get("logs", ())),
            "snapshot": snapshot,
        }
    return jsonify(payload), 200


if __name__ == "__main__":
    port = _parse_port(os.environ.get("PORT"), default=10000)
    app.run(host="0.0.0.0", port=port, threaded=True, use_reloader=False)
