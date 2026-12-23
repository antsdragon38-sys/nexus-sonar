from __future__ import annotations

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

_REQUIRED_OHLC_ATR_COLS = ("open", "high", "low", "close", "volume", "atr", "stop")
_REQUIRED_TREND_COLS = ("ema9", "ema21", "ema50", "macd", "signal")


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


def _normalize_direction(direction: str) -> Optional[str]:
    if not isinstance(direction, str):
        return None
    normalized = direction.strip().upper()
    return normalized if normalized in ("LONG", "SHORT") else None


def _safe_float(row: pd.Series, key: str, default: float) -> float:
    if key not in row.index:
        return default
    val = row[key]
    if val is None or pd.isna(val):
        return default
    try:
        fval = float(val)
    except (TypeError, ValueError):
        return default
    return fval if math.isfinite(fval) else default


def _has_columns(df: Optional[pd.DataFrame], cols: tuple[str, ...]) -> bool:
    if df is None or df.empty:
        return False
    return all(col in df.columns for col in cols)


def verify_data_integrity(market: MarketContext) -> DataIntegrityReport:
    df = market.df
    if df is None or df.empty or len(df) < WARMUP:
        return DataIntegrityReport(False, "Historique insuffisant")
    if not _has_columns(df, (*_REQUIRED_OHLC_ATR_COLS, "ct")):
        return DataIntegrityReport(False, "Colonnes OHLC/ATR/ct manquantes")
    if not math.isfinite(float(market.now_ms)):
        return DataIntegrityReport(False, "Horodatage courant invalide")

    last = df.iloc[-1]
    ct_val = _safe_float(last, "ct", float("nan"))
    if not math.isfinite(ct_val):
        return DataIntegrityReport(False, "Clôture de bougie invalide")
    if market.now_ms - ct_val > AGE_MAX_SECONDES * 1000:
        return DataIntegrityReport(False, "Bougie trop ancienne / périmée")

    cols = list(_REQUIRED_OHLC_ATR_COLS)
    tail5 = df[cols].tail(5)
    if tail5.isna().any().any():
        return DataIntegrityReport(False, "Valeurs manquantes (NaN)")
    if not np.isfinite(tail5.to_numpy(dtype=float)).all():
        return DataIntegrityReport(False, "Valeurs non finies (inf)")

    close_tail20 = df["close"].tail(20)
    if (close_tail20 <= 0).any() or (df["high"].tail(5) < df["low"].tail(5)).any():
        return DataIntegrityReport(False, "Prix ou bornes incohérentes")
    return DataIntegrityReport(True, "OK")


def detect_market_regime(market: MarketContext) -> RegimeInfo:
    df = market.df
    if not _has_columns(df, ("close",)):
        return RegimeInfo("CHOP", 0.0)
    last = df.iloc[-1]
    close_val = _safe_float(last, "close", 0.0)
    atr_pct = _safe_float(last, "atr_pct", 0.0)
    if close_val <= 0 or not _has_columns(df, ("ema9", "ema50")):
        return RegimeInfo("CHOP", atr_pct)

    ema9 = _safe_float(last, "ema9", close_val)
    ema50 = _safe_float(last, "ema50", close_val)
    ema_spread_pct = ((ema9 - ema50) / close_val) * 100.0

    if abs(ema_spread_pct) >= 1.5 and atr_pct >= ATR_MIN_PCT:
        return RegimeInfo("TREND_BULL" if ema_spread_pct > 0 else "TREND_BEAR", atr_pct)
    if atr_pct >= 2.5:
        return RegimeInfo("HIGH_VOL_EXPANSION", atr_pct)
    if atr_pct < ATR_MIN_PCT * 1.5:
        return RegimeInfo("RANGE_LOW_VOL", atr_pct)
    return RegimeInfo("CHOP", atr_pct)


def analyze_volume_flow(market: MarketContext, direction: str) -> VolumeFlowInfo:
    direction_norm = _normalize_direction(direction) or "LONG"
    df = market.df
    if df is None or df.empty:
        return VolumeFlowInfo(vol_ratio=1.0, buy_pressure=0.5, is_healthy=False)

    last = df.iloc[-1]
    vol_ratio = _safe_float(last, "vol_ratio", 1.0)
    buy_pressure = float(np.clip(_safe_float(last, "buy_pressure", 0.5), 0.0, 1.0))

    if direction_norm == "LONG":
        is_healthy = (vol_ratio >= 1.2) and (buy_pressure >= 0.48)
    else:
        is_healthy = (vol_ratio >= 1.2) and (buy_pressure <= 0.52)
    return VolumeFlowInfo(vol_ratio=vol_ratio, buy_pressure=buy_pressure, is_healthy=is_healthy)


def analyze_market_trend(market: MarketContext) -> TrendInfo:
    df = market.df
    if df is None or df.empty:
        return TrendInfo(False, False, 0.5, 50.0, 0.0)

    last = df.iloc[-1]
    close_val = _safe_float(last, "close", 0.0)
    ema9 = _safe_float(last, "ema9", close_val)
    ema21 = _safe_float(last, "ema21", close_val)
    ema50 = _safe_float(last, "ema50", close_val)
    rsi = float(np.clip(_safe_float(last, "rsi", 50.0), 0.0, 100.0))
    macd = _safe_float(last, "macd", 0.0)
    signal_line = _safe_float(last, "signal", 0.0)
    macd_diff = macd - signal_line

    is_bullish = (ema9 > ema21) and (ema21 >= ema50 * 0.995) and (rsi >= 48.0)
    is_bearish = (ema9 < ema21) and (ema21 <= ema50 * 1.005) and (rsi <= 52.0)
    strength = float(
        np.clip(
            0.5
            + 0.15 * float(np.sign(ema9 - ema21))
            + 0.15 * float(np.sign(macd_diff))
            + ((rsi - 50.0) / 100.0),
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
    direction_norm = _normalize_direction(direction) or "LONG"
    df = market.df
    if df is None or df.empty or not _has_columns(df, ("open", "high", "low", "close")):
        return FalseBreakoutInfo(False, 0.0)

    last = df.iloc[-1]
    open_val = _safe_float(last, "open", 0.0)
    high_val = _safe_float(last, "high", 0.0)
    low_val = _safe_float(last, "low", 0.0)
    close_val = _safe_float(last, "close", 0.0)
    candle_range = max(high_val - low_val, 1e-9)

    if direction_norm == "LONG":
        prev_high_20 = float(df["high"].iloc[-21:-1].max()) if len(df) >= 21 else high_val
        upper_wick_ratio = (high_val - max(open_val, close_val)) / candle_range
        broke_above_closed_below = (high_val > prev_high_20) and (close_val < prev_high_20)
        if broke_above_closed_below and upper_wick_ratio > 0.45:
            return FalseBreakoutInfo(True, 0.22)
        if upper_wick_ratio > 0.60 and close_val < open_val:
            return FalseBreakoutInfo(True, 0.12)
    else:
        prev_low_20 = float(df["low"].iloc[-21:-1].min()) if len(df) >= 21 else low_val
        lower_wick_ratio = (min(open_val, close_val) - low_val) / candle_range
        broke_below_closed_above = (low_val < prev_low_20) and (close_val > prev_low_20)
        if broke_below_closed_above and lower_wick_ratio > 0.45:
            return FalseBreakoutInfo(True, 0.22)
        if lower_wick_ratio > 0.60 and close_val > open_val:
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
    direction_norm = _normalize_direction(direction) or "LONG"
    last = market.df.iloc[-1]

    if direction_norm == "LONG":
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

    funding_fallback = float(market.funding_rate) if market.funding_rate is not None else float("nan")
    funding = _safe_float(last, "funding", funding_fallback)
    if math.isfinite(funding):
        if funding <= -0.0001:
            score_regime += 0.08 if direction_norm == "LONG" else -0.08
        elif funding >= 0.0005:
            score_regime -= 0.08 if direction_norm == "LONG" else -0.08

    fng_fallback = float(market.fng_value) if market.fng_value is not None else float("nan")
    fng = _safe_float(last, "fng", fng_fallback)
    if math.isfinite(fng):
        if fng <= 20:
            score_regime -= 0.08 if direction_norm == "LONG" else -0.04
        elif fng >= 85:
            score_regime -= 0.08 if direction_norm == "SHORT" else -0.04

    chute24 = _safe_float(last, "chute24", float("nan"))
    if math.isfinite(chute24) and chute24 <= -0.05:
        score_regime -= 0.12 if direction_norm == "LONG" else -0.05

    score_regime = float(np.clip(score_regime, 0.05, 0.95))
    raw_prob = (0.40 * score_trend) + (0.35 * score_vol) + (0.25 * score_regime) - pattern.penalty
    return float(np.clip(raw_prob, 0.01, 0.99))


def calibrate_probabilities(raw_prob: float) -> CalibratedPrediction:
    prob = float(raw_prob) if math.isfinite(float(raw_prob)) else 0.5
    bounded_raw = float(np.clip(prob, 1e-6, 1.0 - 1e-6))
    logit = math.log(bounded_raw / (1.0 - bounded_raw))
    calibrated = 1.0 / (1.0 + math.exp(-0.85 * logit))
    calibrated = float(np.clip(calibrated, 0.01, 0.99))
    return CalibratedPrediction(
        raw_prob=bounded_raw,
        calibrated_prob=calibrated,
        confidence_is_insufficient=(calibrated < CONFIDENCE_MIN),
        metadata={"threshold": CONFIDENCE_MIN, "unbounded_raw_prob": prob},
    )


def evaluate_execution_risk(
    signal: CandidateSignal,
    market: MarketContext,
    calibrated: Optional[CalibratedPrediction] = None,
) -> ExecutionRiskReport:
    direction_norm = _normalize_direction(signal.direction)
    if direction_norm is None:
        return ExecutionRiskReport(False, 0.0, 0.0, "Direction invalide")

    df = market.df
    atr_pct = _safe_float(df.iloc[-1], "atr_pct", 0.0) if (df is not None and not df.empty) else 0.0
    entry = float(signal.entry_price)
    stop = float(signal.stop_price)

    if not (math.isfinite(entry) and math.isfinite(stop)) or entry <= 0 or stop <= 0:
        return ExecutionRiskReport(False, 0.0, atr_pct, "Prix invalides")

    if direction_norm == "LONG":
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
    return VerifiedSignal(
        symbole=signal.symbole,
        direction=(_normalize_direction(signal.direction) or signal.direction),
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
    if _normalize_direction(signal.direction) is None:
        return "REJECT"
    if not verify_data_integrity(market).is_reliable:
        return "REJECT"

    regime = detect_market_regime(market)
    volume = analyze_volume_flow(market, signal.direction)
    trend = analyze_market_trend(market)
    pattern = detect_false_breakouts(market, signal.direction)
    raw_probabilities = ensemble_prediction(market, regime, volume, trend, pattern, signal.direction)
    calibrated = calibrate_probabilities(raw_probabilities)
    risk = evaluate_execution_risk(signal, market, calibrated)

    if not risk.is_acceptable:
        return "REJECT"
    if calibrated.confidence_is_insufficient:
        return "WAIT"
    return generate_verified_signal(signal, market, regime, volume, trend, calibrated, risk)
 dataclasses import dataclass, field
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

from config import (
    AGE_MAX_SECONDES, ATR_MIN_PCT, CONFIDENCE_MIN, MAX_ATR_PCT_RISK, MAX_STOP_DIST_PCT, WARMUP,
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


def verify_data_integrity(market: MarketContext) -> DataIntegrityReport:
    df = market.df
    if df is None or df.empty or len(df) < WARMUP:
        return DataIntegrityReport(False, "Historique insuffisant")
    last = df.iloc[-1]
    if market.now_ms - float(last["ct"]) > AGE_MAX_SECONDES * 1000:
        return DataIntegrityReport(False, "Bougie trop ancienne / périmée")
    cols = ["open", "high", "low", "close", "volume", "atr", "stop"]
    if df[cols].tail(5).isna().any().any():
        return DataIntegrityReport(False, "Valeurs manquantes (NaN)")
    if (df["close"].tail(20) <= 0).any() or (df["high"].tail(5) < df["low"].tail(5)).any():
        return DataIntegrityReport(False, "Prix ou bornes incohérentes")
    return DataIntegrityReport(True, "OK")


def detect_market_regime(market: MarketContext) -> RegimeInfo:
    last = market.df.iloc[-1]
    atr_pct = float(last.get("atr_pct", 0.0) or 0.0)
    ema_spread_pct = ((float(last["ema9"]) - float(last["ema50"])) / float(last["close"])) * 100.0
    if abs(ema_spread_pct) >= 1.5 and atr_pct >= ATR_MIN_PCT:
        return RegimeInfo("TREND_BULL" if ema_spread_pct > 0 else "TREND_BEAR", atr_pct)
    if atr_pct >= 2.5:
        return RegimeInfo("HIGH_VOL_EXPANSION", atr_pct)
    if atr_pct < ATR_MIN_PCT * 1.5:
        return RegimeInfo("RANGE_LOW_VOL", atr_pct)
    return RegimeInfo("CHOP", atr_pct)


def analyze_volume_flow(market: MarketContext, direction: str) -> VolumeFlowInfo:
    last = market.df.iloc[-1]
    vol_ratio = float(last.get("vol_ratio", 1.0) or 1.0)
    if np.isnan(vol_ratio):
        vol_ratio = 1.0
    buy_pressure = float(last.get("buy_pressure", 0.5) or 0.5)
    if direction == "LONG":
        is_healthy = (vol_ratio >= 1.2) and (buy_pressure >= 0.48)
    else:
        is_healthy = (vol_ratio >= 1.2) and (buy_pressure <= 0.52)
    return VolumeFlowInfo(vol_ratio=vol_ratio, buy_pressure=buy_pressure, is_healthy=is_healthy)


def analyze_market_trend(market: MarketContext) -> TrendInfo:
    last = market.df.iloc[-1]
    ema9, ema21, ema50 = float(last["ema9"]), float(last["ema21"]), float(last["ema50"])
    rsi = float(last.get("rsi", 50.0) or 50.0)
    macd_diff = float(last["macd"] - last["signal"])
    is_bullish = (ema9 > ema21) and (ema21 >= ema50 * 0.995) and (rsi >= 48.0)
    is_bearish = (ema9 < ema21) and (ema21 <= ema50 * 1.005) and (rsi <= 52.0)
    strength = np.clip(0.5 + 0.15 * np.sign(ema9 - ema21) + 0.15 * np.sign(macd_diff) + ((rsi - 50.0) / 100.0), 0.0, 1.0)
    return TrendInfo(is_bullish=bool(is_bullish), is_bearish=bool(is_bearish), strength=float(strength), rsi=rsi, macd_diff=macd_diff)


def detect_false_breakouts(market: MarketContext, direction: str) -> FalseBreakoutInfo:
    df = market.df
    last = df.iloc[-1]
    if direction == "LONG":
        prev_high_20 = float(df["high"].iloc[-21:-1].max()) if len(df) >= 21 else float(last["high"])
        candle_range = max(float(last["high"] - last["low"]), 1e-9)
        upper_wick_ratio = float(last["high"] - max(float(last["open"]), float(last["close"]))) / candle_range
        broke_above_closed_below = (float(last["high"]) > prev_high_20) and (float(last["close"]) < prev_high_20)
        if broke_above_closed_below and upper_wick_ratio > 0.45:
            return FalseBreakoutInfo(True, 0.22)
        if upper_wick_ratio > 0.60 and float(last["close"]) < float(last["open"]):
            return FalseBreakoutInfo(True, 0.12)
    else:
        prev_low_20 = float(df["low"].iloc[-21:-1].min()) if len(df) >= 21 else float(last["low"])
        candle_range = max(float(last["high"] - last["low"]), 1e-9)
        lower_wick_ratio = float(min(float(last["open"]), float(last["close"])) - float(last["low"])) / candle_range
        broke_below_closed_above = (float(last["low"]) < prev_low_20) and (float(last["close"]) > prev_low_20)
        if broke_below_closed_above and lower_wick_ratio > 0.45:
            return FalseBreakoutInfo(True, 0.22)
        if lower_wick_ratio > 0.60 and float(last["close"]) > float(last["open"]):
            return FalseBreakoutInfo(True, 0.12)
    return FalseBreakoutInfo(False, 0.0)


def ensemble_prediction(market, regime, volume, trend, pattern, direction) -> float:
    last = market.df.iloc[-1]
    if direction == "LONG":
        score_trend = trend.strength if trend.is_bullish else max(0.15, trend.strength * 0.5)
        score_regime = {"TREND_BULL": 0.78, "HIGH_VOL_EXPANSION": 0.62, "CHOP": 0.45, "RANGE_LOW_VOL": 0.25, "TREND_BEAR": 0.15}.get(regime.name, 0.50)
    else:
        inverted_strength = 1.0 - trend.strength
        score_trend = inverted_strength if trend.is_bearish else max(0.15, inverted_strength * 0.5)
        score_regime = {"TREND_BEAR": 0.78, "HIGH_VOL_EXPANSION": 0.62, "CHOP": 0.45, "RANGE_LOW_VOL": 0.25, "TREND_BULL": 0.15}.get(regime.name, 0.50)
    score_vol = np.clip(0.35 + 0.12 * min(volume.vol_ratio, 5.0) + 0.25 * abs(volume.buy_pressure - 0.5), 0.0, 1.0)
    funding = last.get("funding", market.funding_rate)
    if funding is not None and not pd.isna(funding):
        if float(funding) <= -0.0001:
            score_regime += 0.08 if direction == "LONG" else -0.08
        elif float(funding) >= 0.0005:
            score_regime -= 0.08 if direction == "LONG" else -0.08
    fng = last.get("fng", market.fng_value)
    if fng is not None and not pd.isna(fng):
        if float(fng) <= 20:
            score_regime -= 0.08
        elif float(fng) >= 85:
            score_regime -= 0.08
    chute24 = last.get("chute24", np.nan)
    if chute24 is not None and not pd.isna(chute24) and float(chute24) <= -0.05:
        score_regime -= 0.12
    score_regime = float(np.clip(score_regime, 0.05, 0.95))
    raw_prob = (0.40 * score_trend) + (0.35 * score_vol) + (0.25 * score_regime) - pattern.penalty
    return float(np.clip(raw_prob, 0.01, 0.99))


def calibrate_probabilities(raw_prob: float) -> CalibratedPrediction:
    logit = np.log(raw_prob / (1.0 - raw_prob))
    calibrated = 1.0 / (1.0 + np.exp(-0.85 * logit))
    calibrated = float(np.clip(calibrated, 0.01, 0.99))
    return CalibratedPrediction(raw_prob=raw_prob, calibrated_prob=calibrated, confidence_is_insufficient=(calibrated < CONFIDENCE_MIN), metadata={"threshold": CONFIDENCE_MIN})


def evaluate_execution_risk(signal, market, calibrated) -> ExecutionRiskReport:
    last = market.df.iloc[-1]
    atr_pct = float(last.get("atr_pct", 0.0) or 0.0)
    entry, stop = float(signal.entry_price), float(signal.stop_price)
    if entry <= 0 or stop <= 0:
        return ExecutionRiskReport(False, 0.0, atr_pct, "Prix invalides")
    if signal.direction == "LONG":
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


def generate_verified_signal(signal, market, regime, volume, trend, calibrated, risk) -> VerifiedSignal:
    return VerifiedSignal(
        symbole=signal.symbole, direction=signal.direction, source_type=signal.source_type,
        entry_price=signal.entry_price, stop_price=signal.stop_price,
        probability=calibrated.calibrated_prob, regime=regime.name,
        vol_ratio=volume.vol_ratio, rsi=trend.rsi, timestamp=signal.timestamp,
    )


def nexus_validate(signal: CandidateSignal, market: MarketContext) -> Any:
    if not verify_data_integrity(market).is_reliable:
        return "REJECT"
    regime = detect_market_regime(market)
    volume = analyze_volume_flow(market, signal.direction)
    trend = analyze_market_trend(market)
    pattern = detect_false_breakouts(market, signal.direction)
    raw_probabilities = ensemble_prediction(market, regime, volume, trend, pattern, signal.direction)
    calibrated = calibrate_probabilities(raw_probabilities)
    risk = evaluate_execution_risk(signal, market, calibrated)
    if not risk.is_acceptable:
        return "REJECT"
    if calibrated.confidence_is_insufficient:
        return "WAIT"
    return generate_verified_signal(signal, market, regime, volume, trend, calibrated, risk)
