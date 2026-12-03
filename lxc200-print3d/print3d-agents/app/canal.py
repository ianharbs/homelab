"""Envio de mensagens: WhatsApp (wa.py, desde 25/11/2026) ou bot do Telegram (desligado com TELEGRAM_OFF=1).
O formato é o do Telegram (HTML + inline_keyboard); wa.py converte."""
import re

from common import E, TOPICS, download, http, kv_get, kv_set, log
import wa

TG_TOKEN = E("TELEGRAM_TOKEN", "")


def tg(method, body=None, timeout=40):
    return http("POST", f"https://api.telegram.org/bot{TG_TOKEN}/{method}", body=body or {}, timeout=timeout)


def forum_id():
    return E("TELEGRAM_FORUM_ID", "") or kv_get("forum_id", "")


def topic_id(kind):
    tid = kv_get(f"topic_{kind}", "")
    if tid or not forum_id():
        return tid
    name, color = TOPICS[kind]
    try:
        tid = str(tg("createForumTopic", {"chat_id": forum_id(), "name": name, "icon_color": color})
                  ["result"]["message_thread_id"])
        kv_set(f"topic_{kind}", tid)
        log.info("tópico %s criado (%s)", name, tid)
    except Exception as e:
        log.error("não consegui criar o tópico %s (bot precisa ser admin com 'Gerenciar tópicos'): %s", name, e)
    return tid


def kind_of_thread(thread):
    if thread in TOPICS:  # WhatsApp: o "tópico" é o próprio tipo do grupo
        return thread
    for k in TOPICS:
        if thread and kv_get(f"topic_{k}", "") == str(thread):
            return k
    return "geral"


def buttons(rows):
    """rows = [[(texto, callback_data), ...], ...]"""
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


def post(kind, text, photo=None, kb=None, reply_to=None):
    """Mensagem na central `kind`. Sem Telegram/WhatsApp configurado, vai para o log (o resto funciona igual)."""
    if wa.ON and wa.group_of(kind):
        try:
            return wa.send(wa.group_of(kind), text, photo=photo, kb=kb, reply_to=reply_to)
        except Exception as e:
            log.error("whatsapp (%s): %s", kind, e)
            return None
    chat, thread = forum_id(), topic_id(kind) if forum_id() else None
    if not (TG_TOKEN and chat) or E("TELEGRAM_OFF") == "1":
        log.info("[telegram desligado → %s]\n%s", kind, re.sub(r"<[^>]+>", "", text))
        return None
    msg = {"chat_id": chat, "parse_mode": "HTML"}
    if thread:
        msg["message_thread_id"] = int(thread)
    if kb:
        msg["reply_markup"] = kb
    if reply_to:
        msg["reply_parameters"] = {"message_id": reply_to, "allow_sending_without_reply": True}
    try:
        if photo:
            try:
                return tg("sendPhoto", {**msg, "photo": photo, "caption": text[:1024]})["result"]
            except Exception as e:
                log.warning("sendPhoto falhou (%s), mandando texto", e)
        parts, r = split(text), None
        for i, part in enumerate(parts):
            m = {**msg, "text": part, "link_preview_options": {"is_disabled": True}}
            if i < len(parts) - 1:
                m.pop("reply_markup", None)   # botões só na última parte
            r = tg("sendMessage", m)
        return r["result"]
    except Exception as e:
        log.error("telegram (%s): %s", kind, e)
        return None


def split(text, n=3900):
    parts, cur = [], ""
    for line in text.split("\n"):
        if len(cur) + len(line) + 1 > n:
            parts.append(cur)
            cur = ""
        cur += line + "\n"
    return parts + [cur] if cur.strip() else parts or [text]


def is_wa(chat):
    return isinstance(chat, str) and "@" in chat


def reply(chat, thread, text, kb=None):
    if is_wa(chat):
        try:
            return wa.send(chat, text, kb=kb)
        except Exception as e:
            log.error("reply (whatsapp): %s", e)
            return None
    if not TG_TOKEN:
        log.info("[resposta] %s", text)
        return None
    msg = {"chat_id": chat, "text": text, "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}}
    if thread:
        msg["message_thread_id"] = int(thread)
    if kb:
        msg["reply_markup"] = kb
    try:
        return tg("sendMessage", msg)["result"]
    except Exception as e:
        log.error("reply: %s", e)


def edit_buttons(chat, message_id, note=None):
    """Tira os botões de uma mensagem já respondida (e acrescenta uma nota)."""
    if is_wa(chat):  # WhatsApp: "botões" são opções; apaga o mapa p/ não responder 2x e responde com a nota
        wa.limpar_botoes(message_id)
        if note:
            try:
                wa.send_text(chat, wa.to_wa(note), reply_to=message_id)
            except Exception as e:
                log.warning("edit_buttons (whatsapp): %s", e)
        return
    try:
        tg("editMessageReplyMarkup", {"chat_id": chat, "message_id": message_id, "reply_markup": {"inline_keyboard": []}})
        if note:
            tg("sendMessage", {"chat_id": chat, "text": note, "parse_mode": "HTML",
                               "reply_parameters": {"message_id": message_id, "allow_sending_without_reply": True}})
    except Exception as e:
        log.warning("edit_buttons: %s", e)


def tg_file(file_id, path):
    if str(file_id).startswith("wa:"):  # anexo do WhatsApp: "wa:<id da mensagem>|<chat>"
        mid, chat = file_id[3:].split("|", 1)
        return wa.baixar(mid, chat, path)
    info = tg("getFile", {"file_id": file_id})["result"]
    return download(f"https://api.telegram.org/file/bot{TG_TOKEN}/{info['file_path']}", path, max_mb=20)
