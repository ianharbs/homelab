"""Séries e filmes: avisa quando ficam DISPONÍVEIS (importados + legenda PT ou áudio PT).

Fluxo:
  Sonarr/Radarr (Webhook, evento On File Import) -> POST /sonarr | /radarr -> item "pendente" no SQLite
  a cada POLL_SECONDS: pergunta ao Bazarr se ainda falta legenda (missing_subtitles).
    - nada faltando, ou áudio já em português  -> pronto
    - passou de TIMEOUT_HOURS                   -> pronto "sem legenda"
  episódios prontos da mesma série são agrupados numa única mensagem (GROUP_MINUTES / QUIET_MINUTES).
"""
import threading
import time

import apis
import whatsapp
from common import E, db as _open, esc, log
import pessoas
import prazo

POLL = int(E("POLL_SECONDS", "300"))
TIMEOUT_H = float(E("TIMEOUT_HOURS", "12"))
GROUP_MIN = float(E("GROUP_MINUTES", "60"))  # manda o que estiver pronto no máximo X min depois do 1º pronto
QUIET_MIN = float(E("QUIET_MINUTES", "5"))  # ...ou antes, se a série não tem mais nada pendente há X min
RESCAN_MIN = float(E("RESCAN_MINUTES", "30"))  # scan-disk no Bazarr (pega legenda do Lingarr / colocada à mão)
PT_AUDIO = {"por", "pob", "pt", "pb"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS item (
  kind TEXT NOT NULL,            -- 'ep' | 'movie'
  item_id INTEGER NOT NULL,      -- sonarr episodeId | radarr movieId
  parent_id INTEGER NOT NULL,    -- sonarr seriesId  | radarr movieId
  title TEXT, year INTEGER, season INTEGER, number INTEGER, ep_title TEXT,
  poster TEXT, provider TEXT,    -- provider = 'tvdb:123' / 'tmdb:456' (link Jellyfin)
  imported_at REAL NOT NULL, ready_at REAL, nosub INTEGER DEFAULT 0,
  last_rescan REAL DEFAULT 0, sent_at REAL,
  PRIMARY KEY (kind, item_id)
);
"""
lock = threading.Lock()


def db():
    return _open(SCHEMA)


# ---------------------------------------------------------------- consultas (statusbot, /pending)
def pendentes(kind=None, parent_id=None):
    """Itens importados ainda não avisados (esperando legenda ou o agrupamento)."""
    sql, args = "SELECT * FROM item WHERE sent_at IS NULL", []
    if kind:
        sql, args = sql + " AND kind=? AND parent_id=?", [kind, parent_id]
    with db() as c:
        return [dict(r) for r in c.execute(sql + " ORDER BY imported_at", args)]


def avisados_desde(ts):
    with db() as c:
        return [dict(r) for r in c.execute("SELECT * FROM item WHERE sent_at >= ? ORDER BY sent_at DESC", (ts,))]


# ---------------------------------------------------------------- entrada (webhooks)
def add_items(rows):
    now = time.time()
    with lock, db() as c:
        for r in rows:
            # reimport do mesmo item que já foi avisado não gera aviso de novo
            c.execute(
                """INSERT INTO item (kind,item_id,parent_id,title,year,season,number,ep_title,poster,provider,imported_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(kind,item_id) DO NOTHING""",
                (r["kind"], r["item_id"], r["parent_id"], r["title"], r.get("year"), r.get("season"),
                 r.get("number"), r.get("ep_title"), r.get("poster"), r.get("provider"), now),
            )
    for r in rows:
        log.info("pendente: %s %s %s", r["kind"], r["title"],
                 f"S{r['season']:02d}E{r['number']:02d}" if r["kind"] == "ep" else r.get("year") or "")


def _poster(obj, key, fetch):
    """Capa do webhook; sem ela, busca no próprio *arr."""
    poster = apis.image(obj.get("images"))
    if not poster and key:
        try:
            poster = apis.image(fetch().get("images"))
        except Exception as e:
            log.warning("poster: %s", e)
    return poster


def on_sonarr(p):
    if p.get("eventType") not in ("Download", "ImportComplete") or p.get("isUpgrade"):
        return
    s = p.get("series") or {}
    poster = _poster(s, apis.SONARR_KEY, lambda: apis.sonarr(f"series/{s['id']}"))
    add_items([
        dict(kind="ep", item_id=ep["id"], parent_id=s["id"], title=s.get("title"), year=s.get("year"),
             season=ep.get("seasonNumber"), number=ep.get("episodeNumber"), ep_title=ep.get("title"),
             poster=poster, provider=f"tvdb:{s.get('tvdbId')}" if s.get("tvdbId") else None)
        for ep in p.get("episodes") or []
    ])


def on_radarr(p):
    if p.get("eventType") != "Download" or p.get("isUpgrade"):
        return
    m = p.get("movie") or {}
    poster = _poster(m, apis.RADARR_KEY, lambda: apis.radarr(f"movie/{m['id']}"))
    add_items([dict(kind="movie", item_id=m["id"], parent_id=m["id"], title=m.get("title"), year=m.get("year"),
                    poster=poster, provider=f"tmdb:{m.get('tmdbId')}" if m.get("tmdbId") else None)])


# ---------------------------------------------------------------- Bazarr
def has_pt_audio(d):
    return any((a.get("code3") or "") in PT_AUDIO or (a.get("code2") or "") in PT_AUDIO
               for a in d.get("audio_language") or [])


def check_pending():
    now = time.time()
    with lock, db() as c:
        rows = [dict(r) for r in c.execute("SELECT * FROM item WHERE ready_at IS NULL")]
    if not rows:
        return
    eps = [r for r in rows if r["kind"] == "ep"]
    movies = [r for r in rows if r["kind"] == "movie"]
    status = {}  # (kind,id) -> dados do Bazarr
    try:
        for i in range(0, len(eps), 50):
            for d in apis.bazarr("episodes", {"episodeid[]": [r["item_id"] for r in eps[i:i + 50]]}).get("data", []):
                status[("ep", d["sonarrEpisodeId"])] = d
        for i in range(0, len(movies), 50):
            for d in apis.bazarr("movies", {"radarrid[]": [r["item_id"] for r in movies[i:i + 50]]}).get("data", []):
                status[("movie", d["radarrId"])] = d
    except Exception as e:
        log.warning("bazarr indisponível: %s", e)

    rescan = set()
    updates = []
    for r in rows:
        d = status.get((r["kind"], r["item_id"]))
        if d is not None and (not d.get("missing_subtitles") or has_pt_audio(d)):
            updates.append((now, 0, r["kind"], r["item_id"]))
            log.info("pronto: %s %s", r["title"], r["item_id"])
        elif now - r["imported_at"] > TIMEOUT_H * 3600:
            updates.append((now, 1, r["kind"], r["item_id"]))
            log.info("prazo esgotado (sem legenda): %s %s", r["title"], r["item_id"])
        elif d is not None and now - r["last_rescan"] > RESCAN_MIN * 60 and now - r["imported_at"] > RESCAN_MIN * 60:
            rescan.add((r["kind"], r["parent_id"]))
    with lock, db() as c:
        c.executemany("UPDATE item SET ready_at=?, nosub=? WHERE kind=? AND item_id=?", updates)
        for kind, pid in rescan:
            c.execute("UPDATE item SET last_rescan=? WHERE kind=? AND parent_id=? AND ready_at IS NULL", (now, kind, pid))
    for kind, pid in rescan:  # o resultado do scan aparece na próxima volta
        try:
            if kind == "ep":
                apis.bazarr("series", {"seriesid": pid, "action": "scan-disk"}, "PATCH")
            else:
                apis.bazarr("movies", {"radarrid": pid, "action": "scan-disk"}, "PATCH")
        except Exception as e:
            log.warning("scan-disk %s %s: %s", kind, pid, e)


# ---------------------------------------------------------------- envio
def ranges(nums):
    nums = sorted(set(n for n in nums if n is not None))
    out, i = [], 0
    while i < len(nums):
        j = i
        while j + 1 < len(nums) and nums[j + 1] == nums[j] + 1:
            j += 1
        out.append(f"E{nums[i]:02d}" + (f"–E{nums[j]:02d}" if j > i else ""))
        i = j + 1
    return ", ".join(out)


def requesters(head, items):
    """Quem pediu no Seerr (série: só pedidos que incluem as temporadas avisadas)."""
    if not head.get("provider"):
        return []
    try:
        reqs = apis.seerr_requests_for(head["provider"]) if apis.SEERR_KEY else []
    except Exception as e:
        log.warning("seerr: %s", e)
        return []
    seasons = {i["season"] for i in items}
    out = []
    for r in reqs:
        if head["kind"] == "ep":
            rs = {s.get("seasonNumber") for s in r.get("seasons") or []}
            if rs and not rs & seasons:
                continue
        name = apis.request_name(r)
        if name and name not in out:
            out.append(name)
    return out


def caption(head, items, extra=()):
    """Texto do aviso; `extra` = linhas antes do link "Assistir"."""
    h = esc(head["title"] or "?")
    if head["kind"] == "test":
        return f"🔔 <b>{h}</b>\nNotificações de mídia funcionando."
    nosub = any(i["nosub"] for i in items)
    if head["kind"] == "movie":
        lines = [f"🎬 <b>{h}</b>" + (f" ({head['year']})" if head.get("year") else "")]
    else:
        lines = [f"📺 <b>{h}</b>"]
        by_season = {}
        for i in items:
            by_season.setdefault(i["season"], []).append(i)
        for season in sorted(by_season, key=lambda s: (s is None, s)):
            its = by_season[season]
            label = "Especiais" if season == 0 else f"Temporada {season}"
            if len(its) == 1 and its[0].get("ep_title"):
                n = its[0]["number"]
                lines.append(f"{label} · E{n:02d} — {esc(its[0]['ep_title'])}" if n is not None else label)
            else:
                lines.append(f"{label} · {ranges(i['number'] for i in its)}")
    if nosub and all(i["nosub"] for i in items):
        lines.append("⚠️ Disponível, mas ainda sem legenda em português")
    elif nosub:
        lines.append("✅ Disponível (alguns episódios ainda sem legenda)")
    else:
        lines.append("✅ Disponível e legendado")
    req = requesters(head, items)
    if req:
        lines.append("🙋 Pedido por " + " e ".join(pessoas.mencao(n) for n in req))
    lines += extra
    lines.append(f'<a href="{apis.jellyfin_link(head["kind"], head["title"], head.get("provider"))}">▶️ Assistir no Jellyfin</a>')
    return "\n".join(lines)


def send(head, items):
    pz = prazo.avaliar(head)  # pedido de convidado: prazo no catálogo vai no aviso
    text = caption(head, items, [prazo.linha(pz)] if pz else ())
    ok = whatsapp.post("series" if head["kind"] == "ep" else "filmes", text, photo=head.get("poster"))
    if ok and pz:
        prazo.salvar(pz)
    return ok


def send_test(path):
    return whatsapp.post("filmes", caption({"kind": "test", "title": f"Teste do {path.strip('/').capitalize()}"}, []))


def flush_ready():
    now = time.time()
    with lock, db() as c:
        ready = [dict(r) for r in c.execute("SELECT * FROM item WHERE ready_at IS NOT NULL AND sent_at IS NULL")]
        waiting = {(r["kind"], r["parent_id"]) for r in c.execute("SELECT kind,parent_id FROM item WHERE ready_at IS NULL")}
    groups = {}
    for r in ready:
        groups.setdefault((r["kind"], r["parent_id"]), []).append(r)
    for key, items in groups.items():
        first = min(i["ready_at"] for i in items)
        last = max(i["ready_at"] for i in items)
        due = (key not in waiting and now - last >= QUIET_MIN * 60) or now - first >= GROUP_MIN * 60
        if not due:
            continue
        items.sort(key=lambda i: (i["season"] or 0, i["number"] or 0))
        if send(items[0], items):
            with lock, db() as c:
                c.executemany("UPDATE item SET sent_at=? WHERE kind=? AND item_id=?",
                              [(now, i["kind"], i["item_id"]) for i in items])
            log.info("enviado: %s (%d itens)", items[0]["title"], len(items))
    with lock, db() as c:  # histórico de 90 dias evita aviso repetido em reimport
        c.execute("DELETE FROM item WHERE sent_at IS NOT NULL AND sent_at < ?", (now - 90 * 86400,))


def worker():
    while True:
        try:
            check_pending()
            flush_ready()
        except Exception as e:
            log.exception("worker: %s", e)
        time.sleep(min(POLL, QUIET_MIN * 60))
