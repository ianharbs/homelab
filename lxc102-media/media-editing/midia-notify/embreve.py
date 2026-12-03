"""Filmes e séries "em breve" (para o widget do iHome Player / Kodi).

Regra do Ian (25/11/2026): só o que foi PEDIDO NO SEERR e lança nos próximos 7 dias.
- filmes: Radarr, ainda sem arquivo, pedido no Seerr (tmdbId), lançamento em mídia física ou digital
  nos próximos EMBREVE_DIAS_FILME dias (padrão 7);
- séries: Sonarr, próximo episódio ainda sem arquivo, série pedida no Seerr (tvdbId), nos próximos
  EMBREVE_DIAS_SERIE dias (padrão 7).
GET /embreve (sem token: só títulos e capas, usado pelo Kodi na rede de casa) -> JSON.
"""
import time
from datetime import datetime, timedelta, timezone

import apis
from common import E, log, parse_iso

DIAS_FILME = int(E("EMBREVE_DIAS_FILME", "7"))
DIAS_SERIE = int(E("EMBREVE_DIAS_SERIE", "7"))
_cache = {"at": 0, "data": None}


def _img(images, kind):
    return apis.image(images, kind) or ""


def pedidos():
    """tmdbIds (filmes) e tvdbIds (séries) com pedido no Seerr que não foi recusado."""
    f, s = set(), set()
    for r in apis.seerr_requests():
        m = r.get("media") or {}
        if r.get("status") == 3:  # recusado
            continue
        if m.get("mediaType") == "movie" and m.get("tmdbId"):
            f.add(int(m["tmdbId"]))
        elif m.get("mediaType") == "tv" and m.get("tvdbId"):
            s.add(int(m["tvdbId"]))
    return f, s


def filmes(pedidos_f):
    hoje = datetime.now(timezone.utc)
    fim = hoje + timedelta(days=DIAS_FILME)
    res = apis.radarr(f"calendar?unmonitored=false&start={hoje:%Y-%m-%d}&end={fim:%Y-%m-%d}")
    out = []
    for m in res or []:
        if m.get("hasFile") or int(m.get("tmdbId") or 0) not in pedidos_f:
            continue
        datas = []
        for campo, rotulo in (("physicalRelease", "mídia física"), ("digitalRelease", "digital")):
            d = parse_iso(m.get(campo)) if m.get(campo) else None
            if d and hoje - timedelta(days=1) <= d <= fim:
                datas.append((d, rotulo))
        if not datas:
            continue
        d, rotulo = min(datas)
        out.append({"tipo": "filme", "titulo": m.get("title"), "ano": m.get("year"), "data": d.date().isoformat(),
                    "lancamento": rotulo, "sinopse": m.get("overview") or "", "tmdb": m.get("tmdbId"),
                    "poster": _img(m.get("images"), "poster"), "fanart": _img(m.get("images"), "fanart")})
    return sorted(out, key=lambda x: x["data"])


def series(pedidos_s):
    hoje = datetime.now(timezone.utc)
    fim = hoje + timedelta(days=DIAS_SERIE)
    res = apis.sonarr(f"calendar?unmonitored=false&includeSeries=true&start={hoje:%Y-%m-%d}&end={fim:%Y-%m-%d}")
    prox = {}
    for e in res or []:
        if e.get("hasFile") or not e.get("airDateUtc"):
            continue
        sid = e.get("seriesId")
        if sid not in prox or e["airDateUtc"] < prox[sid]["airDateUtc"]:
            prox[sid] = e
    out = []
    for e in prox.values():
        s = e.get("series") or {}
        if int(s.get("tvdbId") or 0) not in pedidos_s:
            continue
        d = parse_iso(e["airDateUtc"]).astimezone()
        out.append({"tipo": "serie", "titulo": s.get("title"), "ano": s.get("year"), "data": d.date().isoformat(),
                    "episodio": f"T{e.get('seasonNumber', 0)}E{e.get('episodeNumber', 0):02d}",
                    "nome_episodio": e.get("title") or "", "sinopse": e.get("overview") or s.get("overview") or "",
                    "tvdb": s.get("tvdbId"), "poster": _img(s.get("images"), "poster"),
                    "fanart": _img(s.get("images"), "fanart")})
    return sorted(out, key=lambda x: x["data"])


def dados():
    """Cache de 15 min (o Kodi pede a cada vez que a tela inicial abre)."""
    if _cache["data"] is None or time.time() - _cache["at"] > 900:
        d = {"filmes": [], "series": [], "gerado": time.strftime("%Y-%m-%d %H:%M")}
        try:
            pf, ps = pedidos()
        except Exception as e:
            log.warning("embreve: Seerr indisponível (%s)", e)
            return _cache["data"] or d
        for k, fn, arg in (("filmes", filmes, pf), ("series", series, ps)):
            try:
                d[k] = fn(arg)
            except Exception as e:
                log.warning("embreve %s: %s", k, e)
        _cache.update(at=time.time(), data=d)
    return _cache["data"]
