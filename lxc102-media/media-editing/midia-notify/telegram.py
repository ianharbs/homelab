"""Telegram (bot @iHomeSCbot): envio de avisos para as centrais. Desligado desde 25/11/2026 (tudo no WhatsApp).

O bot que responde perguntas no Telegram está em telegram_bot.py.
"""
import re

from common import E, http, kv_get, kv_set, log, multipart

TG_TOKEN = E("TELEGRAM_TOKEN", "")
TG_GROUP = E("TELEGRAM_CHAT_ID", "")  # grupo antigo: destino padrão de séries/filmes sem central própria
CHANNELS = {  # canal separado por tipo (opcional; o grupo com tópicos abaixo tem prioridade)
    "series": E("TELEGRAM_CHAT_SERIES", "") or TG_GROUP,
    "filmes": E("TELEGRAM_CHAT_FILMES", "") or TG_GROUP,
    "livros": E("TELEGRAM_CHAT_LIVROS", ""),
    "musica": E("TELEGRAM_CHAT_MUSICA", ""),
    "status": E("TELEGRAM_CHAT_STATUS", ""),
}
# Grupo com Tópicos: um tópico por central. O bot detecta o grupo sozinho quando vira admin (kv forum_id)
# e cria os tópicos que faltarem (kv topic_<tipo>); TELEGRAM_FORUM_ID / TELEGRAM_TOPIC_<TIPO> forçam à mão.
TOPICS = {  # tipo -> (nome do tópico, cor do ícone — só as 6 cores aceitas pelo Telegram)
    "series": ("📺 Séries", 7322096), "filmes": ("🎬 Filmes", 16766590), "livros": ("📚 Livros", 13338331),
    "musica": ("🎵 Música", 9367192), "status": ("🤖 Status", 16749490),
}


def tg(method, body=None, timeout=30):
    return http("POST", f"https://api.telegram.org/bot{TG_TOKEN}/{method}", body=body or {}, timeout=timeout)


def forum_id():
    return E("TELEGRAM_FORUM_ID", "") or kv_get("forum_id", "")


def topic_id(kind, create=True):
    tid = E(f"TELEGRAM_TOPIC_{kind.upper()}", "") or kv_get(f"topic_{kind}", "")
    if tid or not create or not forum_id():
        return tid
    name, color = TOPICS[kind]
    try:
        tid = str(tg("createForumTopic", {"chat_id": forum_id(), "name": name, "icon_color": color})
                  ["result"]["message_thread_id"])
        kv_set(f"topic_{kind}", tid)
        log.info("tópico '%s' criado (thread %s)", name, tid)
    except Exception as e:
        log.error("não consegui criar o tópico '%s' (o bot precisa ser admin com 'Gerenciar tópicos'): %s", name, e)
    return tid


def dest(kind):
    """(chat, thread) da central `kind`: tópico do grupo-fórum, senão canal próprio, senão nada."""
    if forum_id():
        tid = topic_id(kind)
        if tid:
            return forum_id(), tid
    return CHANNELS.get(kind), None


def post(kind, text, photo=None, photo_bytes=None):
    """Manda uma mensagem para a central `kind` no Telegram. Sem destino configurado, só registra no log."""
    chat, thread = dest(kind)
    text = re.sub(r'<a href="wa:[^"]*">(.*?)</a>', r"\1", text, flags=re.S)  # menção do WhatsApp vira texto
    if not (TG_TOKEN and chat):
        log.info("[sem central '%s' configurada] mensagem:\n%s", kind, text)
        return True
    msg = {"chat_id": chat, "parse_mode": "HTML"}
    if thread:
        msg["message_thread_id"] = int(thread)
    try:
        if photo_bytes:
            try:  # capa no corpo (multipart): para capas que o Telegram não consegue baixar sozinho
                fields = [(k, str(v)) for k, v in msg.items()] + [("caption", text)]
                multipart(f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto", fields, "photo", photo_bytes)
                return True
            except Exception as e:
                log.warning("upload da capa falhou (%s), mandando só texto", e)
        elif photo:
            try:
                tg("sendPhoto", {**msg, "photo": photo, "caption": text})
                return True
            except Exception as e:
                log.warning("sendPhoto falhou (%s), mandando só texto", e)
        tg("sendMessage", {**msg, "text": text, "link_preview_options": {"is_disabled": True}})
        return True
    except Exception as e:
        log.error("telegram (%s): %s", kind, e)
        return False
