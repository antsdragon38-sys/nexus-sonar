import os
from collections import deque
from flask import Flask, Response, jsonify

from config import FUSEAU, TIMEFRAME  # noqa: F401
from data_client import fetch_klines  # noqa: F401

app = Flask(__name__)

ETAT = {
    "signaux": deque(maxlen=50),
    "marche": [],
    "logs": deque(maxlen=100),
    "scan_status": "Initialisation...",
}

DASHBOARD_HTML = "<!doctype html><html><body><h1>Nexus Sonar</h1><p>Service actif.</p></body></html>"


def _get_snapshot():
    try:
        import sonar_state

        if hasattr(sonar_state, "get_snapshot"):
            return sonar_state.get_snapshot()
        if hasattr(sonar_state, "get_etat_payload"):
            return sonar_state.get_etat_payload().get("snapshot")
        return getattr(sonar_state, "SNAPSHOT", None)
    except Exception:
        return None


@app.get("/")
def index():
    return Response(DASHBOARD_HTML, mimetype="text/html; charset=utf-8")


@app.get("/healthz")
def healthz():
    return jsonify({"status": "ok"}), 200


@app.get("/api/etat")
def api_etat():
    snapshot = _get_snapshot()
    return jsonify({
        "scan_status": ETAT["scan_status"],
        "signaux": list(ETAT["signaux"]),
        "marche": ETAT["marche"],
        "logs": list(ETAT["logs"]),
        "snapshot": snapshot,
    }), 200


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "10000"))
    app.run(host="0.0.0.0", port=port, threaded=True)
