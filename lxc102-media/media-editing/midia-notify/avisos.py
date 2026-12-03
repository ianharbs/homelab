"""Avisos de mídia (series/filmes/livros/musica/status) pelos canais ligados em MEDIA_CHANNELS."""
from common import E
import telegram
import whatsapp

# Para onde vão os avisos de mídia: "whatsapp", "telegram" ou os dois ("whatsapp,telegram").
# Desde 25/11/2026 só WhatsApp (pedido do Ian); o bot do Telegram segue respondendo status e o agente.
MEDIA_CHANNELS = {x.strip() for x in E("MEDIA_CHANNELS", "telegram").lower().split(",") if x.strip()}


def post(kind, text, photo=None, photo_bytes=None):
    """Texto em HTML do Telegram; menções do WhatsApp como <a href="wa:jid">Nome</a>."""
    ok = True
    if "whatsapp" in MEDIA_CHANNELS:
        ok = whatsapp.post(kind, text, photo, photo_bytes) and ok
    if "telegram" in MEDIA_CHANNELS:
        ok = telegram.post(kind, text, photo, photo_bytes) and ok
    return ok
