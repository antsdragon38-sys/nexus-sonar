import os
import re
import threading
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

_SCANNER_STARTED = False
_SCANNER_LOCK = threading.Lock()


def _get_snapshot():
    try:
        import sonar_state

        if hasattr(sonar_state, "get_snapshot"):
            return sonar_state.get_snapshot()
        if hasattr(sonar_state, "get_etat_payload"):
            return sonar_state.get_etat_payload().get("snapshot")
        return getattr(sonar_state, "SNAPSHOT", None)
    except Exception:
        return None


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
                        const rsiClass = m.rsi > 70 ? 'down' : (m.rsi < 30 ? 'up' : '
