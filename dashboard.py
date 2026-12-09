from flask import Flask, render_template_string, jsonify
from collections import deque

app = Flask(__name__)

ETAT = {
    "signaux": [],
    "stats": {},
    "marche": [],
    "logs": deque(maxlen=50), # Garde les 50 derniers logs
    "scan_status": "Initialisation...",
    "scan_en_cours": False
}

DASHBOARD_HTML = """
<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
    <title>Sonar 01 — Centre de Contrôle</title>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body { font-family: 'Segoe UI', Tahoma, Geneva, Verdana, sans-serif; background: #0a0a0f; color: #e0e0e0; padding: 20px; }
        .header { display: flex; justify-content: space-between; align-items: center; margin-bottom: 25px; border-bottom: 1px solid #1f1f2e; padding-bottom: 15px; }
        h1 { font-size: 28px; color: #00d97e; display: flex; align-items: center; gap: 10px; }
        .live-dot { width: 12px; height: 12px; background: #00d97e; border-radius: 50%; animation: pulse 2s infinite; }
        @keyframes pulse { 0% { box-shadow: 0 0 0 0 rgba(0,217,126,0.7); } 70% { box-shadow: 0 0 0 10px rgba(0,217,126,0); } 100% { box-shadow: 0 0 0 0 rgba(0,217,126,0); } }
        .status-bar { font-size: 14px; color: #888; background: #12121a; padding: 10px 15px; border-radius: 8px; border-left: 4px solid #4d96ff; margin-bottom: 25px; }
        .main-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 20px; }
        .panel { background: #12121a; border: 1px solid #1f1f2e; border-radius: 12px; padding: 20px; }
        .panel-title { font-size: 16px; color: #fff; margin-bottom: 15px; border-bottom: 1px solid #1f1f2e; padding-bottom: 10px; display: flex; align-items: center; gap: 8px; }
        .table-market { width: 100%; border-collapse: collapse; font-size: 14px; }
        .table-market th { text-align: left; padding: 10px; color: #888; border-bottom: 1px solid #1f1f2e; }
        .table-market td { padding: 10px; border-bottom: 1px solid #0a0a0f; }
        .up { color: #00d97e; } .down { color: #ff3b30; } .neutral { color: #ffd93d; }
        .console { background: #000; border: 1px solid #333; border-radius: 8px; padding: 15px; height: 400px; overflow-y: auto; font-family: 'Courier New', monospace; font-size: 13px; color: #00d97e; }
        .console div { margin-bottom: 5px; line-height: 1.4; }
        .signaux-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(200px, 1fr)); gap: 15px; margin-top: 20px; }
        .signal-card { background: #1a1a2e; border-left: 4px solid #888; padding: 15px; border-radius: 6px; }
        .signal-card.LONG { border-color: #00d97e; } .signal-card.SHORT { border-color: #ff3b30; }
        .badge { padding: 3px 8px; border-radius: 4px; font-size: 11px; font-weight: bold; }
        .bg-green { background: rgba(0,217,126,0.2); color: #00d97e; } .bg-red { background: rgba(255,59,48,0.2); color: #ff3b30; }
    </style>
</head>
<body>
    <div class="header">
        <h1><div class="live-dot"></div> SONAR 01</h1>
        <div style="font-size: 14px; color: #888;">Plateforme d'Intelligence H24</div>
    </div>
    <div class="status-bar" id="status-bar">⏳ Chargement...</div>
    <div class="main-grid">
        <div class="panel">
            <div class="panel-title">📊 Marché en direct (Watchlist)</div>
            <table class="table-market">
                <thead><tr><th>Paire</th><th>Prix</th><th>24h</th><th>Tendance</th><th>RSI</th></tr></thead>
                <tbody id="market-tbody">
                    <tr><td colspan="5" style="color: #666; text-align: center;">Chargement des marchés...</td></tr>
                </tbody>
            </table>
        </div>
        <div class="panel">
            <div class="panel-title">💻 Console d'activité en direct</div>
            <div class="console" id="console"><div>Connexion au flux de données...</div></div>
        </div>
        <div class="panel" style="grid-column: 1 / -1;">
            <div class="panel-title">🚀 Signaux validés (Aujourd'hui)</div>
            <div class="signaux-grid" id="signaux-grid">
                <div style="color: #666; font-size: 14px;">Aucun signal validé pour l'instant. Le bot analyse le marché...</div>
            </div>
        </div>
    </div>
    <script>
        async function fetchData() {
            try {
                const r = await fetch('/api/etat');
                const data = await r.json();
                
                document.getElementById('status-bar').innerHTML = data.scan_en_cours ? 
                    `<span style="color: #4d96ff;">🔄 ${data.scan_status}</span>` : 
                    `<span style="color: #00d97e;">✅ ${data.scan_status}</span>`;

                if (data.marche && data.marche.length > 0) {
                    document.getElementById('market-tbody').innerHTML = data.marche.map(m => {
                        const varClass = m.variation > 0 ? 'up' : 'down';
                        const tendClass = m.tendance === 'Haussier' ? 'up' : 'down';
                        const rsiClass = m.rsi > 70 ? 'down' : (m.rsi < 30 ? 'up' : 'neutral');
                        return `<tr><td><b>${m.symbole}</b></td><td>${m.prix.toFixed(4)}</td><td class="${varClass}">${m.variation > 0 ? '+' : ''}${m.variation.toFixed(2)}%</td><td class="${tendClass}">${m.tendance}</td><td class="${rsiClass}">${m.rsi.toFixed(1)}</td></tr>`;
                    }).join('');
                }

                const consoleDiv = document.getElementById('console');
                if (data.logs && data.logs.length > 0) {
                    const isScrolledToBottom = consoleDiv.scrollHeight - consoleDiv.clientHeight <= consoleDiv.scrollTop + 50;
                    consoleDiv.innerHTML = data.logs.map(l => `<div>${l}</div>`).join('');
                    if (isScrolledToBottom) consoleDiv.scrollTop = consoleDiv.scrollHeight;
                }

                const signauxDiv = document.getElementById('signaux-grid');
                if (data.signaux && data.signaux.length > 0) {
                    signauxDiv.innerHTML = data.signaux.map(s => `
                        <div class="signal-card ${s.direction}">
                            <div style="display: flex; justify-content: space-between; margin-bottom: 10px;">
                                <b style="font-size: 16px;">${s.symbole}</b>
                                <span class="badge ${s.direction === 'LONG' ? 'bg-green' : 'bg-red'}">${s.direction}</span>
                            </div>
                            <div style="font-size: 13px; color: #aaa;">Entrée : ${s.prix}</div>
                            <div style="font-size: 13px; color: #aaa;">Prob : ${(s.probabilite*100).toFixed(0)}%</div>
                        </div>`).join('');
                }
            } catch (e) { console.error(e); }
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
        "scan_status": ETAT["scan_status"],
        "scan_en_cours": ETAT["scan_en_cours"]
    })

def mettre_a_jour_scan_status(status: str, en_cours: bool):
    ETAT["scan_status"] = status
    ETAT["scan_en_cours"] = en_cours

def mettre_a_jour_marche(data: list):
    ETAT["marche"] = data

def ajouter_log(message: str):
    from datetime import datetime
    ETAT["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] {message}")

def mettre_a_jour_stats(stats: dict):
    ETAT["stats"] = stats

def ajouter_signal(signal: dict):
    ETAT["signaux"].append(signal)