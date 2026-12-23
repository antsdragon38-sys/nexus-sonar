from __future__ import annotations

import logging
import math
import threading
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable, Literal

if TYPE_CHECKING:
    StateLock = threading.Lock | threading.RLock
else:
    StateLock = Any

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


def _is_finite_number(value: Any) -> bool:
    if isinstance(value, bool) or value is None:
        return False
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _sanitize_value(value: Any, depth: int = 0) -> Any:
    if depth > 8:
        return str(value)
    if value is None or isinstance(value, (bool, str, int)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    if isinstance(value, datetime):
        dt = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc).isoformat()
    if isinstance(value, dict):
        return {str(k): _sanitize_value(v, depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize_value(item, depth + 1) for item in value]
    return str(value)


def _sanitize_series(series: Any) -> list[dict[str, Any]]:
    if not isinstance(series, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for item in series[-120:]:
        if isinstance(item, dict):
            cleaned.append({str(k): _sanitize_value(v) for k, v in item.items()})
    return cleaned


def _to_utc_datetime(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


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
    sym = str(symbol or "N/A").strip() or "N/A"
    tf = str(timeframe or "N/A").strip() or "N/A"

    if not isinstance(fetched_at, datetime):
        return asdict(
            SonarSnapshot(
                symbol=sym,
                timeframe=tf,
                regime="STALE",
                score=0.0,
                updated_at=now.isoformat(),
                age_sec=-1.0,
                source_ok=False,
                reason="Horodatage absent ou invalide",
            )
        )

    ts = _to_utc_datetime(fetched_at)
    age_sec = max(0.0, (now - ts).total_seconds())
    max_age = float(max_age_sec) if _is_finite_number(max_age_sec) and float(max_age_sec) > 0 else 120.0

    if age_sec > max_age:
        return asdict(
            SonarSnapshot(
                symbol=sym,
                timeframe=tf,
                regime="STALE",
                score=0.0,
                updated_at=ts.isoformat(),
                age_sec=round(age_sec, 2),
                source_ok=False,
                reason="Donnee perimee",
            )
        )

    if not (
        _is_finite_number(trend_norm)
        and _is_finite_number(momentum_norm)
        and _is_finite_number(w_trend)
        and _is_finite_number(w_mom)
        and _is_finite_number(threshold)
    ):
        return asdict(
            SonarSnapshot(
                symbol=sym,
                timeframe=tf,
                regime="INVALID",
                score=0.0,
                updated_at=ts.isoformat(),
                age_sec=round(age_sec, 2),
                source_ok=False,
                reason="Indicateur manquant ou non fini",
            )
        )

    raw_score = float(w_trend) * float(trend_norm) + float(w_mom) * float(momentum_norm)
    score = max(-1.0, min(1.0, raw_score))
    thr = abs(float(threshold))

    if score >= thr:
        regime: Regime = "HAUSSIER"
        reason = "Alignement haussier"
    elif score <= -thr:
        regime = "BAISSIER"
        reason = "Alignement baissier"
    else:
        regime = "NEUTRE"
        reason = "Sous le seuil de conviction"

    return asdict(
        SonarSnapshot(
            symbol=sym,
            timeframe=tf,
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
        state_lock: StateLock | None = None,
    ) -> None:
        if not isinstance(etat, dict):
            raise TypeError("etat doit être un dictionnaire")
        if not callable(fetch_metrics):
            raise TypeError("fetch_metrics doit être appelable")
        self._etat = etat
        self._fetch_metrics = fetch_metrics
        self._interval_sec = max(5.0, float(interval_sec)) if _is_finite_number(interval_sec) else 30.0
        self._max_age_sec = max(10.0, float(max_age_sec)) if _is_finite_number(max_age_sec) else 120.0
        self._lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()
        self._state_lock = state_lock
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._consecutive_errors = 0
        self._last_ok_at: str | None = None

    def is_running(self) -> bool:
        with self._lifecycle_lock:
            return self._thread is not None and self._thread.is_alive()

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "consecutive_errors": self._consecutive_errors,
                "last_ok_at": self._last_ok_at,
                "running": self.is_running(),
            }

    def run_once(self) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        series: list[dict[str, Any]] = []
        scan_ok = False

        try:
            payload = self._fetch_metrics()
            if not isinstance(payload, (tuple, list)) or len(payload) != 5:
                raise ValueError("Format de retour fetch_metrics invalide (5 elements attendus)")
            symbol, timeframe, trend_norm, momentum_norm, raw_series = payload
            series = _sanitize_series(raw_series)
            snapshot = build_snapshot(
                symbol=symbol,
                timeframe=timeframe,
                trend_norm=trend_norm,
                momentum_norm=momentum_norm,
                fetched_at=now,
                max_age_sec=self._max_age_sec,
            )
            log_entry = f"[{now.strftime('%H:%M:%S UTC')}] {snapshot['symbol']} {snapshot['regime']} ({snapshot['score']})"
            status = f"Actif ({snapshot['regime']})"
            scan_ok = snapshot["regime"] != "INVALID"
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
            log_entry = f"[{now.strftime('%H:%M:%S UTC')}] ERREUR scan: {exc}"
            status = "Degrade (erreur scan)"

        with self._lock:
            if scan_ok:
                self._consecutive_errors = 0
                self._last_ok_at = snapshot["updated_at"]
            else:
                self._consecutive_errors += 1
            consecutive_errors = self._consecutive_errors
            last_ok_at = self._last_ok_at

        def _commit_etat() -> None:
            self._etat["snapshot"] = snapshot
            self._etat["scan_status"] = status
            self._etat["consecutive_errors"] = consecutive_errors
            self._etat["last_ok_at"] = last_ok_at
            if series:
                self._etat["marche"] = series
            current_logs = self._etat.get("logs", [])
            logs = list(current_logs) if isinstance(current_logs, (list, tuple)) else []
            logs.append(log_entry)
            self._etat["logs"] = logs[-100:]
            if snapshot["regime"] in ("HAUSSIER", "BAISSIER"):
                current_signaux = self._etat.get("signaux", [])
                signaux = list(current_signaux) if isinstance(current_signaux, (list, tuple)) else []
                signaux.append(
                    {
                        "timestamp": snapshot["updated_at"],
                        "symbol": snapshot["symbol"],
                        "regime": snapshot["regime"],
                        "score": snapshot["score"],
                    }
                )
                self._etat["signaux"] = signaux[-50:]

        if self._state_lock is not None:
            with self._state_lock:
                _commit_etat()
        else:
            _commit_etat()

        return snapshot

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()

            def _loop() -> None:
                while not self._stop_event.is_set():
                    self.run_once()
                    if self._stop_event.wait(self._interval_sec):
                        break

            thread = threading.Thread(target=_loop, name="nexus-live-scanner", daemon=True)
            thread.start()
            self._thread = thread

    def stop(self, timeout: float = 5.0) -> None:
        safe_timeout = max(0.0, float(timeout)) if _is_finite_number(timeout) else 5.0
        with self._lifecycle_lock:
            self._stop_event.set()
            thread = self._thread
            if thread is None:
                return
            thread.join(timeout=safe_timeout)
            if thread.is_alive():
                logger.warning("Le thread LiveScanner n'a pas termine dans le delai imparti (%.1fs).", safe_timeout)
            else:
                self._thread = None
