from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Optional, Union

from flask import Flask, Response, jsonify

app = Flask(__name__)

ETAT: dict[str, object] = {
    "status": "running",
    "logs": [],
}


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
    return Response(get_dashboard_html(), mimetype="text/html; charset=utf-8")


@app.get("/api/etat")
def api_etat() -> Response:
    return jsonify(ETAT)


@app.get("/favicon.ico")
def favicon() -> Response:
    return Response(status=204)


@app.get("/healthz")
def healthz() -> tuple[Response, int]:
    return jsonify({"status": "ok", "dashboard_present": resolve_dashboard_path() is not None}), 200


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
