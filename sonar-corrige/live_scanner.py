from __future__ import annotations

import logging
import threading
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Literal

logger = logging.getLogger("nexus.scanner")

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
    reason: str


def build_snapshot(
    symbol: str,
    timeframe: str,
    trend_norm: float | None,
    momentum_norm: float | None,
    fetched_at: datetime | None,
    max_age_sec: float = 120.0,
    w_trend: float = 0.65,
    w_mom: float = 0.35,
    threshold: float = 0.35,
) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    if fetched_at is None:
        return asdict(
            SonarSnapshot(
                symbol=symbol,
                timeframe=timeframe,
                regime="STALE",
                score=0.0,
                updated_at=now.isoformat(),
                age_sec=-1.0,
                source_ok=False,
                reason="Horodatage absent",
            )
        )

    ts = fetched_at if fetched_at.tzinfo else fetched_at.replace(tzinfo=timezone.utc)
    age_sec = max(0.0, (now - ts).total_seconds())
    if age_sec > max_age_sec:
        return asdict(
            SonarSnapshot(
                symbol=symbol,
                timeframe=timeframe,
                regime="STALE",
                score=0.0,
                updated_at=ts.isoformat(),
                age_sec=round(age_sec, 2),
                source_ok=False,
                reason="Donnee perimee",
            )
        )

    if trend_norm is None or momentum_norm is None:
        return asdict(
            SonarSnapshot(
                symbol=symbol,
                timeframe=timeframe,
                regime="INVALID",
                score=0.0,
                updated_at=ts.isoformat(),
                age_sec=round(age_sec, 2),
                source_ok=False,
                reason="Indicateur manquant",
            )
        )

    raw_score = w_trend * float(trend_norm) + w_mom * float(momentum_norm)
    score = max(-1.0, min(1.0, raw_score))
    if score >= threshold:
        regime: Regime = "HAUSSIER"
        reason = "Alignement haussier"
    elif score <= -threshold:
        regime = "BAISSIER"
        reason = "Alignement baissier"
    else:
        regime = "NEUTRE"
        reason = "Sous le seuil de conviction"

    return asdict(
        SonarSnapshot(
            symbol=symbol,
            timeframe=timeframe,
            regime=regime,
            score=round(score, 4),
            updated_at=ts.isoformat(),
            age_sec=round(age_sec, 2),
            source_ok=True,
            reason=reason,
        )
    )


class LiveScanner:
    def __init__(
        self,
        etat: dict[str, Any],
        fetch_metrics: Callable[[], tuple[str, str, float | None, float | None, list[dict[str, Any]]]],
        interval_sec: float = 30.0,
        max_age_sec: float = 120.0,
    ) -> None:
        self._etat = etat
        self._fetch_metrics = fetch_metrics
        self._interval_sec = max(5.0, float(interval_sec))
        self._max_age_sec = max(10.0, float(max_age_sec))
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def run_once(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        try:
            symbol, timeframe, trend_norm, momentum_norm, series = self._fetch_metrics()
            snapshot = build_snapshot(
                symbol=symbol,
                timeframe=timeframe,
                trend_norm=trend_norm,
                momentum_norm=momentum_norm,
                fetched_at=now,
                max_age_sec=self._max_age_sec,
            )
            log_entry = f"[{now.strftime('%H:%M:%S UTC')}] {symbol} {snapshot['regime']} ({snapshot['score']})"
            status = f"Actif ({snapshot['regime']})"
        except Exception as exc:
            logger.exception("Echec du cycle de scan")
            snapshot = build_snapshot(
                symbol="N/A",
                timeframe="N/A",
                trend_norm=None,
                momentum_norm=None,
                fetched_at=now,
                max_age_sec=self._max_age_sec,
            )
            series = []
            log_entry = f"[{now.strftime('%H:%M:%S UTC')}] ERREUR scan: {exc}"
            status = "Degrade (erreur scan)"

        with self._lock:
            self._etat["snapshot"] = snapshot
            self._etat["scan_status"] = status
            if series:
                self._etat["marche"] = series[-120:]
            logs = list(self._etat.get("logs", []))
            logs.append(log_entry)
            self._etat["logs"] = logs[-100:]
            if snapshot["regime"] in ("HAUSSIER", "BAISSIER"):
                signaux = list(self._etat.get("signaux", []))
                signaux.append(
                    {
                        "timestamp": snapshot["updated_at"],
                        "symbol": snapshot["symbol"],
                        "regime": snapshot["regime"],
                        "score": snapshot["score"],
                    }
                )
                self._etat["signaux"] = signaux[-50:]
        return snapshot

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()

        def _loop() -> None:
            while not self._stop_event.is_set():
                self.run_once()
                if self._stop_event.wait(self._interval_sec):
                    break

        self._thread = threading.Thread(target=_loop, name="nexus-live-scanner", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=5.0)
