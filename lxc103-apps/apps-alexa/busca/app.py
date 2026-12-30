# -*- coding: utf-8 -*-
"""alexa-busca: servidor da skill de música "iHome Music" (lógica em music.py).

POST /tv                  skill custom "iHome TV" (tv.py)
POST /music               diretivas da Music Skill API, vindas da Lambda iHomeMusic
GET  /music/stream|art/…  áudio e capas do Navidrome, com link assinado
POST /tv, /servidor       skills custom em pt-BR (tv.py, servidor.py), assinadas pela Amazon
POST /video               skill de vídeo, pela Lambda iHomeVideo (video.py)
"""
import hmac
import json
import logging
import os
import threading
import urllib.error
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("busca")

import music  # noqa: E402
import servidor  # noqa: E402
import tv  # noqa: E402
import video  # noqa: E402

PORT = int(os.environ.get("PORT", "5001"))


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype="application/json"):
        data = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            return self._send(200, '{"ok": true}')
        caminho, _, query = self.path.partition("?")
        partes = caminho.split("/")  # ['', 'music', 'stream|art', id]
        if len(partes) == 4 and partes[1] == "music" and partes[2] in ("stream", "art"):
            if not music.SECRET or not music.confere(caminho, query):
                return self._send(403, '{"error": "forbidden"}')
            return self._proxy(partes[2], urllib.parse.unquote(partes[3]))
        self._send(404, '{"error": "not found"}')

    def _proxy(self, tipo, id_):
        """Copia o áudio/capa do Navidrome para a Echo, aos pedaços."""
        try:
            up = music.upstream(tipo, id_, self.headers.get("Range"))
        except urllib.error.HTTPError as e:
            return self._send(e.code, '{"error": "upstream"}')
        except Exception:
            log.exception("proxy %s %s", tipo, id_)
            return self._send(502, '{"error": "upstream"}')
        with up:
            self.send_response(up.status)
            for k in ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges"):
                if up.headers.get(k):
                    self.send_header(k, up.headers[k])
            self.end_headers()
            try:
                while bloco := up.read(65536):
                    self.wfile.write(bloco)
            except (BrokenPipeError, ConnectionResetError):
                pass  # a Echo fechou (pulou a faixa)

    def do_POST(self):
        tamanho = int(self.headers.get("Content-Length") or 0)
        if tamanho > 100_000:
            return self._send(413, '{"error": "too large"}')
        corpo = self.rfile.read(tamanho).decode("utf-8")
        if self.path in ("/tv", "/servidor"):  # skills custom "iHome TV" e "servidor": assinatura da Amazon verificada pelo ask-sdk
            try:
                resposta = (tv if self.path == "/tv" else servidor).webservice.verify_request_and_dispatch(dict(self.headers.items()), corpo)
            except Exception as e:
                log.warning("%s: pedido recusado: %s", self.path[1:], e)
                return self._send(400, '{"error": "bad request"}')
            return self._send(200, resposta if isinstance(resposta, str) else json.dumps(resposta))
        if self.path in ("/music", "/video"):  # vêm das Lambdas iHomeMusic e iHomeVideo, mesmo código e segredo
            skill = music if self.path == "/music" else video
            segredo = self.headers.get("X-iHome-Secret") or ""
            if not music.SECRET or not hmac.compare_digest(segredo, music.SECRET):
                return self._send(403, '{"error": "forbidden"}')
            diretiva = {}
            try:
                diretiva = json.loads(corpo)
                resposta = skill.trata(diretiva)
            except Exception:
                log.exception("%s: falha", self.path)
                resposta = skill.erro("INTERNAL_ERROR")
            log.info("%s %s -> %s", self.path[1:], ((diretiva.get("directive", diretiva) if isinstance(diretiva, dict) else {})
                                         .get("header") or {}).get("name"), resposta.get("event", resposta)["header"]["name"])
            return self._send(200, json.dumps(resposta))
        self._send(404, '{"error": "not found"}')

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    if not music.SECRET:
        log.warning("MUSIC_SECRET vazio: /music e /music/stream vão recusar tudo")
    threading.Thread(target=servidor.aquece, daemon=True).start()
    log.info("ouvindo em :%d", PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
