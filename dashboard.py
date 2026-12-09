"""Dashboard web Flask avec Chart.js pour visualisation en temps réel."""
from flask import Flask, render_template_string, jsonify
from datetime import datetime
import json

app = Flask(__name__)

# État global partagé avec le scanner
ETAT = {
    "signaux": [],  # Liste des derniers signaux
    "stats": {},
    "derniere_maj": None,
    "statut": "démarrage",
}

DASHBOARD_HTML = """
<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
    <title>Sonar 01 — Dashboard</title>
    <script src="https://cdn.jsdelivr.net/npm/chart.js"></script>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
            background: linear-gradient(135deg, #0f0f1e 0%, #1a1a2e 100%);
            color: #ffffff;
            padding: 30px;
            min-height: 100vh;
        }
        h1 {
            font-size: 32px;
            background: linear-gradient(90deg, #00d97e, #4d96ff);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            margin-bottom: 8px;
        }
        .subtitle { color: #888; margin-bottom: 30px; font-size: 14px; }
        .grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
            gap: 20px;
            margin-bottom: 30px;
        }
        .card {
            background: rgba(255,255,255,0.05);
            border: 1px solid rgba(255,255,255,0.1);
            border-radius: 16px;
            padding: 24px;
            backdrop-filter: blur(10px);
        }
        .card-label { color: #888; font-size: 12px; text-transform: uppercase; letter-spacing: 1px; }
        .card-value { font-size: 32px; font-weight: 700; margin-top: 8px; }
        .positive { color: #00d97e; }
        .negative { color: #ff3b30; }
        .neutral { color: #ffd93d; }
        .signaux-table {
            width: 100%;
            border-collapse: collapse;
            background: rgba(255,255,255,0.03);
            border-radius: 12px;
            overflow: hidden;
        }
        .signaux-table th {
            background: rgba(255,255,255,0.08);
            padding: 12px;
            text-align: left;
            font-size: 12px;
            text-transform: uppercase;
            color: #aaa;
        }
        .signaux-table td {
            padding: 14px 12px;
            border-bottom: 1px solid rgba(255,255,255,0.05);
        }
        .badge {
            display: inline-block;
            padding: 4px 12px;
            border-radius: 20px;
            font-size: 11px;
            font-weight: 700;
        }
        .badge-long { background: rgba(0,217,126,0.2); color: #00d97e; }
        .badge-short { background: rgba(255,59,48,0.2); color: #ff3b30; }
        .chart-container {
            background: rgba(255,255,255,0.03);
            border-radius: 16px;
            padding: 24px;
            margin-top: 30px;
        }
        .status-badge {
            display: inline-block;
            padding: 6px 14px;
            border-radius: 20px;
            font-size: 12px;
            background: rgba(0,217,126,0.2);
            color: #00d97e;
            margin-left: 12px;
        }
    </style>
</head>
<body>
    <h1>🎯 Sonar 01 <span class="status-badge" id="status">● LIVE</span></h1>
    <p class="subtitle">Plateforme d'intelligence de marché — Données temps réel Binance</p>

    <div class="grid">
        <div class="card">
            <div class="card-label">Signaux aujourd'hui</div>
            <div class="card-value positive" id="signaux-jour">0</div>
        </div>
        <div class="card">
            <div class="card-label">Winrate global</div>
            <div class="card-value" id="winrate">—</div>
        </div>
        <div class="card">
            <div class="card-label">Profit Factor</div>
            <div class="card-value" id="pf">—</div>
        </div>
        <div class="card">
            <div class="card-label">Drawdown max</div>
            <div class="card-value negative" id="dd">—</div>
        </div>
    </div>

    <div class="chart-container">
        <h2 style="margin-bottom: 20px; font-size: 18px;">📈 Derniers signaux</h2>
        <table class="signaux-table">
            <thead>
                <tr>
                    <th>Heure</th>
                    <th>Paire</th>
                    <th>Direction</th>
                    <th>Prix</th>
                    <th>Probabilité</th>
                    <th>Régime</th>
                </tr>
            </thead>
            <tbody id="signaux-tbody">
                <tr><td colspan="6" style="text-align: center; color: #666;">En attente de signaux...</td></tr>
            </tbody>
        </table>
    </div>

    <div class="chart-container">
        <h2 style="margin-bottom: 20px; font-size: 18px;">💰 Évolution du capital</h2>
        <canvas id="capitalChart" height="100"></canvas>
    </div>

    <script>
        async function majDashboard() {
            try {
                const r = await fetch('/api/etat');
                const data = await r.json();
                
                document.getElementById('signaux-jour').textContent = data.nb_signaux;
                document.getElementById('winrate').textContent = data.stats.winrate ? data.stats.winrate.toFixed(1) + '%' : '—';
                document.getElementById('winrate').className = 'card-value ' + (data.stats.winrate >= 50 ? 'positive' : 'negative');
                document.getElementById('pf').textContent = data.stats.pf ? data.stats.pf.toFixed(2) : '—';
                document.getElementById('dd').textContent = data.stats.max_dd ? data.stats.max_dd.toFixed(1) + '%' : '—';
                
                const tbody = document.getElementById('signaux-tbody');
                if (data.signaux.length === 0) {
                    tbody.innerHTML = '<tr><td colspan="6" style="text-align: center; color: #666;">En attente de signaux...</td></tr>';
                } else {
                    tbody.innerHTML = data.signaux.slice(-10).reverse().map(s => `
                        <tr>
                            <td>${s.heure}</td>
                            <td><b>${s.symbole}</b></td>
                            <td><span class="badge badge-${s.direction.toLowerCase()}">${s.direction}</span></td>
                            <td>${s.prix}</td>
                            <td>${(s.probabilite * 100).toFixed(0)}%</td>
                            <td>${s.regime}</td>
                        </tr>
                    `).join('');
                }
                
                // Courbe capital
                if (data.courbe && data.courbe.length > 0 && !window.capitalChartInstance) {
                    const ctx = document.getElementById('capitalChart').getContext('2d');
                    window.capitalChartInstance = new Chart(ctx, {
                        type: 'line',
                        data: {
                            labels: data.courbe.map((_, i) => i + 1),
                            datasets: [{
                                label: 'Capital',
                                data: data.courbe,
                                borderColor: '#00d97e',
                                backgroundColor: 'rgba(0,217,126,0.1)',
                                fill: true,
                                tension: 0.3,
                            }]
                        },
                        options: {
                            responsive: true,
                            plugins: { legend: { display: false } },
                            scales: {
                                x: { ticks: { color: '#888' }, grid: { color: 'rgba(255,255,255,0.05)' } },
                                y: { ticks: { color: '#888' }, grid: { color: 'rgba(255,255,255,0.05)' } }
                            }
                        }
                    });
                }
            } catch (e) {
                console.error('Erreur maj dashboard:', e);
            }
        }
        
        majDashboard();
        setInterval(majDashboard, 30000);  // Toutes les 30 secondes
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
        "signaux": ETAT["signaux"][-20:],
        "stats": ETAT["stats"],
        "nb_signaux": len(ETAT["signaux"]),
        "courbe": ETAT.get("courbe", []),
    })


def mettre_a_jour_stats(stats: dict, courbe: list = None):
    """Appelé depuis live_scanner pour mettre à jour le dashboard."""
    ETAT["stats"] = stats
    if courbe is not None:
        ETAT["courbe"] = courbe


def ajouter_signal(signal: dict):
    """Appelé depuis live_scanner quand un signal est validé."""
    ETAT["signaux"].append(signal)
    if len(ETAT["signaux"]) > 200:
        ETAT["signaux"] = ETAT["signaux"][-100:]