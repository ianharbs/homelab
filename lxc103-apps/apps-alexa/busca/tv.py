# -*- coding: utf-8 -*-
"""Skill "iHome TV" (pt-BR): séries na TV da sala por voz.

"Alexa, pede pra ihome tv colocar Doctor Who"        -> próximo episódio não visto no Kodi do iHome Player
"Alexa, pede pra ihome tv colocar Andor no Disney"   -> app do serviço na Bravia, aberto na série (link do JustWatch)

POST /tv: pedido assinado pela Amazon (verificado aqui), só o TV_SKILL_ID é aceito.
"""
import html
import json
import logging
import os
import socket
import subprocess
import threading
import time
import unicodedata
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


def norm(s):
    s = unicodedata.normalize("NFKD", s.lower())
    return "".join(c for c in s if c.isalnum() or c == " ").strip()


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


def acha_serie(texto):
    series = kodi("VideoLibrary.GetTVShows", {"properties": ["lastplayed", "originaltitle"]}).get("tvshows", [])
    q = norm(texto)

    def nota(s):
        # "demon slayer" dentro de "Demon Slayer: Kimetsu no Yaiba" vale como achado
        n = max(0.9 if q and norm(t).startswith(q) else SequenceMatcher(None, q, norm(t)).ratio()
                for t in (s["label"], s.get("originaltitle") or s["label"]))
        return n, s.get("lastplayed") or ""  # empate (3 "Doctor Who"): a vista mais recentemente

    melhor = max(series, key=nota, default=None)
    return melhor if melhor and nota(melhor)[0] >= 0.6 else None


def proximo_episodio(tvshowid):
    eps = kodi("VideoLibrary.GetEpisodes", {
        "tvshowid": tvshowid, "properties": ["season", "episode", "playcount"],
        "sort": {"method": "episode"}}).get("episodes", [])
    eps = sorted((e for e in eps if e["season"] > 0), key=lambda e: (e["season"], e["episode"]))
    return next((e for e in eps if not e["playcount"]), eps[0] if eps else None)


# ---------------------------------------------------------------- Bravia (ADB)
def adb(*args):
    subprocess.run(["adb", "connect", TV], capture_output=True, timeout=10)
    r = subprocess.run(["adb", "-s", TV, "shell", *args], capture_output=True, text=True, timeout=15)
    log.info("adb %s -> %s", args[:3], (r.stdout + r.stderr).strip()[:200])


def liga_tv():
    adb("input", "keyevent", "KEYCODE_WAKEUP")


def tocar_kodi(ep):
    liga_tv()
    adb("am", "start", "-a", "android.intent.action.VIEW", "-d",
        f"'content://android.media.tv/passthrough/{HDMI_KODI}'")
    kodi("Player.Open", {"item": {"episodeid": ep["episodeid"]}, "options": {"resume": True}})


# ---------------------------------------------------------------- streaming (JustWatch)
JW = ('query($q:String!){popularTitles(country:BR,first:5,filter:{searchQuery:$q,objectTypes:[SHOW]})'
      '{edges{node{content(country:BR,language:"pt"){title} offers(country:BR,platform:WEB)'
      '{monetizationType package{technicalName} standardWebURL}}}}}')


def link_streaming(texto, pacotes):
    """(título, link) da 1ª série da busca que está no serviço, ou None."""
    # shortcut: API GraphQL não oficial do JustWatch; se mudar, a parte de streaming para (o Kodi não depende dela)
    req = urllib.request.Request("https://apis.justwatch.com/graphql",
                                 data=json.dumps({"query": JW, "variables": {"q": texto}}).encode(),
                                 headers={"Content-Type": "application/json", "User-Agent": "ihome-tv/1"})
    with urllib.request.urlopen(req, timeout=5) as r:
        edges = json.load(r)["data"]["popularTitles"]["edges"]
    for e in edges:
        for o in e["node"]["offers"]:
            if o["package"]["technicalName"] in pacotes and o["monetizationType"] in ("FLATRATE", "FREE", "ADS"):
                return e["node"]["content"]["title"], html.unescape(o["standardWebURL"])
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
PERGUNTA = "Qual série? Pode falar o nome, e o serviço se for HBO, Disney, Paramount ou Prime."


def fala(h, texto):
    return h.response_builder.speak(texto).set_should_end_session(True).response


def slot(h):
    s = (h.request_envelope.request.intent.slots or {}).get("serie")
    return ((s.value if s else "") or "").strip()


@sb.request_handler(can_handle_func=is_request_type("LaunchRequest"))
def launch(h):
    return h.response_builder.speak(PERGUNTA).ask("Qual série?").response


@sb.request_handler(can_handle_func=is_intent_name("KodiIntent"))
def kodi_intent(h):
    texto = slot(h)
    if not texto:
        return h.response_builder.speak(PERGUNTA).ask("Qual série?").response
    serie = acha_serie(texto)
    if not serie:
        return fala(h, f"Não achei {texto} na biblioteca.")
    ep = proximo_episodio(serie["tvshowid"])
    if not ep:
        return fala(h, f"{serie['label']} não tem episódios.")
    em_fundo(tocar_kodi, ep)
    return fala(h, f"Colocando {serie['label']}, temporada {ep['season']}, episódio {ep['episode']}.")


@sb.request_handler(can_handle_func=lambda h: getattr(h.request_envelope.request, "intent", None) is not None
                    and h.request_envelope.request.intent.name in SERVICOS)
def servico_intent(h):
    nome, pacote, tecnicos, ok = SERVICOS[h.request_envelope.request.intent.name]
    texto = slot(h)
    if not texto:
        return h.response_builder.speak(f"Qual série no {nome}?").ask("Qual série?").response
    achou = link_streaming(texto, tecnicos)
    if not achou:
        return fala(h, f"Não achei {texto} no {nome}.")
    em_fundo(abrir_app, pacote, achou[1], ok)
    return fala(h, f"Abrindo {achou[0]} no {nome}.")


@sb.request_handler(can_handle_func=lambda h: is_intent_name("AMAZON.HelpIntent")(h) or is_intent_name("AMAZON.FallbackIntent")(h))
def ajuda(h):
    return h.response_builder.speak(PERGUNTA).ask("Qual série?").response


@sb.request_handler(can_handle_func=lambda h: is_intent_name("AMAZON.StopIntent")(h) or is_intent_name("AMAZON.CancelIntent")(h))
def parar(h):
    return fala(h, "Ok.")


@sb.request_handler(can_handle_func=is_request_type("SessionEndedRequest"))
def fim(h):
    return h.response_builder.response


@sb.exception_handler(can_handle_func=lambda h, e: True)
def erro(h, e):
    log.exception("tv: erro no skill: %s", e)
    return fala(h, "Deu um erro aqui. Tente de novo.")


webservice = WebserviceSkillHandler(skill=sb.create(), verify_signature=True, verify_timestamp=True)


if __name__ == "__main__":  # teste sem a Alexa: python tv.py "doctor who" [HboIntent]
    import sys
    logging.basicConfig(level=logging.INFO)
    if len(sys.argv) > 2:
        print(link_streaming(sys.argv[1], SERVICOS[sys.argv[2]][2]))
    else:
        s = acha_serie(sys.argv[1])
        print(s, s and proximo_episodio(s["tvshowid"]))
