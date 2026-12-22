import copy
import threading
from typing import Any, Dict, Optional

_LOCK = threading.Lock()
SNAPSHOT: Optional[Dict[str, Any]] = None


def set_snapshot(snapshot: Optional[Dict[str, Any]]) -> None:
    """Enregistre une copie défensive du snapshot de diagnostic."""
    global SNAPSHOT
    with _LOCK:
        SNAPSHOT = copy.deepcopy(snapshot) if snapshot is not None else None


def update_snapshot(patch: Dict[str, Any]) -> Dict[str, Any]:
    """Fusionne un dictionnaire partiel dans le snapshot courant."""
    global SNAPSHOT
    with _LOCK:
        base = copy.deepcopy(SNAPSHOT) if isinstance(SNAPSHOT, dict) else {}
        base.update(copy.deepcopy(patch))
        SNAPSHOT = base
        return copy.deepcopy(SNAPSHOT)


def get_snapshot() -> Optional[Dict[str, Any]]:
    """Retourne une copie du dernier snapshot publié (ou None)."""
    with _LOCK:
        return copy.deepcopy(SNAPSHOT) if SNAPSHOT is not None else None


def clear_snapshot() -> None:
    """Réinitialise le snapshot."""
    global SNAPSHOT
    with _LOCK:
        SNAPSHOT = None


def get_etat_payload() -> Dict[str, Any]:
    """Compatibilité avec les appelants attendant {'snapshot': ...}."""
    return {"snapshot": get_snapshot()}
