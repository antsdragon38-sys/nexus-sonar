from __future__ import annotations

import importlib
import sys


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    module_name = (args[0] if len(args) > 0 else "app").strip()
    attr_name = (args[1] if len(args) > 1 else "app").strip()

    if not module_name or not attr_name:
        print("FAIL: nom de module ou d'attribut vide")
        return 1

    try:
        mod = importlib.import_module(module_name)
    except Exception as exc:
        print(f"FAIL: impossible d'importer {module_name} ({type(exc).__name__}: {exc})")
        return 1

    obj = getattr(mod, attr_name, None)
    if obj is None or not callable(obj):
        print(f"FAIL: {module_name}:{attr_name} introuvable ou non callable")
        return 1

    print(f"OK: {module_name}:{attr_name} prêt pour gunicorn")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
