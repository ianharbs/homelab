# -*- coding: utf-8 -*-
"""Skill de música "iHome Music" (Music Skill API, en-US): o Navidrome como serviço de música da Alexa.

A Lambda iHomeMusic repassa cada diretiva para POST /music (cabeçalho X-iHome-Secret).
A Alexa resolve o que foi falado contra os catálogos enviados (python music.py catalogo DIR)
e manda só o entityId, que aqui é o próprio id do Navidrome.
O áudio sai do Navidrome em MP3 (a Alexa não toca FLAC) por /music/stream/<id>, com link assinado.
"""
import hashlib
import hmac
import json
import os
import random
import secrets as _secrets
import sys
import threading
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone


def _env_file(path):
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                if "=" in line and not line.startswith("#"):
                    k, v = line.strip().split("=", 1)
                    os.environ.setdefault(k, v)
    except FileNotFoundError:
        pass


_env_file(os.environ.get("NAVIDROME_ENV", "/run/secrets/NAVIDROME_ENV"))
ND = os.environ.get("NAVIDROME_URL", "http://192.168.10.20:4533").rstrip("/")
ND_USER, ND_PASS = os.environ.get("NAVIDROME_USER", ""), os.environ.get("NAVIDROME_PASSWORD", "")
PUBLIC = os.environ.get("MUSIC_PUBLIC_URL", "https://alexa-busca.ihome.dev.br").rstrip("/")


def _secret(name):
    v = os.environ.get(name, "")
    if v and os.path.isfile(v):
        with open(v, encoding="utf-8") as fh:
            return fh.read().strip()
    return v


SECRET = _secret("MUSIC_SECRET")
VALIDADE = 24 * 3600  # links de stream valem 24 h


# ---------------------------------------------------------------- Navidrome
def _auth():
    salt = _secrets.token_hex(6)
    return {"u": ND_USER, "t": hashlib.md5((ND_PASS + salt).encode()).hexdigest(), "s": salt,
            "v": "1.16.1", "c": "alexa-busca"}


def nd_url(method, **params):
    return f"{ND}/rest/{method}?" + urllib.parse.urlencode({**_auth(), **params})


def nd(method, **params):
    with urllib.request.urlopen(nd_url(method, f="json", **params), timeout=15) as r:
        res = json.loads(r.read())["subsonic-response"]
    if res.get("status") != "ok":
        raise RuntimeError(res.get("error"))
    return res


# ---------------------------------------------------------------- links assinados
def assina(caminho, exp):
    return hmac.new(SECRET.encode(), f"{caminho}|{exp}".encode(), hashlib.sha256).hexdigest()[:32]


def link(tipo, id_):
    exp = int(time.time()) + VALIDADE
    caminho = f"/music/{tipo}/{urllib.parse.quote(id_, safe='')}"
    return f"{PUBLIC}{caminho}?e={exp}&s={assina(caminho, exp)}", exp


def confere(caminho, query):
    q = urllib.parse.parse_qs(query)
    try:
        exp, sig = int(q["e"][0]), q["s"][0]
    except (KeyError, ValueError):
        return False
    return exp > time.time() and hmac.compare_digest(sig, assina(caminho, exp))


def upstream(tipo, id_, rng=None):
    """Resposta do Navidrome para /music/stream|art/<id> (o chamador copia o corpo)."""
    if tipo == "stream":
        url = nd_url("stream", id=id_, format="mp3", maxBitRate="320")
    else:
        url = nd_url("getCoverArt", id=id_, size="600")
    req = urllib.request.Request(url, headers={"Range": rng} if rng else {})
    return urllib.request.urlopen(req, timeout=30)


# ---------------------------------------------------------------- respostas
def _texto(t):
    return {"speech": {"type": "PLAIN_TEXT", "text": t or ""}, "display": t or ""}


def _header(ns, nome):
    return {"namespace": ns, "name": nome, "messageId": str(uuid.uuid4()), "payloadVersion": "1.0"}


def erro(tipo="CONTENT_NOT_FOUND", msg=""):
    return {"header": _header("Alexa.Media", "ErrorResponse"), "payload": {"type": tipo, "message": msg}}


def _arte(cover):
    if not cover:
        return None
    url, _ = link("art", cover)
    return {"sources": [{"url": url, "size": "X_LARGE", "widthPixels": 600, "heightPixels": 600}]}


def _meta(tipo, nome, autor=None, cover=None, album=None):
    m = {"type": tipo, "name": _texto(nome)}
    if autor:
        m["authors"] = [{"name": _texto(autor)}]
    if album:
        m["album"] = {"name": _texto(album)}
    arte = _arte(cover)
    if arte:
        m["art"] = arte
    return m


# ---------------------------------------------------------------- conteúdo
PRIORIDADE = ["TRACK", "ALBUM", "ARTIST", "PLAYLIST"]


def escolhe(attributes):
    """('track'|'album'|'artist'|'playlist'|'random', id) a partir do selectionCriteria."""
    ents = {a.get("type"): a.get("entityId") for a in attributes or [] if a.get("entityId")}
    for t in PRIORIDADE:
        if ents.get(t):
            return t.lower(), ents[t]
    return "random", "-"


def descreve(tipo, id_):
    """Metadados do conteúdo (para GetPlayableContent); None se não existir."""
    try:
        if tipo == "track":
            s = nd("getSong", id=id_)["song"]
            return _meta("TRACK", s.get("title"), s.get("artist"), s.get("coverArt"))
        if tipo == "album":
            a = nd("getAlbum", id=id_)["album"]
            return _meta("ALBUM", a.get("name"), a.get("artist"), a.get("coverArt"))
        if tipo == "artist":
            a = nd("getArtist", id=id_)["artist"]
            return _meta("ARTIST", a.get("name"), None, a.get("coverArt"))
        if tipo == "playlist":
            p = nd("getPlaylist", id=id_)["playlist"]
            return _meta("PLAYLIST", p.get("name"), None, p.get("coverArt"))
        return _meta("PLAYLIST", "your music library")
    except Exception:
        return None


def musicas(tipo, id_):
    """Lista de faixas (dicts do Subsonic) que formam a fila."""
    if tipo == "track":
        s = nd("getSong", id=id_)["song"]
        # depois da música pedida, outras parecidas (rádio do Navidrome), se houver
        try:
            extra = nd("getSimilarSongs2", id=id_, count=40).get("similarSongs2", {}).get("song", [])
        except Exception:
            extra = []
        return [s] + [x for x in extra if x.get("id") != id_]
    if tipo == "album":
        return nd("getAlbum", id=id_)["album"].get("song", [])
    if tipo == "artist":
        faixas = []
        for al in nd("getArtist", id=id_)["artist"].get("album", []):
            faixas += nd("getAlbum", id=al["id"])["album"].get("song", [])
        random.shuffle(faixas)
        return faixas[:300]
    if tipo == "playlist":
        return nd("getPlaylist", id=id_)["playlist"].get("entry", [])
    return nd("getRandomSongs", size=100)["randomSongs"].get("song", [])


# shortcut: filas só em memória; reiniciar o container encerra a fila que estiver tocando. Persistir se incomodar.
FILAS = {}
_LOCK = threading.Lock()


def nova_fila(songs):
    fila_id = uuid.uuid4().hex[:12]
    with _LOCK:
        FILAS[fila_id] = {"songs": songs, "quando": time.time()}
        for velho in [k for k, v in FILAS.items() if time.time() - v["quando"] > 3 * 86400]:
            del FILAS[velho]
    return fila_id


def item(fila_id, i):
    s = FILAS[fila_id]["songs"][i]
    uri, exp = link("stream", s["id"])
    n = len(FILAS[fila_id]["songs"])
    return {
        "id": f"{fila_id}:{i}",
        "playbackInfo": {"type": "DEFAULT"},
        "metadata": _meta("TRACK", s.get("title"), s.get("artist"), s.get("coverArt"), s.get("album")),
        "durationInMilliseconds": int(s.get("duration") or 0) * 1000,
        "controls": [{"type": "COMMAND", "name": "NEXT", "enabled": i + 1 < n},
                     {"type": "COMMAND", "name": "PREVIOUS", "enabled": i > 0}],
        "rules": {"feedbackEnabled": False},
        "stream": {"id": f"{s['id']}:{exp}", "uri": uri, "offsetInMilliseconds": 0,
                   "validUntil": datetime.fromtimestamp(exp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
    }


def _posicao(payload):
    ref = payload.get("currentItemReference") or {}
    fila_id, _, i = (ref.get("id") or "").rpartition(":")
    if fila_id not in FILAS or not i.isdigit():
        return None, None
    return fila_id, int(i)


def trata(diretiva):
    """Diretiva da Music Skill API -> resposta."""
    d = diretiva.get("directive", diretiva)
    h, p = d.get("header") or {}, d.get("payload") or {}
    nome = f"{h.get('namespace')}.{h.get('name')}"

    if nome == "Alexa.Media.Search.GetPlayableContent":
        tipo, id_ = escolhe((p.get("selectionCriteria") or {}).get("attributes"))
        meta = descreve(tipo, id_)
        if not meta:
            return erro()
        return {"header": _header("Alexa.Media.Search", "GetPlayableContent.Response"),
                "payload": {"content": {"id": f"{tipo}:{id_}", "metadata": meta}}}

    if nome == "Alexa.Media.Playback.Initiate":
        tipo, _, id_ = (p.get("contentId") or "").partition(":")
        try:
            songs = musicas(tipo, id_)
        except Exception as e:
            return erro("CONTENT_NOT_FOUND", str(e)[:200])
        if not songs:
            return erro()
        if (p.get("playbackModes") or {}).get("shuffle"):
            random.shuffle(songs)
        fila_id = nova_fila(songs)
        return {"header": _header("Alexa.Media.Playback", "Initiate.Response"),
                "payload": {"playbackMethod": {"type": "ALEXA_AUDIO_PLAYER_QUEUE", "id": fila_id,
                                               "rules": {"feedback": {"type": "PREFERENCE", "enabled": False}},
                                               "firstItem": item(fila_id, 0)}}}

    if nome == "Alexa.Audio.PlayQueue.GetNextItem":
        fila_id, i = _posicao(p)
        ns = "Alexa.Audio.PlayQueue"
        if fila_id is None or i + 1 >= len(FILAS[fila_id]["songs"]):
            return {"header": _header(ns, "GetNextItem.Response"), "payload": {"isQueueFinished": True}}
        return {"header": _header(ns, "GetNextItem.Response"),
                "payload": {"isQueueFinished": False, "item": item(fila_id, i + 1)}}

    if nome == "Alexa.Audio.PlayQueue.GetPreviousItem":
        fila_id, i = _posicao(p)
        if fila_id is None or i == 0:
            return erro("ITEM_NOT_FOUND")
        return {"header": _header("Alexa.Audio.PlayQueue", "GetPreviousItem.Response"),
                "payload": {"item": item(fila_id, i - 1)}}

    return {"header": {**_header("Alexa", "ErrorResponse"), "payloadVersion": "3.0"},
            "payload": {"type": "INVALID_DIRECTIVE", "message": nome}}


# ---------------------------------------------------------------- catálogos
def catalogo(saida):
    """Gera os catálogos AMAZON.MusicGroup/MusicAlbum/MusicRecording/MusicPlaylist a partir do Navidrome."""
    agora = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    loc = [{"country": "US", "language": "en"}]

    def nomes(n):
        return [{"language": "en", "value": n[:512]}]

    def ent(id_, nome, pop=50, **extra):
        return {"id": id_, "names": nomes(nome), "popularity": {"default": pop}, "lastUpdatedTime": agora,
                "locales": loc, "deleted": False, **extra}

    artistas = [a for i in nd("getArtists")["artists"].get("index", []) for a in i.get("artist", [])]
    albuns, off = [], 0
    while True:
        lote = nd("getAlbumList2", type="alphabeticalByName", size=500, offset=off)["albumList2"].get("album", [])
        albuns += lote
        if len(lote) < 500:
            break
        off += 500
    faixas, off = [], 0
    while True:
        lote = nd("search3", query="", songCount=500, songOffset=off, artistCount=0, albumCount=0)[
            "searchResult3"].get("song", [])
        faixas += lote
        if len(lote) < 500:
            break
        off += 500
    playlists = nd("getPlaylists")["playlists"].get("playlist", [])

    def ref(id_, nome):
        return {"id": id_, "names": nomes(nome or "unknown")}

    def popular(n):
        return max(1, min(100, int(n or 0)))

    cats = {
        "artistas": ("AMAZON.MusicGroup", [ent(a["id"], a["name"], popular(a.get("albumCount", 0) * 5))
                                           for a in artistas if a.get("name")]),
        "albuns": ("AMAZON.MusicAlbum", [ent(a["id"], a["name"], popular(a.get("playCount", 0) + 20),
                                             releaseType="Studio Album", languageOfContent=["pt", "en"],
                                             artists=[ref(a.get("artistId") or a["id"] + "-a", a.get("artist"))])
                                         for a in albuns if a.get("name")]),
        "faixas": ("AMAZON.MusicRecording", [ent(s["id"], s["title"], popular(s.get("playCount", 0) + 20),
                                                 languageOfContent=["pt", "en"],
                                                 artists=[ref(s.get("artistId") or s["id"] + "-a", s.get("artist"))],
                                                 albums=[ref(s.get("albumId") or s["id"] + "-b", s.get("album"))])
                                             for s in faixas if s.get("title")]),
        "playlists": ("AMAZON.MusicPlaylist", [ent(p["id"], p["name"], 60) for p in playlists if p.get("name")]),
    }
    os.makedirs(saida, exist_ok=True)
    for nome, (tipo, ents) in cats.items():
        with open(os.path.join(saida, nome + ".json"), "w", encoding="utf-8") as fh:
            json.dump({"type": tipo, "version": 2.0, "locales": loc, "entities": ents}, fh, ensure_ascii=False)
        print(nome, tipo, len(ents))


def _teste():
    global SECRET
    SECRET = "x"
    assert escolhe([{"type": "ARTIST", "entityId": "a"}, {"type": "TRACK", "entityId": "t"}]) == ("track", "t")
    assert escolhe([{"type": "MEDIA_TYPE", "value": "TRACK"}]) == ("random", "-")
    url, _ = link("stream", "abc")
    u = urllib.parse.urlsplit(url)
    assert confere(u.path, u.query) and not confere(u.path, u.query.replace("s=", "s=0"))
    FILAS["f"] = {"songs": [{"id": "1", "title": "a"}, {"id": "2", "title": "b"}], "quando": time.time()}
    r = trata({"header": {"namespace": "Alexa.Audio.PlayQueue", "name": "GetNextItem"},
               "payload": {"currentItemReference": {"id": "f:0"}}})
    assert r["payload"]["item"]["id"] == "f:1"
    r = trata({"header": {"namespace": "Alexa.Audio.PlayQueue", "name": "GetNextItem"},
               "payload": {"currentItemReference": {"id": "f:1"}}})
    assert r["payload"]["isQueueFinished"] is True
    print("ok")


if __name__ == "__main__":
    if sys.argv[1:2] == ["catalogo"]:
        catalogo(sys.argv[2] if len(sys.argv) > 2 else "/tmp/catalogo")
    else:
        _teste()
