# -*- coding: utf-8 -*-
"""Skill de vídeo "iHome Video" (pt-BR): a TV da sala como aparelho da Alexa.

"Alexa, reproduzir Doctor Who na TV" -> Lambda iHomeVideo -> POST /video -> Kodi do iHome Player.
Este tipo de skill não conversa: toca o mais parecido, sem perguntar. Para sugestão com sim/não, a skill é a de tv.py.
"""
import logging
import uuid

import tv

log = logging.getLogger("video")
ENDPOINT = "ihome-player"


def _cap(interface, versao="3", **extra):
    return {"type": "AlexaInterface", "interface": interface, "version": versao, **extra}


APARELHO = {
    "endpointId": ENDPOINT, "manufacturerName": "iHome", "friendlyName": "TV",
    "description": "Kodi do iHome Player na TV da sala", "displayCategories": ["TV"],
    "capabilities": [
        _cap("Alexa"),
        _cap("Alexa.RemoteVideoPlayer", "3.1", properties={}, configurations={
            "operations": ["SearchAndPlay", "SearchAndDisplayResults"],
            "catalogs": [{"type": "VIDEO_PUBLIC_CATALOG_IDENTIFIER", "sourceId": "imdb"}]}),
        _cap("Alexa.PlaybackController", properties={}, supportedOperations=["Play", "Pause", "Stop"]),
    ]}


def _evento(namespace, nome, payload, h=None):
    cab = {"namespace": namespace, "name": nome, "messageId": str(uuid.uuid4()), "payloadVersion": "3"}
    if h and h.get("correlationToken"):
        cab["correlationToken"] = h["correlationToken"]
    ev = {"header": cab, "payload": payload}
    if namespace == "Alexa":
        ev["endpoint"] = {"endpointId": ENDPOINT}
    return {"event": ev}


def erro(tipo="INTERNAL_ERROR", msg="", h=None):
    return _evento("Alexa", "ErrorResponse", {"type": tipo, "message": msg or tipo}, h)


def pedidos(payload):
    """Textos a procurar: o que a pessoa falou e, depois, os títulos que a Alexa reconheceu."""
    falado = payload.get("searchText") or []
    falado = falado if isinstance(falado, list) else [falado]  # a documentação mostra dos dois jeitos
    textos = [x.get("transcribed") for x in falado]
    textos += [e.get("value") for e in payload.get("entities") or [] if e.get("type") in ("Video", "Franchise")]
    return [t for t in textos if t]


def escolhe(textos):
    """O que tocar ({"movieid"} ou {"episodeid"}), ou None."""
    itens = tv.biblioteca()
    for texto in textos:
        p = tv.interpreta(texto)
        achados = tv.procura(itens, p)
        if achados:
            item = achados[0][1]
            break
    else:
        if not textos:
            return None
        p = tv.interpreta(textos[0])
        try:
            item = next(iter(tv.pergunta_gemini(textos[0], itens)[0]), None)
        except Exception:
            log.exception("video: Gemini falhou")
            item = None
        if not item:
            return None
    log.info("video: %r -> %s (%s)", textos, item["label"], item["year"])
    if item["tipo"] == "filme":
        return {"movieid": item["id"]}
    ep = tv.escolhe_episodio(tv.episodios(item["id"]), p["temporada"], p["episodio"])
    return ep and {"episodeid": ep["episodeid"]}


def trata(diretiva):
    d = diretiva["directive"]
    h, payload = d["header"], d.get("payload") or {}
    ns, nome = h["namespace"], h["name"]
    if ns == "Alexa.Discovery":
        return _evento("Alexa.Discovery", "Discover.Response", {"endpoints": [APARELHO]})
    if ns == "Alexa.Authorization":
        return _evento("Alexa.Authorization", "AcceptGrant.Response", {})
    try:
        if ns == "Alexa.RemoteVideoPlayer":
            log.info("video: %s %s", nome, {k: payload.get(k) for k in ("searchText", "entities")})
            alvo = escolhe(pedidos(payload))
            if not alvo:
                return erro("INVALID_VALUE", "título não encontrado", h)
            tv.em_fundo(tv.tocar_kodi, alvo)
            return _evento("Alexa", "Response", {}, h)
        if ns == "Alexa.PlaybackController" and nome in ("Play", "Pause", "Stop"):
            pid = tv.tocando()
            if pid is None:
                return erro("INVALID_VALUE", "nada tocando", h)
            if nome == "Stop":
                tv.kodi("Player.Stop", {"playerid": pid})
            else:
                tv.kodi("Player.PlayPause", {"playerid": pid, "play": nome == "Play"})
            return _evento("Alexa", "Response", {}, h)
    except OSError:
        log.exception("video: Kodi não respondeu")
        return erro("ENDPOINT_UNREACHABLE", "Kodi não respondeu", h)
    return erro("INVALID_DIRECTIVE", f"{ns}.{nome}", h)
