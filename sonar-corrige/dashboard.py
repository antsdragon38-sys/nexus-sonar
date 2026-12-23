from __future__ import annotations

import importlib
import os
from pathlib import Path
import threading
from typing import Any, Callable, Iterable, Optional, Union

from flask import Flask, Response, jsonify

app = Flask(__name__)

ETAT: dict[str, Any] = {
    "status": "running",
    "scan_status": "Initialisation",
    "logs": [],
}

_SCANNER_HOOK_LOCK = threading.Lock()
_SCANNER_HOOK_STARTED = False


def _load_scanner_module() -> Any | None:
    try:
        return importlib.import_module("dashboard")
    except Exception:
        return None


def _ensure_scanner_started() -> None:
    global _SCANNER_HOOK_STARTED
    mod = _load_scanner_module()
    if mod is None:
        return

    ensure_fn: Callable[[], None] | None = getattr(mod, "ensure_background_scanner", None)
    if callable(ensure_fn):
        ensure_fn()
        return

    run_fn: Callable[[], None] | None = getattr(mod, "run_scan_cycle", None)
    if not callable(run_fn):
        return

    with _SCANNER_HOOK_LOCK:
        if _SCANNER_HOOK_STARTED:
            return
        thread = threading.Thread(target=run_fn, name="sonar-fallback-scan", daemon=True)
        thread.start()
        _SCANNER_HOOK_STARTED = True


def _is_valid_path_token(value: str) -> bool:
    return bool(value.strip()) and "\x00" not in value


def _safe_resolve_file(candidate: Path) -> Optional[Path]:
    try:
        resolved = candidate.resolve()
        if resolved.is_file():
            return resolved
    except OSError:
        return None
    return None


def _resolve_dashboard_path() -> Optional[Path]:
    """Résout le chemin interne par défaut du tableau de bord HTML."""
    base_dir = Path(__file__).resolve().parent
    candidates = (
        base_dir / "dashboard.html",
        base_dir / "templates" / "dashboard.html",
        base_dir / "static" / "dashboard.html",
        Path.cwd() / "dashboard.html",
    )
    for candidate in candidates:
        resolved = _safe_resolve_file(candidate)
        if resolved is not None:
            return resolved
    return None


def resolve_dashboard_path(
    filename: Optional[str] = None,
    search_dirs: Optional[Iterable[Union[str, Path]]] = None,
) -> Optional[Path]:
    """Résout le chemin du fichier HTML du tableau de bord avec validation et repli sûr."""
    base_dir = Path(__file__).resolve().parent

    env_raw = os.getenv("SONAR_DASHBOARD_PATH", "").strip()
    if _is_valid_path_token(env_raw):
        env_path = Path(env_raw)
        target = env_path if env_path.is_absolute() else (base_dir / env_path)
        resolved_env = _safe_resolve_file(target)
        if resolved_env is not None:
            return resolved_env

    if filename is None and search_dirs is None:
        return _resolve_dashboard_path()

    names = (
        [filename.strip()]
        if isinstance(filename, str) and _is_valid_path_token(filename)
        else ["dashboard.html", "live_sonar.html", "index.html"]
    )

    directories: list[Path] = []
    if search_dirs is not None:
        for directory in search_dirs:
            raw_dir = str(directory)
            if not _is_valid_path_token(raw_dir):
                continue
            path_dir = Path(raw_dir.strip())
            directories.append(path_dir if path_dir.is_absolute() else (base_dir / path_dir))
    else:
        directories = [base_dir, base_dir / "templates", base_dir / "static", Path.cwd()]

    for directory in directories:
        for name in names:
            resolved = _safe_resolve_file(directory / name)
            if resolved is not None:
                return resolved

    return None


def get_dashboard_html() -> str:
    """Retourne le contenu HTML du tableau de bord ou un repli minimal valide."""
    path = resolve_dashboard_path()
    if path is None:
        return "<!doctype html><html><body><h1>Nexus Sonar</h1><p>dashboard.html introuvable.</p></body></html>"
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        return f"<!doctype html><html><body><h1>Nexus Sonar</h1><p>Erreur lecture dashboard: {exc}</p></body></html>"


@app.get("/")
def index() -> Response:
    _ensure_scanner_started()
    return Response(get_dashboard_html(), mimetype="text/html; charset=utf-8")


@app.get("/api/etat")
def api_etat() -> Response:
    _ensure_scanner_started()
    mod = _load_scanner_module()
    if mod is not None:
        remote_etat = getattr(mod, "ETAT", None)
        build_fn: Callable[[dict[str, Any]], dict[str, Any]] | None = getattr(mod, "build_etat_payload", None)
        if isinstance(remote_etat, dict) and callable(build_fn):
            return jsonify(build_fn(remote_etat))
        if isinstance(remote_etat, dict):
            return jsonify(remote_etat)
    return jsonify(ETAT)


@app.get("/favicon.ico")
def favicon() -> Response:
    return Response(status=204)


@app.get("/healthz")
def healthz() -> tuple[Response, int]:
    _ensure_scanner_started()
    mod = _load_scanner_module()
    extra: dict[str, Any] = {}
    if mod is not None:
        symbols = getattr(mod, "SONAR_SYMBOLS", None)
        cache = getattr(mod, "_SYMBOL_RESULTS", None)
        etat_remote = getattr(mod, "ETAT", None)
        if isinstance(symbols, list):
            extra["universe_size"] = len(symbols)
        if isinstance(cache, dict):
            extra["cached_symbols"] = len(cache)
        if isinstance(etat_remote, dict) and isinstance(etat_remote.get("last_scan_ts"), (int, float)):
            import time

            extra["age_sec"] = max(0, int(time.time() - float(etat_remote["last_scan_ts"])))

    return (
        jsonify(
            {
                "status": "ok",
                "dashboard_present": resolve_dashboard_path() is not None,
                **extra,
            }
        ),
        200,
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
