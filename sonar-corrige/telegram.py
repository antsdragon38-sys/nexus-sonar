import io
import urllib.error
import urllib.parse
import urllib.request
from config import TELEGRAM_TOKEN, TELEGRAM_CHAT_ID


def _detail(e: Exception) -> str:
    """Message d'erreur lisible, avec la réponse de Telegram s'il y en a une."""
    if isinstance(e, urllib.error.HTTPError):
        try:
            return f"{e} - {e.read()[:200].decode('utf-8', 'replace')}"
        except Exception:
            pass
    return str(e)


def envoyer_telegram(message: str) -> bool:
    """Envoie un message texte simple."""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID or "TON_" in TELEGRAM_TOKEN:
        print("[Telegram non configuré]\n" + message.replace("<b>", "").replace("</b>", ""))
        return True
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = urllib.parse.urlencode({"chat_id": TELEGRAM_CHAT_ID, "text": message, "parse_mode": "HTML"}).encode()
    try:
        req = urllib.request.Request(url, data=payload, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=10):
            return True
    except Exception as e:
        print(f"⚠️ Telegram échoué: {_detail(e)}")
        return False


def envoyer_telegram_avec_image(message: str, image_buffer: io.BytesIO) -> bool:
    """Envoie une image avec un message (multipart/form-data)."""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID or "TON_" in TELEGRAM_TOKEN:
        print("[Telegram non configuré — image non envoyée]")
        return True
    
    if image_buffer is None:
        return envoyer_telegram(message)
    
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
    
    boundary = "----Sonar01Boundary"
    body = io.BytesIO()
    
    # Message caption
    body.write(f"--{boundary}\r\n".encode())
    body.write(b'Content-Disposition: form-data; name="chat_id"\r\n\r\n')
    body.write(f"{TELEGRAM_CHAT_ID}\r\n".encode())
    
    body.write(f"--{boundary}\r\n".encode())
    body.write(b'Content-Disposition: form-data; name="caption"\r\n\r\n')
    body.write(f"{message}\r\n".encode())
    
    body.write(f"--{boundary}\r\n".encode())
    body.write(b'Content-Disposition: form-data; name="parse_mode"\r\n\r\n')
    body.write(b"HTML\r\n")
    
    body.write(f"--{boundary}\r\n".encode())
    body.write(b'Content-Disposition: form-data; name="photo"; filename="signal.png"\r\n')
    body.write(b'Content-Type: image/png\r\n\r\n')
    body.write(image_buffer.read())
    body.write(b"\r\n")
    body.write(f"--{boundary}--\r\n".encode())
    
    body.seek(0)
    try:
        req = urllib.request.Request(
            url, data=body.read(),
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": "Mozilla/5.0"
            }
        )
        with urllib.request.urlopen(req, timeout=30):
            return True
    except Exception as e:
        print(f"⚠️ Telegram image échouée: {_detail(e)}")
        return False