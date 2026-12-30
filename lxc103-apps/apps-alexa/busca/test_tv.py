"""python test_tv.py — busca e conversa sim/não, sem Kodi, TV nem internet."""
import tv
from ask_sdk_model import RequestEnvelope
from ask_sdk_core.serialize import DefaultSerializer


def item(tipo, id_, label, year, pendente=True, visto=""):
    return {"tipo": tipo, "id": id_, "label": label, "year": year, "pendente": pendente, "lastplayed": visto}


BIB = [item("filme", 1, "Suzane von Richthofen: O Que o Tempo Não Apaga", 2026),
       item("serie", 2, "Doctor Who", 1963, True, "2026-11-12"), item("serie", 3, "Doctor Who", 2005, False, "2026-12-05"),
       item("serie", 4, "Doctor Who", 2024, False, "2026-12-20"),
       item("serie", 5, "Demon Slayer: Kimetsu no Yaiba", 2019), item("filme", 6, "Toy Story 3", 2010),
       item("filme", 7, "Pânico", 1996), item("filme", 8, "Pânico", 2022),
       item("filme", 9, "De Volta para o Futuro", 1985), item("filme", 10, "Lilo & Stitch", 2002)]
EPS = [{"season": 1, "episode": n, "playcount": n < 3, "episodeid": n} for n in (1, 2, 3, 4)]


def busca(texto):
    a = tv.procura(BIB, tv.interpreta(texto))
    return (a[0][1]["id"], tv.certeza(a)) if a else None


assert busca("o filme da suzanne von richtofen na tv") == (1, False)  # parecido: pergunta
assert busca("doctor who") == (2, True)            # empate: a que tem episódio pendente
assert busca("doctor who de 2005") == (3, True)
assert busca("demon slayer") == (5, True)
assert busca("toy story 2") == (6, False)          # número diferente nunca toca direto
assert busca("panico")[1] is False                 # dois filmes iguais: pergunta
assert busca("panico de 1996") == (7, True)
assert busca("o filme de volta para o futuro") == (9, True)
assert busca("xuxa contra o baixo astral") is None
p = tv.interpreta("a segunda coisa")
assert p["temporada"] is None
p = tv.interpreta("temporada dois episódio 3 de doctor who")
assert (p["busca"], p["temporada"], p["episodio"]) == ("doctor who", 2, 3), p
assert tv.escolhe_episodio(EPS)["episode"] == 3 and tv.escolhe_episodio(EPS, 1, 1)["episode"] == 1
assert tv.escolhe_episodio(EPS, 9) is None

F = [{"index": 0, "language": "pt", "isforced": True}, {"index": 1, "language": "pt"}, {"index": 2, "language": "ar"},
     {"index": 3, "language": "eng"}]
assert [tv.proxima_faixa(F, 1), tv.proxima_faixa(F, 3), tv.proxima_faixa(F, 1, "ingles"), tv.proxima_faixa(F, 1, "japones")] == [3, 1, 3, None]

# conversa inteira, pelo mesmo caminho da Alexa
feito, chamadas = [], []
tv.biblioteca = lambda: BIB
tv.episodios = lambda _id: EPS
tv.em_fundo = lambda f, *a: feito.append((f.__name__, *a))
tv.pergunta_gemini = lambda t, itens: ([BIB[0]] if "matou os pais" in t else [], "Título Certo")
tv.link_streaming = lambda t, s, tipo=None: ("Título Certo", "HboIntent", "https://x")
estado = {"tocando": 1, "item": {"type": "episode", "id": 3, "tvshowid": 2, "showtitle": "Doctor Who"}}


def kodi_falso(metodo, params=None):
    chamadas.append((metodo, params))
    return {"Player.GetActivePlayers": [{"playerid": 1, "type": "video"}] if estado["tocando"] else [],
            "Player.GetItem": {"item": estado["item"]},
            "Player.GetProperties": {"subtitles": F, "currentsubtitle": F[1], "subtitleenabled": True, "audiostreams": F[1:2], "currentaudiostream": F[1]}
            }.get(metodo, "OK")


tv.kodi = kodi_falso
skill, sessao = tv.sb.create(), {}


def diz(intent, **slots):
    req = {"type": "IntentRequest", "requestId": "r", "timestamp": "2026-12-30T12:00:00Z", "locale": "pt-BR",
           "intent": {"name": intent, "slots": {k: {"name": k, "value": v} for k, v in slots.items()}}}
    aplic = {"applicationId": tv.sb.skill_id or "x"}
    env = {"version": "1.0", "session": {"new": False, "sessionId": "s", "application": aplic, "user": {"userId": "u"},
                                         "attributes": dict(sessao)},
           "context": {"System": {"application": aplic, "user": {"userId": "u"}, "device": {"deviceId": "d", "supportedInterfaces": {}},
                                  "apiEndpoint": "https://x", "apiAccessToken": "x"}}, "request": req}
    r = skill.invoke(DefaultSerializer().deserialize(__import__("json").dumps(env), RequestEnvelope), None)
    sessao.clear()
    if not r.response.should_end_session:
        sessao.update(r.session_attributes or {})
    return r.response.output_speech.ssml


assert "Você se referiu ao filme Suzane von Richthofen: O Que o Tempo Não Apaga, de 2026?" in diz("KodiIntent", serie="o filme da suzanne von richtofen")
assert "Colocando Suzane" in diz("AMAZON.YesIntent") and feito.pop() == ("tocar_kodi", {"movieid": 1})
assert "temporada 1, episódio 3" in diz("KodiIntent", serie="doctor who") and feito.pop() == ("tocar_kodi", {"episodeid": 3})
assert "Lilo &amp; Stitch" in diz("KodiIntent", serie="lilo stitch")  # & cru quebra a fala
sessao.clear()
assert "Suzane" in diz("KodiIntent", serie="aquele da menina que matou os pais")
sessao.clear(); feito.clear()
assert "Toy Story 3" in diz("KodiIntent", serie="toy story 2")
assert "Achei Título Certo no HBO Max" in diz("AMAZON.NoIntent")
assert "Abrindo" in diz("AMAZON.YesIntent") and feito.pop()[0] == "abrir_app"
assert "episódio 4" in diz("AMAZON.NextIntent") and feito.pop() == ("tocar_kodi", {"episodeid": 4})
assert "episódio 2" in diz("AMAZON.PreviousIntent")
diz("AMAZON.PauseIntent"); assert chamadas[-1] == ("Player.PlayPause", {"playerid": 1, "play": False})
diz("VoltarIntent", minutos="2"); assert chamadas[-1] == ("Player.Seek", {"playerid": 1, "value": {"seconds": -120}})
assert "inglês" in diz("LegendaIntent") and chamadas[-1][1]["subtitle"] == 3
assert "não tem outro áudio" in diz("AudioIntent")
estado["tocando"] = 0
assert "nada tocando" in diz("AMAZON.PauseIntent")

# skill de vídeo
import video


def manda(ns, nome, **payload):
    r = video.trata({"directive": {"header": {"namespace": ns, "name": nome, "correlationToken": "c"}, "payload": payload}})
    return r["event"]["header"]["name"], r["event"]["payload"]


feito.clear()
RVP = "Alexa.RemoteVideoPlayer"
assert manda("Alexa.Discovery", "Discover")[1]["endpoints"][0]["friendlyName"] == "TV"
assert manda(RVP, "SearchAndPlay", searchText=[{"transcribed": "filme suzanne von richtofen"}])[0] == "Response"
assert feito.pop() == ("tocar_kodi", {"movieid": 1})
assert manda(RVP, "SearchAndPlay", entities=[{"type": "Video", "value": "Doctor Who"}])[0] == "Response"
assert feito.pop() == ("tocar_kodi", {"episodeid": 3})
assert manda(RVP, "SearchAndPlay", searchText={"transcribed": "xuxa contra o baixo astral"})[1]["type"] == "INVALID_VALUE" and not feito
assert manda("Alexa.PlaybackController", "Pause")[0] == "ErrorResponse"  # nada tocando
estado["tocando"] = 1
assert manda("Alexa.PlaybackController", "Pause")[0] == "Response" and chamadas[-1][1]["play"] is False
print("ok")
