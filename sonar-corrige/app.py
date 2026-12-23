from __future__ import annotations

import os
from pathlib import Path

from dashboard import (
    ETAT,
    app,
    api_etat,
    favicon,
    get_dashboard_html,
    healthz,
    index,
    resolve_dashboard_path,
)

__all__ = [
    "ETAT",
    "app",
    "api_etat",
    "favicon",
    "get_dashboard_html",
    "healthz",
    "index",
    "resolve_dashboard_path",
]


def _parse_port(raw: str | None, default: int = 10000) -> int:
    if raw is None or not raw.strip():
        return default
    try:
        port = int(raw.strip())
    except ValueError:
        return default
    if not (1 <= port <= 65535):
        return default
    return port


def _ensure_dashboard_present() -> None:
    dashboard_path = resolve_dashboard_path()
    if dashboard_path is not None:
        return
    fallback = Path(__file__).resolve().parent / "dashboard.html"
    logs = ETAT.get("logs")
    if isinstance(logs, list):
        logs.append(f"WARN: dashboard.html introuvable ({fallback})")


if __name__ == "__main__":
    _ensure_dashboard_present()
    port = _parse_port(os.environ.get("PORT"), default=10000)
    app.run(host="0.0.0.0", port=port, threaded=True, use_reloader=False)
