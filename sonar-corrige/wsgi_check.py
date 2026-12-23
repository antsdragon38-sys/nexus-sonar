from __future__ import annotations

import importlib
import sys
from typing import Any, Callable


def _validate_target(module_name: str, attr_name: str) -> tuple[bool, str]:
    cleaned_module = module_name.strip()
    cleaned_attr = attr_name.strip()
    if not cleaned_module or not cleaned_attr:
        return False, "FAIL: nom de module ou d'attribut vide"

    try:
        mod = importlib.import_module(cleaned_module)
    except Exception as exc:
        return False, f"FAIL: impossible d'importer {cleaned_module} ({type(exc).__name__}: {exc})"

    obj: Any = getattr(mod, cleaned_attr, None)
    if obj is None or not callable(obj):
        return False, f"FAIL: {cleaned_module}:{cleaned_attr} introuvable ou non callable"

    test_client_fn: Callable[[], Any] | None = getattr(obj, "test_client", None)
    if callable(test_client_fn):
        try:
            client = test_client_fn()
            response = client.get("/healthz")
            status_code = getattr(response, "status_code", None)
            if status_code != 200:
                return False, f"FAIL: /healthz a retourné {status_code}"
        except Exception as exc:
            return False, f"FAIL: échec smoke test /healthz ({type(exc).__name__}: {exc})"

    return True, f"OK: {cleaned_module}:{cleaned_attr} prêt pour gunicorn"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    module_name = args[0] if len(args) > 0 else "app"
    attr_name = args[1] if len(args) > 1 else "app"

    ok, message = _validate_target(module_name, attr_name)
    print(message)
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
 __future__ import annotations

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
