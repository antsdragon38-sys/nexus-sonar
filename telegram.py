"""Envoi d'alertes texte et graphiques Telegram pour Nexus Sonar."""

import html
import io
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

from config import TELEGRAM_CHAT_ID as CFG_CHAT_ID
from config import TELEGRAM_TOKEN as CFG_TOKEN

MAX_MESSAGE_LEN = 4096
MAX_CAPTION_LEN = 1024


def _credentials() -> tuple[Optional[str], Optional[str]]:
    token = (os.environ.get("TELEGRAM_TOKEN") or CFG_TOKEN or "").strip()
    chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or CFG_CHAT_ID or "").strip()
    if not token or not chat_id or "TON_" in token or "TON_" in chat_id:
        return None, None
    return token, chat_id


def _sanitize_html_caption(text: str, limit: int) -> str:
    """Tronque proprement sans couper une balise HTML en plein milieu."""
    cleaned = (text or "").strip()
    if len(cleaned) <= limit:
        return cleaned
    # Repli sûr : texte échappé tronqué si le HTML dépasse la limite
    plain = html.unescape(cleaned)
    return html.escape(plain[: limit - 3]) + "..."


def _post_with_retry(url: str, data: bytes, content_type: str, timeout: int, retries: int = 3) -> bool:
    last_err: Optional[Exception] = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(
                url,
                data=data,
                headers={
                    "Content-Type": content_type,
                    "User-Agent": "NexusSonar/1.0",
                },
            )
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(raw) if raw else {}
                if isinstance(parsed, dict) and parsed.get("ok") is False:
                    print(f"⚠️ Telegram API refusée: {parsed.get('description', raw)}")
                    return False
                return True
        except urllib.error.HTTPError as exc:
            last_err = exc
            # 4xx hors 429 : inutile de rejouer en boucle
            if 400 <= exc.code < 500 and exc.code != 429:
                print(f"⚠️ Telegram HTTP {exc.code}: {exc.reason}")
                return False
        except Exception as exc:
            last_err = exc
        if attempt < retries - 1:
            time.sleep(0.5 * (attempt + 1))
    print(f"⚠️ Telegram échoué après {retries} essais: {last_err}")
    return False


def _read_image_bytes(image_buffer: Optional[io.BytesIO]) -> Optional[bytes]:
    if image_buffer is None:
        return None
    try:
        image_buffer.seek(0)
        data = image_buffer.read()
        return data if data else None
    except Exception:
        return None


def envoyer_telegram(message: str) -> bool:
    """Envoie un message texte HTML sur Telegram."""
    token, chat_id = _credentials()
    if not token or not chat_id:
        plain = html.unescape((message or "").replace("<b>", "").replace("</b>", ""))
        print(f"[Telegram non configuré]\n{plain}")
        return True

    caption = _sanitize_html_caption(message, MAX_MESSAGE_LEN)
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": caption,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode("utf-8")
    return _post_with_retry(url, payload, "application/x-www-form-urlencoded", timeout=10)


def envoyer_telegram_avec_image(
    message: str,
    image_buffer: Optional[io.BytesIO],
    filename: str = "signal.png",
) -> bool:
    """Envoie une photo PNG (multipart/form-data) avec légende HTML ; repli texte si image absente."""
    token, chat_id = _credentials()
    if not token or not chat_id:
        print("[Telegram non configuré — image non envoyée]")
        return True

    image_bytes = _read_image_bytes(image_buffer)
    if not image_bytes:
        return envoyer_telegram(message)

    safe_name = "".join(ch for ch in (filename or "signal.png") if ch.isalnum() or ch in "._-") or "signal.png"
    caption = _sanitize_html_caption(message, MAX_CAPTION_LEN)
    boundary = "----Sonar01Boundary9f8e7d6c5b4a"

    body = io.BytesIO()
    parts = [
        ("chat_id", chat_id.encode("utf-8")),
        ("caption", caption.encode("utf-8")),
        ("parse_mode", b"HTML"),
    ]
    for name, val in parts:
        body.write(f"--{boundary}\r\n".encode("ascii"))
        body.write(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("ascii"))
        body.write(val)
        body.write(b"\r\n")

    body.write(f"--{boundary}\r\n".encode("ascii"))
    body.write(
        f'Content-Disposition: form-data; name="photo"; filename="{safe_name}"\r\n'.encode("ascii")
    )
    body.write(b"Content-Type: image/png\r\n\r\n")
    body.write(image_bytes)
    body.write(f"\r\n--{boundary}--\r\n".encode("ascii"))

    url = f"https://api.telegram.org/bot{token}/sendPhoto"
    return _post_with_retry(
        url,
        body.getvalue(),
        f"multipart/form-data; boundary={boundary}",
        timeout=30,
    )
