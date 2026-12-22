import math
import threading
from datetime import UTC, datetime
from typing import Any

state_lock = threading.Lock()


def _safe_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(parsed) or math.isinf(parsed):
        return None
    return parsed


def _norm_symbol(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip().upper()


def reconcile_universe(current_market: dict[str, Any] | None, signals: list[dict[str, Any]] | None) -> dict[str, Any]:
    market = current_market or {}
    sigs = signals or []
    active_syms = {_norm_symbol(k) for k in market.keys() if _norm_symbol(k)}
    signal_syms = {
        _norm_symbol(s.get("symbole"))
        for s in sigs
        if isinstance(s, dict) and _norm_symbol(s.get("symbole"))
    }
    orphan_syms = sorted(signal_syms - active_syms)
    return {
        "active_count": len(active_syms),
        "orphan_signal_symbols": orphan_syms,
    }


def normalize_trend_label(variation_pct: float | None, ema_trend: str | None) -> tuple[str, bool]:
    label = ema_trend if ema_trend in ("Haussier", "Baissier", "Neutre") else "Neutre"
    conflict = False
    if variation_pct is not None and label in ("Haussier", "Baissier"):
        if (variation_pct > 5.0 and label != "Haussier") or (variation_pct < -5.0 and label != "Baissier"):
            conflict = True
    return label, conflict


def build_snapshot(
    market_rows: list[dict[str, Any]] | None,
    signals: list[dict[str, Any]] | None,
    prev_count: int | None,
    *,
    status: str = "OK",
) -> dict[str, Any]:
    rows = market_rows or []
    sigs = signals or []

    market_map: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        sym = _norm_symbol(row.get("symbole"))
        if sym:
            market_map[sym] = row

    curr_count = len(market_map)
    delta = None if prev_count is None else curr_count - int(prev_count)

    conflicts: list[str] = []
    invalid_variations: list[str] = []
    for sym, row in market_map.items():
        raw_var = row.get("variation")
        var_val = _safe_float(raw_var)
        if var_val is None and raw_var is not None:
            invalid_variations.append(sym)
        _, is_conflict = normalize_trend_label(var_val, row.get("tendance"))
        if is_conflict:
            conflicts.append(sym)

    recon = reconcile_universe(market_map, sigs)
    now_iso = datetime.now(UTC).isoformat()

    with state_lock:
        return {
            "timestamp": now_iso,
            "updated_at": now_iso,
            "statut": status,
            "paires_scannees": curr_count,
            "pairs_count": curr_count,
            "pairs_delta": delta,
            "trend_conflicts": conflicts,
            "invalid_variations": invalid_variations,
            "orphan_signal_symbols": recon["orphan_signal_symbols"],
        }
