import logging
import os
from collections import deque
from pathlib import Path
from typing import Any

from flask import Flask, Response, jsonify

logger = logging.getLogger("nexus.dashboard")

BASE_DIR = Path(__file__).resolve().parent
DASHBOARD_PATH = BASE_DIR / "dashboard.html"
TEMPLATE_DASHBOARD_PATH = BASE_DIR / "templates" / "dashboard.html"

app = Flask(__name__)

ETAT: dict[str, Any] = {
    "signaux": deque(maxlen=50),
    "marche": [],
    "logs": deque(maxlen=100),
    "scan_status": "Initialisation...",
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
            return sonar_state.get_snapshot()
        if hasattr(sonar_state, "get_etat_payload"):
            payload = sonar_state.get_etat_payload()
            return payload.get("snapshot") if isinstance(payload, dict) else None
        return getattr(sonar_state, "SNAPSHOT", None)
    except Exception:
        return None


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
    return jsonify(
        {
            "scan_status": ETAT["scan_status"],
            "signaux": list(ETAT["signaux"]),
            "marche": ETAT["marche"],
            "logs": list(ETAT["logs"]),
            "snapshot": snapshot,
        }
    ), 200


if __name__ == "__main__":
    raw_port = os.environ.get("PORT", "10000").strip()
    port = int(raw_port) if raw_port.isdigit() else 10000
    app.run(host="0.0.0.0", port=port, threaded=True, use_reloader=False)
