"""Pessoas: usuário do Jellyfin/Seerr -> nome e WhatsApp (tabela pessoa), menções e convites.

Comandos só do Ian: /pessoa usuario telefone [nome], /pessoas, /convidar usuario|todos.
"""
import html
import re
import time

from common import E, db as _open, esc, kv_pairs, log
import whatsapp

SCHEMA = "CREATE TABLE IF NOT EXISTS pessoa (usuario TEXT PRIMARY KEY, nome TEXT, telefone TEXT, jid TEXT, convite_em REAL)"
REQ_NAMES = kv_pairs(E("REQUESTER_NAMES", ""))  # usuário do Seerr -> nome bonito
REQ_TG = kv_pairs(E("REQUESTER_TELEGRAM", ""))  # usuário do Seerr -> id do Telegram (menciona de verdade)


def db():
    return _open(SCHEMA)


def resolve_jid(telefone):
    """Número -> usuário exato do WhatsApp. Contas antigas no Brasil existem SEM o 9 (ex.: 55 47 9xxxx-xxxx existe como 55 47 xxxx-xxxx),
    então testa com e sem o 9 e fica com o que tem aparelho registrado."""
    n = re.sub(r"\D", "", telefone)
    if len(n) in (10, 11):  # sem o 55
        n = "55" + n
    cands = [n]
    if n.startswith("55") and len(n) == 13 and n[4] == "9":
        cands.append(n[:4] + n[5:])
    elif n.startswith("55") and len(n) == 12:
        cands.append(n[:4] + "9" + n[4:])
    for i, cnd in enumerate(cands):
        if i:
            time.sleep(4)  # WhatsApp devolve 429 (rate-overlimit) com consultas seguidas
        try:
            d = (whatsapp.api("GET", f"/user/info?phone={cnd}").get("results") or {}).get("data") or []
            devs = d[0].get("devices") if d else None
            if devs:
                return str(devs[0].get("User") or cnd)
        except Exception as e:
            log.warning("whatsapp: /user/info %s: %s", cnd, e)
    return ""


def pessoa_set(usuario, telefone, nome=None):
    jid = resolve_jid(telefone)
    if not jid:
        return f"❌ {telefone} não tem WhatsApp (testei com e sem o 9)."
    with db() as c:
        c.execute("INSERT INTO pessoa (usuario, nome, telefone, jid) VALUES (?,?,?,?) ON CONFLICT(usuario) DO UPDATE"
                  " SET nome=COALESCE(excluded.nome, pessoa.nome), telefone=excluded.telefone, jid=excluded.jid",
                  (usuario.lower(), nome, telefone, jid))
    return f"✅ {nome or usuario}: {jid}"


def pessoa(name):
    """Linha da pessoa pelo usuário do Jellyfin/Seerr ou pelo nome (sem diferenciar maiúsculas)."""
    if not name:
        return None
    with db() as c:
        return c.execute("SELECT * FROM pessoa WHERE usuario=? OR lower(nome)=?",
                         (name.lower(), name.lower())).fetchone()


def pessoa_por_jid(jid):
    num = whatsapp.numero(jid)
    if not num:
        return None
    with db() as c:
        return c.execute("SELECT * FROM pessoa WHERE jid=?", (num,)).fetchone()


def todas():
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM pessoa ORDER BY usuario")]


def mencao(name):
    """Quem pediu, em HTML: @menção no WhatsApp (telefone na tabela pessoa), menção no Telegram
    (REQUESTER_TELEGRAM) ou só o nome."""
    p = pessoa(name)
    nice = esc(REQ_NAMES.get(name.lower()) or (p["nome"] if p and p["nome"] else name))
    if p and p["jid"]:
        return f'<a href="wa:{p["jid"]}">{nice}</a>'
    tg = REQ_TG.get(name.lower())
    return f'<a href="tg://user?id={tg}">{nice}</a>' if tg else nice


def convidar(usuario):
    p = pessoa(usuario)
    if not p:
        return f"❌ {usuario} não tem telefone cadastrado (use /pessoa {usuario} <telefone> [nome])."
    link = (whatsapp.api("GET", f"/group/invite-link?group_id={whatsapp.COMMUNITY}").get("results") or {}).get("invite_link")
    primeiro = (p["nome"] or p["usuario"]).split()[0]
    whatsapp.send_text(p["jid"], f"Oi, {primeiro}! 👋 Aqui é o *iHome* 🏠\n\n"
                                 "Criamos uma comunidade no WhatsApp com os avisos do servidor: quando chega filme ou série "
                                 "nova, e quando o que você pediu fica disponível (você é marcado no aviso).\n\n"
                                 f"Entre por aqui: {link}\n\n"
                                 "Lá dentro, no grupo 🤖 Status e Pedidos, dá para perguntar (\"cadê o filme Duna?\") "
                                 "e pedir filmes e séries (\"quero o filme Duna\").")
    with db() as c:
        c.execute("UPDATE pessoa SET convite_em=? WHERE usuario=?", (time.time(), p["usuario"]))
    return f"📨 Convite enviado para {p['nome'] or p['usuario']} ({p['jid']})."


def nova_conta(usuario, telefone, nome):
    """Conta criada pelo cadastro (CT 109): grava o telefone e manda o link da Comunidade no privado.
    Devolve o texto para o grupo Aprovações (HTML)."""
    r = pessoa_set(usuario, telefone, nome)
    if r.startswith("❌"):
        return (f"⚠️ {html.escape(nome or usuario)} criou a conta, mas o número não tem WhatsApp: "
                f"{html.escape(r[2:])}\nCorrija com /pessoa {html.escape(usuario)} &lt;telefone&gt;.")
    time.sleep(3)
    r = convidar(usuario)
    log.info("cadastro: %s", r)
    return html.escape(r)


def admin_cmd(text):
    """Comandos só do dono: /pessoa usuario telefone [nome], /convidar usuario|todos, /pessoas. None se não for um."""
    cmd, _, arg = text.partition(" ")
    cmd, args = cmd.lower(), arg.split()
    if cmd == "/pessoas":
        rows = todas()
        return "\n".join(f"• {r['usuario']} ({r['nome'] or '-'}): {r['jid']}"
                         f"{' — convidado ' + time.strftime('%d/%m', time.localtime(r['convite_em'])) if r['convite_em'] else ''}"
                         for r in rows) or "Ninguém cadastrado. Use /pessoa <usuario> <telefone> [nome]."
    if cmd == "/pessoa":
        if len(args) < 2:
            return "Uso: /pessoa <usuario do Jellyfin> <telefone com DDD> [nome]"
        return pessoa_set(args[0], args[1], " ".join(args[2:]) or None)
    if cmd == "/convidar":
        if not args:
            return "Uso: /convidar <usuario> | /convidar todos (só quem ainda não foi convidado)"
        alvos = [r["usuario"] for r in todas() if not r["convite_em"]] if args[0].lower() == "todos" else [args[0]]
        out = []
        for u in alvos:
            out.append(convidar(u))
            time.sleep(3)
        return "\n".join(out) or "Todo mundo já foi convidado."
    return None
