#!/usr/bin/env python3
"""Playlists de descoberta que tocam por streaming (octo-fiesta) e só baixam o que for favoritado.

Lê as recomendações que o DroppedNeedle já calcula (catalog_discover_picks = seleção da semana,
catalog_discover_candidates = artistas novos / lançamentos dos seus artistas), acha as faixas no
Deezer (API pública) e grava um JSON por playlist em OUT_DIR. O octo-fiesta (patch
DiscoveryPlaylistsController.cs) mostra esses JSONs como playlists no getPlaylists e serve as faixas
como ext-deezer-song-*, que tocam sem baixar; ★ numa faixa baixa ela para a biblioteca.

Refaz quando o DroppedNeedle reconstrói o pool ou quando a playlist tem mais de 7 dias. Artistas
mostrados nas últimas semanas ficam fora por HIST_WEEKS semanas, para a seleção mudar.
Só biblioteca padrão do Python.
"""
import json, os, re, sqlite3, sys, time, unicodedata, urllib.parse, urllib.request
from datetime import datetime, timedelta, timezone

DN_DB = os.environ.get("DN_DB", "/dn/library.db")
OUT = os.environ.get("OUT_DIR", "/out")
DN_USER = os.environ.get("DN_USER", "ianharbs")
ND_DB = os.environ.get("ND_DB", "/navidrome/navidrome.db")
LANC_MIN_PLAYS = int(os.environ.get("LANCAMENTOS_MIN_PLAYS", "3"))
N_DESC = int(os.environ.get("DESCOBERTAS_FAIXAS", "50"))
N_LANC = int(os.environ.get("LANCAMENTOS_FAIXAS", "40"))
LANC_DIAS = int(os.environ.get("LANCAMENTOS_DIAS", "180"))
HIST_WEEKS = int(os.environ.get("HIST_WEEKS", "4"))
MAX_AGE = timedelta(days=7)
API = "https://api.deezer.com"
UA = "homelab-descobertas/1.0"
HIST = os.path.join(OUT, ".historico.json")
STATE = os.path.join(OUT, ".estado.json")


def log(*a):
    print(datetime.now().strftime("%Y-%m-%d %H:%M:%S"), *a, flush=True)


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\s*[\(\[].*?[\)\]]", "", s)
    return re.sub(r"[^a-z0-9]+", "", s)


_last = 0.0


def dz(path, **q):
    global _last
    wait = 0.15 - (time.time() - _last)
    if wait > 0:
        time.sleep(wait)
    url = f"{API}/{path}" + ("?" + urllib.parse.urlencode(q) if q else "")
    for tent in range(4):
        try:
            _last = time.time()
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=20) as r:
                d = json.load(r)
            if isinstance(d, dict) and d.get("error", {}).get("code") == 4:  # quota
                time.sleep(5)
                continue
            return d
        except Exception as e:
            log("deezer erro", path, e)
            time.sleep(2 * (tent + 1))
    return {}


def find_album(artist, title):
    """Álbum no Deezer pelo artista + título (busca avançada, depois simples)."""
    na, nt = norm(artist), norm(title)
    for q in (f'artist:"{artist}" album:"{title}"', f"{artist} {title}"):
        for a in dz("search/album", q=q, limit=10).get("data", []):
            if norm(a["artist"]["name"]) == na and (norm(a["title"]) == nt or nt in norm(a["title"])):
                return a
    return None


def album_top(album_id, n):
    al = dz(f"album/{album_id}")
    tracks = [t for t in al.get("tracks", {}).get("data", []) if t.get("readable", True)]
    tracks.sort(key=lambda t: -t.get("rank", 0))
    return al, tracks[:n]


def artist_top(artist, n):
    na = norm(artist)
    for a in dz("search/artist", q=artist, limit=5).get("data", []):
        if norm(a["name"]) == na:
            return [t for t in dz(f"artist/{a['id']}/top", limit=n).get("data", []) if t.get("readable", True)][:n]
    return []


def entry(t, why):
    return {"id": str(t["id"]), "duration": int(t.get("duration") or 0),
            "artist": t.get("artist", {}).get("name", ""), "title": t.get("title", ""), "why": why}


def artist_plays():
    """Reproduções por artista (nome normalizado) no último ano, do histórico do Navidrome."""
    try:
        nd = sqlite3.connect(f"file:{ND_DB}?mode=ro", uri=True)
        since = int((datetime.now() - timedelta(days=365)).timestamp())
        rows = nd.execute("""select a.name, count(*) from scrobbles s join user u on u.id = s.user_id
                             join media_file_artists f on f.media_file_id = s.media_file_id and f.role = 'artist'
                             join artist a on a.id = f.artist_id
                             where u.user_name = ? and s.submission_time >= ? group by a.id""", (DN_USER, since))
        out = {}
        for name, n in rows:
            out[norm(name)] = out.get(norm(name), 0) + n
        return out
    except Exception as e:
        log("sem histórico do Navidrome:", e)
        return None


def build(db):
    uid = db.execute("select id from auth_users where username=?", (DN_USER,)).fetchone()[0]
    hist = json.load(open(HIST)) if os.path.exists(HIST) else {}
    cutoff = (datetime.now() - timedelta(weeks=HIST_WEEKS)).isoformat()
    recent = {a for a, when in hist.items() if when >= cutoff}

    # --- Descobertas: seleção da semana do DN primeiro, depois candidatos de artistas novos,
    #     alternando entre os grupos (cada grupo = uma "vizinhança" do seu gosto) ---
    picks = db.execute("""select artist_name, album_name, evidence from catalog_discover_picks
                          where user_id=? and let_go_at is null and requested_at is null
                          order by last_offered_at desc""", (uid,)).fetchall()
    cands = db.execute("""select artist_name, title, coalesce(group_no, 99), rank from catalog_discover_candidates
                          where user_id=? and kind in ('new_artist','thread') order by rank""", (uid,)).fetchall()
    groups = {}
    for a, t, g, _ in cands:
        groups.setdefault(g, []).append((a, t))
    rr, gl = [], [groups[g] for g in sorted(groups)]
    while any(gl):
        for g in gl:
            if g:
                rr.append(g.pop(0))

    def why_of(ev):
        try:
            return json.loads(ev)["reason"]["line"]
        except Exception:
            return ""

    queue = [(a, t, why_of(ev), 3) for a, t, ev in picks] + [(a, t, "", 2) for a, t in rr]
    desc, seen = [], set()
    for artist, album, why, n in queue:
        if len(desc) >= N_DESC:
            break
        k = norm(artist)
        if k in seen or (k in recent and n < 3):
            continue
        seen.add(k)
        al = find_album(artist, album)
        tracks = album_top(al["id"], n)[1] if al else artist_top(artist, n)
        for t in tracks:
            desc.append(entry(t, why))
        if tracks:
            hist[k] = datetime.now().isoformat()

    # --- Lançamentos dos seus artistas: kind 'fresh', mais novos primeiro ---
    since = (datetime.now() - timedelta(days=LANC_DIAS)).strftime("%Y-%m-%d")
    fresh = db.execute("""select artist_name, title, primary_type, first_release_date from catalog_discover_candidates
                          where user_id=? and kind='fresh' and first_release_date >= ?
                          order by first_release_date desc, rank""", (uid, since)).fetchall()
    plays = artist_plays()
    lanc, seen_al = [], set()
    for artist, title, ptype, date in fresh:
        if len(lanc) >= N_LANC:
            break
        if plays is not None and plays.get(norm(artist), 0) < LANC_MIN_PLAYS:
            continue
        al = find_album(artist, title)
        if not al or al["id"] in seen_al:
            continue
        seen_al.add(al["id"])
        n = 1 if (ptype or "").lower() == "single" else 2
        for t in album_top(al["id"], n)[1]:
            lanc.append(entry(t, f"{ptype or 'Lançamento'} de {date}"))

    json.dump(hist, open(HIST, "w"), ensure_ascii=False)
    return desc, lanc


def write(pid, name, comment, tracks):
    if not tracks:
        log("vazia, mantida a anterior:", name)
        return
    cover = None
    first = dz(f"track/{tracks[0]['id']}")
    if first.get("album", {}).get("id"):
        cover = f"ext-deezer-album-{first['album']['id']}"
    data = {"id": pid, "name": name, "comment": comment, "cover": cover,
            "updated": datetime.now(timezone.utc).isoformat(), "tracks": tracks}
    tmp = os.path.join(OUT, f".{pid}.tmp")
    json.dump(data, open(tmp, "w"), ensure_ascii=False, indent=1)
    os.replace(tmp, os.path.join(OUT, f"{pid}.json"))
    log(f"{name}: {len(tracks)} faixas")


def run_once(force=False):
    db = sqlite3.connect(f"file:{DN_DB}?mode=ro", uri=True)
    pool = db.execute("select max(built_at) from catalog_discover_pool_builds").fetchone()[0]
    st = json.load(open(STATE)) if os.path.exists(STATE) else {}
    last = datetime.fromisoformat(st["at"]) if st.get("at") else datetime.min
    if not force and st.get("pool") == pool and datetime.now() - last < MAX_AGE:
        return
    log("gerando (pool do DN:", pool, ")")
    desc, lanc = build(db)
    hoje = datetime.now().strftime("%d/%m")
    nota = "Toca pela internet; favorite (★) o que quiser guardar na biblioteca."
    write("dsc-descobertas", "Descobertas da semana",
          f"Artistas que você ainda não tem, perto do que você ouve (DroppedNeedle). {nota} Atualizada em {hoje}.", desc)
    write("dsc-lancamentos", "Lançamentos dos seus artistas",
          f"Discos novos de artistas que você ouve e ainda não estão na biblioteca. {nota} Atualizada em {hoje}.", lanc)
    json.dump({"pool": pool, "at": datetime.now().isoformat()}, open(STATE, "w"))


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    if "--once" in sys.argv:
        run_once(force=True)
        sys.exit(0)
    while True:
        try:
            run_once()
        except Exception as e:
            log("erro:", repr(e))
        time.sleep(3600)
