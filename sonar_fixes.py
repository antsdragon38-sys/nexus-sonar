import math
import threading
from datetime import UTC, datetime

state_lock = threading.Lock()


def _safe_float(value) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(parsed) or math.isinf(parsed):
        return None
    return parsed


def reconcile_universe(current_market: dict, signals: list[dict]) -> dict:
    active_syms = set(current_market.keys())
    signal_syms = {s.get("symbole") for s in signals if s.get("symbole")}
    orphan_syms = sorted(signal_syms - active_syms)
    return {
        "active_count": len(active_syms),
        "orphan_signal_symbols": orphan_syms,
    }


def normalize_trend_label(variation_pct: float | None, ema_trend: str | None) -> tuple[str, bool]:
    conflict = False
    if (
        variation_pct is not None
        and ema_trend in ("Haussier", "Baissier")
        and (
            variation_pct > 5.0
            and ema_trend != "Haussier"
            or variation_pct < -5.0
            and ema_trend != "Baissier"
        )
    ):
        conflict = True
    return (ema_trend or "Neutre"), conflict


def build_snapshot(market_rows: list[dict], signals: list[dict], prev_count: int | None) -> dict:
    market_map = {row["symbole"]: row for row in market_rows if row.get("symbole")}
    curr_count = len(market_map)
    delta = None if prev_count is None else curr_count - prev_count

    conflicts = []
    invalid_variations = []
    for sym, row in market_map.items():
        var_val = _safe_float(row.get("variation"))
        if var_val is None and row.get("variation") is not None:
            invalid_variations.append(sym)
        _, is_conflict = normalize_trend_label(var_val, row.get("tendance"))
        if is_conflict:
            conflicts.append(sym)

    recon = reconcile_universe(market_map, signals)
    return {
        "updated_at": datetime.now(UTC).isoformat(),
        "pairs_count": curr_count,
        "pairs_delta": delta,
        "trend_conflicts": conflicts,
        "invalid_variations": invalid_variations,
        "orphan_signal_symbols": recon["orphan_signal_symbols"],
    }
