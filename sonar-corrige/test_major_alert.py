import time


def make_candles(
    direction: str = "up",
    vol_spike: float = 3.2,
    delta_last: float = 0.015,
    delta_prev: float = 0.008,
    calm: bool = False,
) -> list[dict]:
    candles = []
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

    sign = 1.0 if direction == "up" else -1.0
    c_prev = price * (1.0 + sign * abs(delta_prev))
    candles.append(
        {
            "open": price,
            "high": max(price, c_prev) * 1.003,
            "low": min(price, c_prev) * 0.997,
            "close": c_prev,
            "volume": 180.0,
        }
    )

    c_last = c_prev * (1.0 + sign * abs(delta_last))
    candles.append(
        {
            "open": c_prev,
            "high": max(c_prev, c_last) * 1.003,
            "low": min(c_prev, c_last) * 0.997,
            "close": c_last,
            "volume": 100.0 * vol_spike,
        }
    )
    return candles


def simulate_major(
    symbol: str,
    candles: list[dict],
    news_items: list[dict],
    global_sent: float,
    now_ts: float,
    calm_vol_threshold: float = 0.6,
    calm_score_cap: float = 35.0,
) -> dict:
    if len(candles) < 3:
        return {"major_alert": "NONE", "vol_ratio": 0.0, "range_pct": 0.0, "score_global": 0.0}

    closes = [float(c["close"]) for c in candles]
    highs = [float(c["high"]) for c in candles]
    lows = [float(c["low"]) for c in candles]
    vols = [float(c["volume"]) for c in candles]

    if closes[-2] == 0.0 or closes[-3] == 0.0:
        return {"major_alert": "NONE", "vol_ratio": 0.0, "range_pct": 0.0, "score_global": 0.0}

    delta_pct = (closes[-1] - closes[-2]) / closes[-2] * 100.0
    prev_delta_pct = (closes[-2] - closes[-3]) / closes[-3] * 100.0

    prior_highs = highs[-21:-1] if len(highs) >= 21 else highs[:-1]
    prior_lows = lows[-21:-1] if len(lows) >= 21 else lows[:-1]
    breakout_high = max(prior_highs) if prior_highs else max(highs)
    breakout_low = min(prior_lows) if prior_lows else min(lows)

    win_low = min(lows[-20:])
    range_pct = ((max(highs[-20:]) - win_low) / win_low * 100.0) if win_low > 0 else 999.0

    hist_vols = vols[-21:-1] if len(vols) > 1 else vols
    avg_vol = (sum(hist_vols) / len(hist_vols)) if hist_vols else 0.0
    vol_ratio = (vols[-1] / avg_vol) if avg_vol > 0 else 0.0

    sym_news = [
        n
        for n in news_items
        if symbol in n.get("symbols", []) or "GLOBAL" in n.get("symbols", [])
    ]
    has_critical = any(
        n.get("risk") == "NEWS_CRITICAL"
        and (now_ts - float(n.get("published_ts", 0.0))) <= 6 * 3600
        for n in sym_news[:6]
    )
    sym_sent = (
        sum(float(n.get("sentiment", 0.0)) for n in sym_news[:8]) / len(sym_news[:8])
        if sym_news
        else global_sent * 0.5
    )

    major_type = "NONE"
    if not has_critical and range_pct <= 5.5 and vol_ratio >= 2.5:
        if delta_pct >= 1.2 and prev_delta_pct > 0.0 and closes[-1] > breakout_high and sym_sent >= -0.15:
            major_type = "ALERTE_MAJEURE_HAUSS"
        elif delta_pct <= -1.2 and prev_delta_pct < 0.0 and closes[-1] < breakout_low:
            major_type = "ALERTE_MAJEURE_BAISS"

    score_marche = min(100.0, max(0.0, (vol_ratio * 22.0) + abs(delta_pct) * 14.0))
    if major_type != "NONE":
        score_marche = max(score_marche, 80.0)
    score_global = min(100.0, max(0.0, score_marche * 0.8 + (50.0 + sym_sent * 15.0) * 0.2))
    if has_critical:
        score_global *= 0.85
    if vol_ratio < calm_vol_threshold:
        score_global = min(score_global, calm_score_cap)
    score_global = round(score_global, 2)

    if major_type != "NONE" and score_global < 75.0:
        major_type = "NONE"

    return {
        "major_alert": major_type,
        "vol_ratio": round(vol_ratio, 2),
        "range_pct": round(range_pct, 2),
        "score_global": score_global,
    }


def check_cooldown(state: dict[str, float], sym: str, mtype: str, ts: float, cd: float = 1800.0) -> bool:
    key = f"{sym}:{mtype}"
    prev = state.get(key)
    if prev is None or (ts - prev) >= cd:
        state[key] = ts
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
