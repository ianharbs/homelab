"""Grupo ✅ Aprovações no WhatsApp (só o Ian): pedidos pendentes do Seerr, pedidos de acesso e avisos de prazo.

- Seerr (webhook "MEDIA_PENDING") -> mensagem com capa; o Ian RESPONDE à mensagem com "ok" (aprova) ou
  "não" (recusa) e o bot faz isso no Seerr.
- Pedido de acesso do cadastro (CT 109) -> "ok" / "não" chama o link assinado do cadastro.
- Prazo de convidado vencendo (prazo.py) -> o Ian responde "manter" para o título ficar de vez.
- /prazos no grupo lista o que tem prazo.
A ligação mensagem -> pedido/prazo fica no kv (whatsapp.ligar).
"""
import re
import threading

import apis
from common import esc, http, log, norm
import pessoas
import prazo
import whatsapp

SIM = {"ok", "sim", "aprovar", "aprova", "aprovado", "pode", "s", "👍", "✅", "👌", "❤"}
NAO = {"nao", "não", "recusar", "recusa", "recusado", "n", "👎", "❌"}
MANTER = {"manter", "mantem", "mantém", "fica", "deixa", "📌", "👍", "✅", "❤"}


def _send(text, photo=None, dados=None):
    whatsapp.post("aprovacoes", text, photo=photo, dados=dados)


def on_seerr(p):
    """Webhook do Seerr (notifications/webhook, só MEDIA_PENDING e TEST)."""
    t = p.get("notification_type")
    if t == "TEST_NOTIFICATION":
        _send("🔔 <b>Teste do Seerr</b>\nPedidos que precisam de aprovação vão chegar aqui.")
        return
    if t != "MEDIA_PENDING":
        return
    req = p.get("request") or {}
    media = p.get("media") or {}
    user = req.get("requestedBy_username") or "?"
    tipo = "📺 série" if media.get("media_type") == "tv" else "🎬 filme"
    extra = {e.get("name"): e.get("value") for e in p.get("extra") or [] if isinstance(e, dict)}
    linhas = [f"🙋 {pessoas.mencao(user)} pediu {tipo}: <b>{p.get('subject', '?')}</b>"]
    seasons = extra.get("Requested Seasons")
    if seasons:
        linhas.append(f"Temporadas: {seasons}")
    dias = prazo.dias_se_aprovado(user, media.get("media_type"))
    if dias:
        linhas.append(f"⏳ Se aprovar, fica {dias} dias no catálogo.")
    linhas.append("\nResponda <b>ok</b> para aprovar ou <b>não</b> para recusar.")
    _send("\n".join(linhas), photo=p.get("image") or None,
          dados={"tipo": "pedido", "id": req.get("request_id"), "title": p.get("subject")})
    log.info("aprovações: pedido %s de %s (%s)", p.get("subject"), user, req.get("request_id"))


def on_cadastro(p):
    """Pedido de acesso ao Jellyfin (app cadastro, CT 109). evento = pedido | status | conta."""
    if p.get("evento") == "pedido":
        linhas = ["🎬 <b>Pedido de acesso ao Jellyfin</b>", f"Nome: <b>{esc(p.get('nome') or '?')}</b>"]
        if p.get("email"):
            linhas.append(f"E-mail: {esc(p['email'])}")
        if p.get("telefone"):
            linhas.append(f"WhatsApp: {esc(p['telefone'])}")
        if p.get("recado"):
            linhas.append(f"Recado: {esc(p['recado'])}")
        linhas.append(f"<i>#{p.get('id')} · {esc(p.get('criado') or '')} · IP {esc(p.get('ip') or '?')}</i>")
        linhas.append("\nResponda <b>ok</b> para aprovar ou <b>não</b> para rejeitar.")
        _send("\n".join(linhas), dados={"tipo": "cadastro", "nome": p.get("nome"), "aprovar": p.get("aprovar_url"),
                                        "rejeitar": p.get("rejeitar_url")})
        log.info("aprovações: pedido de acesso #%s de %s", p.get("id"), p.get("nome"))
    elif p.get("evento") == "status" and p.get("texto"):
        _send(p["texto"])
    elif p.get("evento") == "conta" and p.get("usuario") and p.get("telefone"):
        # em thread: resolve_jid espera entre tentativas e o cadastro só aguarda 20 s pela resposta
        threading.Thread(target=_conta_nova, args=(p,), daemon=True).start()


def _conta_nova(p):
    usuario = p["usuario"]
    try:
        _send(pessoas.nova_conta(usuario, p["telefone"], (p.get("nome") or "").strip() or None))
    except Exception as e:
        log.exception("cadastro: convite do WhatsApp para %s: %s", usuario, e)
        _send(f"⚠️ Falhou o convite do WhatsApp para {esc(usuario)}: {esc(str(e)[:150])}")


def on_reply(replied_to, text):
    """Resposta do Ian a uma mensagem do grupo. Devolve o texto de confirmação, ou None se não era comando."""
    if text.strip().lower() == "/prazos":
        return prazo.listar()
    d = whatsapp.ligado(replied_to)
    if not d:
        return None
    w = norm(text).strip() or text.strip()
    w = re.sub(r"[.!]+$", "", w)
    if d["tipo"] == "pedido" and (w in SIM or w in NAO):
        acao = "approve" if w in SIM else "decline"
        try:
            apis.seerr(f"/request/{d['id']}/{acao}", "POST", {})
        except Exception as e:
            return f"⚠️ O Seerr não aceitou: {e}"
        return f"✅ Aprovado: {d['title']}" if acao == "approve" else f"❌ Recusado: {d['title']}"
    if d["tipo"] == "cadastro" and (w in SIM or w in NAO):
        url = d["aprovar"] if w in SIM else d["rejeitar"]
        try:  # mesmo link assinado do botão (pela URL pública; o CT 109 não aceita conexão da LAN)
            http("POST", url, {"User-Agent": "midia-notify"}, {}, timeout=60, raw=True)
        except Exception as e:
            return f"⚠️ O cadastro não aceitou: {e}"
        return f"✅ Aprovado: {d['nome']} (convite na página do pedido)" if w in SIM else f"❌ Rejeitado: {d['nome']}"
    if d["tipo"] == "prazo" and w in MANTER:
        prazo.manter(d["kind"], d["arr_id"])
        return f"📌 {d['title']} fica no catálogo de vez."
    return None
