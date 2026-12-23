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
        try:
            if candidate.is_file():
                return candidate.resolve()
        except OSError:
            continue
    return None


def resolve_dashboard_path(
    filename: Optional[str] = None,
    search_dirs: Optional[Iterable[Union[str, Path]]] = None,
) -> Optional[Path]:
    """Résout le chemin du fichier HTML du tableau de bord avec validation et repli sûr."""
    base_dir = Path(__file__).resolve().parent

    env_raw = os.getenv("SONAR_DASHBOARD_PATH", "").strip()
    if env_raw and "\x00" not in env_raw:
        env_path = Path(env_raw)
        resolved_env = env_path if env_path.is_absolute() else (base_dir / env_path)
        try:
            candidate_env = resolved_env.resolve()
            if candidate_env.is_file():
                return candidate_env
        except OSError:
            pass

    if filename is None and search_dirs is None:
        return _resolve_dashboard_path()

    names = (
        [filename.strip()]
        if isinstance(filename, str) and filename.strip() and "\x00" not in filename
        else ["dashboard.html", "live_sonar.html", "index.html"]
    )

    directories = (
        [Path(d) for d in search_dirs if str(d).strip() and "\x00" not in str(d)]
        if search_dirs is not None
        else [base_dir, base_dir / "templates", base_dir / "static", Path.cwd()]
    )

    for directory in directories:
        resolved_dir = directory if directory.is_absolute() else (base_dir / directory)
        for name in names:
            candidate = resolved_dir / name
            try:
                if candidate.is_file():
                    return candidate.resolve()
            except OSError:
                continue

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
