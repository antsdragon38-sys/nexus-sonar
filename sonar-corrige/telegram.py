from __future__ import annotations

import io
import json
import urllib.error
import urllib.parse
import urllib.request
import uuid

from config import TELEGRAM_CHAT_ID, TELEGRAM_TOKEN

MAX_TEXT_LENGTH = 4096
MAX_CAPTION_LENGTH = 1024
USER_AGENT = "NexusSonar/1.0"
TELEGRAM_API_BASE = "https://api.telegram.org"


def _masquer_token(texte: str) -> str:
    """Supprime le token Telegram de toute chaîne susceptible d'être journalisée."""
    if not texte:
        return ""
    token = str(TELEGRAM_TOKEN or "")
    if token:
        return texte.replace(token, "<TELEGRAM_TOKEN>")
    return texte


def _detail(e: Exception) -> str:
    """Message d'erreur lisible et expurgé du token Telegram."""
    if isinstance(e, urllib.error.HTTPError):
        try:
            corps = e.read(200).decode("utf-8", "replace")
            return _masquer_token(f"{e} - {corps}")
        except OSError:
            pass
    return _masquer_token(str(e))


def _configuration_valide() -> bool:
    """Vérifie la présence d'une configuration Telegram non-placeholder."""
    token = str(TELEGRAM_TOKEN or "").strip()
    chat_id = str(TELEGRAM_CHAT_ID or "").strip()
    if not token or not chat_id:
        return False
    if "TON_" in token or "TON_" in chat_id:
        return False
    return True


def _tronquer_texte(texte: str, limite: int) -> str:
    """Tronque proprement un texte à la limite Telegram indiquée."""
    if limite <= 0:
        return ""
    if len(texte) <= limite:
        return texte
    if limite == 1:
        return "…"
    return texte[: limite - 1] + "…"


def _extraire_octets_image(image_buffer: io.BufferedIOBase | io.BytesIO) -> bytes:
    """Lit les octets d'un buffer image en repositionnant le curseur si possible."""
    if hasattr(image_buffer, "seek"):
        try:
            image_buffer.seek(0)
        except (OSError, ValueError):
            pass
    donnees = image_buffer.read()
    if not isinstance(donnees, (bytes, bytearray, memoryview)):
        raise ValueError("image_buffer doit retourner des octets via read().")
    return bytes(donnees)


def _reponse_telegram_ok(raw_body: bytes) -> bool:
    """Valide le champ `ok` de la réponse JSON Telegram si disponible."""
    if not raw_body:
        return True
    try:
        parsed = json.loads(raw_body.decode("utf-8", "replace"))
    except ValueError:
        return True
    if isinstance(parsed, dict) and "ok" in parsed:
        return bool(parsed["ok"])
    return True


def envoyer_telegram(message: str) -> bool:
    """Envoie un message texte simple via l'API Telegram Bot."""
    brut = "" if message is None else str(message)
    texte = _tronquer_texte(brut, MAX_TEXT_LENGTH)
    if not texte.strip():
        print("⚠️ Telegram message vide : envoi annulé.")
        return False

    if not _configuration_valide():
        print("[Telegram non configuré]\n" + texte.replace("<b>", "").replace("</b>", ""))
        return False

    token = str(TELEGRAM_TOKEN).strip()
    chat_id = str(TELEGRAM_CHAT_ID).strip()
    url = f"{TELEGRAM_API_BASE}/bot{token}/sendMessage"
    payload = urllib.parse.urlencode(
        {
            "chat_id": chat_id,
            "text": texte,
            "parse_mode": "HTML",
        }
    ).encode("utf-8")

    try:
        req = urllib.request.Request(
            url,
            data=payload,
            headers={
                "Content-Type": "application/x-www-form-urlencoded; charset=utf-8",
                "User-Agent": USER_AGENT,
            },
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            corps = resp.read(4096)
            if not _reponse_telegram_ok(corps):
                print(f"⚠️ Telegram réponse invalide: {_masquer_token(corps.decode('utf-8', 'replace'))}")
                return False
            return True
    except urllib.error.HTTPError as e:
        print(f"⚠️ Telegram HTTP échoué: {_detail(e)}")
        return False
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(f"⚠️ Telegram réseau échoué: {_detail(e)}")
        return False


def envoyer_telegram_avec_image(
    message: str,
    image_buffer: io.BufferedIOBase | io.BytesIO | None,
) -> bool:
    """Envoie une image avec légende (multipart/form-data) via l'API Telegram Bot."""
    brut = "" if message is None else str(message)
    legende = _tronquer_texte(brut, MAX_CAPTION_LENGTH)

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

    token = str(TELEGRAM_TOKEN).strip()
    chat_id = str(TELEGRAM_CHAT_ID).strip()
    url = f"{TELEGRAM_API_BASE}/bot{token}/sendPhoto"
    boundary = f"----SonarBoundary{uuid.uuid4().hex}"
    body = io.BytesIO()

    body.write(f"--{boundary}\r\n".encode("ascii"))
    body.write(b'Content-Disposition: form-data; name="chat_id"\r\n\r\n')
    body.write(chat_id.encode("utf-8") + b"\r\n")

    if legende.strip():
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
        with urllib.request.urlopen(req, timeout=30) as resp:
            corps = resp.read(4096)
            if not _reponse_telegram_ok(corps):
                print(f"⚠️ Telegram image réponse invalide: {_masquer_token(corps.decode('utf-8', 'replace'))}")
                return False
            return True
    except urllib.error.HTTPError as e:
        print(f"⚠️ Telegram image HTTP échouée: {_detail(e)}")
        return False
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        print(f"⚠️ Telegram image réseau échouée: {_detail(e)}")
        return False
