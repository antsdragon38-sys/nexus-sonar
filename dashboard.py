from collections import deque
from datetime import datetime
import math
import os
import threading
from typing import Any, Dict, List, Optional

from flask import Flask, jsonify, render_template_string, request

from data_client import fetch_klines

app = Flask(__name__)

_ETAT_LOCK = threading.Lock()
_SCANNER_LOCK = threading.Lock()
_SCANNER_STARTED = False

ETAT: Dict[str, Any] = {
    "signaux": [],
    "stats": {},
    "marche": [],
    "logs": deque(maxlen=120),
    "scan_status": "Initialisation...",
    "scan_en_cours": False,
    "signaux_actifs": {},
}

DASHBOARD_HTML = """
<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>SONAR 01 — Station de Trading</title>
    <script src="https://unpkg.com/lightweight-charts/dist/lightweight-charts.standalone.production.js"></script>
    <style>
        :root {
            --bg: #0b0f17;
            --panel: #111827;
            --panel-2: #0f172a;
            --border: #1f2937;
            --text: #e5e7eb;
            --muted: #9ca3af;
            --long: #10b981;
            --short: #ef4444;
            --accent: #38bdf8;
            --warn: #f59e0b;
        }
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif;
            background: var(--bg);
            color: var(--text);
            padding: 20px;
            min-height: 100vh;
        }
        .mono { font-variant-numeric: tabular-nums; font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace; }
        .header {
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            align-items: center;
            gap: 12px;
            margin-bottom: 16px;
            padding-bottom: 14px;
            border-bottom: 1px solid var(--border);
        }
        .brand { display: flex; align-items: center; gap: 12px; }
        .brand h1 { font-size: 20px; letter-spacing: 0.06em; color: #f9fafb; font-weight: 700; }
        .badge {
            font-size: 11px;
            padding: 3px 9px;
            border-radius: 999px;
            background: rgba(16, 185, 129, 0.14);
            color: var(--long);
            border: 1px solid rgba(16, 185, 129, 0.35);
            font-weight: 600;
        }
        .badge.warn {
            background: rgba(245, 158, 11, 0.14);
            color: var(--warn);
            border-color: rgba(245, 158, 11, 0.35);
        }
        .header-meta { display: flex; align-items: center; gap: 10px; font-size: 12px; color: var(--muted); }
        .btn {
            background: var(--panel);
            color: var(--text);
            border: 1px solid var(--border);
            padding: 6px 12px;
            border-radius: 6px;
            cursor: pointer;
            font-size: 12px;
            font-weight: 600;
        }
        .btn:hover { border-color: var(--accent); color: #fff; }
        .btn-primary { background: rgba(56, 189, 248, 0.16); border-color: rgba(56, 189, 248, 0.45); color: #bae6fd; }
        .status-bar {
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            gap: 10px;
            font-size: 13px;
            color: var(--text);
            background: var(--panel);
            padding: 10px 14px;
            border-radius: 10px;
            border: 1px solid var(--border);
            border-left: 3px solid var(--accent);
            margin-bottom: 16px;
        }
        .kpis {
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            gap: 12px;
            margin-bottom: 16px;
        }
        .kpi {
            background: var(--panel);
            border: 1px solid var(--border);
            border-radius: 10px;
            padding: 12px 14px;
        }
        .kpi-label { font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }
        .kpi-val { font-size: 20px; font-weight: 700; margin-top: 4px; color: #f9fafb; }
        .kpi-sub { font-size: 11px; color: var(--muted); margin-top: 2px; }
        .main-grid { display: grid; grid-template-columns: 1.35fr 1fr; gap: 16px; align-items: start; }
        .panel {
            background: var(--panel);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 14px;
        }
        .panel-head {
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            align-items: center;
            gap: 10px;
            margin-bottom: 12px;
            padding-bottom: 10px;
            border-bottom: 1px solid var(--border);
        }
        .panel-title { font-size: 14px; font-weight: 600; color: #f9fafb; }
        .controls { display: flex; gap: 8px; align-items: center; }
        .input, .select {
            background: var(--panel-2);
            color: var(--text);
            border: 1px solid var(--border);
            border-radius: 6px;
            padding: 5px 9px;
            font-size: 12px;
            outline: none;
        }
        .input:focus, .select:focus { border-color: var(--accent); }
        .table-wrap { overflow-x: auto; max-height: 520px; }
        .table-market { width: 100%; border-collapse: collapse; font-size: 13px; }
        .table-market th {
            position: sticky;
            top: 0;
            background: var(--panel-2);
            text-align: left;
            padding: 8px;
            color: var(--muted);
            font-size: 11px;
            text-transform: uppercase;
            border-bottom: 1px solid var(--border);
            z-index: 1;
        }
        .table-market td { padding: 9px 8px; border-bottom: 1px solid rgba(31, 41, 55, 0.55); white-space: nowrap; }
        .table-market tr:hover td { background: rgba(255, 255, 255, 0.02); }
        .up { color: var(--long); font-weight: 600; }
        .down { color: var(--short); font-weight: 600; }
        .neutral { color: var(--warn); font-weight: 600; }
        .console {
            background: #06090f;
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 12px;
            height: 520px;
            overflow-y: auto;
            font-size: 12px;
            color: #d1d5db;
        }
        .console .line { padding: 2px 0; border-bottom: 1px solid rgba(31, 41, 55, 0.35); word-break: break-word; }
        .console .dbg { color: var(--accent); }
        .console .err { color: var(--short); }
        .console .ok { color: var(--long); }
        .modal {
            display: none;
            position: fixed;
            inset: 0;
            background: rgba(3, 7, 18, 0.85);
            z-index: 1000;
            justify-content: center;
            align-items: center;
            backdrop-filter: blur(4px);
            padding: 16px;
        }
        .modal.open { display: flex; }
        .modal-content {
            background: var(--panel);
            width: 100%;
            max-width: 980px;
            border-radius: 12px;
            border: 1px solid var(--border);
            padding: 18px;
            position: relative;
        }
        .modal-top {
            display: flex;
            flex-wrap: wrap;
            justify-content: space-between;
            align-items: center;
            gap: 10px;
            margin-bottom: 12px;
        }
        .modal-title { font-size: 17px; font-weight: 700; color: #f9fafb; }
        .close-btn {
            background: transparent;
            color: var(--muted);
            border: 1px solid var(--border);
            border-radius: 6px;
            padding: 4px 10px;
            cursor: pointer;
            font-size: 16px;
        }
        .close-btn:hover { color: #fff; border-color: var(--short); }
        #chart-container {
            width: 100%;
            height: 480px;
            display: flex;
            justify-content: center;
            align-items: center;
            color: var(--muted);
            background: var(--panel-2);
            border-radius: 8px;
            border: 1px solid var(--border);
        }
        @media (max-width: 980px) {
            .kpis { grid-template-columns: repeat(2, minmax(0, 1fr)); }
            .main-grid { grid-template-columns: 1fr; }
        }
    </style>
</head>
<body>
    <div class="header">
        <div class="brand">
            <h1>SONAR 01</h1>
            <span class="badge" id="live-badge">LIVE</span>
        </div>
        <div class="header-meta">
            <span class="mono" id="last-sync">Sync: --:--:--</span>
            <button class="btn" id="btn-refresh" type="button">Actualiser</button>
        </div>
    </div>

    <div class="status-bar">
        <div id="status-bar">Chargement...</div>
        <div class="mono" id="snapshot-meta">Snapshot: en attente</div>
    </div>

    <div class="kpis">
        <div class="kpi">
            <div class="kpi-label">Paires scannées</div>
            <div class="kpi-val mono" id="kpi-pairs">0</div>
            <div class="kpi-sub" id="kpi-candidates">Candidats: 0</div>
        </div>
        <div class="kpi">
            <div class="kpi-label">Signaux validés</div>
            <div class="kpi-val mono" id="kpi-signals">0</div>
            <div class="kpi-sub" id="kpi-rejects">Rejets: 0</div>
        </div>
        <div class="kpi">
            <div class="kpi-label">Durée cycle</div>
            <div class="kpi-val mono" id="kpi-duration">-- s</div>
            <div class="kpi-sub" id="kpi-errors">Erreurs: 0</div>
        </div>
        <div class="kpi">
            <div class="kpi-label">État moteur</div>
            <div class="kpi-val" id="kpi-engine">--</div>
            <div class="kpi-sub" id="kpi-tf">TF: 4h</div>
        </div>
    </div>

    <div class="main-grid">
        <div class="panel">
            <div class="panel-head">
                <div class="panel-title">Marché en direct</div>
                <div class="controls">
                    <input class="input" id="search-input" type="search" placeholder="Filtrer paire (ex. BTC)..." />
                    <select class="select" id="trend-filter">
                        <option value="ALL">Toutes tendances</option>
                        <option value="Haussier">Haussier</option>
                        <option value="Baissier">Baissier</option>
                    </select>
                </div>
            </div>
            <div class="table-wrap">
                <table class="table-market">
                    <thead>
                        <tr><th>Paire</th><th>Prix</th><th>24h</th><th>Tendance</th><th>RSI</th><th>Action</th></tr>
                    </thead>
                    <tbody id="market-tbody">
                        <tr><td colspan="6" style="color:var(--muted);text-align:center;padding:24px;">Aucune donnée marché pour le moment.</td></tr>
                    </tbody>
                </table>
            </div>
        </div>

        <div class="panel">
            <div class="panel-head">
                <div class="panel-title">Console d'activité</div>
                <div class="controls">
                    <label style="font-size:12px;color:var(--muted);display:flex;align-items:center;gap:5px;">
                        <input type="checkbox" id="autoscroll" checked /> Auto-scroll
                    </label>
                    <button class="btn" id="btn-clear-console" type="button">Vider</button>
                </div>
            </div>
            <div class="console mono" id="console"></div>
        </div>
    </div>

    <div class="modal" id="chart-modal" role="dialog" aria-modal="true" aria-labelledby="modal-title">
        <div class="modal-content">
            <div class="modal-top">
                <div class="modal-title mono" id="modal-title">Graphique</div>
                <div class="controls">
                    <select class="select" id="chart-tf">
                        <option value="1h">1h</option>
                        <option value="4h" selected>4h</option>
                        <option value="1d">1d</option>
                    </select>
                    <button class="close-btn" id="btn-close-modal" type="button" aria-label="Fermer">×</button>
                </div>
            </div>
            <div id="chart-container">Chargement du graphique...</div>
        </div>
    </div>

    <script>
        let currentChart = null;
        let resizeObserver = null;
        let activeSymbol = null;
        let lastMarket = [];
        let consoleClearedAt = 0;

        function num(v, fallback = 0) {
            const n = Number(v);
            return Number.isFinite(n) ? n : fallback;
        }

        function escapeHtml(str) {
            return String(str ?? "")
                .replaceAll("&", "&amp;")
                .replaceAll("<", "&lt;")
                .replaceAll(">", "&gt;")
                .replaceAll('"', "&quot;");
        }

        function normalizeSymbol(sym) {
            const clean = String(sym || "").toUpperCase().replace(/[^A-Z0-9]/g, "");
            if (!clean) return "";
            return clean.endsWith("USDT") ? clean : `${clean}USDT`;
        }

        function renderMarket(items) {
            const query = (document.getElementById("search-input").value || "").trim().toUpperCase();
            const trend = document.getElementById("trend-filter").value;
            const tbody = document.getElementById("market-tbody");

            const filtered = (items || []).filter(m => {
                const sym = String(m.symbole || "").toUpperCase();
                const matchSym = !query || sym.includes(query);
                const matchTrend = trend === "ALL" || String(m.tendance || "") === trend;
                return matchSym && matchTrend;
            });

            if (filtered.length === 0) {
                tbody.innerHTML = '<tr><td colspan="6" style="color:var(--muted);text-align:center;padding:24px;">Aucune paire correspondante.</td></tr>';
                return;
            }

            tbody.innerHTML = filtered.map(m => {
                const sym = escapeHtml(m.symbole || "");
                const prix = num(m.prix);
                const variation = num(m.variation);
                const rsi = num(m.rsi, 50);
                const tend = String(m.tendance || "Neutre");
                const varClass = variation > 0 ? "up" : (variation < 0 ? "down" : "neutral");
                const tendClass = tend === "Haussier" ? "up" : (tend === "Baissier" ? "down" : "neutral");
                const rsiClass = rsi >= 70 ? "down" : (rsi <= 30 ? "up" : "neutral");
                const decimals = prix >= 100 ? 2 : (prix >= 1 ? 4 : 6);
                const chartSym = normalizeSymbol(sym);

                return `<tr>
                    <td class="mono"><b>${sym}</b></td>
                    <td class="mono">${prix.toFixed(decimals)}</td>
                    <td class="mono ${varClass}">${variation >= 0 ? "+" : ""}${variation.toFixed(2)}%</td>
                    <td class="${tendClass}">${escapeHtml(tend)}</td>
                    <td class="mono ${rsiClass}">${rsi.toFixed(1)}</td>
                    <td><button class="btn btn-primary" type="button" onclick="openChart('${chartSym}')">Voir</button></td>
                </tr>`;
            }).join("");
        }

        function renderKpis(data) {
            const snap = data.snapshot || {};
            const stats = data.stats || {};
            const pairs = snap.paires_scannees ?? snap.nb_paires ?? (data.marche ? data.marche.length : 0);
            const candidates = snap.candidats_detectes ?? 0;
            const signals = snap.signaux_valides ?? (data.signaux_count ?? 0);
            const rejects = snap.rejets ?? 0;
            const errors = snap.erreurs_scan ?? 0;
            const dur = snap.duree_secondes;

            document.getElementById("kpi-pairs").textContent = String(num(pairs, 0));
            document.getElementById("kpi-candidates").textContent = `Candidats: ${num(candidates, 0)}`;
            document.getElementById("kpi-signals").textContent = String(num(signals, 0));
            document.getElementById("kpi-rejects").textContent = `Rejets: ${num(rejects, 0)}`;
            document.getElementById("kpi-duration").textContent = (dur !== undefined && dur !== null && Number.isFinite(Number(dur)))
                ? `${Number(dur).toFixed(1)} s` : "-- s";
            document.getElementById("kpi-errors").textContent = `Erreurs: ${num(errors, 0)}`;
            document.getElementById("kpi-engine").textContent = snap.statut || (data.scan_en_cours ? "ACTIF" : "VEILLE");
            document.getElementById("kpi-tf").textContent = `TF: ${stats.timeframe || "4h"}`;

            const badge = document.getElementById("live-badge");
            const hasSnap = Boolean(data.snapshot);
            badge.textContent = hasSnap ? "LIVE" : "DEGRADED";
            badge.className = hasSnap ? "badge" : "badge warn";
            document.getElementById("snapshot-meta").textContent = hasSnap
                ? `Snapshot: ${escapeHtml(snap.timestamp || "ok")}`
                : "Snapshot: absent";
        }

        async function fetchData() {
            try {
                const r = await fetch("/api/etat", { cache: "no-store" });
                if (!r.ok) throw new Error(`HTTP ${r.status}`);
                const data = await r.json();

                document.getElementById("status-bar").textContent = data.scan_status || "En attente";
                lastMarket = Array.isArray(data.marche) ? data.marche : [];
                renderMarket(lastMarket);
                renderKpis(data);

                const consoleDiv = document.getElementById("console");
                const logs = Array.isArray(data.logs) ? data.logs.slice(consoleClearedAt) : [];
                consoleDiv.innerHTML = logs.map(l => {
                    const txt = String(l || "");
                    let cls = "line";
                    if (txt.includes("SONAR_DEBUG")) cls += " dbg";
                    else if (/erreur|error|exception|failed/i.test(txt)) cls += " err";
                    else if (/valid|ok|signal/i.test(txt)) cls += " ok";
                    return `<div class="${cls}">${escapeHtml(txt)}</div>`;
                }).join("");

                if (document.getElementById("autoscroll").checked) {
                    consoleDiv.scrollTop = consoleDiv.scrollHeight;
                }

                const now = new Date();
                document.getElementById("last-sync").textContent = `Sync: ${now.toTimeString().slice(0, 8)}`;
            } catch (e) {
                document.getElementById("status-bar").textContent = `Erreur synchro: ${e.message}`;
            }
        }

        function destroyChart() {
            if (resizeObserver) {
                resizeObserver.disconnect();
                resizeObserver = null;
            }
            if (currentChart) {
                currentChart.remove();
                currentChart = null;
            }
        }

        async function openChart(symbol) {
            activeSymbol = normalizeSymbol(symbol);
            if (!activeSymbol) return;

            const tf = document.getElementById("chart-tf").value || "4h";
            const modal = document.getElementById("chart-modal");
            const container = document.getElementById("chart-container");

            modal.classList.add("open");
            document.getElementById("modal-title").textContent = `${activeSymbol} — ${tf}`;
            container.innerHTML = "Chargement des données...";

            try {
                const r = await fetch(`/api/chart/${encodeURIComponent(activeSymbol)}?interval=${encodeURIComponent(tf)}`, { cache: "no-store" });
                const data = await r.json();

                if (!r.ok || data.error) {
                    container.textContent = `Erreur API : ${data.error || r.status}`;
                    return;
                }
                if (typeof LightweightCharts === "undefined") {
                    container.textContent = "Librairie graphique indisponible (CDN bloqué).";
                    return;
                }
                if (!Array.isArray(data.klines) || data.klines.length === 0) {
                    container.textContent = "Aucune bougie disponible.";
                    return;
                }

                destroyChart();
                container.innerHTML = "";

                currentChart = LightweightCharts.createChart(container, {
                    width: container.clientWidth || 800,
                    height: 480,
                    layout: { background: { color: "#0f172a" }, textColor: "#9ca3af" },
                    grid: { vertLines: { color: "#1f2937" }, horzLines: { color: "#1f2937" } },
                    timeScale: { timeVisible: true, secondsVisible: false, borderColor: "#1f2937" },
                    rightPriceScale: { borderColor: "#1f2937" },
                });

                const candleSeries = currentChart.addSeries(LightweightCharts.CandlestickSeries, {
                    upColor: "#10b981",
                    downColor: "#ef4444",
                    borderVisible: false,
                    wickUpColor: "#10b981",
                    wickDownColor: "#ef4444",
                });
                candleSeries.setData(data.klines);

                const volumeSeries = currentChart.addSeries(LightweightCharts.HistogramSeries, {
                    priceFormat: { type: "volume" },
                    priceScaleId: "",
                    scaleMargins: { top: 0.82, bottom: 0 },
                });
                volumeSeries.setData(data.volumes || []);

                resizeObserver = new ResizeObserver(() => {
                    if (currentChart && container.clientWidth > 0) {
                        currentChart.applyOptions({ width: container.clientWidth });
                    }
                });
                resizeObserver.observe(container);
            } catch (e) {
                container.textContent = `Erreur affichage : ${e.message}`;
            }
        }

        function closeModal() {
            document.getElementById("chart-modal").classList.remove("open");
            destroyChart();
        }

        document.getElementById("btn-refresh").addEventListener("click", fetchData);
        document.getElementById("btn-clear-console").addEventListener("click", () => {
            const logs = document.querySelectorAll("#console .line").length;
            consoleClearedAt += logs;
            document.getElementById("console").innerHTML = "";
        });
        document.getElementById("search-input").addEventListener("input", () => renderMarket(lastMarket));
        document.getElementById("trend-filter").addEventListener("change", () => renderMarket(lastMarket));
        document.getElementById("chart-tf").addEventListener("change", () => {
            if (activeSymbol) openChart(activeSymbol);
        });
        document.getElementById("btn-close-modal").addEventListener("click", closeModal);
        document.getElementById("chart-modal").addEventListener("click", (e) => {
            if (e.target.id === "chart-modal") closeModal();
        });
        document.addEventListener("keydown", (e) => {
            if (e.key === "Escape") closeModal();
        });

        fetchData();
        setInterval(fetchData, 5000);
    </script>
</body>
</html>
"""


def _safe_float(val: Any, default: float = 0.0) -> float:
    try:
        out = float(val)
        return out if math.isfinite(out) else default
    except (TypeError, ValueError):
        return default


def _lire_snapshot() -> Optional[Dict[str, Any]]:
    try:
        import sonar_state
        if hasattr(sonar_state, "get_snapshot"):
            return sonar_state.get_snapshot()
        if hasattr(sonar_state, "get_etat_payload"):
            payload = sonar_state.get_etat_payload()
            if isinstance(payload, dict):
                return payload.get("snapshot")
        return getattr(sonar_state, "SNAPSHOT", None)
    except Exception:
        return None


def _demarrer_scanner_si_besoin() -> None:
    global _SCANNER_STARTED
    if os.environ.get("SONAR_DISABLE_AUTOSCAN", "").lower() in ("1", "true", "yes"):
        return
    with _SCANNER_LOCK:
        if _SCANNER_STARTED:
            return
        try:
            import live_scanner
            cible = getattr(live_scanner, "lancer_live", None)
            if not callable(cible):
                return
            thread = threading.Thread(target=cible, name="sonar-live-scanner", daemon=True)
            thread.start()
            _SCANNER_STARTED = True
        except Exception as exc:
            ajouter_log(f"[SONAR_DEBUG] autoscan non démarré: {exc}")


@app.route("/")
def index():
    _demarrer_scanner_si_besoin()
    return render_template_string(DASHBOARD_HTML)


@app.route("/healthz")
def healthz():
    return jsonify({"status": "ok", "scanner_started": _SCANNER_STARTED}), 200


@app.route("/api/etat")
def api_etat():
    _demarrer_scanner_si_besoin()
    snapshot = _lire_snapshot()
    with _ETAT_LOCK:
        marche = list(ETAT["marche"])
        logs = list(ETAT["logs"])
        scan_status = ETAT["scan_status"]
        scan_en_cours = bool(ETAT["scan_en_cours"])
        stats = dict(ETAT["stats"])
        signaux_count = len(ETAT["signaux"])
    return jsonify({
        "marche": marche,
        "logs": logs,
        "scan_status": scan_status,
        "scan_en_cours": scan_en_cours,
        "stats": stats,
        "signaux_count": signaux_count,
        "snapshot": snapshot,
    })


@app.route("/api/chart/<symbol>")
def api_chart(symbol: str):
    cleaned = "".join(ch for ch in symbol.upper() if ch.isalnum())
    if not cleaned or len(cleaned) > 20:
        return jsonify({"error": "Symbole invalide"}), 400
    if not cleaned.endswith("USDT"):
        cleaned = f"{cleaned}USDT"

    interval = request.args.get("interval", "4h")
    if interval not in {"1m", "5m", "15m", "1h", "4h", "1d"}:
        interval = "4h"

    try:
        df = fetch_klines(cleaned, interval=interval, limit=120)
        if df is None or df.empty:
            return jsonify({"error": "Aucune donnée klines"}), 404

        klines: List[Dict[str, Any]] = []
        volumes: List[Dict[str, Any]] = []

        for _, row in df.iterrows():
            ts = row.get("time")
            if ts is None:
                continue
            t = int(ts.timestamp()) if hasattr(ts, "timestamp") else int(ts)
            o = _safe_float(row.get("open"))
            h = _safe_float(row.get("high"))
            l = _safe_float(row.get("low"))
            c = _safe_float(row.get("close"))
            v = _safe_float(row.get("volume"))
            if o <= 0 or h <= 0 or l <= 0 or c <= 0:
                continue
            klines.append({"time": t, "open": o, "high": h, "low": l, "close": c})
            volumes.append({
                "time": t,
                "value": v,
                "color": "#10b981" if c >= o else "#ef4444",
            })

        return jsonify({"symbol": cleaned, "interval": interval, "klines": klines, "volumes": volumes})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 500


def mettre_a_jour_scan_status(status: str, en_cours: bool) -> None:
    with _ETAT_LOCK:
        ETAT["scan_status"] = status
        ETAT["scan_en_cours"] = bool(en_cours)


def mettre_a_jour_marche(data: list) -> None:
    with _ETAT_LOCK:
        ETAT["marche"] = list(data) if isinstance(data, list) else []


def ajouter_log(message: str) -> None:
    horodatage = datetime.now().strftime("%H:%M:%S")
    with _ETAT_LOCK:
        ETAT["logs"].append(f"[{horodatage}] {message}")


def ajouter_signal(signal: dict) -> None:
    with _ETAT_LOCK:
        ETAT["signaux"].append(dict(signal))


_demarrer_scanner_si_besoin()
