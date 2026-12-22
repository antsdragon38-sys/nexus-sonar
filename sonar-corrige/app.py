import os
import re
import threading
from collections import deque
from datetime import datetime

from flask import Flask, Response, jsonify

from config import FUSEAU, TIMEFRAME
from data_client import fetch_klines

app = Flask(__name__)

ETAT = {
    "signaux": deque(maxlen=50),
    "marche": [],
    "logs": deque(maxlen=100),
    "scan_status": "Initialisation...",
}

_SCANNER_STARTED = False
_SCANNER_LOCK = threading.Lock()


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


DASHBOARD_HTML = ""
