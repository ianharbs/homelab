# -*- coding: utf-8 -*-
"""Skill "servidor" (pt-BR): a música do Navidrome por conversa, tocando na própria Echo (AudioPlayer).

"Alexa, pede pro servidor tocar Daft Punk"        -> toca
"... tocar o álbum ten do pearl jam"              -> álbum
"... tocar aquela do queen que bate palma"        -> Gemini adivinha a música, a skill sugere e espera sim/não
"Alexa, próxima" / "pausar" / "continuar"         -> durante a música, sem falar o nome

POST /servidor: pedido assinado pela Amazon, só o SERVIDOR_SKILL_ID é aceito. Fila e áudio são os de music.py.
"""
import heapq
import logging
import os
import re
import time

from ask_sdk_core.skill_builder import SkillBuilder
from ask_sdk_core.utils import is_request_type
from ask_sdk_model.interfaces.audioplayer import (AudioItem, AudioItemMetadata, PlayBehavior, PlayDirective,
                                                  StopDirective, Stream)
from ask_sdk_model.interfaces.display import Image, ImageInstance
from ask_sdk_webservice_support.webservice_handler import WebserviceSkillHandler

import music
import tv
from tv import DIRETO, PARECIDO, fala, intent, norm, pergunta, slot

log = logging.getLogger("servidor")

ORDEM = {"artist": 3, "album": 2, "track": 1, "playlist": 0}  # mesmo nome: o artista ganha do álbum, que ganha da faixa
QUAL = {"artist": "ao artista", "album": "ao álbum", "track": "à música", "playlist": "à playlist"}
TIPOS = [("artist", r"musicas (?=d[aeo]s? )|banda|artista|cantora|cantor|grupo|dupla"), ("album", "album|disco|cd"),
         ("track", "musica|cancao|faixa"), ("playlist", "playlist|lista")]
QUALQUER = re.compile(r"((uma|a|umas|as|minhas?) )?(musicas?|qualquer (coisa|musica)|biblioteca)( (aleatorias?|qualquer|da biblioteca))?")
NUM_EN = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split()


# ---------------------------------------------------------------- biblioteca em memória
def pedacos(s):
    s = f" {s} "
    return {s[i:i + 3] for i in range(len(s) - 2)}


def _item(tipo, id_, nome, artista=""):
    n, a = norm(nome), norm(artista)
    return {"tipo": tipo, "id": id_, "nome": nome, "artista": artista, "n": n, "a": a, "p": pedacos(f"{n} {a}")}


def carrega():
    itens = [_item("artist", a["id"], a["name"]) for i in music.nd("getArtists")["artists"].get("index", [])
             for a in i.get("artist", [])]
    r = music.nd("search3", query="", artistCount=0, albumCount=100000, songCount=100000)["searchResult3"]
    itens += [_item("album", a["id"], a["name"], a.get("artist") or "") for a in r.get("album", [])]
    itens += [_item("track", s["id"], s["title"], s.get("artist") or "") for s in r.get("song", [])]
    itens += [_item("playlist", p["id"], p["name"]) for p in music.nd("getPlaylists")["playlists"].get("playlist", [])]
    unicos = {}  # a mesma faixa em vários álbuns conta uma vez
    for i in itens:
        if i["n"]:
            unicos.setdefault((i["tipo"], i["n"], i["a"]), i)
    return list(unicos.values())


_BIB = []


def biblioteca():
    global _BIB
    if not _BIB:
        _BIB = carrega()
    return _BIB


def aquece():
    """Thread do app.py: carregar leva ~8 s, o limite da Alexa; por isso fica pronto antes do 1º pedido."""
    global _BIB
    while True:
        try:
            _BIB = carrega()
            log.info("biblioteca: %d itens", len(_BIB))
        except Exception:
            log.exception("servidor: falha ao carregar a biblioteca")
        time.sleep(3600 if _BIB else 60)


# ---------------------------------------------------------------- busca
def interpreta(texto):
    """'o álbum ten do pearl jam no servidor' -> ('album', 'ten do pearl jam')"""
    t = re.sub(r" n[ao] (meu )?(servidor|echo|alexa)$", "", norm(texto))
    t = re.sub(r"^(algo|alguma coisa|um pouco|som) d[aeo]s? ", "", t)
    if QUALQUER.fullmatch(t):
        return "random", ""
    for tipo, palavras in TIPOS:
        m = re.match(rf"(?:(?:o|a|as|um|uma) )?(?:{palavras}) ?(.+)", t)
        if m and f" {t} ".find(f" {m[1]} ") > 0:  # palavra inteira: "discoteca" não é "disco"
            return tipo, m[1]
    return None, t


def _variantes(q):
    qs = {q, re.sub(r"^((o|a|os|as|d[aeo]s?) )+", "", q)}
    # a Alexa escreve "o álbum ten" como "10"
    qs |= {re.sub(r"\b\d{1,2}\b", lambda m: NUM_EN[int(m[0])] if int(m[0]) < len(NUM_EN) else m[0], x) for x in qs}
    return qs - {""}


def _sem_de(s):
    return re.sub(r"\b(d[aeo]s?|e|the) ", "", s)


def nota(qs, i):
    n = max(tv.nota(q, x) for q in qs for x in {i["n"], i["n"].removeprefix("the ")})
    if i["a"]:
        n = max([n] + [tv.nota(_sem_de(q), _sem_de(x)) for q in qs for x in (f"{i['n']} {i['a']}", f"{i['a']} {i['n']}")
                       if len(q) > len(i["n"]) + 2])
    return n


def procura(itens, texto):
    """[(nota, item)] parecidos com o pedido, melhores primeiro."""
    tipo, q = interpreta(texto)
    qs = _variantes(q)
    alvo = set().union(*map(pedacos, qs))
    for so_tipo in (tipo, None) if tipo else (None,):  # "a música da Adele" não é faixa: tenta sem o tipo
        # shortcut: só os 80 com mais trechos em comum passam pela comparação lenta; aumentar se faltar achado óbvio
        perto = heapq.nlargest(80, (i for i in itens if so_tipo in (None, i["tipo"])),
                               key=lambda i: len(alvo & i["p"]) / (len(i["p"]) + len(alvo)))
        achados = [(n, i) for n, i in ((nota(qs, i), i) for i in perto) if n >= PARECIDO]
        if achados:
            return sorted(achados, key=lambda x: (x[0], ORDEM[x[1]["tipo"]]), reverse=True)
    return []


def certeza(achados):
    """Dúvida de verdade: mesma nota, mesmo tipo, outro artista (duas músicas chamadas "Hurt")."""
    (n, a), *resto = achados
    return n >= DIRETO and not any(m == n and i["tipo"] == a["tipo"] for m, i in resto)


def adivinha(texto, itens):
    """O Gemini diz quais músicas podem ser; só voltam as que existem na biblioteca. Não recebe a biblioteca."""
    d = tv.gemini("Uma pessoa no Brasil pediu música por voz; a transcrição pode ter erros ou ser só uma descrição ou um "
                  f"trecho da letra.\nPedido: {texto!r}\n\npalpites: até 5 músicas, álbuns ou artistas que ela provavelmente "
                  "quer, do mais provável ao menos. nome: o título oficial (ou o nome do artista); artista: de quem é.",
                  {"type": "OBJECT", "required": ["palpites"], "properties": {"palpites": {"type": "ARRAY", "items": {
                      "type": "OBJECT", "required": ["tipo", "nome", "artista"], "properties": {
                          "tipo": {"type": "STRING", "enum": ["track", "album", "artist"]},
                          "nome": {"type": "STRING"}, "artista": {"type": "STRING"}}}}}})
    achados = []
    for p in d["palpites"]:
        n, a = norm(p["nome"]), norm(p["artista"])
        achados += [i for i in itens if i["tipo"] == p["tipo"] and i["n"] == n
                    and (i["tipo"] == "artist" or tv.nota(a, i["a"]) >= PARECIDO)][:1]
    return achados[:3]


# ---------------------------------------------------------------- tocar
sb = SkillBuilder()
sb.skill_id = os.environ.get("SERVIDOR_SKILL_ID") or "falta-configurar"
PERGUNTA = "O que você quer ouvir? Fale tocar e o nome do artista, do álbum ou da música."


def toca(h, token, inicio_ms=0, depois_de=None):
    """Manda a Echo tocar a posição "fila:n"; depois_de = token atual, para emendar sem cortar."""
    fila_id, _, n = token.rpartition(":")
    s = music.FILAS[fila_id]["songs"][int(n)]
    arte = music.link("art", s["coverArt"])[0] if s.get("coverArt") else None
    imagem = Image(sources=[ImageInstance(url=arte)]) if arte else None
    h.response_builder.add_directive(PlayDirective(
        play_behavior=PlayBehavior.ENQUEUE if depois_de else PlayBehavior.REPLACE_ALL,
        audio_item=AudioItem(
            stream=Stream(token=token, url=music.link("stream", s["id"])[0], offset_in_milliseconds=inicio_ms,
                          expected_previous_token=depois_de),
            metadata=AudioItemMetadata(title=s.get("title"), subtitle=s.get("artist"), art=imagem))))


def vizinha(token, passo):
    """Token da faixa seguinte/anterior, ou None se a fila acabou ou se perdeu num reinício."""
    fila_id, _, n = (token or "").rpartition(":")
    if fila_id not in music.FILAS or not 0 <= int(n) + passo < len(music.FILAS[fila_id]["songs"]):
        return None
    return f"{fila_id}:{int(n) + passo}"


def atual(h):
    a = h.request_envelope.context.audio_player
    return (a.token, a.offset_in_milliseconds or 0) if a and a.token else (None, 0)


def nome_de(o):
    return f"{o['nome']}, de {o['artista']}" if o["artista"] else o["nome"]


def executa(h, o):
    songs = music.musicas(o["tipo"], o["id"])
    if not songs:
        return fala(h, f"{o['nome']} está sem músicas.")
    toca(h, f"{music.nova_fila(songs)}:0")
    return fala(h, "Tocando músicas da sua biblioteca." if o["tipo"] == "random" else f"Tocando {nome_de(o)}.")


def opcao(i):
    return {k: i[k] for k in ("tipo", "id", "nome", "artista")}


def sugere(h, opcoes, texto, plano_b):
    h.attributes_manager.session_attributes.update(opcoes=opcoes, texto=texto, plano_b=plano_b)
    return pergunta(h, f"Você se referiu {QUAL[opcoes[0]['tipo']]} {nome_de(opcoes[0])}?", "É esse?")


def tenta_plano_b(h, texto, recusados=()):
    try:
        achados = [i for i in adivinha(texto, biblioteca()) if i["id"] not in recusados]
        if achados:
            return sugere(h, [opcao(i) for i in achados], texto, False)
    except Exception:
        log.exception("servidor: Gemini falhou")
    return fala(h, f"Não achei {texto} na sua biblioteca.")


@sb.request_handler(can_handle_func=is_request_type("LaunchRequest"))
def launch(h):
    return pergunta(h, PERGUNTA, "O que você quer ouvir?")


@sb.request_handler(can_handle_func=intent("TocarIntent"))
def tocar_intent(h):
    texto = slot(h, "busca")
    if not texto:
        return launch(h)
    log.info("servidor: pedido %r", texto)
    if interpreta(texto)[0] == "random":
        return aleatorio(h)
    achados = procura(biblioteca(), texto)
    if not achados:
        return tenta_plano_b(h, texto)
    if certeza(achados):
        return executa(h, opcao(achados[0][1]))
    return sugere(h, [opcao(i) for _, i in achados[:3]], texto, True)


@sb.request_handler(can_handle_func=intent("AleatorioIntent"))
def aleatorio(h):
    return executa(h, {"tipo": "random", "id": "-", "nome": "Sua biblioteca", "artista": ""})


@sb.request_handler(can_handle_func=intent("AMAZON.YesIntent"))
def sim(h):
    opcoes = h.attributes_manager.session_attributes.get("opcoes")
    return executa(h, opcoes[0]) if opcoes else launch(h)


@sb.request_handler(can_handle_func=intent("AMAZON.NoIntent"))
def nao(h):
    a = h.attributes_manager.session_attributes
    a["recusados"] = a.get("recusados", []) + [o["id"] for o in a.get("opcoes", [])[:1]]
    resto = a.get("opcoes", [])[1:]
    if resto:
        return sugere(h, resto, a["texto"], a["plano_b"])
    if a.get("plano_b"):
        return tenta_plano_b(h, a["texto"], a["recusados"])
    return fala(h, "Tudo bem. Então não achei.")


# ---- controles: por voz (Alexa, próxima) e pelos botões da tela
@sb.request_handler(can_handle_func=lambda h: intent("AMAZON.NextIntent", "AMAZON.PreviousIntent")(h)
                    or is_request_type("PlaybackController.NextCommandIssued")(h)
                    or is_request_type("PlaybackController.PreviousCommandIssued")(h))
def pula(h):
    voz = is_request_type("IntentRequest")(h)
    passo = 1 if intent("AMAZON.NextIntent")(h) or is_request_type("PlaybackController.NextCommandIssued")(h) else -1
    token = vizinha(atual(h)[0], passo)
    if token:
        toca(h, token)
    elif voz:
        return fala(h, "Não tem mais música nessa fila.")
    return h.response_builder.set_should_end_session(True).response if voz else h.response_builder.response


@sb.request_handler(can_handle_func=lambda h: intent("AMAZON.PauseIntent", "AMAZON.StopIntent", "AMAZON.CancelIntent",
                                                     "AMAZON.NavigateHomeIntent")(h)
                    or is_request_type("PlaybackController.PauseCommandIssued")(h))
def pausa(h):
    return h.response_builder.add_directive(StopDirective()).response


@sb.request_handler(can_handle_func=lambda h: intent("AMAZON.ResumeIntent")(h)
                    or is_request_type("PlaybackController.PlayCommandIssued")(h))
def continua(h):
    token, ms = atual(h)
    if vizinha(token, 0):
        toca(h, token, ms)
        return h.response_builder.response
    return fala(h, "Não tem música pausada.") if is_request_type("IntentRequest")(h) else h.response_builder.response


@sb.request_handler(can_handle_func=is_request_type("AudioPlayer.PlaybackNearlyFinished"))
def emenda(h):
    token = h.request_envelope.request.token
    proxima = vizinha(token, 1)
    if proxima:
        toca(h, proxima, depois_de=token)
    return h.response_builder.response


@sb.request_handler(can_handle_func=is_request_type("AudioPlayer.PlaybackFailed"))
def falhou(h):
    log.warning("servidor: a Echo não tocou %s: %s", h.request_envelope.request.token, h.request_envelope.request.error)
    return h.response_builder.response


@sb.request_handler(can_handle_func=intent("AMAZON.HelpIntent", "AMAZON.FallbackIntent"))
def ajuda(h):
    return launch(h)


@sb.request_handler(can_handle_func=lambda h: not is_request_type("IntentRequest")(h))
def outros(h):  # início/fim de faixa, fim de sessão: só precisam de resposta vazia
    return h.response_builder.response


@sb.exception_handler(can_handle_func=lambda h, e: True)
def erro(h, e):
    log.exception("servidor: erro no skill: %s", e)
    if not is_request_type("IntentRequest")(h):
        return h.response_builder.response  # evento do player não aceita fala
    return fala(h, "O servidor de música não respondeu. Tente de novo." if isinstance(e, OSError) else "Deu um erro aqui. Tente de novo.")


webservice = WebserviceSkillHandler(skill=sb.create(), verify_signature=True, verify_timestamp=True)
