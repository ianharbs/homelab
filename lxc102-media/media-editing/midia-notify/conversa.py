"""Mensagens recebidas no WhatsApp (webhook do GOWA -> POST /whatsapp) e mensagens para o grupo Homelab.

Quem fala com o bot, e onde:
- 🖥️ Homelab (só o Ian): tudo vai para o agente (Claude Code no pve); reações também (confirmações).
- ✅ Aprovações (só o Ian): respostas/reações às mensagens do bot (ok / não / manter, /prazos).
- 🏡 Status/Pedidos Casa: todos os membros, modo completo (livros e música).
- 🤖 Status e Pedidos: todos, só filmes e séries (o Ian vê tudo). Nos outros grupos do iHome, só comando
  (/fila) ou menção ao bot. No privado, só números em WA_ALLOWED e o Ian.
As respostas do bot vão pela API e não voltam como evento de outra pessoa (testado em 25/11): sem loop.
"""
import hashlib
import hmac
import json
import re
import threading
import time
import urllib.parse

import aprovacoes
from common import E, http, log
import pedidos
import pessoas
import statusbot
import whatsapp

WA_SECRET = E("WA_WEBHOOK_SECRET", "")
WA_ALLOWED = {re.sub(r"\D", "", x) for x in E("WA_ALLOWED", "").split(",") if x.strip()}
AGENT_URL, AGENT_TOKEN = E("AGENT_URL", "").rstrip("/"), E("AGENT_TOKEN", "")
AJUDA_DONO = ("\n\nSó aqui: /pessoa <usuario> <telefone> [nome], /pessoas, /convidar <usuario>|todos, "
              "/prazos. Pedidos: \"quero o filme X\" e responda com o número.")

_seen = {}
_seen_lock = threading.Lock()


def check_sig(raw, sig):
    if not WA_SECRET:
        return False
    want = hmac.new(WA_SECRET.encode(), raw, hashlib.sha256).hexdigest()
    return hmac.compare_digest(want, (sig or "").removeprefix("sha256="))


def on_webhook(raw, sig):
    """Chamado pelo servidor HTTP do notify.py. Retorna o código HTTP."""
    if not check_sig(raw, sig):
        log.warning("whatsapp: webhook com assinatura inválida")
        return 403
    try:
        ev = json.loads(raw or b"{}")
    except ValueError:
        return 400
    if E("WA_DEBUG") == "1":
        log.info("whatsapp evento: %s", raw[:1500])
    if ev.get("event") == "message.reaction":
        threading.Thread(target=_reacao, args=(ev.get("payload") or {},), daemon=True).start()
    elif ev.get("event") == "message":
        threading.Thread(target=_mensagem, args=(ev.get("payload") or {},), daemon=True).start()
    return 200


def _primeira_vez(mid):
    """O GOWA pode reenviar o mesmo evento: True só na primeira vez que `mid` aparece (lembra 10 min)."""
    with _seen_lock:
        now = time.time()
        for k in [k for k, t in _seen.items() if now - t > 600]:
            _seen.pop(k)
        if mid in _seen:
            return False
        _seen[mid] = now
        return True


def _agente(body, chat=None, mid=None):
    """Repassa ao agente no pve (pve-host/telegram-agent). Sem resposta, avisa no chat (se houver)."""
    if not (AGENT_URL and AGENT_TOKEN):
        if chat:
            whatsapp.send_text(chat, "⚠️ Agente não configurado (AGENT_URL/AGENT_TOKEN).", reply_to=mid)
        return
    try:
        http("POST", f"{AGENT_URL}/whatsapp?token={urllib.parse.quote(AGENT_TOKEN)}", body=body, timeout=15)
    except Exception as e:
        log.warning("agente (whatsapp): %s", e)
        if chat:
            whatsapp.send_text(chat, f"⚠️ O agente no pve não respondeu ({e}).", reply_to=mid)


def _aprovacao(chat, replied_to, text, reply_to):
    try:
        out = aprovacoes.on_reply(replied_to, text)
    except Exception as e:
        log.exception("aprovações: %s", e)
        out = f"⚠️ Erro: {e}"
    if out:
        whatsapp.send_text(chat, whatsapp.to_wa(out), reply_to=reply_to)


def emoji_base(e):
    """Tira tom de pele e seletor de variação: 👍🏽 -> 👍, ❤️ -> ❤."""
    return re.sub("[\U0001F3FB-\U0001F3FF️]", "", e or "").strip()


def _reacao(p):
    """Reação do Ian (emoji) a uma mensagem do bot em Aprovações ou Homelab = resposta com aquele emoji."""
    emo, alvo, chat = emoji_base(p.get("reaction")), p.get("reacted_message_id"), p.get("chat_id") or ""
    if not emo or not alvo or not whatsapp.eh_dono(p):  # "" = reação removida
        return
    if chat == whatsapp.group_of("aprovacoes"):
        _aprovacao(chat, alvo, emo, alvo)
    elif chat == whatsapp.group_of("homelab"):  # o agente só usa a reação se ela for numa pergunta de confirmação
        _agente({"id": p.get("id") or alvo, "text": emo, "replied_to_id": alvo, "reacao": True})


def _pode_perguntar(p, chat, text):
    """Grupos do iHome: no Status tudo, nos outros só comando ou menção. Privado: WA_ALLOWED e o Ian."""
    if chat.endswith("@g.us"):
        if chat not in {whatsapp.group_of(k) for k in whatsapp.GROUPS}:
            return False
        me = whatsapp.my_jid()
        mencionado = text.startswith("/") or any(me and me in str(m) for m in p.get("mentions") or [])
        return chat == whatsapp.group_of("status") or mencionado
    num = whatsapp.numero(p.get("from") or chat)
    if num in WA_ALLOWED or whatsapp.eh_dono(p):
        return True
    log.info("whatsapp: privado de número não autorizado %s (%s)", num, p.get("from_name"))
    return False


def _mensagem(p):
    mid, chat, text = p.get("id"), p.get("chat_id") or "", (p.get("body") or "").strip()
    if not text or not mid or p.get("is_from_me") or not _primeira_vez(mid):  # is_from_me = o próprio bot
        return
    if chat == whatsapp.group_of("homelab"):  # só o Ian: tudo vai para o agente (Claude Code no pve)
        if whatsapp.eh_dono(p):
            _agente({"id": mid, "text": text, "replied_to_id": p.get("replied_to_id") or "",
                     "quoted_body": p.get("quoted_body") or ""}, chat, mid)
        return
    if chat == whatsapp.group_of("aprovacoes"):  # grupo só do Ian: respostas às mensagens do bot
        if whatsapp.eh_dono(p):
            _aprovacao(chat, p.get("replied_to_id"), text, mid)
        return
    completo = chat == whatsapp.group_of("casa")
    if not completo and not _pode_perguntar(p, chat, text):
        return
    me = whatsapp.my_jid()
    if me:
        text = re.sub(rf"@{me}\b", "", text).strip()
    if text:
        _responder(p, chat, mid, text, completo)


def _responder(p, chat, mid, text, completo):
    """Escolha de opção de pedido > resposta do Ian a aprovação > comando do Ian > pedido > pergunta de status."""
    dono = whatsapp.eh_dono(p)
    rid = p.get("replied_to_id")
    dados = None
    try:
        out = pedidos.escolher(rid, text, p) if rid and text.strip().isdigit() else None
        if out is None and dono:
            out = aprovacoes.on_reply(rid, text) or pessoas.admin_cmd(text)
        if out is None and pedidos.eh_pedido(text):
            out, dados = pedidos.pedir(p, text)
        if out is None:  # livros e música: só no grupo da casa e para o Ian
            out = statusbot.answer(text, so_video=not (completo or dono))
            if dono and completo and text.strip().lower() in ("/ajuda", "/help", "/start"):
                out += AJUDA_DONO
    except Exception as e:
        log.exception("whatsapp: %s", e)
        out = f"⚠️ Erro: {e}"
    log.info("whatsapp: %s de %s: %s", "casa" if completo else "pergunta",
             p.get("sender_display_name") or p.get("from_name"), text[:80])
    try:
        whatsapp.ligar(whatsapp.responder(chat, out, mid), dados)
    except Exception as e:
        log.error("whatsapp: resposta falhou: %s", e)


def para_homelab(p):
    """POST /homelab: mensagem para o grupo 🖥️ Homelab (stack-watch no CT 105 e agente no pve).
    p = {text, fmt ('wa' ou HTML do Telegram), edit (id a editar), reply_to}. Devolve o id da mensagem."""
    jid = whatsapp.group_of("homelab")
    text = p.get("text") or ""
    if p.get("fmt") != "wa":  # HTML do Telegram (stack-watch)
        text = whatsapp.to_wa(text)
    if p.get("edit"):
        whatsapp.api("POST", f"/message/{p['edit']}/update", {"phone": jid, "message": text})
        return p["edit"]
    return whatsapp.message_id(whatsapp.send_text(jid, text, reply_to=p.get("reply_to") or None))
