import time


def make_candles(breakout_up: bool = True, vol_spike: float = 3.2, delta_last: float = 0.015, delta_prev: float = 0.008):
    candles = []
    price = 47000.0
    for _ in range(38):
        o = price
        c = price * 1.0005
        candles.append({"open": o, "high": price * 1.004, "low": price * 0.996, "close": c, "volume": 100.0})
        price = c

    c_prev = price * (1.0 + delta_prev)
    candles.append({
        "open": price,
        "high": max(price, c_prev) * 1.003,
        "low": min(price, c_prev) * 0.997,
        "close": c_prev,
        "volume": 180.0,
    })

    direction = 1.0 if breakout_up else -1.0
    c_last = c_prev * (1.0 + direction * abs(delta_last))
    candles.append({
        "open": c_prev,
        "high": max(c_prev, c_last) * 1.003,
        "low": min(c_prev, c_last) * 0.997,
        "close": c_last,
        "volume": 100.0 * vol_spike,
    })
    return candles


def simulate_major(symbol: str, candles: list[dict], news_items: list[dict], global_sent: float, now_ts: float) -> dict:
    closes = [c["close"] for c in candles]
    highs = [c["high"] for c in candles]
    lows = [c["low"] for c in candles]
    vols = [c["volume"] for c in candles]

    delta_pct = (closes[-1] - closes[-2]) / closes[-2] * 100.0
    prev_delta_pct = (closes[-2] - closes[-3]) / closes[-3] * 100.0
    breakout_high = max(highs[-21:-1])
    range_pct = (max(highs[-20:]) - min(lows[-20:])) / min(lows[-20:]) * 100.0
    vol_ratio = vols[-1] / (sum(vols[-21:-1]) / len(vols[-21:-1]))

    sym_news = [n for n in news_items if symbol in n.get("symbols", [])]
    has_critical = any(
        n.get("risk") == "NEWS_CRITICAL" and (now_ts - n.get("published_ts", 0.0)) <= 6 * 3600
        for n in sym_news[:6]
    )
    sym_sent = (sum(n.get("sentiment", 0.0) for n in sym_news[:8]) / len(sym_news[:8])) if sym_news else global_sent * 0.5

    major_type = "NONE"
    if (
        not has_critical
        and range_pct <= 5.5
        and vol_ratio >= 2.5
        and delta_pct >= 1.2
        and prev_delta_pct > 0.0
        and closes[-1] > breakout_high
        and sym_sent >= -0.15
    ):
        major_type = "ALERTE_MAJEURE_HAUSS"

    score_marche = min(100.0, max(0.0, (vol_ratio * 22.0) + abs(delta_pct) * 14.0))
    if major_type != "NONE":
        score_marche = max(score_marche, 80.0)
    score_global = round(min(100.0, max(0.0, score_marche * 0.8 + (50.0 + sym_sent * 15.0) * 0.2)), 2)
    if major_type != "NONE" and score_global < 75.0:
        major_type = "NONE"

    return {"major_alert": major_type, "vol_ratio": round(vol_ratio, 2), "score_global": score_global}


if __name__ == "__main__":
    now = time.time()
    candles = make_candles()
    ok = simulate_major("BTCUSDT", candles, [{"symbols": ["BTCUSDT"], "sentiment": 0.4, "risk": "OK", "published_ts": now - 300}], 0.2, now)
    veto = simulate_major("BTCUSDT", candles, [{"symbols": ["BTCUSDT"], "sentiment": -0.8, "risk": "NEWS_CRITICAL", "published_ts": now - 300}], -0.5, now)
    assert ok["major_alert"] == "ALERTE_MAJEURE_HAUSS", ok
    assert veto["major_alert"] == "NONE", veto
    print("OK:", ok, "| VETO:", veto)
