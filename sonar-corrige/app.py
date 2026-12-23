from __future__ import annotations

import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

_SYMBOL_RE = re.compile(r"^[A-Z0-9]{4,20}$")


def parse_symbols(raw: Optional[str], fallback: Sequence[str]) -> List[str]:
    """Valide et déduplique une liste de symboles séparés par des virgules."""
    if not raw:
        return [s.strip().upper() for s in fallback if _SYMBOL_RE.match(s.strip().upper())]
    seen = set()
    result: List[str] = []
    for token in raw.split(","):
        sym = token.strip().upper()
        if not sym or not _SYMBOL_RE.match(sym) or sym in seen:
            continue
        seen.add(sym)
        result.append(sym)
    if result:
        return result
    return [s.strip().upper() for s in fallback if _SYMBOL_RE.match(s.strip().upper())]


def _parse_int_env(name: str, default: int, min_val: int, max_val: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return max(min_val, min(max_val, value))


def _parse_float_env(name: str, default: float, min_val: float, max_val: float) -> float:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        return default
    return max(min_val, min(max_val, value))


@dataclass
class BatchConfig:
    universe: List[str]
    pinned: List[str]
    batch_size: int
    pause_sec: float
    cooldown_sec: float
    stale_ttl_sec: float

    @classmethod
    def from_env(cls) -> "BatchConfig":
        default_universe = [
            "BTCUSDT",
            "ETHUSDT",
            "SOLUSDT",
            "BNBUSDT",
            "XRPUSDT",
        ]
        universe = parse_symbols(os.getenv("SONAR_SYMBOLS"), default_universe)
        pinned_raw = parse_symbols(os.getenv("SONAR_PINNED_SYMBOLS"), [])
        universe_set = set(universe)
        pinned = [s for s in pinned_raw if s in universe_set]
        batch_size = _parse_int_env("SONAR_BATCH_SIZE", default=10, min_val=1, max_val=100)
        pause_sec = _parse_float_env("SONAR_BATCH_PAUSE_SEC", default=0.25, min_val=0.0, max_val=5.0)
        cooldown_sec = _parse_float_env("SONAR_SYMBOL_COOLDOWN_SEC", default=900.0, min_val=30.0, max_val=86400.0)
        stale_ttl_sec = _parse_float_env("SONAR_STALE_TTL_SEC", default=900.0, min_val=60.0, max_val=86400.0)
        return cls(
            universe=universe,
            pinned=pinned,
            batch_size=batch_size,
            pause_sec=pause_sec,
            cooldown_sec=cooldown_sec,
            stale_ttl_sec=stale_ttl_sec,
        )


class RotatingBatchScanner:
    """Gère la rotation par lots, le cooldown par symbole et le cache glissant."""

    def __init__(self, config: BatchConfig) -> None:
        self.config = config
        self._lock = threading.Lock()
        self._cursor = 0
        self._cycle_count = 0
        self._cooldowns: Dict[str, float] = {}
        self._symbol_state: Dict[str, Dict[str, Any]] = {}

    def mark_cooldown(self, symbol: str, duration_sec: Optional[float] = None) -> None:
        sym = symbol.strip().upper()
        ttl = self.config.cooldown_sec if duration_sec is None else max(1.0, float(duration_sec))
        with self._lock:
            self._cooldowns[sym] = time.monotonic() + ttl

    def _eligible_rotating_symbols(self, now_mono: float) -> List[str]:
        pinned_set = set(self.config.pinned)
        eligible: List[str] = []
        for sym in self.config.universe:
            if sym in pinned_set:
                continue
            until = self._cooldowns.get(sym, 0.0)
            if until > now_mono:
                continue
            eligible.append(sym)
        return eligible

    def next_batch(self) -> Tuple[List[str], Dict[str, Any]]:
        now_mono = time.monotonic()
        with self._lock:
            pinned_active = [
                s for s in self.config.pinned if self._cooldowns.get(s, 0.0) <= now_mono
            ]
            rotating = self._eligible_rotating_symbols(now_mono)
            batch_size = self.config.batch_size

            slice_syms: List[str] = []
            total_rotating = len(rotating)
            batch_total = max(1, (total_rotating + batch_size - 1) // batch_size) if total_rotating else 1
            batch_index = 0

            if total_rotating > 0:
                start = self._cursor % total_rotating
                batch_index = (start // batch_size) + 1
                for offset in range(min(batch_size, total_rotating)):
                    slice_syms.append(rotating[(start + offset) % total_rotating])
                self._cursor = (start + batch_size) % total_rotating

            active_symbols: List[str] = []
            seen = set()
            for sym in pinned_active + slice_syms:
                if sym not in seen:
                    seen.add(sym)
                    active_symbols.append(sym)

            self._cycle_count += 1
            meta = {
                "cycle": self._cycle_count,
                "batch_index": batch_index,
                "batch_total": batch_total,
                "batch_size": batch_size,
                "universe_size": len(self.config.universe),
                "pinned_count": len(pinned_active),
                "cooldown_count": sum(1 for _, exp in self._cooldowns.items() if exp > now_mono),
                "active_symbols": active_symbols,
            }
            return active_symbols, meta

    def run_cycle(
        self,
        analyze_fn: Callable[[str], Dict[str, Any]],
        on_symbol_error: Optional[Callable[[str, Exception], Optional[float]]] = None,
    ) -> Dict[str, Any]:
        active_symbols, meta = self.next_batch()
        now_wall = time.time()
        scanned_ok = 0
        scanned_err = 0

        for idx, sym in enumerate(active_symbols):
            if idx > 0 and self.config.pause_sec > 0:
                time.sleep(self.config.pause_sec)
            try:
                metrics = analyze_fn(sym)
                if not isinstance(metrics, dict):
                    raise ValueError(f"analyze_fn returned non-dict for {sym}")
                entry = dict(metrics)
                entry["symbol"] = sym
                entry["updated_at"] = now_wall
                entry["stale"] = False
                with self._lock:
                    self._symbol_state[sym] = entry
                scanned_ok += 1
            except Exception as exc:
                scanned_err += 1
                cooldown_override = on_symbol_error(sym, exc) if on_symbol_error else None
                self.mark_cooldown(sym, cooldown_override)

        snapshot = self.snapshot(now_wall=now_wall)
        snapshot["meta"] = {
            **meta,
            "scanned_ok": scanned_ok,
            "scanned_err": scanned_err,
            "last_cycle_at": now_wall,
        }
        return snapshot

    def snapshot(self, now_wall: Optional[float] = None) -> Dict[str, Any]:
        now = time.time() if now_wall is None else now_wall
        fresh_items: List[Dict[str, Any]] = []
        by_symbol: Dict[str, Dict[str, Any]] = {}

        with self._lock:
            for sym in self.config.universe:
                item = self._symbol_state.get(sym)
                if not item:
                    continue
                updated_at = float(item.get("updated_at", 0.0))
                age_sec = max(0.0, now - updated_at)
                is_stale = age_sec > self.config.stale_ttl_sec
                enriched = dict(item)
                enriched["age_sec"] = round(age_sec, 1)
                enriched["stale"] = is_stale
                by_symbol[sym] = enriched
                if not is_stale:
                    fresh_items.append(enriched)

        fresh_items.sort(key=lambda x: float(x.get("score_global", 0.0)), reverse=True)
        return {
            "eclosions": fresh_items,
            "marche": by_symbol,
        }


def build_default_scanner() -> RotatingBatchScanner:
    return RotatingBatchScanner(BatchConfig.from_env())
