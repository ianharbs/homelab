"""WhatsApp pelo GOWA (container `whatsapp`, conta do chip do bot pareada como aparelho conectado): cliente.

- post(kind, ...): avisos nos grupos da Comunidade iHome, criados por create_groups() (jid no kv
  wa_group_<tipo>); WA_GROUP_<TIPO>=<jid>@g.us força à mão.
  Quem participa de cada grupo é decidido no próprio WhatsApp (admins da Comunidade), não aqui.
- ligar/ligado: mensagem do bot -> dados (pedido, prazo, busca) para casar a resposta de quem lê.
As mensagens recebidas (webhook) são tratadas em conversa.py.
"""
import base64
import html
import json
import re
import time

from common import E, http, kv_get, kv_set, log, multipart

WA_URL = E("WA_URL", "http://whatsapp:3000").rstrip("/")
WA_AUTH = E("WA_AUTH", "")  # usuário:senha do APP_BASIC_AUTH do GOWA
WA_DEVICE = E("WA_DEVICE", "ihome")
# Dono (Ian). Até 25/11/2026 a conta do bot ERA o número dele; desde então o bot usa um chip próprio e o
# Ian é reconhecido pelo número de quem manda.
WA_OWNER = re.sub(r"\D", "", E("WA_OWNER", ""))  # número do Ian, no secrets.env (repo é público)
COMMUNITY = E("WA_COMMUNITY", "120363433701703657@g.us")  # Comunidade iHome (criada pelo Ian no celular)


def numero(jid):
    """'5547...:12@s.whatsapp.net' -> '5547...'."""
    return re.sub(r"\D", "", str(jid or "").split("@")[0].split(":")[0])


def eh_dono(p):
    return bool(WA_OWNER) and not p.get("is_from_me") and numero(p.get("from")) == WA_OWNER


def _headers():
    return {"Authorization": "Basic " + base64.b64encode(WA_AUTH.encode()).decode(), "X-Device-Id": WA_DEVICE}


def api(method, path, body=None, timeout=30):
    return http(method, WA_URL + path, _headers(), body, timeout=timeout)


def my_jid():
    j = kv_get(f"wa_my_jid_{WA_DEVICE}", "")
    if j:
        return j
    try:
        for d in api("GET", "/devices").get("results") or []:
            if d.get("id") == WA_DEVICE and d.get("jid"):
                j = numero(d["jid"])
                kv_set(f"wa_my_jid_{WA_DEVICE}", j)
    except Exception as e:
        log.warning("whatsapp: /devices: %s", e)
    return j


# Grupos criados pelo próprio bot (create_groups); o jid fica no kv "wa_group_<tipo>". NÃO procura por nome.
GROUPS = {  # tipo -> (nome, descrição, só admins enviam)
    "series": ("📺 Séries", "Avisos de episódios novos disponíveis no Jellyfin (iHome).", True),
    "filmes": ("🎬 Filmes", "Avisos de filmes novos disponíveis no Jellyfin (iHome).", True),
    "livros": ("📚 Livros", "Avisos de livros e audiolivros que chegaram (BookOrbit / Audiobookshelf).", True),
    "musica": ("🎵 Música", "Álbuns novos no Navidrome e lançamentos das bandas favoritas.", True),
    "status": ("🤖 Status e Pedidos", "Pergunte: \"cadê o filme Duna?\", \"status da série Severance\", /fila, /recentes. "
               "Peça: \"quero o filme Duna\" ou \"/pedir Severance temporada 2\" e responda com o número da opção.", False),
    # Status e Pedidos "da casa" (grupo oculto na Comunidade): TODOS os membros têm o modo completo,
    # com livros e música; comandos de admin (/pessoa, /convidar) só do Ian
    # nome: o GOWA aceita no máximo 25 BYTES (emoji = 4)
    "casa": ("🏡 Status/Pedidos Casa", "Pergunte sobre filmes, séries, livros e músicas (\"cadê o livro Trono de "
             "Vidro?\", \"tem o álbum Clube da Esquina?\") e peça filmes e séries (\"quero o filme Duna\" e responda "
             "com o número). /fila, /recentes, /ajuda.", False),
    # só o Ian: alertas do homelab (stack-watch) e conversa com o Claude Code no pve (pve-host/homelab-agent),
    # com confirmação de mudanças respondendo sim/não
    "homelab": ("🖥️ Homelab", "Só o Ian. Alertas do servidor (Komodo/Proxmox) e conversa com o Claude: escreva o "
                "pedido; responda sim/não às confirmações (ver mostra o comando); /parar interrompe.", False),
    # só o Ian, FORA da Comunidade: pedidos para aprovar e prazos vencendo (aprovacoes.py)
    "aprovacoes": ("✅ Aprovações", "Só o Ian. Responda a mensagem com ok / não (pedidos) ou manter (prazo). /prazos lista.", False),
}


def group_of(kind):
    return E(f"WA_GROUP_{kind.upper()}", "") or kv_get(f"wa_group_{kind}", "")


def create_groups():
    """Cria os grupos que faltam (só com o dono da conta) e guarda os jids. Idempotente."""
    out = {}
    for kind, (name, desc, announce) in GROUPS.items():
        jid = group_of(kind)
        if not jid:
            r = api("POST", "/group", {"title": name, "participants": [my_jid()]})  # GOWA exige ≥1 participante
            jid = (r.get("results") or {}).get("group_id") or (r.get("results") or {}).get("jid")
            if not jid:
                raise RuntimeError(f"criar {name}: resposta sem id: {r}")
            kv_set(f"wa_group_{kind}", jid)
            log.info("whatsapp: grupo '%s' criado (%s)", name, jid)
            time.sleep(2)
        for path, body in (("/group/topic", {"group_id": jid, "topic": desc}),
                           ("/group/announce", {"group_id": jid, "announce": announce})):
            try:
                api("POST", path, body)
            except Exception as e:
                log.warning("whatsapp: %s em %s: %s", path, name, e)
        out[kind] = jid
    return out


# ---------------------------------------------------------------- envio
def to_wa(text):
    """HTML simples (<b>, <i>, <a>, <code>…) -> formatação do WhatsApp; <a href="wa:jid"> vira @menção."""
    def link(m):
        url, label = m.group(1), re.sub(r"<[^>]+>", "", m.group(2))
        if url.startswith("wa:"):
            return "@" + url[3:]
        return url if html.unescape(label) == html.unescape(url) else f"{label}: {url}"
    t = re.sub(r'<a href="([^"]+)"[^>]*>(.*?)</a>', link, text, flags=re.S)
    for tag, mark in (("b", "*"), ("strong", "*"), ("i", "_"), ("em", "_"), ("s", "~"), ("code", "`")):
        t = re.sub(rf"<{tag}>(.*?)</{tag}>", lambda m: mark + m.group(1).strip() + mark if m.group(1).strip() else "",
                   t, flags=re.S)
    t = re.sub(r"<[^>]+>", "", t)
    return html.unescape(t).strip()


def mentions_of(text):
    return re.findall(r'<a href="wa:(\d+)"', text or "")


def message_id(r):
    return ((r or {}).get("results") or {}).get("message_id")


def send_text(jid, text, reply_to=None, mentions=None):
    body = {"phone": jid, "message": text}
    if mentions:
        body["mentions"] = mentions
    if reply_to:
        body["reply_message_id"] = reply_to
    return api("POST", "/send/message", body)


def send_image(jid, caption, data, mentions=None):
    fields = [("phone", jid), ("caption", caption), ("compress", "false")] + [("mentions", m) for m in mentions or []]
    return multipart(WA_URL + "/send/image", fields, "image", data, headers=_headers())


def responder(chat, text, reply_to):
    """Resposta em texto puro, em pedaços de 4000 caracteres. Devolve o id da última mensagem."""
    r = None
    for i in range(0, max(len(text), 1), 4000):
        r = send_text(chat, text[i:i + 4000] or "…", reply_to=reply_to)
    return message_id(r)


def enviar(jid, text, photo=None, photo_bytes=None):
    """Texto em HTML (com <a href="wa:jid"> = @menção) e capa opcional. Devolve o id da mensagem; erro sobe."""
    msg, men = to_wa(text), mentions_of(text)
    if photo or photo_bytes:
        try:
            data = photo_bytes or http("GET", photo, raw=True, timeout=30)  # o GOWA às vezes não baixa capas
            return message_id(send_image(jid, msg, data, mentions=men))
        except Exception as e:
            log.warning("whatsapp: imagem falhou (%s), mandando só texto", e)
    return message_id(send_text(jid, msg, mentions=men))


def post(kind, text, photo=None, photo_bytes=None, dados=None):
    """Manda no grupo `kind`; `dados` ficam ligados à mensagem (ver ligado). False se o envio falhou."""
    jid = group_of(kind)
    if not jid:
        log.info("[whatsapp: sem grupo de '%s'] mensagem:\n%s", kind, to_wa(text))
        return True
    try:
        ligar(enviar(jid, text, photo, photo_bytes), dados)
        return True
    except Exception as e:
        log.error("whatsapp (%s): %s", kind, e)
        return False


def ligar(mid, dados):
    if mid and dados:
        kv_set(f"wa_msg_{mid}", json.dumps(dados))


def ligado(mid):
    """Dados ligados à mensagem `mid` do bot, ou None."""
    data = kv_get(f"wa_msg_{mid}") if mid else None
    return json.loads(data) if data else None
