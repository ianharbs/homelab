"""Prazo no catálogo para pedidos de convidados (regra do Ian, 25/11/2026).

Pedido no Seerr que NÃO é do Ian nem da Ana (PRAZO_SEM_PRAZO) fica no catálogo:
  filmes 7 dias, séries 30 dias (a série recomeça a contar a cada episódio novo avisado).
O prazo sai no aviso de "disponível". 2 dias antes: aviso no grupo do tipo (marcando quem pediu) e no grupo
Aprovações, onde o Ian responde "manter". Ao vencer: apaga do Radarr/Sonarr COM os arquivos e libera a mídia
no Seerr (pode ser pedida de novo).

Sem prazo quando: ninguém pediu pelo Seerr (adicionado à mão); Ian/Ana também pediram; ou o item já estava
no Radarr/Sonarr antes do pedido (ex.: pediram a T3 de uma série que o Ian já tinha — apagar levaria tudo).
"""
import time

import apis
import avisos
from common import E, db as _open, log, parse_iso
import pessoas
import whatsapp

SEM_PRAZO = {x.strip().lower() for x in E("PRAZO_SEM_PRAZO", "ianharbs,anapgo").split(",") if x.strip()}
DIAS = {"movie": int(E("PRAZO_DIAS_FILME", "7")), "series": int(E("PRAZO_DIAS_SERIE", "30"))}
AVISO_DIAS = float(E("PRAZO_AVISO_DIAS", "2"))
APAGAR = E("PRAZO_APAGAR", "1") == "1"  # 0 = só avisa, não apaga (modo de teste)
SCHEMA = """CREATE TABLE IF NOT EXISTS prazo (
    kind TEXT NOT NULL,            -- 'movie' | 'series'
    arr_id INTEGER NOT NULL,       -- radarr movieId | sonarr seriesId
    title TEXT, provider TEXT, users TEXT, dias INTEGER,
    expires_at REAL NOT NULL, warned INTEGER DEFAULT 0, kept INTEGER DEFAULT 0, removed_at REAL,
    PRIMARY KEY (kind, arr_id))"""


def db():
    return _open(SCHEMA)


def dias_se_aprovado(usuario, media_type):
    """Quantos dias o pedido de `usuario` fica no catálogo (media_type 'tv' | 'movie'), ou None se não tem prazo."""
    if (usuario or "").lower() in SEM_PRAZO:
        return None
    return DIAS["series" if media_type == "tv" else "movie"]


def avaliar(head):
    """Prazo deste aviso, ou None se não tem prazo. head = 1º item do aviso (tabela item)."""
    if not (apis.SEERR_KEY and head.get("provider")) or head.get("kind") not in ("ep", "movie"):
        return None
    kind = "series" if head["kind"] == "ep" else "movie"
    try:
        reqs = apis.seerr_requests_for(head["provider"])
        if not reqs:
            return None
        users = sorted({apis.request_login(r) for r in reqs if apis.request_login(r)})
        if not users or set(users) & SEM_PRAZO:
            return None
        arr = apis.sonarr if kind == "series" else apis.radarr
        added = parse_iso(arr(f"{'series' if kind == 'series' else 'movie'}/{head['parent_id']}").get("added"))
        first_req = min(t for t in (parse_iso(r.get("createdAt")) for r in reqs) if t)
        if added and added.timestamp() < first_req.timestamp() - 86400:
            log.info("prazo: %s já estava no %s antes do pedido — sem prazo", head.get("title"),
                     "Sonarr" if kind == "series" else "Radarr")
            return None
    except Exception as e:
        log.warning("prazo: não consegui avaliar %s (%s) — sem prazo", head.get("title"), e)
        return None
    dias = DIAS[kind]
    expires = time.time() + dias * 86400
    with db() as c:
        old = c.execute("SELECT * FROM prazo WHERE kind=? AND arr_id=?", (kind, head["parent_id"])).fetchone()
    if old and old["kept"]:
        return None
    if old and kind == "movie" and not old["removed_at"]:
        expires = old["expires_at"]  # reimport/upgrade do filme não renova o prazo
    return {"kind": kind, "arr_id": head["parent_id"], "title": head.get("title"), "provider": head["provider"],
            "users": users, "dias": dias, "expires_at": expires}


def linha(p):
    return f"⏳ Fica no catálogo até <b>{time.strftime('%d/%m', time.localtime(p['expires_at']))}</b> ({p['dias']} dias)"


def salvar(p):
    with db() as c:
        c.execute("INSERT INTO prazo (kind, arr_id, title, provider, users, dias, expires_at) VALUES (?,?,?,?,?,?,?)"
                  " ON CONFLICT(kind, arr_id) DO UPDATE SET title=excluded.title, users=excluded.users,"
                  " dias=excluded.dias, expires_at=excluded.expires_at, warned=0, removed_at=NULL",
                  (p["kind"], p["arr_id"], p["title"], p["provider"], ",".join(p["users"]), p["dias"], p["expires_at"]))


def manter(kind, arr_id):
    with db() as c:
        c.execute("UPDATE prazo SET kept=1 WHERE kind=? AND arr_id=?", (kind, arr_id))


def listar():
    with db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM prazo WHERE removed_at IS NULL AND kept=0 ORDER BY expires_at")]
    return "\n".join(f"{'📺' if r['kind'] == 'series' else '🎬'} {r['title']} — até "
                     f"{time.strftime('%d/%m', time.localtime(r['expires_at']))} ({r['users']})" for r in rows) \
        or "Nada com prazo no catálogo agora."


def _apagar(r):
    if r["kind"] == "series":
        apis.sonarr(f"series/{r['arr_id']}?deleteFiles=true&addImportListExclusion=false", "DELETE", timeout=120)
    else:
        apis.radarr(f"movie/{r['arr_id']}?deleteFiles=true&addImportExclusion=false", "DELETE", timeout=120)
    try:  # libera no Seerr (volta a poder ser pedido)
        for req in apis.seerr_requests_for(r["provider"]):
            mid = (req.get("media") or {}).get("id")
            if mid:
                apis.seerr(f"/media/{mid}", "DELETE")
                break
    except Exception as e:
        log.warning("prazo: Seerr não liberou %s: %s", r["title"], e)


def tick():
    now = time.time()
    with db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM prazo WHERE removed_at IS NULL AND kept=0")]
    for r in rows:
        when = time.strftime("%d/%m", time.localtime(r["expires_at"]))
        quem = " e ".join(pessoas.mencao(u) for u in (r["users"] or "").split(",") if u)
        if not r["warned"] and r["expires_at"] - now <= AVISO_DIAS * 86400:
            avisos.post("series" if r["kind"] == "series" else "filmes",
                        f"⏳ <b>{r['title']}</b> sai do catálogo em <b>{when}</b>." + (f"\n🙋 Pedido por {quem}" if quem else ""))
            whatsapp.post("aprovacoes", f"⏳ <b>{r['title']}</b> (pedido por {r['users']}) sai do catálogo em <b>{when}</b>.\n"
                                        f"Responda <b>manter</b> para ficar de vez.",
                          dados={"tipo": "prazo", "kind": r["kind"], "arr_id": r["arr_id"], "title": r["title"]})
            with db() as c:
                c.execute("UPDATE prazo SET warned=1 WHERE kind=? AND arr_id=?", (r["kind"], r["arr_id"]))
        if r["expires_at"] <= now:
            # alguém da casa pode ter pedido no meio do caminho
            try:
                if {apis.request_login(x) for x in apis.seerr_requests_for(r["provider"])} & SEM_PRAZO:
                    manter(r["kind"], r["arr_id"])
                    continue
            except Exception as e:
                log.warning("prazo: conferência no Seerr falhou (%s); adio %s", e, r["title"])
                continue
            if not APAGAR:
                log.info("prazo: [teste] apagaria %s", r["title"])
                continue
            try:
                _apagar(r)
            except Exception as e:
                log.error("prazo: falhou ao apagar %s: %s", r["title"], e)
                whatsapp.post("aprovacoes", f"⚠️ Não consegui tirar <b>{r['title']}</b> do catálogo: {e}")
                continue
            with db() as c:
                c.execute("UPDATE prazo SET removed_at=? WHERE kind=? AND arr_id=?", (now, r["kind"], r["arr_id"]))
            log.info("prazo: %s removido (%s dias)", r["title"], r["dias"])
            whatsapp.post("aprovacoes", f"🗑️ <b>{r['title']}</b> saiu do catálogo (prazo de {r['dias']} dias, pedido por "
                                        f"{r['users']}).")


def worker():
    while True:
        try:
            tick()
        except Exception as e:
            log.exception("prazo: %s", e)
        time.sleep(1800)
