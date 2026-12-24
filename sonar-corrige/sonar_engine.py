from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class SonarConfig:
    conviction_threshold: float = 0.55
    min_vol_ratio: float = 1.20
    max_atr_pct: float = 8.0
    account_equity: float = 10_000.0
    risk_per_trade_pct: float = 0.01
    fee_bps: float = 10.0
    slippage_bps: float = 8.0


def _to_float(value: Any, default: float | None = None) -> float | None:
    if value is None or isinstance(value, bool):
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def evaluate_candidate(row: dict[str, Any], cfg: SonarConfig) -> dict[str, Any]:
    if not isinstance(row, dict):
        raise ValueError("Candidate row must be a dict")

    symbol = str(row.get("symbol") or "").strip().upper()
    if not symbol:
        raise ValueError("Candidate symbol is required")

    score = _to_float(row.get("score_global"), 0.0) or 0.0
    vol_ratio_raw = _to_float(row.get("vol_ratio"), None)
    vol_ratio = vol_ratio_raw if vol_ratio_raw is not None else 0.0
    atr_pct_raw = _to_float(row.get("atr_pct"), None)
    atr_pct = atr_pct_raw if atr_pct_raw is not None else 0.0
    close = _to_float(row.get("close"), 0.0) or 0.0

    raw_flag = str(row.get("risk_flag") or "").strip().upper()
    data_complete = close > 0.0 and vol_ratio_raw is not None
    risk_flag = raw_flag if raw_flag else ("OK" if data_complete else "DATA_GAP")

    reasons: list[str] = []
    if not data_complete:
        reasons.append("missing_data")
    if risk_flag != "OK":
        reasons.append(f"flag:{risk_flag}")
    if score < cfg.conviction_threshold:
        reasons.append(f"score<{cfg.conviction_threshold:.2f}")
    if vol_ratio < cfg.min_vol_ratio:
        reasons.append(f"vol<{cfg.min_vol_ratio:.2f}x")
    if atr_pct_raw is not None and atr_pct > cfg.max_atr_pct:
        reasons.append(f"atr>{cfg.max_atr_pct:.1f}%")

    validated = len(reasons) == 0 and atr_pct_raw is not None and atr_pct > 0.0
    raw_phase = str(row.get("phase") or "NEUTRE").strip().upper()
    if validated:
        effective_phase = "ECLOSION"
    elif raw_phase == "ECLOSION":
        effective_phase = "RADAR"
    else:
        effective_phase = raw_phase

    plan_eligible = validated and atr_pct > 0.0
    stop_dist_pct = max(atr_pct * 1.5, 0.5) if atr_pct > 0.0 else 0.0
    risk_budget = cfg.account_equity * cfg.risk_per_trade_pct
    position_notional = (risk_budget / (stop_dist_pct / 100.0)) if (plan_eligible and stop_dist_pct > 0.0) else 0.0
    roundtrip_cost_pct = (cfg.fee_bps + cfg.slippage_bps) * 2.0 / 100.0

    enriched = dict(row)
    enriched["symbol"] = symbol
    enriched["risk_flag"] = risk_flag
    enriched["phase"] = effective_phase
    enriched["data_complete"] = data_complete
    enriched["validated_pepite"] = validated
    enriched["gate_reasons"] = reasons
    enriched["reason_detail"] = "OK" if validated else (", ".join(reasons) if reasons else "gate_check")
    enriched["paper_plan"] = {
        "eligible": plan_eligible,
        "stop_dist_pct": round(stop_dist_pct, 2),
        "risk_budget_usd": round(risk_budget, 2),
        "suggested_notional_usd": round(min(position_notional, cfg.account_equity * 0.25), 2),
        "est_roundtrip_cost_pct": round(roundtrip_cost_pct, 3),
    }
    return enriched


def build_pepites(eclosions: list[dict[str, Any]], cfg: SonarConfig) -> list[dict[str, Any]]:
    evaluated = [evaluate_candidate(r, cfg) for r in eclosions if isinstance(r, dict)]
    pepites = [r for r in evaluated if r["validated_pepite"]]
    pepites.sort(key=lambda r: (_to_float(r.get("score_global"), -1.0) or -1.0), reverse=True)
    return pepites
