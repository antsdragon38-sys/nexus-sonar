import threading

from sonar_fixes import build_snapshot

state_lock = threading.Lock()
latest_state = {"marche": [], "signaux": [], "snapshot": {}}
prev_pairs_count: int | None = None


def update_sonar_state(market_rows: list[dict], signals: list[dict]) -> dict:
    global prev_pairs_count
    with state_lock:
        snapshot = build_snapshot(market_rows, signals, prev_count=prev_pairs_count)
        prev_pairs_count = snapshot["pairs_count"]
        latest_state["marche"] = market_rows
        latest_state["signaux"] = signals
        latest_state["snapshot"] = snapshot
        return snapshot


def get_etat_payload() -> dict:
    with state_lock:
        return {
            "marche": list(latest_state["marche"]),
            "signaux": list(latest_state["signaux"]),
            "snapshot": dict(latest_state["snapshot"]),
        }


def get_snapshot() -> dict:
    with state_lock:
        return dict(latest_state["snapshot"])
