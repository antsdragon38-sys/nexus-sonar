import logging
import os
import threading
import time
from typing import Callable

from dashboard import app
from live_scanner import lancer_live

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("nexus.entrypoint")

_bot_lock = threading.Lock()
_bot_thread: threading.Thread | None = None


def _parse_port(raw: str | None, default: int = 8080) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        port = int(raw.strip())
    except ValueError as exc:
        raise ValueError(f"PORT invalide : {raw!r}") from exc
    if not (1 <= port <= 65535):
        raise ValueError(f"PORT hors limites (1-65535) : {port}")
    return port


def _run_bot_loop(runner: Callable[[], None], retry_delay_s: float = 10.0) -> None:
    while True:
        try:
            runner()
            logger.warning("lancer_live() s'est terminé normalement ; redémarrage dans %.0fs", retry_delay_s)
        except Exception:
            logger.exception("Erreur critique dans lancer_live() ; redémarrage dans %.0fs", retry_delay_s)
        time.sleep(retry_delay_s)


def ensure_bot_started() -> threading.Thread | None:
    global _bot_thread
    if os.environ.get("SONAR_DISABLE_AUTOSCAN") == "1":
        logger.info("Autoscan désactivé via SONAR_DISABLE_AUTOSCAN=1")
        return None

    with _bot_lock:
        if _bot_thread is not None and _bot_thread.is_alive():
            return _bot_thread
        _bot_thread = threading.Thread(
            target=_run_bot_loop,
            args=(lancer_live,),
            name="nexus-live-scanner",
            daemon=True,
        )
        _bot_thread.start()
        return _bot_thread


if __name__ == "__main__":
    port = _parse_port(os.environ.get("PORT"), default=8080)
    ensure_bot_started()
    app.run(host="0.0.0.0", port=port, threaded=True, use_reloader=False)
