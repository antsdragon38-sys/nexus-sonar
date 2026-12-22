from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Literal

Regime = Literal["HAUSSIER", "BAISSIER", "NEUTRE", "STALE", "INVALID"]


@dataclass(frozen=True)
class SonarSnapshot:
    symbol: str
    timeframe: str
    regime: Regime
    score: float
    updated_at: str
    age_sec: float
    source_ok: bool


def build_snapshot(
    symbol: str,
    timeframe: str,
    trend_norm: float | None,
    momentum_norm: float | None,
    fetched_at: datetime | None,
    max_age_sec: float = 120.0,
) -> dict[str, object]:
    now = datetime.now(timezone.utc)
    if fetched_at is None:
        snap = SonarSnapshot(symbol, timeframe, "STALE", 0.0, now.isoformat(), -1.0, False)
        return asdict(snap)

    ts = fetched_at if fetched_at.tzinfo else fetched_at.replace(tzinfo=timezone.utc)
    age_sec = max(0.0, (now - ts).total_seconds())
    if age_sec > max_age_sec:
        snap = SonarSnapshot(symbol, timeframe, "STALE", 0.0, ts.isoformat(), round(age_sec, 2), False)
        return asdict(snap)

    if trend_norm is None or momentum_norm is None:
        snap = SonarSnapshot(symbol, timeframe, "INVALID", 0.0, ts.isoformat(), round(age_sec, 2), False)
        return asdict(snap)

    score = max(-1.0, min(1.0, 0.65 * trend_norm + 0.35 * momentum_norm))
    if score >= 0.35:
        regime: Regime = "HAUSSIER"
    elif score <= -0.35:
        regime = "BAISSIER"
    else:
        regime = "NEUTRE"

    snap = SonarSnapshot(symbol, timeframe, regime, round(score, 4), ts.isoformat(), round(age_sec, 2), True)
    return asdict(snap)
