from dataclasses import dataclass, field
import math
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

from config import (
    AGE_MAX_SECONDES,
    ATR_MIN_PCT,
    CONFIDENCE_MIN,
    MAX_ATR_PCT_RISK,
    MAX_STOP_DIST_PCT,
    WARMUP,
)


@dataclass
class CandidateSignal:
    symbole: str
    direction: str
    source_type: str
    entry_price: float
    stop_price: float
    timestamp: pd.Timestamp


@dataclass
class MarketContext:
    symbole: str
    df: pd.DataFrame
    now_ms: float
    funding_rate: Optional[float] = None
    fng_value: Optional[float] = None


@dataclass
class DataIntegrityReport:
    is_reliable: bool
    reason: str = ""


@dataclass
class RegimeInfo:
    name: str
    volatility_score: float


@dataclass
class VolumeFlowInfo:
    vol_ratio: float
    buy_pressure: float
    is_healthy: bool


@dataclass
class TrendInfo:
    is_bullish: bool
    is_bearish: bool
    strength: float
    rsi: float
    macd_diff: float


@dataclass
class FalseBreakoutInfo:
    has_false_breakout: bool
    penalty: float


@dataclass
class CalibratedPrediction:
    raw_prob: float
    calibrated_prob: float
    confidence_is_insufficient: bool
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ExecutionRiskReport:
    is_acceptable: bool
    stop_distance_pct: float
    atr_pct: float
    reason: str = ""


@dataclass
class VerifiedSignal:
    symbole: str
    direction: str
    source_type: str
    entry_price: float
    stop_price: float
    probability: float
    regime: str
    vol_ratio: float
    rsi: float
    timestamp: pd.Timestamp


def _finite_float(val: Any, default: float) -> float:
    if val is None:
        return default
    try:
        out = float(val)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _norm_direction(direction: str) -> str:
    d = (direction or "").strip().upper()
    return d if d in {"LONG", "SHORT"} else "LONG"


def verify_data_integrity(market: MarketContext) -> DataIntegrityReport:
    df = market.df
    if df is None or df.empty or len(df) < WARMUP:
        return DataIntegrityReport(False, "Historique insuffisant")

    required_cols = ["open", "high", "low", "close", "volume", "atr", "stop", "ct"]
    missing = [c for c in required_cols if c not in df.columns]
    if missing:
        return DataIntegrityReport(False, f"Colonnes manquantes: {', '.join(missing)}")

    last = df.iloc[-1]
    last_ct = _finite_float(last.get("ct"), -1.0)
    now_ms = _finite_float(market.now_ms, 0.0)
    if last_ct <= 0 or now_ms <= 0:
        return DataIntegrityReport(False, "Horodatage invalide")
    if (now_ms - last_ct) > AGE_MAX_SECONDES * 1000:
        return DataIntegrityReport(False, "Bougie trop ancienne / périmée")

    tail5 = df[required_cols[:-1]].tail(5)
    if tail5.isna().any().any() or not np.isfinite(tail5.to_numpy(dtype=float)).all():
        return DataIntegrityReport(False, "Valeurs manquantes ou non finies (NaN/inf)")

    close_tail = df["close"].tail(20).to_numpy(dtype=float)
    high_tail = df["high"].tail(5).to_numpy(dtype=float)
    low_tail = df["low"].tail(5).to_numpy(dtype=float)
    if (close_tail <= 0).any() or (high_tail < low_tail).any():
        return DataIntegrityReport(False, "Prix ou bornes incohérentes")

    return DataIntegrityReport(True, "OK")


def detect_market_regime(market: MarketContext) -> RegimeInfo:
    last = market.df.iloc[-1]
    close = max(_finite_float(last.get("close"), 0.0), 1e-9)
    atr_pct = max(0.0, _finite_float(last.get("atr_pct"), 0.0))
    ema9 = _finite_float(last.get("ema9"), close)
    ema50 = _finite_float(last.get("ema50"), close)
    ema_spread_pct = ((ema9 - ema50) / close) * 100.0

    if abs(ema_spread_pct) >= 1.5 and atr_pct >= ATR_MIN_PCT:
        return RegimeInfo("TREND_BULL" if ema_spread_pct > 0 else "TREND_BEAR", atr_pct)
    if atr_pct >= 2.5:
        return RegimeInfo("HIGH_VOL_EXPANSION", atr_pct)
    if atr_pct < ATR_MIN_PCT * 1.5:
        return RegimeInfo("RANGE_LOW_VOL", atr_pct)
    return RegimeInfo("CHOP", atr_pct)


def analyze_volume_flow(market: MarketContext, direction: str) -> VolumeFlowInfo:
    d = _norm_direction(direction)
    last = market.df.iloc[-1]
    vol_ratio = max(0.0, _finite_float(last.get("vol_ratio"), 1.0))
    buy_pressure = float(np.clip(_finite_float(last.get("buy_pressure"), 0.5), 0.0, 1.0))
    if d == "LONG":
        is_healthy = (vol_ratio >= 1.2) and (buy_pressure >= 0.48)
    else:
        is_healthy = (vol_ratio >= 1.2) and (buy_pressure <= 0.52)
    return VolumeFlowInfo(vol_ratio=vol_ratio, buy_pressure=buy_pressure, is_healthy=is_healthy)


def analyze_market_trend(market: MarketContext) -> TrendInfo:
    last = market.df.iloc[-1]
    close = max(_finite_float(last.get("close"), 0.0), 1e-9)
    ema9 = _finite_float(last.get("ema9"), close)
    ema21 = _finite_float(last.get("ema21"), close)
    ema50 = _finite_float(last.get("ema50"), close)
    rsi = float(np.clip(_finite_float(last.get("rsi"), 50.0), 0.0, 100.0))
    macd = _finite_float(last.get("macd"), 0.0)
    signal = _finite_float(last.get("signal"), 0.0)
    macd_diff = macd - signal

    is_bullish = (ema9 > ema21) and (ema21 >= ema50 * 0.995) and (rsi >= 48.0)
    is_bearish = (ema9 < ema21) and (ema21 <= ema50 * 1.005) and (rsi <= 52.0)
    strength = float(
        np.clip(
            0.5 + 0.15 * np.sign(ema9 - ema21) + 0.15 * np.sign(macd_diff) + ((rsi - 50.0) / 100.0),
            0.0,
            1.0,
        )
    )
    return TrendInfo(
        is_bullish=bool(is_bullish),
        is_bearish=bool(is_bearish),
        strength=strength,
        rsi=rsi,
        macd_diff=macd_diff,
    )


def detect_false_breakouts(market: MarketContext, direction: str) -> FalseBreakoutInfo:
    d = _norm_direction(direction)
    df = market.df
    last = df.iloc[-1]
    open_p = _finite_float(last.get("open"), 0.0)
    close_p = _finite_float(last.get("close"), 0.0)
    high_p = _finite_float(last.get("high"), close_p)
    low_p = _finite_float(last.get("low"), close_p)
    candle_range = max(high_p - low_p, 1e-9)

    if d == "LONG":
        prev_high_20 = float(df["high"].iloc[-21:-1].max()) if len(df) >= 21 else high_p
        upper_wick_ratio = (high_p - max(open_p, close_p)) / candle_range
        broke_above_closed_below = (high_p > prev_high_20) and (close_p < prev_high_20)
        if broke_above_closed_below and upper_wick_ratio > 0.45:
            return FalseBreakoutInfo(True, 0.22)
        if upper_wick_ratio > 0.60 and close_p < open_p:
            return FalseBreakoutInfo(True, 0.12)
    else:
        prev_low_20 = float(df["low"].iloc[-21:-1].min()) if len(df) >= 21 else low_p
        lower_wick_ratio = (min(open_p, close_p) - low_p) / candle_range
        broke_below_closed_above = (low_p < prev_low_20) and (close_p > prev_low_20)
        if broke_below_closed_above and lower_wick_ratio > 0.45:
            return FalseBreakoutInfo(True, 0.22)
        if lower_wick_ratio > 0.60 and close_p > open_p:
            return FalseBreakoutInfo(True, 0.12)
    return FalseBreakoutInfo(False, 0.0)


def ensemble_prediction(
    market: MarketContext,
    regime: RegimeInfo,
    volume: VolumeFlowInfo,
    trend: TrendInfo,
    pattern: FalseBreakoutInfo,
    direction: str,
) -> float:
    d = _norm_direction(direction)
    last = market.df.iloc[-1]

    if d == "LONG":
        score_trend = trend.strength if trend.is_bullish else max(0.15, trend.strength * 0.5)
        score_regime = {
            "TREND_BULL": 0.78,
            "HIGH_VOL_EXPANSION": 0.62,
            "CHOP": 0.45,
            "RANGE_LOW_VOL": 0.25,
            "TREND_BEAR": 0.15,
        }.get(regime.name, 0.50)
    else:
        inverted_strength = 1.0 - trend.strength
        score_trend = inverted_strength if trend.is_bearish else max(0.15, inverted_strength * 0.5)
        score_regime = {
            "TREND_BEAR": 0.78,
            "HIGH_VOL_EXPANSION": 0.62,
            "CHOP": 0.45,
            "RANGE_LOW_VOL": 0.25,
            "TREND_BULL": 0.15,
        }.get(regime.name, 0.50)

    score_vol = float(
        np.clip(
            0.35 + 0.12 * min(volume.vol_ratio, 5.0) + 0.25 * abs(volume.buy_pressure - 0.5),
            0.0,
            1.0,
        )
    )

    funding_raw = last.get("funding", market.funding_rate)
    funding = _finite_float(funding_raw, math.nan)
    if math.isfinite(funding):
        if funding <= -0.0001:
            score_regime += 0.08 if d == "LONG" else -0.08
        elif funding >= 0.0005:
            score_regime -= 0.08 if d == "LONG" else -0.08

    fng_raw = last.get("fng", market.fng_value)
    fng = _finite_float(fng_raw, math.nan)
    if math.isfinite(fng) and (fng <= 20 or fng >= 85):
        score_regime -= 0.08

    chute24 = _finite_float(last.get("chute24"), math.nan)
    if math.isfinite(chute24) and chute24 <= -0.05:
        score_regime -= 0.12

    score_regime = float(np.clip(score_regime, 0.05, 0.95))
    raw_prob = (0.40 * score_trend) + (0.35 * score_vol) + (0.25 * score_regime) - pattern.penalty
    return float(np.clip(raw_prob, 0.01, 0.99))


def calibrate_probabilities(raw_prob: float) -> CalibratedPrediction:
    p = float(np.clip(_finite_float(raw_prob, 0.5), 0.01, 0.99))
    logit = math.log(p / (1.0 - p))
    calibrated = 1.0 / (1.0 + math.exp(-0.85 * logit))
    calibrated = float(np.clip(calibrated, 0.01, 0.99))
    return CalibratedPrediction(
        raw_prob=p,
        calibrated_prob=calibrated,
        confidence_is_insufficient=(calibrated < CONFIDENCE_MIN),
        metadata={"threshold": CONFIDENCE_MIN},
    )


def evaluate_execution_risk(
    signal: CandidateSignal,
    market: MarketContext,
    calibrated: CalibratedPrediction,
) -> ExecutionRiskReport:
    del calibrated
    d = _norm_direction(signal.direction)
    last = market.df.iloc[-1]
    atr_pct = max(0.0, _finite_float(last.get("atr_pct"), 0.0))
    entry = _finite_float(signal.entry_price, 0.0)
    stop = _finite_float(signal.stop_price, 0.0)

    if entry <= 0 or stop <= 0:
        return ExecutionRiskReport(False, 0.0, atr_pct, "Prix invalides")

    if d == "LONG":
        if stop >= entry:
            return ExecutionRiskReport(False, 0.0, atr_pct, "Stop >= entrée (LONG invalide)")
        stop_dist_pct = ((entry - stop) / entry) * 100.0
    else:
        if stop <= entry:
            return ExecutionRiskReport(False, 0.0, atr_pct, "Stop <= entrée (SHORT invalide)")
        stop_dist_pct = ((stop - entry) / entry) * 100.0

    if atr_pct > MAX_ATR_PCT_RISK:
        return ExecutionRiskReport(False, stop_dist_pct, atr_pct, f"Volatilité excessive ({atr_pct:.2f}%)")
    if stop_dist_pct > MAX_STOP_DIST_PCT:
        return ExecutionRiskReport(False, stop_dist_pct, atr_pct, f"Stop trop éloigné ({stop_dist_pct:.2f}%)")
    return ExecutionRiskReport(True, stop_dist_pct, atr_pct, "OK")


def generate_verified_signal(
    signal: CandidateSignal,
    market: MarketContext,
    regime: RegimeInfo,
    volume: VolumeFlowInfo,
    trend: TrendInfo,
    calibrated: CalibratedPrediction,
    risk: ExecutionRiskReport,
) -> VerifiedSignal:
    del market, risk
    return VerifiedSignal(
        symbole=signal.symbole,
        direction=_norm_direction(signal.direction),
        source_type=signal.source_type,
        entry_price=float(signal.entry_price),
        stop_price=float(signal.stop_price),
        probability=calibrated.calibrated_prob,
        regime=regime.name,
        vol_ratio=volume.vol_ratio,
        rsi=trend.rsi,
        timestamp=signal.timestamp,
    )


def nexus_validate(signal: CandidateSignal, market: MarketContext) -> Any:
    if not verify_data_integrity(market).is_reliable:
        return "REJECT"
    direction = _norm_direction(signal.direction)
    regime = detect_market_regime(market)
    volume = analyze_volume_flow(market, direction)
    trend = analyze_market_trend(market)
    pattern = detect_false_breakouts(market, direction)
    raw_probabilities = ensemble_prediction(market, regime, volume, trend, pattern, direction)
    calibrated = calibrate_probabilities(raw_probabilities)
    risk = evaluate_execution_risk(signal, market, calibrated)
    if not risk.is_acceptable:
        return "REJECT"
    if calibrated.confidence_is_insufficient:
        return "WAIT"
    return generate_verified_signal(signal, market, regime, volume, trend, calibrated, risk)
