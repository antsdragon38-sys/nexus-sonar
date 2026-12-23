from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Optional, Union


def resolve_dashboard_path(
    filename: Optional[str] = None,
    search_dirs: Optional[Iterable[Union[str, Path]]] = None,
) -> Optional[Path]:
    """Résout le chemin du fichier HTML du tableau de bord avec validation et repli sûr."""
    base_dir = Path(__file__).resolve().parent

    env_raw = os.getenv("SONAR_DASHBOARD_PATH", "").strip()
    if env_raw:
        env_path = Path(env_raw)
        resolved_env = env_path if env_path.is_absolute() else (base_dir / env_path)
        try:
            resolved_env = resolved_env.resolve()
        except OSError:
            resolved_env = None
        if resolved_env is not None and resolved_env.is_file():
            return resolved_env

    existing_private = globals().get("_resolve_dashboard_path")
    if callable(existing_private) and filename is None and search_dirs is None:
        private_path = existing_private()
        if private_path is not None:
            return Path(private_path)

    candidate_names = (
        [filename.strip()]
        if isinstance(filename, str) and filename.strip()
        else ["dashboard.html", "live_sonar.html", "index.html"]
    )

    directories = (
        [Path(d) for d in search_dirs if str(d).strip()]
        if search_dirs is not None
        else [
            base_dir,
            base_dir / "templates",
            base_dir / "static",
            Path.cwd(),
        ]
    )

    for directory in directories:
        resolved_dir = directory if directory.is_absolute() else (base_dir / directory)
        for name in candidate_names:
            if not name or "\x00" in name:
                continue
            candidate = resolved_dir / name
            try:
                if candidate.is_file():
                    return candidate.resolve()
            except OSError:
                continue

    return None
