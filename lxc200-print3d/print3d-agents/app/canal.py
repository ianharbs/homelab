"""Envio de mensagens pelo WhatsApp (wa.py; GOWA no CT 102). Sem WhatsApp configurado, vai para o log.
O texto é HTML simples e os botões são inline_keyboard (rows de texto/callback_data); wa.py converte em
formatação do WhatsApp e opções numeradas."""
import re

from common import log
import wa


def buttons(rows):
    """rows = [[(texto, callback_data), ...], ...]"""
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


def post(kind, text, photo=None, kb=None, reply_to=None):
    """Mensagem no grupo do agente `kind`. Sem WhatsApp configurado, vai para o log (o resto funciona igual)."""
    if not (wa.ON and wa.group_of(kind)):
        log.info("[whatsapp desligado → %s]\n%s", kind, re.sub(r"<[^>]+>", "", text))
        return None
    try:
        return wa.send(wa.group_of(kind), text, photo=photo, kb=kb, reply_to=reply_to)
    except Exception as e:
        log.error("whatsapp (%s): %s", kind, e)
        return None


def reply(chat, thread, text, kb=None):
    try:
        return wa.send(chat, text, kb=kb)
    except Exception as e:
        log.error("reply (whatsapp): %s", e)
        return None


def edit_buttons(chat, message_id, note=None):
    """Mensagem já respondida: as opções deixam de valer (não executa 2x) e a nota vai como resposta a ela."""
    wa.limpar_botoes(message_id)
    if note:
        try:
            wa.send_text(chat, wa.to_wa(note), reply_to=message_id)
        except Exception as e:
            log.warning("edit_buttons (whatsapp): %s", e)


def baixar_anexo(file_id, path):
    """Anexo do WhatsApp: file_id = "wa:<id da mensagem>|<chat>"."""
    mid, chat = file_id[3:].split("|", 1)
    return wa.baixar(mid, chat, path)
