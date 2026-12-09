from flask import Flask, render_template_string, jsonify
from collections import deque
import time
from data_client import fetch_klines

app = Flask(__name__)

ETAT = {
    "signaux": [],
    "stats": {},
    "marche": [],
    "logs": deque(maxlen=50),
    "scan_status": "Initialisation...",
    "scan_en_cours": False,
    "signaux_actifs": {} 
}

DASHBOARD_HTML = """
<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
    <title>Sonar 01 — Station de Trading</title>
    <script src="https://unpkg.com/lightweight-charts/dist/lightweight-charts.standalone.production.js"></script>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body { font-family: 'Segoe UI', sans-serif; background: #0a0a0f; color: #e0e0e0; padding: 20px; }
        .header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 20px; border-bottom: 1px solid #1f1f2e; padding-bottom: 15px; }
        h1 { font-size: 24px; color: #00d97e; display: flex; align-items: center; gap: 10px; }
        .status-bar { font-size: 13px; color: #888; background: #12121a; padding: 10px 15px; border-radius: 8px; border-left: 4px solid #4d96ff; margin-bottom: 20px; }
        .main-grid { display: grid; grid-template-columns: 1.2fr 1fr; gap: 20px; }
        .panel { background: #12121a; border: 1px solid #1f1f2e; border-radius: 12px; padding: 15px; }
        .panel-title { font-size: 15px; color: #fff; margin-bottom: 15px; border-bottom: 1px solid #1f1f2e; padding-bottom: 10px; }
        .table-market { width: 100%; border-collapse: collapse; font-size: 13px; }
        .table-market th { text-align: left; padding: 8px; color: #888; border-bottom: 1px solid #1f1f2e; }
        .table-market td { padding: 10px 8px; border-bottom: 1px solid #0a0a0f; cursor: pointer; transition: background 0.2s; }
        .table-market tr:hover td { background: #1a1a2e; }
        .up { color: #00d97e; font-weight: bold; } .down { color: #ff3b30; font-weight: bold; } .neutral { color: #ffd93d; font-weight: bold; }
        .console { background: #000; border: 1px solid #333; border-radius: 8px; padding: 12px; height: 400px; overflow-y: auto; font-family: 'Courier New', monospace; font-size: 12px; color: #00d97e; }
        .console div { margin-bottom: 4px; line-height: 1.3; }
        .modal { display: none; position: fixed; top: 0; left: 0; width: 100%; height: 100%; background: rgba(0,0,0,0.85); z-index: 1000; justify-content: center; align-items: center; backdrop-filter: blur(5px); }
        .modal-content { background: #12121a; width: 80%; max-width: 900px; border-radius: 12px; border: 1px solid #333; padding: 20px; position: relative; }
        .close-btn { position: absolute; top: 15px; right: 20px; color: #ff3b30; font-size: 24px; cursor: pointer; font-weight: bold; }
        #chart-container { width: 100%; height: 500px; display: flex; justify-content: center; align-items: center; color: #888; font-size: 18px; }
        .modal-title { font-size: 20px; color: #fff; margin-bottom: 15px; }
    </style>
</head>
<body>
    <div class="header">
        <h1>SONAR 01</h1>
    </div>
    <div class="status-bar" id="status-bar">⏳ Chargement...</div>
    
    <div class="main-grid">
        <div class="panel">
            <div class="panel-title">📊 Marché (Cliquez sur une ligne)</div>
            <table class="table-market">
                <thead><tr><th>Paire</th><th>Prix</th><th>24h</th><th>Tendance</th><th>RSI</th></tr></thead>
                <tbody id="market-tbody"></tbody>
            </table>
        </div>
        <div class="panel">
            <div class="panel-title">💻 Console</div>
            <div class="console" id="console"></div>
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
        console.log("Script chargé !");
        let currentChart = null;

        async function fetchData() {
            try {
                const r = await fetch('/api/etat');
                const data = await r.json();
                
                document.getElementById('status-bar').innerHTML = data.scan_status;

                if (data.marche && data.marche.length > 0) {
                    document.getElementById('market-tbody').innerHTML = data.marche.map(m => {
                        const varClass = m.variation > 0 ? 'up' : 'down';
                        const tendClass = m.tendance === 'Haussier' ? 'up' : 'down';
                        const rsiClass = m.rsi > 70 ? 'down' : (m.rsi < 30 ? 'up' : 'neutral');
                        // On ajoute un console.log au clic pour voir si ça marche
                        return `<tr onclick="testClick('${m.symbole}USDT')">
                            <td><b>${m.symbole}</b></td>
                            <td>${m.prix.toFixed(4)}</td>
                            <td class="${varClass}">${m.variation.toFixed(2)}%</td>
                            <td class="${tendClass}">${m.tendance}</td>
                            <td class="${rsiClass}">${m.rsi.toFixed(1)}</td>
                        </tr>`;
                    }).join('');
                }

                const consoleDiv = document.getElementById('console');
                if (data.logs) {
                    consoleDiv.innerHTML = data.logs.map(l => `<div>${l}</div>`).join('');
                }
            } catch (e) { console.error("Erreur fetch", e); }
        }

        // 1. Fonction de test pour voir si le clic est détecté
        function testClick(symbol) {
            console.log("Clic détecté sur " + symbol);
            alert("Clic détecté sur " + symbol + " ! Regarde le terminal.");
            openChart(symbol);
        }

        async function openChart(symbol) {
            document.getElementById('chart-modal').style.display = 'flex';
            document.getElementById('modal-title').innerText = symbol;
            document.getElementById('chart-container').innerHTML = "Chargement des données...";
            
            try {
                const r = await fetch(`/api/chart/${symbol}`);
                const data = await r.json();
                
                if (data.error) {
                    document.getElementById('chart-container').innerHTML = "Erreur API : " + data.error;
                    return;
                }

                // 2. Vérification de la librairie
                if (typeof LightweightCharts === 'undefined') {
                    document.getElementById('chart-container').innerHTML = "Erreur : Librairie TradingView bloquée par le navigateur.";
                    return;
                }

                const chartContainer = document.getElementById('chart-container');
                chartContainer.innerHTML = ""; 
                
                if (currentChart) { currentChart.remove(); }
                
                currentChart = LightweightCharts.createChart(chartContainer, {
                    width: chartContainer.clientWidth,
                    height: 500,
                    layout: { background: { color: '#12121a' }, textColor: '#888' },
                    grid: { vertLines: { color: '#1f1f2e' }, horzLines: { color: '#1f1f2e' } },
                    timeScale: { timeVisible: true, secondsVisible: false },
                });

                const candleSeries = currentChart.addSeries(LightweightCharts.CandlestickSeries, {
                    upColor: '#00d97e', downColor: '#ff3b30', borderVisible: false
                });
                candleSeries.setData(data.klines);

                const volumeSeries = currentChart.addSeries(LightweightCharts.HistogramSeries, {
                    color: '#26a69a', priceScaleId: '', scaleMargins: { top: 0.8, bottom: 0 }
                });
                volumeSeries.setData(data.volumes);

            } catch (e) {
                document.getElementById('chart-container').innerHTML = "Erreur JS : " + e;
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
    return render_template_string(DASHBOARD_HTML)

@app.route("/api/etat")
def api_etat():
    return jsonify({
        "signaux": ETAT["signaux"][-10:],
        "marche": ETAT["marche"],
        "logs": list(ETAT["logs"]),
        "scan_status": ETAT["scan_status"]
    })

@app.route("/api/chart/<symbol>")
def api_chart(symbol):
    try:
        df = fetch_klines(symbol, interval="4h", limit=100)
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
    from datetime import datetime
    ETAT["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] {message}")

def mettre_a_jour_stats(stats: dict):
    ETAT["stats"] = stats

def ajouter_signal(signal: dict):
    ETAT["signaux"].append(signal)