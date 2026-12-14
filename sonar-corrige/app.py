import os
import threading
from dashboard import app
from live_scanner import lancer_live

def run_bot():
    lancer_live()

if __name__ == "__main__":
    bot_thread = threading.Thread(target=run_bot, daemon=True)
    bot_thread.start()
    
    port = int(os.environ.get("PORT", 8080)) # Utilise le port 8080 par défaut en local
    app.run(host="0.0.0.0", port=port)