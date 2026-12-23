from __future__ import annotations

import importlib
import os
import threading
import time
import traceback as _tb
from pathlib import Path
from typing import Any, Iterable, Optional, Union

from flask import Flask, Response, g, jsonify, request

from sonar_engine import SonarConfig, build_pepites, evaluate_candidate
from sonar_store import SonarStore

app = Flask(__name__)

ETAT: dict[str, Any] = {
    "status": "running",
    "scan_status": "Initialisation",
    "logs": [],
}

_SCANNER_LOCK = threading.Lock()
_SCANNER_INSTANCE: Any | None = None
_SCANNER_MODE: str = "none"
_SCANNER_ERROR: str | None = None
_STORE_LOCK = threading.Lock()
_STORE_INSTANCE: SonarStore | None = None


def _parse_csv_env(name: str, default: str) -> list[str]:
    raw = os.getenv(name, default)
    items = [part.strip().upper() for part in raw.split(",") if part.strip()]
    return list(dict.fromkeys(items))


def _get_sonar_config() -> SonarConfig:
    return SonarConfig(
        conviction_threshold=float(os.getenv("SONAR_CONVICTION_THRESHOLD", "0.55")),
        min_vol_ratio=float(os.getenv("SONAR_MIN_VOL_RATIO", "1.20")),
        max_atr_pct=float(os.getenv("SONAR_MAX_ATR_PCT", "8.0")),
        account_equity=float(os.getenv("SONAR_PAPER_EQUITY", "10000.0")),
        risk_per_trade_pct=float(os.getenv("SONAR_RISK_PER_TRADE_PCT", "0.01")),
        fee_bps=float(os.getenv("SONAR_FEE_BPS", "10.0")),
        slippage_bps=float(os.getenv("SONAR_SLIPPAGE_BPS", "8.0")),
    )


def _get_store() -> SonarStore | None:
    global _STORE_INSTANCE
    if os.getenv("SONAR_STORE_ENABLED", "1").strip().lower() in ("0", "false", "no"):
        return None
    with _STORE_LOCK:
        if _STORE_INSTANCE is not None:
            return _STORE_INSTANCE
        try:
            _STORE_INSTANCE = SonarStore(os.getenv("SONAR_DB_PATH"))
        except OSError:
            return None
        return _STORE_INSTANCE


def _fetch_live_metrics() -> tuple[str, str, float | None, float | None, list[dict[str, Any]]]:
    symbol = "BTCUSDT"
    try:
        dc = importlib.import_module("data_client")
        get_syms = getattr(dc, "get_symboles", None)
        if callable(get_syms):
            syms = get_syms()
            if isinstance(syms, (list, tuple)) and syms:
                symbol = str(syms[0])

        fetch_klines = getattr(dc, "fetch_klines", None)
        if not callable(fetch_klines):
            return (symbol, "NO_DATA", None, None, [])

        df = fetch_klines(symbol)
        add_ind = getattr(dc, "ajouter_indicateurs", None)
        if callable(add_ind) and df is not None:
            df = add_ind(df)

        if df is None or getattr(df, "empty", True):
            return (symbol, "EMPTY", None, None, [])

        records = df.tail(120).to_dict(orient="records")
        last = records[-1]
        close_val = last.get("close")
        close = float(close_val) if close_val is not None else None

        delta_pct: float | None = None
        if len(records) >= 2 and close is not None:
            prev_val = records[-2].get("close")
            if prev_val not in (None, 0):
                delta_pct = round(((close - float(prev_val)) / float(prev_val)) * 100.0, 4)

        phase = str(last.get("phase") or ("BULL" if (delta_pct or 0) >= 0 else "BEAR"))
        return (symbol, phase, close, delta_pct, records)
    except Exception as exc:
        with _SCANNER_LOCK:
            ETAT["scan_error"] = f"{type(exc).__name__}: {exc}"
        return (symbol, "ERROR", None, None, [])


def _sync_etat_from_rotation(etat_rot: dict[str, Any]) -> None:
    ETAT.clear()
    ETAT.update(etat_rot)
    last_ok = etat_rot.get("last_ok_at")
    if isinstance(last_ok, str) and last_ok:
        ETAT["last_ok_at"] = last_ok
    ETAT["last_scan_ts"] = time.time()


def _enrich_and_persist_payload(payload: dict[str, Any], scanner_mode: str) -> dict[str, Any]:
    cfg = _get_sonar_config()
    enriched_payload = dict(payload)

    raw_eclosions = enriched_payload.get("eclosions")
    evaluated_rows: list[dict[str, Any]] = []
    if isinstance(raw_eclosions, list):
        for row in raw_eclosions:
            if not isinstance(row, dict):
                continue
            try:
                evaluated_rows.append(evaluate_candidate(row, cfg))
            except ValueError:
                evaluated_rows.append(dict(row))

    pepites = build_pepites(evaluated_rows, cfg) if evaluated_rows else []
    enriched_payload["eclosions"] = evaluated_rows
    enriched_payload["pepites"] = pepites
    enriched_payload["conviction_threshold"] = cfg.conviction_threshold

    snap = enriched_payload.get("snapshot")
    if isinstance(snap, dict) and snap.get("symbol"):
        try:
            snap_eval = evaluate_candidate(snap, cfg)
            snap_eval["regime"] = snap.get("regime", enriched_payload.get("regime"))
            snap_eval["score"] = snap.get("score", snap_eval.get("score_global"))
            snap_eval["timeframe"] = snap.get("timeframe", os.getenv("SONAR_INTERVAL", "4h"))
            snap_eval["age_sec"] = snap.get("age_sec", enriched_payload.get("age_sec"))
            enriched_payload["snapshot"] = snap_eval
        except ValueError:
            pass

    stats = dict(enriched_payload.get("scanner_stats") or {})
    store = _get_store()
    if store is not None:
        try:
            store_stats = store.stats()
            stats.update(store_stats)
            cycle_num = int(stats.get("cycles") or 0)
            last_recorded = getattr(_enrich_and_persist_payload, "_last_cycle_num", -1)
            if cycle_num > 0 and cycle_num != last_recorded:
                duration_ms = float(stats.get("last_cycle_ms") or stats.get("avg_cycle_ms") or 0.0)
                store.record_cycle(
                    cycle_num=cycle_num,
                    duration_ms=duration_ms,
                    cached_symbols=int(stats.get("cached_symbols") or 0),
                    universe_size=int(stats.get("universe_size") or 0),
                    pepites=pepites,
                    error_text=str(enriched_payload.get("last_error") or ""),
                )
                _enrich_and_persist_payload._last_cycle_num = cycle_num
                stats.update(store.stats())
        except Exception:
            pass

    enriched_payload["scanner_stats"] = stats
    enriched_payload["scanner_mode"] = scanner_mode
    return enriched_payload


def _start_rotation_scanner() -> Any:
    sr_mod = importlib.import_module("sonar_radar")
    scanner_cls = getattr(sr_mod, "RotationScanner")
    scanner = scanner_cls(
        interval=os.getenv("SONAR_INTERVAL", "4h"),
        limit=int(os.getenv("SONAR_LIMIT", "100")),
        batch_size=int(os.getenv("SONAR_BATCH_SIZE", "5")),
        cycle_sleep_sec=float(os.getenv("SONAR_CYCLE_SLEEP_SEC", "20")),
        conviction_threshold=float(os.getenv("SONAR_CONVICTION_THRESHOLD", "0.55")),
        pinned_symbols=_parse_csv_env("SONAR_PINNED", "ADAUSDT"),
        universe=_parse_csv_env(
            "SONAR_UNIVERSE",
            "BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,ADAUSDT,XRPUSDT,DOGEUSDT,AVAXUSDT,"
            "LINKUSDT,DOTUSDT,NEARUSDT,SUIUSDT,APTUSDT,ARBUSDT,OPUSDT,INJUSDT,"
            "TIAUSDT,SEIUSDT,ATOMUSDT,LTCUSDT",
        ),
    )
    scanner.start()
    return scanner


def _start_legacy_scanner() -> Any:
    ls_mod = importlib.import_module("live_scanner")
    scanner_cls = getattr(ls_mod, "LiveScanner")
    scanner = scanner_cls(
        etat=ETAT,
        fetch_metrics=_fetch_live_metrics,
        interval_sec=float(os.getenv("SONAR_SCAN_INTERVAL_SEC", "30")),
        max_age_sec=float(os.getenv("SONAR_MAX_AGE_SEC", "120")),
    )
    scanner.start()
    return scanner


def _ensure_live_scanner() -> None:
    global _SCANNER_INSTANCE, _SCANNER_MODE, _SCANNER_ERROR
    with _SCANNER_LOCK:
        if _SCANNER_INSTANCE is not None:
            is_running = getattr(_SCANNER_INSTANCE, "is_running", None)
            if callable(is_running) and is_running():
                return

        preferred_mode = os.getenv("SONAR_SCANNER_MODE", "rotation").strip().lower()
        try:
            if preferred_mode == "legacy":
                _SCANNER_INSTANCE = _start_legacy_scanner()
                _SCANNER_MODE = "legacy"
            else:
                _SCANNER_INSTANCE = _start_rotation_scanner()
                _SCANNER_MODE = "rotation"
            _SCANNER_ERROR = None
            ETAT.pop("scan_error", None)
            ETAT.pop("scan_trace", None)
        except Exception as exc:
            first_err = f"{type(exc).__name__}: {exc}"
            if preferred_mode != "legacy":
                try:
                    _SCANNER_INSTANCE = _start_legacy_scanner()
                    _SCANNER_MODE = "legacy"
                    _SCANNER_ERROR = f"Fallback legacy ({first_err})"
                    ETAT["scan_error"] = _SCANNER_ERROR
                    return
                except Exception as legacy_exc:
                    _SCANNER_ERROR = f"{first_err} | fallback: {type(legacy_exc).__name__}: {legacy_exc}"
            else:
                _SCANNER_ERROR = first_err
            _SCANNER_MODE = "error"
            ETAT["scan_error"] = _SCANNER_ERROR
            ETAT["scan_trace"] = _tb.format_exc(limit=3)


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
    path = resolve_dashboard_path()
    if path is None:
        return "<!doctype html><html><body><h1>Nexus Sonar</h1><p>dashboard.html introuvable.</p></body></html>"
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        return f"<!doctype html><html><body><h1>Nexus Sonar</h1><p>Erreur lecture dashboard: {exc}</p></body></html>"


@app.before_request
def _start_timer() -> None:
    g.req_start = time.perf_counter()


@app.after_request
def _add_timing_headers(response: Response) -> Response:
    start = getattr(g, "req_start", None)
    if isinstance(start, (int, float)):
        elapsed_ms = max(0.0, (time.perf_counter() - start) * 1000.0)
        response.headers["X-Response-Time-Ms"] = f"{elapsed_ms:.1f}"
    if request.path == "/":
        response.headers["Cache-Control"] = "no-cache, must-revalidate"
    return response


@app.get("/")
def index() -> Response:
    _ensure_live_scanner()
    return Response(get_dashboard_html(), mimetype="text/html; charset=utf-8")


@app.get("/api/etat")
def api_etat() -> Response:
    _ensure_live_scanner()
    requested_symbol = request.args.get("symbol")

    with _SCANNER_LOCK:
        scanner = _SCANNER_INSTANCE
        mode = _SCANNER_MODE

    if mode == "rotation" and scanner is not None and callable(getattr(scanner, "get_etat", None)):
        raw_payload = scanner.get_etat(requested_symbol=requested_symbol)
        payload = _enrich_and_persist_payload(raw_payload, "rotation")
        with _SCANNER_LOCK:
            _sync_etat_from_rotation(payload)
        return jsonify(payload)

    with _SCANNER_LOCK:
        payload = dict(ETAT)
        if scanner is not None and callable(getattr(scanner, "stats", None)):
            payload["scanner_stats"] = scanner.stats()
    payload = _enrich_and_persist_payload(payload, mode)
    return jsonify(payload)


@app.get("/favicon.ico")
def favicon() -> Response:
    return Response(status=204)


@app.get("/healthz")
def healthz() -> tuple[Response, int]:
    _ensure_live_scanner()
    with _SCANNER_LOCK:
        scanner = _SCANNER_INSTANCE
        mode = _SCANNER_MODE
        err = _SCANNER_ERROR
        etat_copy = dict(ETAT)

    running = bool(
        scanner is not None
        and callable(getattr(scanner, "is_running", None))
        and scanner.is_running()
    )
    payload: dict[str, Any] = {
        "status": "ok",
        "dashboard_present": resolve_dashboard_path() is not None,
        "scanner_running": running,
        "scanner_mode": mode,
    }
    if err:
        payload["scanner_error"] = err

    if mode == "rotation" and scanner is not None and callable(getattr(scanner, "get_etat", None)):
        try:
            etat_rot = scanner.get_etat()
            stats = etat_rot.get("scanner_stats") or {}
            payload["cycles"] = stats.get("cycles", 0)
            payload["cached_symbols"] = stats.get("cached_symbols", 0)
            payload["universe_size"] = stats.get("universe_size", 0)
            if etat_rot.get("age_sec") is not None:
                payload["age_sec"] = etat_rot["age_sec"]
        except Exception as exc:
            payload["scanner_error"] = f"{type(exc).__name__}: {exc}"
    elif isinstance(etat_copy.get("last_scan_ts"), (int, float)):
        payload["age_sec"] = max(0, int(time.time() - float(etat_copy["last_scan_ts"])))

    store = _get_store()
    if store is not None:
        try:
            payload["store"] = store.stats()
        except Exception:
            pass

    return (jsonify(payload), 200)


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
 __future__ import annotations

import importlib
import os
import threading
import time
import traceback as _tb
from pathlib import Path
from typing import Any, Iterable, Optional, Union

from flask import Flask, Response, jsonify, request

app = Flask(__name__)

ETAT: dict[str, Any] = {
    "status": "running",
    "scan_status": "Initialisation",
    "logs": [],
}

_SCANNER_LOCK = threading.Lock()
_SCANNER_INSTANCE: Any | None = None
_SCANNER_MODE: str = "none"
_SCANNER_ERROR: str | None = None


def _parse_csv_env(name: str, default: str) -> list[str]:
    raw = os.getenv(name, default)
    items = [part.strip().upper() for part in raw.split(",") if part.strip()]
    return list(dict.fromkeys(items))


def _fetch_live_metrics() -> tuple[str, str, float | None, float | None, list[dict[str, Any]]]:
    symbol = "BTCUSDT"
    try:
        dc = importlib.import_module("data_client")
        get_syms = getattr(dc, "get_symboles", None)
        if callable(get_syms):
            syms = get_syms()
            if isinstance(syms, (list, tuple)) and syms:
                symbol = str(syms[0])

        fetch_klines = getattr(dc, "fetch_klines", None)
        if not callable(fetch_klines):
            return (symbol, "NO_DATA", None, None, [])

        df = fetch_klines(symbol)
        add_ind = getattr(dc, "ajouter_indicateurs", None)
        if callable(add_ind) and df is not None:
            df = add_ind(df)

        if df is None or getattr(df, "empty", True):
            return (symbol, "EMPTY", None, None, [])

        records = df.tail(120).to_dict(orient="records")
        last = records[-1]
        close_val = last.get("close")
        close = float(close_val) if close_val is not None else None

        delta_pct: float | None = None
        if len(records) >= 2 and close is not None:
            prev_val = records[-2].get("close")
            if prev_val not in (None, 0):
                delta_pct = round(((close - float(prev_val)) / float(prev_val)) * 100.0, 4)

        phase = str(last.get("phase") or ("BULL" if (delta_pct or 0) >= 0 else "BEAR"))
        return (symbol, phase, close, delta_pct, records)
    except Exception as exc:
        ETAT["scan_error"] = f"{type(exc).__name__}: {exc}"
        return (symbol, "ERROR", None, None, [])


def _sync_etat_from_rotation(etat_rot: dict[str, Any]) -> None:
    ETAT.clear()
    ETAT.update(etat_rot)
    last_ok = etat_rot.get("last_ok_at")
    if isinstance(last_ok, str) and last_ok:
        ETAT["last_ok_at"] = last_ok
    ETAT["last_scan_ts"] = time.time()


def _start_rotation_scanner() -> Any:
    sr_mod = importlib.import_module("sonar_radar")
    scanner_cls = getattr(sr_mod, "RotationScanner")
    scanner = scanner_cls(
        interval=os.getenv("SONAR_INTERVAL", "4h"),
        limit=int(os.getenv("SONAR_LIMIT", "100")),
        batch_size=int(os.getenv("SONAR_BATCH_SIZE", "5")),
        cycle_sleep_sec=float(os.getenv("SONAR_CYCLE_SLEEP_SEC", "20")),
        conviction_threshold=float(os.getenv("SONAR_CONVICTION_THRESHOLD", "0.62")),
        pinned_symbols=_parse_csv_env("SONAR_PINNED", "ADAUSDT"),
        universe=_parse_csv_env(
            "SONAR_UNIVERSE",
            "BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,ADAUSDT,XRPUSDT,DOGEUSDT,AVAXUSDT,"
            "LINKUSDT,DOTUSDT,NEARUSDT,SUIUSDT,APTUSDT,ARBUSDT,OPUSDT,INJUSDT,"
            "TIAUSDT,SEIUSDT,ATOMUSDT,LTCUSDT",
        ),
    )
    scanner.start()
    return scanner


def _start_legacy_scanner() -> Any:
    ls_mod = importlib.import_module("live_scanner")
    scanner_cls = getattr(ls_mod, "LiveScanner")
    scanner = scanner_cls(
        etat=ETAT,
        fetch_metrics=_fetch_live_metrics,
        interval_sec=float(os.getenv("SONAR_SCAN_INTERVAL_SEC", "30")),
        max_age_sec=float(os.getenv("SONAR_MAX_AGE_SEC", "120")),
    )
    scanner.start()
    return scanner


def _ensure_live_scanner() -> None:
    global _SCANNER_INSTANCE, _SCANNER_MODE, _SCANNER_ERROR
    with _SCANNER_LOCK:
        if _SCANNER_INSTANCE is not None:
            is_running = getattr(_SCANNER_INSTANCE, "is_running", None)
            if callable(is_running) and is_running():
                return

        preferred_mode = os.getenv("SONAR_SCANNER_MODE", "rotation").strip().lower()
        try:
            if preferred_mode == "legacy":
                _SCANNER_INSTANCE = _start_legacy_scanner()
                _SCANNER_MODE = "legacy"
            else:
                _SCANNER_INSTANCE = _start_rotation_scanner()
                _SCANNER_MODE = "rotation"
            _SCANNER_ERROR = None
            ETAT.pop("scan_error", None)
            ETAT.pop("scan_trace", None)
        except Exception as exc:
            first_err = f"{type(exc).__name__}: {exc}"
            if preferred_mode != "legacy":
                try:
                    _SCANNER_INSTANCE = _start_legacy_scanner()
                    _SCANNER_MODE = "legacy"
                    _SCANNER_ERROR = f"Fallback legacy ({first_err})"
                    ETAT["scan_error"] = _SCANNER_ERROR
                    return
                except Exception as legacy_exc:
                    _SCANNER_ERROR = f"{first_err} | fallback: {type(legacy_exc).__name__}: {legacy_exc}"
            else:
                _SCANNER_ERROR = first_err
            _SCANNER_MODE = "error"
            ETAT["scan_error"] = _SCANNER_ERROR
            ETAT["scan_trace"] = _tb.format_exc(limit=3)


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
    path = resolve_dashboard_path()
    if path is None:
        return "<!doctype html><html><body><h1>Nexus Sonar</h1><p>dashboard.html introuvable.</p></body></html>"
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        return f"<!doctype html><html><body><h1>Nexus Sonar</h1><p>Erreur lecture dashboard: {exc}</p></body></html>"


@app.get("/")
def index() -> Response:
    _ensure_live_scanner()
    return Response(get_dashboard_html(), mimetype="text/html; charset=utf-8")


@app.get("/api/etat")
def api_etat() -> Response:
    _ensure_live_scanner()
    requested_symbol = request.args.get("symbol")

    if _SCANNER_MODE == "rotation" and _SCANNER_INSTANCE is not None and callable(getattr(_SCANNER_INSTANCE, "get_etat", None)):
        payload = _SCANNER_INSTANCE.get_etat(requested_symbol=requested_symbol)
        with _SCANNER_LOCK:
            _sync_etat_from_rotation(payload)
        payload["scanner_mode"] = "rotation"
        return jsonify(payload)

    with _SCANNER_LOCK:
        payload = dict(ETAT)
    if _SCANNER_INSTANCE is not None and callable(getattr(_SCANNER_INSTANCE, "stats", None)):
        payload["scanner_stats"] = _SCANNER_INSTANCE.stats()
    payload["scanner_mode"] = _SCANNER_MODE
    return jsonify(payload)


@app.get("/favicon.ico")
def favicon() -> Response:
    return Response(status=204)


@app.get("/healthz")
def healthz() -> tuple[Response, int]:
    _ensure_live_scanner()
    running = bool(
        _SCANNER_INSTANCE is not None
        and callable(getattr(_SCANNER_INSTANCE, "is_running", None))
        and _SCANNER_INSTANCE.is_running()
    )
    payload: dict[str, Any] = {
        "status": "ok",
        "dashboard_present": resolve_dashboard_path() is not None,
        "scanner_running": running,
        "scanner_mode": _SCANNER_MODE,
    }
    if _SCANNER_ERROR:
        payload["scanner_error"] = _SCANNER_ERROR

    if _SCANNER_MODE == "rotation" and _SCANNER_INSTANCE is not None and callable(getattr(_SCANNER_INSTANCE, "get_etat", None)):
        etat_rot = _SCANNER_INSTANCE.get_etat()
        stats = etat_rot.get("scanner_stats") or {}
        payload["cycles"] = stats.get("cycles", 0)
        payload["cached_symbols"] = stats.get("cached_symbols", 0)
        payload["universe_size"] = stats.get("universe_size", 0)
        if etat_rot.get("age_sec") is not None:
            payload["age_sec"] = etat_rot["age_sec"]
    elif isinstance(ETAT.get("last_scan_ts"), (int, float)):
        payload["age_sec"] = max(0, int(time.time() - float(ETAT["last_scan_ts"])))

    return (jsonify(payload), 200)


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
