import re
from collections import deque
from datetime import datetime

from flask import Flask, Response, jsonify

from config import FUSEAU, TIMEFRAME
from data_client import fetch_klines

app = Flask(__name__)

ETAT = {
    "signaux": deque(maxlen=50),
    "marche": [],
    "logs": deque(maxlen=100),
    "scan_status": "Initialisation...",
}

DASHBOARD_HTML = """
<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Sonar 01 — Station de Trading</title>
    <script src="https://unpkg.com/lightweight-charts@5.0.8/dist/lightweight-charts.standalone.production.js"></script>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body { font-family: 'Segoe UI', sans-serif; background: #0a0a0f; color: #e0e0e0; padding: 20px; }
        .header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; border-bottom: 1px solid #1f1f2e; padding-bottom: 15px; }
        h1 { font-size: 24px; color: #00d97e; }
        .status-bar { font-size: 13px; color: #888; background: #12121a; padding: 10px 15px; border-radius: 8px; border-left: 4px solid #4d96ff; margin-bottom: 20px; }
        .main-grid { display: grid; grid-template-columns: 1.2fr 1fr; gap: 20px; }
        .col { display: flex; flex-direction: column; gap: 20px; min-width: 0; }
        .panel { background: #12121a; border: 1px solid #1f1f2e; border-radius: 12px; padding: 15px; overflow-x: auto; }
        .panel-title { font-size: 15px; color: #fff; margin-bottom: 15px; border-bottom: 1px solid #1f1f2e; padding-bottom: 10px; }
        .table-market { width: 100%; border-collapse: collapse; font-size: 13px; }
        .table-market th { text-align: left; padding: 8px; color: #888; border-bottom: 1px solid #1f1f2e; }
        .table-market td { padding: 10px 8px; border-bottom: 1px solid #0a0a0f; white-space: nowrap; }
        .note { font-size: 11px; color: #666; margin-top: 10px; }
        .vide { color: #666; text-align: center; padding: 14px; }
        .up { color: #00d97e; font-weight: bold; } .down { color: #ff3b30; font-weight: bold; } .neutral { color: #ffd93d; font-weight: bold; }
        .btn-chart { background: #4d96ff; color: white; border: none; padding: 6px 12px; border-radius: 4px; cursor: pointer; font-weight: bold; }
        .btn-chart:hover { background: #357abd; }
        .console { background: #000; border: 1px solid #333; border-radius: 8px; padding: 12px; height: 400px; overflow-y: auto; font-family: 'Courier New', monospace; font-size: 12px; color: #00d97e; }
        .console div { margin-bottom: 4px; line-height: 1.3; }
        .modal { display: none; position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: rgba(0,0,0,0.85); z-index: 1000; justify-content: center; align-items: center; backdrop-filter: blur(5px); }
        .modal-content { background: #12121a; width: 80%; max-width: 900px; border-radius: 12px; border: 1px solid #333; padding: 20px; position: relative; }
        .close-btn { position: absolute; top: 15px; right: 20px; color: #ff3b30; font-size: 24px; cursor: pointer; font-weight: bold; }
        #chart-container { width: 100%; height: 500px; display: flex; justify-content: center; align-items: center; color: #888; font-size: 18px; }
        .modal-title { font-size: 20px; color: #fff; margin-bottom: 15px; }
        @media (max-width: 800px) {
            body { padding: 10px; }
            .main-grid { grid-template-columns: 1fr; }
            .console { height: 300px; }
            .table-market { font-size: 12px; }
            .table-market th, .table-market td { padding: 8px 3px; }
            .btn-chart { padding: 5px 7px; }
            #chart-container { height: 380px; }
            .modal-content { width: 95%; padding: 12px; }
        }
    </style>
</head>
<body>
    <div class="header">
        <h1>SONAR 01</h1>
    </div>
    <div class="status-bar" id="status-bar">⏳ Chargement...</div>

    <div class="main-grid">
        <div class="panel">
            <div class="panel-title">📊 Marché en direct</div>
            <table class="table-market">
                <thead><tr><th>Paire</th><th>Prix</th><th>24h</th><th>Tendance</th><th>RSI</th><th>Action</th></tr></thead>
                <tbody id="market-tbody"></tbody>
            </table>
            <div class="note">Prix et 24h en direct. RSI et tendance : dernière bougie clôturée.</div>
        </div>
        <div class="col">
            <div class="panel">
                <div class="panel-title">🚨 Derniers signaux envoyés</div>
                <table class="table-market">
                    <thead><tr><th>Date</th><th>Paire</th><th>Sens</th><th>Entrée</th><th>SL</th><th>TP</th><th>Score</th></tr></thead>
                    <tbody id="signals-tbody"></tbody>
                </table>
            </div>
            <div class="panel">
                <div class="panel-title">💻 Console d'activité</div>
                <div class="console" id="console"></div>
            </div>
        </div>
    </div>

    <div class="modal" id="chart-modal">
        <div class="modal-content">
            <span class="close-btn" onclick="closeModal()">×</span>
            <div class="modal-title" id="modal-title">Chargement...</div>
            <div id="chart-container">Chargement du graphique...</div>
        </div>
    </div>

    <script>
        let currentChart = null;
        let premiereFois = true;

        const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
        const fmtPrix = p => p.toFixed(p >= 100 ? 2 : p >= 1 ? 4 : p >= 0.01 ? 5 : p >= 0.0001 ? 7 : 10);

        async function fetchData() {
            try {
                const r = await fetch('/api/etat');
                const data = await r.json();

                document.getElementById('status-bar').textContent = data.scan_status;

                if (data.marche && data.marche.length > 0) {
                    document.getElementById('market-tbody').innerHTML = data.marche.map(m => {
                        const varClass = m.variation > 0 ? 'up' : 'down';
                        const tendClass = m.tendance === 'Haussier' ? 'up' : 'down';
                        const rsiClass = m.rsi > 70 ? 'down' : (m.rsi < 30 ? 'up' : 'neutral');
                        return `<tr>
                            <td><b>${esc(m.symbole)}</b></td>
                            <td>${fmtPrix(m.prix)}</td>
                            <td class="${varClass}">${m.variation.toFixed(2)}%</td>
                            <td class="${tendClass}">${esc(m.tendance)}</td>
                            <td class="${rsiClass}">${m.rsi.toFixed(1)}</td>
                            <td><button class="btn-chart" onclick="openChart('${esc(m.symbole)}USDT')">📈 Voir</button></td>
                        </tr>`;
                    }).join('');
                }

                const sig = (data.signaux || []).slice().reverse();
                document.getElementById('signals-tbody').innerHTML = sig.length ? sig.map(s => `<tr>
                        <td>${esc(s.jour)}</td>
                        <td><b>${esc(s.symbole)}</b></td>
                        <td class="${s.direction === 'LONG' ? 'up' : 'down'}">${esc(s.direction)}</td>
                        <td>${esc(s.prix)}</td><td>${esc(s.sl)}</td><td>${esc(s.tp)}</td><td>${esc(s.score)}</td>
                    </tr>`).join('') : `<tr><td colspan="7" class="vide">Aucun signal envoyé pour l'instant</td></tr>`;

                const consoleDiv = document.getElementById('console');
                if (data.logs) {
                    // Reste en bas si on y était (ou au premier affichage), sans bloquer la lecture plus haut
                    const enBas = consoleDiv.scrollHeight - consoleDiv.scrollTop - consoleDiv.clientHeight < 40;
                    consoleDiv.innerHTML = data.logs.map(l => `<div>${esc(l)}</div>`).join('');
                    if (enBas || premiereFois) {
                        consoleDiv.scrollTop = consoleDiv.scrollHeight;
                        premiereFois = false;
                    }
                }
            } catch (e) { console.error(e); }
        }

        async function openChart(symbol) {
            document.getElementById('chart-modal').style.display = 'flex';
            document.getElementById('modal-title').innerText = symbol;
            document.getElementById('chart-container').innerHTML = "Chargement des données...";

            try {
                const r = await fetch(`/api/chart/${symbol}`);
                const data = await r.json();

                if (data.error) {
                    document.getElementById('chart-container').textContent = "Erreur API : " + data.error;
                    return;
                }

                if (typeof LightweightCharts === 'undefined') {
                    document.getElementById('chart-container').innerHTML = "⚠️ ERREUR : Votre navigateur bloque la librairie TradingView.";
                    return;
                }

                const chartContainer = document.getElementById('chart-container');
                chartContainer.innerHTML = "";

                if (currentChart) { currentChart.remove(); currentChart = null; }

                currentChart = LightweightCharts.createChart(chartContainer, {
                    width: chartContainer.clientWidth,
                    height: chartContainer.clientHeight || 500,
                    layout: { background: { color: '#12121a' }, textColor: '#888' },
                    grid: { vertLines: { color: '#1f1f2e' }, horzLines: { color: '#1f1f2e' } },
                    timeScale: { timeVisible: true, secondsVisible: false },
                });

                const candleSeries = currentChart.addSeries(LightweightCharts.CandlestickSeries, {
                    upColor: '#00d97e', downColor: '#ff3b30', borderVisible: false
                });
                candleSeries.setData(data.klines);

                const volumeSeries = currentChart.addSeries(LightweightCharts.HistogramSeries, {
                    color: '#26a69a', priceScaleId: ''
                });
                volumeSeries.priceScale().applyOptions({ scaleMargins: { top: 0.8, bottom: 0 } });
                volumeSeries.setData(data.volumes);
                candleSeries.priceScale().applyOptions({ scaleMargins: { top: 0.05, bottom: 0.25 } });
                currentChart.timeScale().fitContent();

            } catch (e) {
                document.getElementById('chart-container').textContent = "Erreur JS : " + e;
            }
        }

        function closeModal() {
            document.getElementById('chart-modal').style.display = 'none';
        }

        fetchData();
        setInterval(fetchData, 5000);
    </script>
</body>
</html>
"""


@app.route("/")
def index():
    return Response(DASHBOARD_HTML, mimetype="text/html")


@app.route("/api/etat")
def api_etat():
    return jsonify({
        "marche": ETAT["marche"],
        "signaux": list(ETAT["signaux"]),
        "logs": list(ETAT["logs"]),
        "scan_status": ETAT["scan_status"],
    })


@app.route("/api/chart/<symbol>")
def api_chart(symbol):
    if not re.fullmatch(r"[A-Z0-9]{2,20}", symbol):
        return jsonify({"error": "symbole invalide"}), 400
    try:
        df = fetch_klines(symbol, interval=TIMEFRAME, limit=100)
        klines = []
        volumes = []

        for _, row in df.iterrows():
            t = int(row["time"].timestamp())
            klines.append({
                "time": t, "open": float(row["open"]), "high": float(row["high"]),
                "low": float(row["low"]), "close": float(row["close"])
            })
            volumes.append({
                "time": t, "value": float(row["volume"]),
                "color": "#00d97e" if row["close"] >= row["open"] else "#ff3b30"
            })

        return jsonify({"klines": klines, "volumes": volumes})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def mettre_a_jour_scan_status(status: str, en_cours: bool):
    ETAT["scan_status"] = status


def mettre_a_jour_marche(data: list):
    ETAT["marche"] = data


def ajouter_log(message: str):
    print(message, flush=True)
    ETAT["logs"].append(f"[{datetime.now(FUSEAU).strftime('%H:%M:%S')}] {message}")


def ajouter_signal(signal: dict):
    ETAT["signaux"].append(signal)
