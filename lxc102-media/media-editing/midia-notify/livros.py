"""Central de livros: webhook do Shelfarr (POST /shelfarr) -> grupo Livros."""
import apis
import whatsapp
from common import esc, log
import pessoas

BOOK_EVENTS = {"request_completed", "request_failed", "test"}


def on_shelfarr(p):
    """Shelfarr (Configurações > Webhook): livro baixado/importado ou que falhou -> central de livros."""
    ev = p.get("event")
    if ev not in BOOK_EVENTS:
        return
    if ev == "test":
        whatsapp.post("livros", "🔔 <b>Teste do Shelfarr</b>\nNotificações de livros funcionando.")
        return
    b, u = p.get("book") or {}, p.get("user") or {}
    audio = b.get("book_type") == "audiobook"
    head = f"{'🎧' if audio else '📚'} <b>{esc(b.get('title') or '?')}</b>"
    if b.get("author"):
        head += f"\n✍️ {esc(b['author'])}"
    lines = [head]
    if ev == "request_completed":
        lines.append("✅ Disponível" + (" (audiolivro)" if audio else ""))
    else:
        lines.append("❌ Não consegui baixar" + (f": {esc(p.get('message'))}" if p.get("message") else ""))
    if u.get("username"):
        lines.append("🙋 Pedido por " + pessoas.mencao(u["username"]))
    if ev == "request_completed":
        lines.append(f'<a href="{apis.ABS_PUBLIC if audio else apis.BOOKORBIT_PUBLIC}">'
                     f'{"🎧 Ouvir no Audiobookshelf" if audio else "📖 Ler no BookOrbit"}</a>')
    whatsapp.post("livros", "\n".join(lines), photo=b.get("cover_url"))
    log.info("livro %s: %s", ev, b.get("title"))
