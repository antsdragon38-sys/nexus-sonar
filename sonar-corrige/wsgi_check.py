import importlib
import sys


def main() -> int:
    module_name = sys.argv[1] if len(sys.argv) > 1 else "app"
    attr_name = sys.argv[2] if len(sys.argv) > 2 else "app"
    mod = importlib.import_module(module_name)
    obj = getattr(mod, attr_name, None)
    if obj is None or not callable(obj):
        print(f"FAIL: {module_name}:{attr_name} introuvable ou non callable")
        return 1
    print(f"OK: {module_name}:{attr_name} prêt pour gunicorn")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
