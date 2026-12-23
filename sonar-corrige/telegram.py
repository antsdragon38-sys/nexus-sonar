from __future__ import annotations

import io
import urllib.error
import urllib.parse
import urllib.request
import uuid

from config import TELEGRAM_CHAT_ID, TELEGRAM_TOKEN

MAX_TEXT_LENGTH = 4096
MAX_CAPTION_LENGTH = 1024
USER_AGENT = "NexusSonar/1.0"


def _masquer_token(texte: str) -> str:
    """Supprime le token Telegram de toute chaîne susceptible d'être journalisée."""
    if not texte:
        return ""
    if TELEGRAM_TOKEN:
        return texte.replace(TELEGRAM_TOKEN, "<TELEGRAM_TOKEN>")
    return texte


def _detail(e: Exception) -> str:
    """Message d'erreur lisible et expurgé du token Telegram."""
    if isinstance(e, urllib.error.HTTPError):
        try:
            corps = e.read()[:200].decode("utf-8", "replace")
            return _masquer_token(f"{e} - {corps}")
        except OSError:
            pass
    return _masquer_token(str(e))


def _configuration_valide() -> bool:
    """Vérifie la présence d'une configuration Telegram non-placeholder."""
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        return False
    if "TON_" in TELEGRAM_TOKEN or "TON_" in str(TELEGRAM_CHAT_ID):
        return False
    return True


def _tronquer_texte(texte: str, limite: int) -> str:
    """Tronque proprement un texte à la limite Telegram indiquée."""
    if len(texte) <= limite:
        return texte
    if limite <= 1:
        return texte[:limite]
    return texte[: limite - 1] + "…"


def _extraire_octets_image(image_buffer: io.BytesIO) -> bytes:
    """Lit les octets d'un buffer image en repositionnant le curseur si possible."""
    if hasattr(image_buffer, "seek"):
        try:
            image_buffer.seek(0)
        except (OSError, ValueError):
            pass
    donnees = image_buffer.read()
    if not isinstance(donnees, (bytes, bytearray)):
        raise ValueError("image_buffer doit retourner des octets via read().")
    return bytes(donnees)


def envoyer_telegram(message: str) -> bool:
    """Envoie un message texte simple via l'API Telegram Bot."""
    texte = _tronquer_texte(str(message), MAX_TEXT_LENGTH)
    if not _configuration_valide():
        print("[Telegram non configuré]\n" + texte.replace("<b>", "").replace("</b>", ""))
        return False

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = urllib.parse.urlencode(
        {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": texte,
            "parse_mode": "HTML",
        }
    ).encode("utf-8")

    try:
        req = urllib.request.Request(
            url,
            data=payload,
            headers={"User-Agent": USER_AGENT},
        )
        with urllib.request.urlopen(req, timeout=10):
            return True
    except urllib.error.HTTPError as e:
        print(f"⚠️ Telegram HTTP échoué: {_detail(e)}")
        return False
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(f"⚠️ Telegram réseau échoué: {_detail(e)}")
        return False


def envoyer_telegram_avec_image(message: str, image_buffer: io.BytesIO | None) -> bool:
    """Envoie une image avec légende (multipart/form-data) via l'API Telegram Bot."""
    legende = _tronquer_texte(str(message), MAX_CAPTION_LENGTH)
    if not _configuration_valide():
        print("[Telegram non configuré — image non envoyée]")
        return False

    if image_buffer is None:
        return envoyer_telegram(legende)

    try:
        octets_image = _extraire_octets_image(image_buffer)
    except (ValueError, OSError) as e:
        print(f"⚠️ Telegram buffer image invalide: {_detail(e)}")
        return False

    if not octets_image:
        print("⚠️ Telegram buffer image vide : repli sur message texte.")
        return envoyer_telegram(legende)

    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendPhoto"
    boundary = f"----SonarBoundary{uuid.uuid4().hex}"
    body = io.BytesIO()

    body.write(f"--{boundary}\r\n".encode("ascii"))
    body.write(b'Content-Disposition: form-data; name="chat_id"\r\n\r\n')
    body.write(str(TELEGRAM_CHAT_ID).encode("utf-8") + b"\r\n")

    body.write(f"--{boundary}\r\n".encode("ascii"))
    body.write(b'Content-Disposition: form-data; name="caption"\r\n\r\n')
    body.write(legende.encode("utf-8") + b"\r\n")

    body.write(f"--{boundary}\r\n".encode("ascii"))
    body.write(b'Content-Disposition: form-data; name="parse_mode"\r\n\r\n')
    body.write(b"HTML\r\n")

    body.write(f"--{boundary}\r\n".encode("ascii"))
    body.write(b'Content-Disposition: form-data; name="photo"; filename="signal.png"\r\n')
    body.write(b"Content-Type: image/png\r\n\r\n")
    body.write(octets_image + b"\r\n")
    body.write(f"--{boundary}--\r\n".encode("ascii"))

    try:
        req = urllib.request.Request(
            url,
            data=body.getvalue(),
            headers={
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": USER_AGENT,
            },
        )
        with urllib.request.urlopen(req, timeout=30):
            return True
    except urllib.error.HTTPError as e:
        print(f"⚠️ Telegram image HTTP échouée: {_detail(e)}")
        return False
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(f"⚠️ Telegram image réseau échouée: {_detail(e)}")
        return False
