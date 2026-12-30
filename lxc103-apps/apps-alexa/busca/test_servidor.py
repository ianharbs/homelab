"""python test_servidor.py — busca, conversa e fila da skill "servidor", sem Navidrome nem internet."""
import json
import os
os.environ["SERVIDOR_SKILL_ID"] = "x"
import music
import servidor as s
from ask_sdk_core.serialize import DefaultSerializer
from ask_sdk_model import RequestEnvelope

music.SECRET = "x"
BIB = [s._item("artist", "a1", "Legião Urbana"), s._item("album", "b1", "Legião Urbana", "Legião Urbana"),
       s._item("album", "b2", "Ten", "Pearl Jam"), s._item("artist", "a2", "Pearl Jam"),
       s._item("track", "t1", "Faroeste Caboclo", "Legião Urbana"), s._item("track", "t2", "Hurt", "Johnny Cash"),
       s._item("track", "t3", "Hurt", "Nine Inch Nails"), s._item("artist", "a3", "The Beatles"),
       s._item("track", "t4", "We Will Rock You", "Queen"), s._item("artist", "a4", "Discoteca"),
       s._item("playlist", "p1", "Your Weekly Mix")]


def busca(t):
    a = s.procura(BIB, t)
    return (a[0][1]["id"], s.certeza(a)) if a else None


for texto, quer in {"legião urbana": ("a1", True), "o álbum legião urbana": ("b1", True), "o álbum 10 do pearl jam": ("b2", True),
                    "músicas da legião urbana": ("a1", True), "faroeste caboclo de legião urbana": ("t1", True),
                    "beatles": ("a3", True), "a banda discoteca": ("a4", True), "discoteca": ("a4", True),
                    "hurt do johnny cash": ("t2", True), "a playlist your weekly mix no servidor": ("p1", True),
                    "xuxa só para baixinhos": None}.items():
    assert busca(texto) == quer, (texto, busca(texto))
assert busca("hurt")[1] is False and busca("perl jem") == ("a2", False)
assert s.interpreta("qualquer coisa")[0] == s.interpreta("músicas aleatórias")[0] == "random"

s._BIB = BIB
music.musicas = lambda tipo, id_: [{"id": f"{id_}-{n}", "title": f"faixa {n}", "artist": "x"} for n in range(3)]
s.adivinha = lambda t, itens: [BIB[8]] if "palma" in t else []
skill, sessao, tocador = s.sb.create(), {}, {}


def pede(tipo, nome=None, **slots):
    req = {"type": tipo, "requestId": "r", "timestamp": "2026-12-30T12:00:00Z", "locale": "pt-BR"}
    if nome:
        req["intent"] = {"name": nome, "slots": {k: {"name": k, "value": v} for k, v in slots.items()}}
    if tipo.startswith("AudioPlayer"):
        req.update(token=tocador["token"], offsetInMilliseconds=1)
    ap = {"applicationId": "x"}
    env = {"version": "1.0", "session": {"new": False, "sessionId": "s", "application": ap, "user": {"userId": "u"}, "attributes": dict(sessao)},
           "context": {"System": {"application": ap, "user": {"userId": "u"}, "device": {"deviceId": "d", "supportedInterfaces": {}},
                                  "apiEndpoint": "https://x", "apiAccessToken": "x"},
                       "AudioPlayer": {"playerActivity": "PLAYING", **tocador}}, "request": req}
    r = skill.invoke(DefaultSerializer().deserialize(json.dumps(env), RequestEnvelope), None)
    r = DefaultSerializer().serialize(r)
    sessao.clear()
    sessao.update(r.get("sessionAttributes") or {} if r["response"].get("shouldEndSession") is False else {})
    d = (r["response"].get("directives") or [{}])[0]
    return (r["response"].get("outputSpeech") or {}).get("ssml", ""), d


f, d = pede("IntentRequest", "TocarIntent", busca="legião urbana")
assert "Tocando Legião Urbana" in f and d["type"] == "AudioPlayer.Play" and d["playBehavior"] == "REPLACE_ALL"
st = d["audioItem"]["stream"]
assert "/music/stream/a1-0?" in st["url"]
tocador.update(token=st["token"], offsetInMilliseconds=4200)
f, d = pede("AudioPlayer.PlaybackNearlyFinished")
assert not f and d["playBehavior"] == "ENQUEUE" and d["audioItem"]["stream"]["expectedPreviousToken"] == tocador["token"]
assert "/a1-1?" in d["audioItem"]["stream"]["url"]
assert pede("IntentRequest", "AMAZON.PauseIntent")[1]["type"] == "AudioPlayer.Stop"
assert pede("IntentRequest", "AMAZON.ResumeIntent")[1]["audioItem"]["stream"]["offsetInMilliseconds"] == 4200
assert "/a1-1?" in pede("IntentRequest", "AMAZON.NextIntent")[1]["audioItem"]["stream"]["url"]
assert "Não tem mais" in pede("IntentRequest", "AMAZON.PreviousIntent")[0]
assert pede("AudioPlayer.PlaybackStarted") == ("", {})
assert "à música Hurt, de" in pede("IntentRequest", "TocarIntent", busca="hurt")[0]
assert "à música Hurt, de" in pede("IntentRequest", "AMAZON.NoIntent")[0]
assert "Tocando Hurt" in pede("IntentRequest", "AMAZON.YesIntent")[0]
assert "We Will Rock You, de Queen?" in pede("IntentRequest", "TocarIntent", busca="aquela que bate palma")[0]
assert "Tocando" in pede("IntentRequest", "AMAZON.YesIntent")[0]
tocador.update(token="perdida:0")  # reinício do container
assert "Não tem música pausada" in pede("IntentRequest", "AMAZON.ResumeIntent")[0]
print("ok")
