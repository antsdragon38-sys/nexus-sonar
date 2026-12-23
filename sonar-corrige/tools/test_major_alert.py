from __future__ import annotations

import math
import time
from typing import Any


def _to_finite_float(value: Any, default: float = 0.0) -> float:
    if isinstance(value, bool) or value is None:
        return default
    try:
        num = float(value)
    except (TypeError, ValueError):
        return default
    return num if math.isfinite(num) else default


def make_candles(
    direction: str = "up",
    vol_spike: float = 3.2,
    delta_last: float = 0.015,
    delta_prev: float = 0.008,
    calm: bool = False,
) -> list[dict[str, float]]:
    spike = max(0.0, _to_finite_float(vol_spike, 3.2))
    d_last = abs(_to_finite_float(delta_last, 0.015))
    d_prev = abs(_to_finite_float(delta_prev, 0.008))

    candles: list[dict[str, float]] = []
    price = 47000.0
    for _ in range(38):
        o = price
        c = price * 1.0005
        candles.append(
            {
                "open": o,
                "high": price * 1.004,
                "low": price * 0.996,
                "close": c,
                "volume": 100.0,
            }
        )
        price = c

    if calm:
        return candles

    sign = 1.0 if str(direction).lower() == "up" else -1.0
    c_prev = price * (1.0 + sign * d_prev)
    candles.append(
        {
            "open": price,
            "high": max(price, c_prev) * 1.003,
            "low": min(price, c_prev) * 0.997,
            "close": c_prev,
            "volume": 180.0,
        }
    )

    c_last = c_prev * (1.0 + sign * d_last)
    candles.append(
        {
            "open": c_prev,
            "high": max(c_prev, c_last) * 1.003,
            "low": min(c_prev, c_last) * 0.997,
            "close": c_last,
            "volume": 100.0 * spike,
        }
    )
    return candles


def simulate_major(
    symbol: str,
    candles: list[dict[str, Any]],
    news_items: list[dict[str, Any]],
    global_sent: float,
    now_ts: float,
    calm_vol_threshold: float = 0.6,
    calm_score_cap: float = 35.0,
) -> dict[str, Any]:
    empty = {"major_alert": "NONE", "vol_ratio": 0.0, "range_pct": 0.0, "score_global": 0.0}
    if not isinstance(candles, list) or len(candles) < 3:
        return empty

    now_val = _to_finite_float(now_ts, time.time())
    g_sent = _to_finite_float(global_sent, 0.0)
    calm_vol = max(0.0, _to_finite_float(calm_vol_threshold, 0.6))
    calm_cap = max(0.0, min(100.0, _to_finite_float(calm_score_cap, 35.0)))

    closes = [_to_finite_float(c.get("close"), math.nan) for c in candles]
    highs = [_to_finite_float(c.get("high"), math.nan) for c in candles]
    lows = [_to_finite_float(c.get("low"), math.nan) for c in candles]
    vols = [_to_finite_float(c.get("volume"), 0.0) for c in candles]

    if not (
        math.isfinite(closes[-1])
        and math.isfinite(closes[-2])
        and math.isfinite(closes[-3])
        and closes[-2] != 0.0
        and closes[-3] != 0.0
    ):
        return empty

    delta_pct = (closes[-1] - closes[-2]) / closes[-2] * 100.0
    prev_delta_pct = (closes[-2] - closes[-3]) / closes[-3] * 100.0

    valid_highs = [h for h in highs[-21:-1] if math.isfinite(h)] or [h for h in highs if math.isfinite(h)]
    valid_lows = [l for l in lows[-21:-1] if math.isfinite(l)] or [l for l in lows if math.isfinite(l)]
    if not valid_highs or not valid_lows:
        return empty

    breakout_high = max(valid_highs)
    breakout_low = min(valid_lows)

    win_highs = [h for h in highs[-20:] if math.isfinite(h)]
    win_lows = [l for l in lows[-20:] if math.isfinite(l)]
    if win_highs and win_lows and min(win_lows) > 0.0:
        win_low = min(win_lows)
        range_pct = (max(win_highs) - win_low) / win_low * 100.0
    else:
        range_pct = 999.0

    hist_vols = [max(0.0, v) for v in (vols[-21:-1] if len(vols) > 1 else vols)]
    avg_vol = (sum(hist_vols) / len(hist_vols)) if hist_vols else 0.0
    last_vol = max(0.0, vols[-1])
    vol_ratio = (last_vol / avg_vol) if avg_vol > 0.0 else 0.0

    sym_norm = str(symbol or "").strip().upper()
    sym_news = [
        n
        for n in (news_items or [])
        if isinstance(n, dict)
        and (
            sym_norm in {str(s).strip().upper() for s in n.get("symbols", [])}
            or "GLOBAL" in {str(s).strip().upper() for s in n.get("symbols", [])}
        )
    ]

    has_critical = False
    for n in sym_news[:6]:
        if n.get("risk") != "NEWS_CRITICAL":
            continue
        pub_ts = _to_finite_float(n.get("published_ts"), float("-inf"))
        age_sec = now_val - pub_ts
        if 0.0 <= age_sec <= 6 * 3600:
            has_critical = True
            break

    if sym_news:
        sent_vals = [_to_finite_float(n.get("sentiment"), 0.0) for n in sym_news[:8]]
        sym_sent = sum(sent_vals) / len(sent_vals)
    else:
        sym_sent = g_sent * 0.5

    major_type = "NONE"
    if not has_critical and range_pct <= 5.5 and vol_ratio >= 2.5:
        if (
            delta_pct >= 1.2
            and prev_delta_pct > 0.0
            and closes[-1] > breakout_high
            and sym_sent >= -0.15
        ):
            major_type = "ALERTE_MAJEURE_HAUSS"
        elif (
            delta_pct <= -1.2
            and prev_delta_pct < 0.0
            and closes[-1] < breakout_low
            and sym_sent <= 0.15
        ):
            major_type = "ALERTE_MAJEURE_BAISS"

    score_marche = min(100.0, max(0.0, (vol_ratio * 22.0) + abs(delta_pct) * 14.0))
    if major_type != "NONE":
        score_marche = max(score_marche, 80.0)
    score_global = min(100.0, max(0.0, score_marche * 0.8 + (50.0 + sym_sent * 15.0) * 0.2))
    if has_critical:
        score_global *= 0.85
    if vol_ratio < calm_vol:
        score_global = min(score_global, calm_cap)
    score_global = round(score_global, 2)

    if major_type != "NONE" and score_global < 75.0:
        major_type = "NONE"

    return {
        "major_alert": major_type,
        "vol_ratio": round(vol_ratio, 2),
        "range_pct": round(range_pct, 2),
        "score_global": score_global,
    }


def check_cooldown(
    state: dict[str, float],
    sym: str,
    mtype: str,
    ts: float,
    cd: float = 1800.0,
) -> bool:
    ts_val = _to_finite_float(ts, math.nan)
    if not math.isfinite(ts_val):
        return False
    cooldown_sec = max(0.0, _to_finite_float(cd, 1800.0))
    key = f"{str(sym).strip().upper()}:{str(mtype).strip().upper()}"
    prev = state.get(key)
    if prev is None or (ts_val - prev) >= cooldown_sec:
        state[key] = ts_val
        return True
    return False


if __name__ == "__main__":
    now = time.time()
    ok_up = simulate_major(
        "BTCUSDT",
        make_candles("up"),
        [{"symbols": ["BTCUSDT"], "sentiment": 0.4, "risk": "OK", "published_ts": now - 300}],
        0.2,
        now,
    )
    ok_down = simulate_major(
        "BTCUSDT",
        make_candles("down"),
        [{"symbols": ["GLOBAL"], "sentiment": -0.2, "risk": "OK", "published_ts": now - 300}],
        -0.2,
        now,
    )
    veto = simulate_major(
        "BTCUSDT",
        make_candles("up"),
        [{"symbols": ["BTCUSDT"], "sentiment": -0.8, "risk": "NEWS_CRITICAL", "published_ts": now - 300}],
        -0.5,
        now,
    )
    calm = simulate_major("BTCUSDT", make_candles(calm=True), [], 0.0, now)

    cd_state: dict[str, float] = {}
    cd_first = check_cooldown(cd_state, "BTCUSDT", "ALERTE_MAJEURE_HAUSS", now)
    cd_dup = check_cooldown(cd_state, "BTCUSDT", "ALERTE_MAJEURE_HAUSS", now + 60)
    cd_rearm = check_cooldown(cd_state, "BTCUSDT", "ALERTE_MAJEURE_HAUSS", now + 1801)

    assert ok_up["major_alert"] == "ALERTE_MAJEURE_HAUSS", ok_up
    assert ok_down["major_alert"] == "ALERTE_MAJEURE_BAISS", ok_down
    assert veto["major_alert"] == "NONE", veto
    assert calm["major_alert"] == "NONE" and calm["score_global"] <= 35.0, calm
    assert cd_first is True and cd_dup is False and cd_rearm is True

    print("UP:", ok_up)
    print("DOWN:", ok_down)
    print("VETO:", veto)
    print("CALM:", calm)
    print("COOLDOWN:", {"first": cd_first, "dup": cd_dup, "rearm": cd_rearm})
