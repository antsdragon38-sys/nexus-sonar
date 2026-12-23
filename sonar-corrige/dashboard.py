from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable, Optional, Union


def resolve_dashboard_path(
    filename: Optional[str] = None,
    search_dirs: Optional[Iterable[Union[str, Path]]] = None,
) -> Path:
    """Résout le chemin du fichier HTML du tableau de bord avec repli déterministe."""
    base_dir = Path(__file__).resolve().parent
    env_override = os.getenv("SONAR_DASHBOARD_PATH", "").strip()

    if env_override:
        override_path = Path(env_override)
        if not override_path.is_absolute():
            override_path = base_dir / override_path
        if override_path.is_file():
            return override_path

    candidates_names = (
        [filename.strip()]
        if filename and filename.strip()
        else ["dashboard.html", "live_sonar.html", "index.html"]
    )
    directories = (
        [Path(d) for d in search_dirs]
        if search_dirs is not None
        else [
            base_dir,
            base_dir / "templates",
            base_dir / "static",
            Path.cwd(),
        ]
    )

    for directory in directories:
        for name in candidates_names:
            candidate = directory / name
            if candidate.is_file():
                return candidate

    return base_dir / candidates_names[0]
