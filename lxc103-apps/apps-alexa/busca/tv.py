# -*- coding: utf-8 -*-
"""Skill "iHome TV" (pt-BR): filmes e séries na TV da sala por voz.

"Alexa, pede pra ihome tv colocar Doctor Who"        -> próximo episódio não visto no Kodi do iHome Player
"... reproduzir o filme da Suzanne von Richtofen"    -> não bateu exato: sugere o título e espera sim/não
"... colocar Andor no Disney"                        -> app do serviço na Bravia, aberto no título (link do JustWatch)
"... próximo episódio / pausar / trocar a legenda"   -> controla o que está tocando no Kodi

Sem nada parecido na biblioteca, o Gemini tenta entender o pedido; depois procura na HBO e no Prime.
POST /tv: pedido assinado pela Amazon (verificado aqui), só o TV_SKILL_ID é aceito.
"""
import html
import json
import logging
import os
import re
import socket
import subprocess
import threading
import time
import unicodedata
import urllib.error
import urllib.request
from difflib import SequenceMatcher

from ask_sdk_core.skill_builder import SkillBuilder
from ask_sdk_core.utils import is_intent_name, is_request_type
from ask_sdk_webservice_support.webservice_handler import WebserviceSkillHandler

log = logging.getLogger("tv")

KODI = (os.environ.get("KODI_HOST", "192.168.0.11"), 9090)
TV = os.environ.get("TV_ADB", "192.168.0.12:5555")
HDMI_KODI = "com.sony.dtv.tvinput.external/.ExternalTvInputService/HW4"  # HDMI 4 = iHome Player

# intent -> (nome falado, pacote Android, technicalNames do JustWatch, apertar OK depois de abrir?)
SERVICOS = {
    "HboIntent": ("HBO Max", "com.wbd.stream", {"max"}, False),  # o link já dá play
    "DisneyIntent": ("Disney+", "com.disney.disneyplus", {"disneyplus"}, False),
    "ParamountIntent": ("Paramount+", "com.cbs.ca", {"paramountplus", "paramountpluspremium"}, False),
    "PrimeIntent": ("Prime Video", "com.amazon.amazonvideo.livingroom",
                    {"amazonprimevideo", "amazonprimevideowithads"}, True),  # abre a página com "Retomar" em foco
}

SUGERE = ("HboIntent", "PrimeIntent")  # shortcut: só os serviços com login na TV; incluir Disney/Paramount quando logar

GEMINI_CHAVE = os.environ.get("GEMINI_KEY_FILE", "/run/secrets/GEMINI_KEY")
GEMINI_MODELO = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite")

DIRETO, PARECIDO = 0.92, 0.72  # nota para tocar sem perguntar / para sugerir
NUMEROS = {n: i for i, n in enumerate(
    "um dois tres quatro cinco seis sete oito nove dez onze doze treze quatorze quinze".split(), 1)}
IDIOMAS = {"portugues": {"pt", "por", "pob"}, "ingles": {"en", "eng"}, "espanhol": {"es", "spa"}, "japones": {"ja", "jpn"}}


def norm(s):
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))
    return " ".join("".join(c if c.isalnum() else " " for c in s).split())


# ---------------------------------------------------------------- Kodi (JSON-RPC TCP, sem senha)
def kodi(metodo, params=None):
    req = {"jsonrpc": "2.0", "id": 1, "method": metodo, "params": params or {}}
    with socket.create_connection(KODI, timeout=5) as s:
        s.sendall(json.dumps(req).encode())
        buf, dec = "", json.JSONDecoder()
        while True:
            pedaco = s.recv(65536)
            if not pedaco:
                raise OSError("Kodi fechou a conexão")
            buf += pedaco.decode(errors="replace")
            while buf.strip():
                buf = buf.lstrip()
                try:
                    obj, fim = dec.raw_decode(buf)
                except ValueError:
                    break
                buf = buf[fim:]
                if obj.get("id") == 1:  # o resto são notificações
                    if "error" in obj:
                        raise RuntimeError(obj["error"])
                    return obj["result"]


def biblioteca():
    props = ["year", "originaltitle", "lastplayed", "playcount"]
    itens = [{"tipo": "filme", "id": f["movieid"], "pendente": not f["playcount"], **f}
             for f in kodi("VideoLibrary.GetMovies", {"properties": props}).get("movies", [])]
    itens += [{"tipo": "serie", "id": x["tvshowid"], "pendente": x["watchedepisodes"] < x["episode"], **x}
              for x in kodi("VideoLibrary.GetTVShows",
                            {"properties": props + ["episode", "watchedepisodes"]}).get("tvshows", [])]
    return itens


def interpreta(texto):
    """'a temporada 2 episódio 3 da série X na tv' -> {busca, tipo, temporada, episodio}"""
    t = re.sub(r" n[ao] (tv|televisao|kodi)( da sala)?$", "", norm(texto))
    p = {"tipo": None, "temporada": None, "episodio": None}
    num = lambda v: int(v) if v.isdigit() else NUMEROS.get(v)
    m = re.search(r"\btemporada (\w+)", t)
    if m and num(m[1]):
        p["temporada"] = num(m[1])
        t = t.replace(m[0], " ", 1)
        m = re.search(r"\bepisodio (\w+)", t)
        if m and num(m[1]):
            p["episodio"] = num(m[1])
            t = t.replace(m[0], " ", 1)
        t = re.sub(r"^((o|a|d[aeo]) )+|( (o|a|d[aeo]|e))+$", "", " ".join(t.split()))
    m = re.match(r"(?:(?:o|a|um|uma) )?(filme|serie|seriado|desenho|anime) (.+)", t)
    if m:
        p["tipo"] = {"filme": "filme", "serie": "serie", "seriado": "serie"}.get(m[1])
        t = m[2]
    p["busca"] = t
    return p


def nota(q, titulo):
    if q == titulo:
        return 1.0
    parecido = lambda a, b: SequenceMatcher(None, a, b).ratio()
    n = parecido(q, titulo)
    if re.findall(r"\d+", q) != re.findall(r"\d+", titulo):
        n = min(n, 0.85)  # "Toy Story 2" não é "Toy Story 3"
    if titulo.startswith(q + " "):
        return max(n, 0.95)
    pq, pt = q.split(), titulo.split()
    trechos = (" ".join(pt[i:i + len(pq)]) for i in range(len(pt) - len(pq) + 1))
    return max([n] + [0.9 * parecido(q, x) for x in trechos])


def procura(itens, p):
    """Itens parecidos com o pedido: [(nota, item)], melhores primeiro."""
    itens = [i for i in itens if p["tipo"] in (None, i["tipo"])]
    if p["temporada"]:
        itens = [i for i in itens if i["tipo"] == "serie"]
    q = p["busca"]
    m = re.fullmatch(r"(.+?) de ((?:19|20)\d\d)", q)
    if m:
        do_ano = [i for i in itens if i["year"] == int(m[2])]
        achou = procura(do_ano, {**p, "busca": m[1]})
        if achou:
            return achou
    # "da suzane" -> "suzane", sem perder "de volta para o futuro"
    buscas = {q, re.sub(r"^((o|a|os|as|d[aeo]s?) )+", "", q)} - {""}
    notas = [(max(nota(b, norm(t)) for b in buscas for t in {i["label"], i.get("originaltitle") or i["label"]}), i)
             for i in itens]
    # empate (3 "Doctor Who"): a que tem o que ver, depois a vista mais recentemente
    return sorted((x for x in notas if x[0] >= PARECIDO),
                  key=lambda x: (x[0], x[1]["pendente"], x[1]["lastplayed"]), reverse=True)


def certeza(achados):
    """O 1º é claramente o pedido? Séries de mesmo nome não contam como dúvida (vale o desempate)."""
    (n, a), *resto = achados
    return n >= DIRETO and all(m < n or (a["tipo"] == i["tipo"] == "serie" and a["label"] == i["label"])
                               for m, i in resto)


def episodios(tvshowid):
    eps = kodi("VideoLibrary.GetEpisodes", {
        "tvshowid": tvshowid, "properties": ["season", "episode", "playcount"]}).get("episodes", [])
    return sorted((e for e in eps if e["season"] > 0), key=lambda e: (e["season"], e["episode"]))


def escolhe_episodio(eps, temporada=None, episodio=None):
    eps = [e for e in eps if temporada in (None, e["season"]) and episodio in (None, e["episode"])]
    return next((e for e in eps if not e["playcount"]), eps[0] if eps else None)


def tocando():
    return next((x["playerid"] for x in kodi("Player.GetActivePlayers") if x["type"] == "video"), None)


# ---------------------------------------------------------------- Gemini (só quando a busca normal não acha)
def gemini(prompt, esquema):
    corpo = {"contents": [{"parts": [{"text": prompt}]}],
             "generationConfig": {"temperature": 0, "responseMimeType": "application/json", "responseSchema": esquema}}
    with open(GEMINI_CHAVE) as f:
        chave = f.read().strip()
    req = urllib.request.Request(
        f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODELO}:generateContent",
        data=json.dumps(corpo).encode(), headers={"Content-Type": "application/json", "x-goog-api-key": chave})
    fim = time.monotonic() + 5.5  # a Alexa desiste em ~8 s
    while True:
        try:
            with urllib.request.urlopen(req, timeout=max(1, fim - time.monotonic())) as r:
                return json.loads(json.load(r)["candidates"][0]["content"]["parts"][0]["text"])
        except urllib.error.HTTPError as e:  # 503 de modelo cheio volta rápido: tenta de novo se der tempo
            if e.code not in (429, 500, 503) or fim - time.monotonic() < 2.5:
                raise


def pergunta_gemini(texto, itens):
    """(itens da biblioteca que podem ser o pedido, título correto do pedido)."""
    lista = "\n".join(f"{n}|{i['tipo']}|{i['label']} ({i['year']})" for n, i in enumerate(itens))
    prompt = ("Uma pessoa no Brasil pediu por voz um filme ou série; a transcrição pode ter erros ou ser só uma "
              f"descrição.\nPedido: {json.dumps(texto, ensure_ascii=False)}\n\nBiblioteca (número|tipo|título):\n{lista}\n\n"
              "ids: até 3 números da biblioteca que são provavelmente o que ela pediu, do mais provável ao menos; "
              "vazio se nenhum for. titulo: o título oficial no Brasil do que ela pediu, ou vazio se não souber.")
    esquema = {"type": "OBJECT", "properties": {"ids": {"type": "ARRAY", "items": {"type": "INTEGER"}},
                                                "titulo": {"type": "STRING"}}, "required": ["ids", "titulo"]}
    d = gemini(prompt, esquema)
    return [itens[n] for n in d["ids"][:3] if 0 <= n < len(itens)], d["titulo"].strip()


# ---------------------------------------------------------------- Bravia (ADB)
def adb(*args):
    subprocess.run(["adb", "connect", TV], capture_output=True, timeout=10)
    r = subprocess.run(["adb", "-s", TV, "shell", *args], capture_output=True, text=True, timeout=15)
    log.info("adb %s -> %s", args[:3], (r.stdout + r.stderr).strip()[:200])


def liga_tv():
    adb("input", "keyevent", "KEYCODE_WAKEUP")


def tocar_kodi(item):
    liga_tv()
    adb("am", "start", "-a", "android.intent.action.VIEW", "-d",
        f"'content://android.media.tv/passthrough/{HDMI_KODI}'")
    kodi("Player.Open", {"item": item, "options": {"resume": True}})


# ---------------------------------------------------------------- streaming (JustWatch)
JW = ('query($q:String!,$t:[ObjectType!]){popularTitles(country:BR,first:5,filter:{searchQuery:$q,objectTypes:$t})'
      '{edges{node{content(country:BR,language:"pt"){title} offers(country:BR,platform:WEB)'
      '{monetizationType package{technicalName} standardWebURL}}}}}')


def link_streaming(texto, servicos, tipo=None):
    """(título, serviço, link) do 1º resultado da busca que está em um dos serviços, ou None."""
    # shortcut: API GraphQL não oficial do JustWatch; se mudar, a parte de streaming para (o Kodi não depende dela)
    tipos = {"filme": ["MOVIE"], "serie": ["SHOW"]}.get(tipo, ["SHOW", "MOVIE"])
    req = urllib.request.Request("https://apis.justwatch.com/graphql",
                                 data=json.dumps({"query": JW, "variables": {"q": texto, "t": tipos}}).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "ihome-tv/1"})
    with urllib.request.urlopen(req, timeout=2.5) as r:
        edges = json.load(r)["data"]["popularTitles"]["edges"]
    for e in edges:
        for o in e["node"]["offers"]:
            for servico in servicos:
                if o["package"]["technicalName"] in SERVICOS[servico][2] and o["monetizationType"] in ("FLATRATE", "FREE", "ADS"):
                    return e["node"]["content"]["title"], servico, html.unescape(o["standardWebURL"])
    return None


def abrir_app(pacote, link, ok):
    liga_tv()
    adb("am", "start", "-a", "android.intent.action.VIEW", "-p", pacote, "-d", f"'{link}'")
    if ok:
        time.sleep(12)
        adb("input", "keyevent", "KEYCODE_DPAD_CENTER")


def em_fundo(f, *a):
    def roda():
        try:
            f(*a)
        except Exception:
            log.exception("tv: falha em %s", f.__name__)
    threading.Thread(target=roda, daemon=True).start()


# ---------------------------------------------------------------- skill
sb = SkillBuilder()
sb.skill_id = os.environ.get("TV_SKILL_ID") or None
PERGUNTA = "O que você quer ver? Fale colocar e o nome do filme ou da série."


def fala(h, texto):
    return h.response_builder.speak(html.escape(texto, quote=False)).set_should_end_session(True).response


def pergunta(h, texto, de_novo="O que você quer ver?"):
    return h.response_builder.speak(html.escape(texto, quote=False)).ask(de_novo).response


def slot(h, nome="serie"):
    s = (h.request_envelope.request.intent.slots or {}).get(nome)
    return ((s.value if s else "") or "").strip()


def intent(*nomes):
    return lambda h: any(is_intent_name(n)(h) for n in nomes)


def opcao(i, p):
    return {"tipo": i["tipo"], "id": i["id"], "label": i["label"], "year": i["year"],
            "temporada": p["temporada"], "episodio": p["episodio"]}


def executa(h, o):
    if "servico" in o:
        nome, pacote, _, ok = SERVICOS[o["servico"]]
        em_fundo(abrir_app, pacote, o["link"], ok)
        return fala(h, f"Abrindo {o['label']} no {nome}.")
    if o["tipo"] == "filme":
        em_fundo(tocar_kodi, {"movieid": o["id"]})
        return fala(h, f"Colocando {o['label']}.")
    ep = escolhe_episodio(episodios(o["id"]), o["temporada"], o["episodio"])
    if not ep:
        return fala(h, f"Não achei esse episódio de {o['label']}." if o["temporada"] else f"{o['label']} não tem episódios.")
    em_fundo(tocar_kodi, {"episodeid": ep["episodeid"]})
    return fala(h, f"Colocando {o['label']}, temporada {ep['season']}, episódio {ep['episode']}.")


def sugere(h, opcoes, texto, plano_b):
    """Pergunta pela 1ª opção; sim/não continuam daqui. plano_b: ainda dá para tentar Gemini e streaming?"""
    h.attributes_manager.session_attributes.update(opcoes=opcoes, texto=texto, plano_b=plano_b)
    o = opcoes[0]
    if "servico" in o:
        return pergunta(h, f"Achei {o['label']} no {SERVICOS[o['servico']][0]}. Quer que eu abra?", "Quer que eu abra?")
    qual = "ao filme" if o["tipo"] == "filme" else "à série"
    ano = f", de {o['year']}" if o["year"] else ""
    return pergunta(h, f"Você se referiu {qual} {o['label']}{ano}?", "É esse?")


def tenta_plano_b(h, texto, recusados=()):
    p, itens = interpreta(texto), biblioteca()
    titulo = ""
    try:
        achados, titulo = pergunta_gemini(texto, itens)
        achados = [i for i in achados if [i["tipo"], i["id"]] not in recusados]
        if achados:
            return sugere(h, [opcao(i, p) for i in achados], texto, False)
    except Exception:
        log.exception("tv: Gemini falhou")
    try:
        achou = link_streaming(titulo or p["busca"], SUGERE, p["tipo"])
        if achou and nota(norm(titulo or p["busca"]), norm(achou[0])) >= PARECIDO:
            return sugere(h, [{"label": achou[0], "servico": achou[1], "link": achou[2]}], texto, False)
    except Exception:
        log.exception("tv: JustWatch falhou")
    return fala(h, f"Não achei {titulo or texto}.")


@sb.request_handler(can_handle_func=is_request_type("LaunchRequest"))
def launch(h):
    return pergunta(h, PERGUNTA)


@sb.request_handler(can_handle_func=intent("KodiIntent"))
def kodi_intent(h):
    texto = slot(h)
    if not texto:
        return pergunta(h, PERGUNTA)
    log.info("tv: pedido %r", texto)
    p = interpreta(texto)
    achados = procura(biblioteca(), p)
    if not achados:
        return tenta_plano_b(h, texto)
    if certeza(achados):
        return executa(h, opcao(achados[0][1], p))
    return sugere(h, [opcao(i, p) for _, i in achados[:3]], texto, True)


@sb.request_handler(can_handle_func=intent("AMAZON.YesIntent"))
def sim(h):
    opcoes = h.attributes_manager.session_attributes.get("opcoes")
    return executa(h, opcoes[0]) if opcoes else pergunta(h, PERGUNTA)


@sb.request_handler(can_handle_func=intent("AMAZON.NoIntent"))
def nao(h):
    a = h.attributes_manager.session_attributes
    recusados = a.get("recusados", []) + [[o["tipo"], o["id"]] for o in a.get("opcoes", [])[:1] if "id" in o]
    a["recusados"] = recusados
    resto = a.get("opcoes", [])[1:]
    if resto:
        return sugere(h, resto, a["texto"], a["plano_b"])
    if a.get("plano_b"):
        return tenta_plano_b(h, a["texto"], recusados)
    return fala(h, "Tudo bem. Então não achei.")


@sb.request_handler(can_handle_func=intent(*SERVICOS))
def servico_intent(h):
    servico = h.request_envelope.request.intent.name
    nome, texto = SERVICOS[servico][0], slot(h)
    if not texto:
        return pergunta(h, f"O que você quer ver no {nome}?")
    log.info("tv: pedido %r no %s", texto, nome)
    p = interpreta(texto)
    achou = link_streaming(p["busca"], [servico], p["tipo"])
    if not achou:
        return fala(h, f"Não achei {texto} no {nome}.")
    o = {"label": achou[0], "servico": servico, "link": achou[2]}
    return executa(h, o) if nota(p["busca"], norm(o["label"])) >= PARECIDO else sugere(h, [o], texto, False)


# ---- controle do que está tocando
def controle(*nomes):
    """Handler que recebe também o playerid; sem vídeo tocando, só avisa."""
    def deco(f):
        def handler(h):
            pid = tocando()
            return fala(h, "Não tem nada tocando no Kodi.") if pid is None else f(h, pid)
        sb.request_handler(can_handle_func=intent(*nomes))(handler)
        return f
    return deco


@controle("AMAZON.PauseIntent", "AMAZON.ResumeIntent")
def pausa(h, pid):
    play = intent("AMAZON.ResumeIntent")(h)
    kodi("Player.PlayPause", {"playerid": pid, "play": play})
    return fala(h, "Continuando." if play else "Pausado.")


@controle("PararVideoIntent")
def parar_video(h, pid):
    kodi("Player.Stop", {"playerid": pid})
    return fala(h, "Parei.")


@controle("AMAZON.NextIntent", "AMAZON.PreviousIntent")
def vizinho(h, pid):
    passo = 1 if intent("AMAZON.NextIntent")(h) else -1
    item = kodi("Player.GetItem", {"playerid": pid, "properties": ["tvshowid", "showtitle"]})["item"]
    if item.get("type") != "episode" or item.get("tvshowid", -1) < 0:
        return fala(h, "O que está tocando não é um episódio de série.")
    eps = episodios(item["tvshowid"])
    n = next((n for n, e in enumerate(eps) if e["episodeid"] == item["id"]), None)
    if n is None or not 0 <= n + passo < len(eps):
        return fala(h, "Não tem próximo episódio." if passo > 0 else "Não tem episódio anterior.")
    ep = eps[n + passo]
    em_fundo(tocar_kodi, {"episodeid": ep["episodeid"]})
    return fala(h, f"{item['showtitle']}, temporada {ep['season']}, episódio {ep['episode']}.")


@controle("AvancarIntent", "VoltarIntent")
def pula(h, pid):
    v = slot(h, "minutos")
    minutos = int(v) if v.isdigit() else 1
    sinal = 1 if intent("AvancarIntent")(h) else -1
    kodi("Player.Seek", {"playerid": pid, "value": {"seconds": sinal * minutos * 60}})
    return fala(h, "Pronto.")


def proxima_faixa(faixas, atual, idioma=None):
    """Próxima faixa do idioma; sem idioma, roda entre português e inglês (há vídeo com 45 legendas)."""
    codigos = IDIOMAS.get(idioma) or IDIOMAS["portugues"] | IDIOMAS["ingles"]
    boas = [f["index"] for f in faixas if (f.get("language") or "").lower()[:3].split("-")[0] in codigos
            and not f.get("isforced")]
    if not boas and not idioma:
        boas = [f["index"] for f in faixas]
    return next((i for i in boas if i > atual), boas[0] if boas else None)


@controle("TirarLegendaIntent")
def tirar_legenda(h, pid):
    kodi("Player.SetSubtitle", {"playerid": pid, "subtitle": "off"})
    return fala(h, "Legenda desligada.")


@controle("LegendaIntent", "AudioIntent")
def faixa(h, pid):
    legenda = intent("LegendaIntent")(h)
    lista, atual = ("subtitles", "currentsubtitle") if legenda else ("audiostreams", "currentaudiostream")
    prop = kodi("Player.GetProperties", {"playerid": pid, "properties": [lista, atual, "subtitleenabled"]})
    idioma = norm(slot(h, "idioma"))
    if legenda and not idioma and not prop["subtitleenabled"]:
        kodi("Player.SetSubtitle", {"playerid": pid, "subtitle": "on"})
        return fala(h, "Legenda ligada.")
    idx_atual = (prop[atual] or {}).get("index", -1)
    i = proxima_faixa(prop[lista], idx_atual, idioma)
    if i is None or (i == idx_atual and not legenda):
        return fala(h, f"Este vídeo não tem {'essa legenda' if legenda else 'outro áudio'}.")
    if legenda:
        kodi("Player.SetSubtitle", {"playerid": pid, "subtitle": i, "enable": True})
    else:
        kodi("Player.SetAudioStream", {"playerid": pid, "stream": i})
    lingua = next((f.get("language") or "" for f in prop[lista] if f["index"] == i), "").lower()[:3]
    lingua = next((n for n, c in IDIOMAS.items() if lingua in c), "")
    nome = {"portugues": " em português", "ingles": " em inglês", "espanhol": " em espanhol", "japones": " em japonês"}.get(lingua, "")
    return fala(h, f"{'Legenda' if legenda else 'Áudio'}{nome}.")


@sb.request_handler(can_handle_func=intent("AMAZON.HelpIntent", "AMAZON.FallbackIntent"))
def ajuda(h):
    return pergunta(h, PERGUNTA)


@sb.request_handler(can_handle_func=intent("AMAZON.StopIntent", "AMAZON.CancelIntent", "AMAZON.NavigateHomeIntent"))
def parar(h):
    return fala(h, "Ok.")


@sb.request_handler(can_handle_func=is_request_type("SessionEndedRequest"))
def fim(h):
    return h.response_builder.response


@sb.exception_handler(can_handle_func=lambda h, e: True)
def erro(h, e):
    log.exception("tv: erro no skill: %s", e)
    if isinstance(e, OSError):
        return fala(h, "O Kodi ou a internet não respondeu. Tente de novo.")
    return fala(h, "Deu um erro aqui. Tente de novo.")


webservice = WebserviceSkillHandler(skill=sb.create(), verify_signature=True, verify_timestamp=True)


if __name__ == "__main__":  # teste sem a Alexa, não toca nada: python tv.py "doctor who" [ia|HboIntent]
    import sys
    logging.basicConfig(level=logging.INFO)
    pedido = interpreta(sys.argv[1])
    modo = sys.argv[2] if len(sys.argv) > 2 else ""
    if modo == "ia":
        nomes, titulo = pergunta_gemini(sys.argv[1], biblioteca())
        print([(i["tipo"], i["label"], i["year"]) for i in nomes], repr(titulo))
    elif modo:
        print(link_streaming(pedido["busca"], [modo], pedido["tipo"]))
    else:
        achados = procura(biblioteca(), pedido)
        print("TOCA" if achados and certeza(achados) else "PERGUNTA" if achados else "NADA", pedido)
        for n, i in achados[:3]:
            print(f"  {n:.2f} {i['tipo']} {i['label']} ({i['year']})")
