"""midia-notify: avisos de mídia e bot de status/pedidos do iHome (WhatsApp; Telegram desligado desde 25/11/2026).

Servidor HTTP (:8095) e as rotinas em segundo plano. Quem faz o quê:
  disponivel.py   séries/filmes disponíveis (webhooks do Sonarr/Radarr + legenda no Bazarr)
  livros.py       webhook do Shelfarr
  musica.py       álbuns novos no Navidrome; lancamentos.py: lançamentos das bandas favoritas (Deezer)
  aprovacoes.py   pedidos do Seerr e de acesso (cadastro) para o Ian aprovar; prazo.py: prazo de convidados
  conversa.py     mensagens recebidas no WhatsApp -> pedidos.py / statusbot.py / agente do pve
  embreve.py      GET /embreve para o widget do iHome Player
  avisos.py       envio pelos canais (whatsapp.py / telegram.py); telegram_bot.py: bot do Telegram

Só biblioteca padrão do Python (sem pip).
"""
import json
import logging
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from common import E, log  # noqa: E402  (carrega /state/secrets.env)
import aprovacoes  # noqa: E402
import conversa  # noqa: E402
import disponivel  # noqa: E402
import embreve  # noqa: E402
import lancamentos  # noqa: E402
import livros  # noqa: E402
import musica  # noqa: E402
import prazo  # noqa: E402
import telegram_bot  # noqa: E402

PORT = int(E("PORT", "8095"))
WEBHOOK_TOKEN = E("WEBHOOK_TOKEN", "")
CADASTRO_TOKEN = E("CADASTRO_TOKEN", "")  # só para /cadastro (vem do CT 109, exposto à internet)
HOMELAB_TOKENS = {E("HOMELAB_TOKEN", ""), E("AGENT_TOKEN", "")} - {""}

logging.basicConfig(level=E("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(message)s")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def reply(self, code, text="ok"):
        self.send_response(code)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(text.encode())

    def reply_json(self, obj, indent=None):
        body = json.dumps(obj, ensure_ascii=False, indent=indent).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.end_headers()
        self.wfile.write(body)

    def token(self):
        return urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("token", [""])[0]

    def raw_body(self):
        return self.rfile.read(int(self.headers.get("Content-Length", 0)))

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path.startswith("/health"):
            return self.reply(200)
        if path.startswith("/embreve"):  # widget "Em breve" do iHome Player (só títulos/capas: sem token)
            return self.reply_json(embreve.dados())
        if WEBHOOK_TOKEN and self.token() != WEBHOOK_TOKEN:  # porta publicada na LAN desde 25/11
            return self.reply(403, "forbidden")
        if path.startswith("/chats"):  # canais/grupos do Telegram onde o bot foi adicionado (para achar os ids)
            return self.reply_json(telegram_bot.known_chats(), indent=1)
        if path.startswith("/pending"):
            return self.reply_json(disponivel.pendentes(), indent=1)
        self.reply(404, "not found")

    def do_POST(self):
        path = urllib.parse.urlparse(self.path).path
        if path == "/whatsapp":  # GOWA assina o corpo (HMAC), não manda o token na URL
            return self.reply(conversa.on_webhook(self.raw_body(), self.headers.get("X-Hub-Signature-256")))
        if path == "/homelab":  # mensagens p/ o grupo 🖥️ Homelab: stack-watch (CT 105) e agente (pve)
            if self.token() not in HOMELAB_TOKENS:
                return self.reply(403, "forbidden")
            try:
                mid = conversa.para_homelab(json.loads(self.raw_body() or b"{}"))
            except Exception as e:
                log.exception("homelab: %s", e)
                return self.reply(500, "error")
            return self.reply_json({"message_id": mid})
        if path == "/cadastro":  # pedidos de acesso do CT 109, com token próprio
            if not CADASTRO_TOKEN or self.token() != CADASTRO_TOKEN:
                return self.reply(403, "forbidden")
            handler = aprovacoes.on_cadastro
        elif WEBHOOK_TOKEN and self.token() != WEBHOOK_TOKEN:
            return self.reply(403, "forbidden")
        else:
            handler = {"/shelfarr": livros.on_shelfarr, "/seerr": aprovacoes.on_seerr,
                       "/sonarr": disponivel.on_sonarr, "/radarr": disponivel.on_radarr}.get(path)
        try:
            p = json.loads(self.raw_body() or b"{}")
        except Exception:
            return self.reply(400, "bad json")
        try:
            if path in ("/sonarr", "/radarr") and p.get("eventType") == "Test":
                log.info("teste recebido de %s", path)
                disponivel.send_test(path)
            elif handler:
                handler(p)
            else:
                return self.reply(404, "not found")
        except Exception as e:
            log.exception("webhook %s: %s", path, e)
            return self.reply(500, "error")
        self.reply(200)


if __name__ == "__main__":
    for worker in (disponivel.worker, musica.worker, lancamentos.worker, telegram_bot.worker, prazo.worker):
        threading.Thread(target=worker, daemon=True).start()
    log.info("ouvindo em :%d", PORT)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
