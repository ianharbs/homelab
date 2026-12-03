"""Bot do Telegram (@iHomeSCbot): perguntas de status por long polling (getUpdates). Desligado desde 25/11/2026
(TELEGRAM_OFF=1; tudo no WhatsApp).

  - tópico "Status" do grupo com Tópicos (o bot precisa ser admin para ver mensagens sem comando);
    nos outros tópicos só responde a comando/menção;
  - posts no canal TELEGRAM_CHAT_STATUS (alternativa a tópicos; o bot precisa ser admin do canal);
  - conversa privada com quem está em STATUS_ALLOWED_USERS / REQUESTER_TELEGRAM;
  - comandos/menções no grupo antigo (TELEGRAM_CHAT_ID).
No tópico Homelab, o que o Ian escreve vai para o agente no pve (to_agent; pve-host/telegram-agent).
"""
import re
import threading
import time
import urllib.parse

from common import E, db as _open, http, kv_get, kv_set, log
import statusbot
from telegram import CHANNELS, TG_GROUP, TG_TOKEN, TOPICS, forum_id, tg, topic_id

SCHEMA = "CREATE TABLE IF NOT EXISTS chat (id INTEGER PRIMARY KEY, type TEXT, title TEXT, status TEXT, at REAL)"
ALLOWED = {x.strip() for x in E("STATUS_ALLOWED_USERS", "").split(",") if x.strip()} | {
    p.split("=", 1)[1].strip() for p in E("REQUESTER_TELEGRAM", "").split(",") if "=" in p}
BOT_NAME = {"username": ""}
# Agente do homelab (pve-host/telegram-agent): mensagens dos AGENT_ADMINS no tópico AGENT_THREAD
# (Homelab) e cliques nos botões "ag:…" vão para o Claude Code no pve em vez da central de status.
AGENT_URL, AGENT_TOKEN = E("AGENT_URL", "").rstrip("/"), E("AGENT_TOKEN", "")
AGENT_THREAD = E("AGENT_THREAD", "25")
AGENT_ADMINS = {x.strip() for x in E("AGENT_ADMINS", "").split(",") if x.strip()}


def db():
    return _open(SCHEMA)


def known_chats():
    """Canais/grupos onde o bot foi adicionado (para achar os ids): GET /chats."""
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM chat ORDER BY at DESC")]


def reply(chat_id, msg_id, text, thread=None):
    for i in range(0, max(len(text), 1), 4000):
        body = {"chat_id": chat_id, "text": text[i:i + 4000] or "…",
                "reply_parameters": {"message_id": msg_id, "allow_sending_without_reply": True},
                "link_preview_options": {"is_disabled": True}}
        if thread:
            body["message_thread_id"] = int(thread)
        tg("sendMessage", body)


def maybe_adopt(chat):
    """Grupo com Tópicos onde o bot é admin vira a central (se ainda não há uma): cria os 5 tópicos."""
    if forum_id() or chat.get("type") != "supergroup" or not chat.get("is_forum"):
        return False
    try:
        me = tg("getChatMember", {"chat_id": chat["id"], "user_id": int(TG_TOKEN.split(":")[0])})["result"]
    except Exception as e:
        log.warning("getChatMember: %s", e)
        return False
    if me.get("status") != "administrator":
        log.info("grupo-fórum '%s' visto, mas o bot ainda não é admin", chat.get("title"))
        return False
    kv_set("forum_id", chat["id"])
    log.info("central adotada: grupo-fórum '%s' (id %s)", chat.get("title"), chat["id"])
    for kind in TOPICS:
        topic_id(kind)
    st = topic_id("status", create=False)
    if st:
        tg("sendMessage", {"chat_id": chat["id"], "message_thread_id": int(st), "text": "Central de status pronta. " + statusbot.HELP})
    return True


def to_agent(u):
    """Repassa o update ao agente no pve. True = era para o agente (repassado ou avisado do erro)."""
    if not (AGENT_URL and AGENT_TOKEN):
        return False
    cq = u.get("callback_query")
    if cq:
        if not (cq.get("data") or "").startswith("ag:"):
            return False
    else:
        m = u.get("message") or {}
        if not (m.get("is_topic_message") and str(m.get("message_thread_id")) == AGENT_THREAD
                and str(m.get("chat", {}).get("id")) == str(forum_id())
                and str((m.get("from") or {}).get("id")) in AGENT_ADMINS):
            return False
    try:
        http("POST", f"{AGENT_URL}/telegram?token={urllib.parse.quote(AGENT_TOKEN)}", body=u, timeout=15)
    except Exception as e:
        log.warning("agente do homelab: %s", e)
        if cq:
            tg("answerCallbackQuery", {"callback_query_id": cq["id"], "text": "Agente fora do ar"})
        else:
            reply(m["chat"]["id"], m["message_id"], f"⚠️ O agente no pve não respondeu ({e}).", AGENT_THREAD)
    return True


def handle(u):
    if to_agent(u):
        return
    if "my_chat_member" in u:  # bot adicionado/removido de um canal ou grupo: guarda o id
        m = u["my_chat_member"]
        ch, st = m["chat"], m["new_chat_member"]["status"]
        with db() as c:
            c.execute("INSERT INTO chat VALUES (?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET type=excluded.type,"
                      " title=excluded.title, status=excluded.status, at=excluded.at",
                      (ch["id"], ch.get("type"), ch.get("title") or ch.get("username"), st, time.time()))
        log.info("bot agora é '%s' em %s '%s' (id %s, fórum %s)", st, ch.get("type"), ch.get("title"), ch["id"],
                 ch.get("is_forum", False))
        maybe_adopt(ch)
        return
    m = u.get("channel_post") or u.get("message")
    if not m:
        return
    chat, frm = m["chat"], m.get("from") or {}
    cid = str(chat["id"])
    if m.get("migrate_to_chat_id"):  # grupo comum virou supergrupo (ao ligar Tópicos): id novo
        log.info("grupo '%s' migrou para o id %s", chat.get("title"), m["migrate_to_chat_id"])
        return
    if cid != forum_id() and chat.get("is_forum"):
        maybe_adopt(chat)
    text = m.get("text")
    if not text:
        return
    mentioned = text.startswith("/") or bool(BOT_NAME["username"] and f"@{BOT_NAME['username'].lower()}" in text.lower())
    thread = m.get("message_thread_id") if m.get("is_topic_message") else None
    if "channel_post" in u:
        if cid != CHANNELS["status"]:
            return
    elif chat["type"] == "private":
        if str(frm.get("id")) not in ALLOWED:
            log.info("mensagem privada de usuário não autorizado %s (%s)", frm.get("id"), frm.get("first_name"))
            reply(chat["id"], m["message_id"], f"Não autorizado. Peça para incluir seu id {frm.get('id')}.")
            return
    elif cid == forum_id():
        # no tópico Status responde tudo; nos outros tópicos só comando ou menção
        if str(thread or "") != str(topic_id("status", create=False)) and not mentioned:
            return
    elif cid not in (TG_GROUP, CHANNELS["status"]):
        return
    if BOT_NAME["username"]:
        text = re.sub(rf"@{BOT_NAME['username']}\b", "", text, flags=re.I).strip()
    if not text:
        return
    log.info("pergunta (%s): %s", chat.get("title") or frm.get("first_name"), text)
    try:
        tg("sendChatAction", {"chat_id": chat["id"], "action": "typing", **({"message_thread_id": thread} if thread else {})})
    except Exception:
        pass
    try:
        out = statusbot.answer(text)
    except Exception as e:
        log.exception("status: %s", e)
        out = f"Deu erro ao consultar: {e}"
    reply(chat["id"], m["message_id"], out, thread)


def worker():
    if not TG_TOKEN or E("TELEGRAM_OFF") == "1":  # grupo do Telegram desativado em 25/11/2026 (tudo no WhatsApp)
        log.info("status: Telegram desligado (TELEGRAM_OFF=1)")
        return
    try:
        BOT_NAME["username"] = tg("getMe")["result"]["username"]
    except Exception as e:
        log.warning("getMe: %s", e)
    log.info("status: ouvindo o Telegram (IA %s, central %s)",
             statusbot.LLM_MODEL if statusbot.LLM_URL and statusbot.LLM_KEY else "desligada",
             f"grupo-fórum {forum_id()}" if forum_id() else "ainda sem grupo-fórum")
    offset = int(kv_get("tg_offset", "0"))
    while True:
        try:
            res = tg("getUpdates", {"offset": offset, "timeout": 50,
                                    "allowed_updates": ["message", "channel_post", "my_chat_member", "callback_query"]}, timeout=70)
            for u in res.get("result", []):
                offset = u["update_id"] + 1
                kv_set("tg_offset", offset)
                threading.Thread(target=handle, args=(u,), daemon=True).start()
        except Exception as e:
            log.warning("getUpdates: %s", e)
            time.sleep(10)
