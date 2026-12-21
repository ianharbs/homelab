"""Serviços de mídia (Sonarr, Radarr, Bazarr, Seerr, Jellyfin): endereços, chaves e chamadas."""
import urllib.parse

from common import E, cached, http, log

SONARR_URL, SONARR_KEY = E("SONARR_URL", "http://sonarr:8989"), E("SONARR_API_KEY", "")
RADARR_URL, RADARR_KEY = E("RADARR_URL", "http://radarr:7878"), E("RADARR_API_KEY", "")
BAZARR_URL, BAZARR_KEY = E("BAZARR_URL", "http://bazarr:6767"), E("BAZARR_API_KEY", "")
SEERR_URL, SEERR_KEY = E("SEERR_URL", "http://seerr:5055"), E("SEERR_API_KEY", "")
SHELFARR_URL, SHELFARR_KEY = E("SHELFARR_URL", "http://shelfarr:80"), E("SHELFARR_API_TOKEN", "")
JELLYFIN_URL, JELLYFIN_KEY = E("JELLYFIN_URL", "http://jellyfin:8096"), E("JELLYFIN_API_KEY", "")

JELLYFIN_PUBLIC = E("JELLYFIN_PUBLIC_URL", "https://video.ihome.dev.br").rstrip("/")  # Jellyfin público (CT 109)
SEERR_PUBLIC = E("SEERR_PUBLIC_URL", "https://seerr.ihome.dev.br").rstrip("/")
BOOKORBIT_PUBLIC = E("BOOKORBIT_PUBLIC_URL", "https://book.ihome.dev.br")
ABS_PUBLIC = E("ABS_PUBLIC_URL", "https://audiobook.ihome.dev.br")
DN_PUBLIC = E("DROPPEDNEEDLE_PUBLIC_URL", "https://dn.ihome.dev.br").rstrip("/")


def sonarr(path, method="GET", timeout=30):
    return http(method, f"{SONARR_URL}/api/v3/{path}", {"X-Api-Key": SONARR_KEY}, timeout=timeout)


def radarr(path, method="GET", timeout=30):
    return http(method, f"{RADARR_URL}/api/v3/{path}", {"X-Api-Key": RADARR_KEY}, timeout=timeout)


def bazarr(path, params, method="GET"):
    q = urllib.parse.urlencode(params, doseq=True)
    return http(method, f"{BAZARR_URL}/api/{path}?{q}", {"X-API-KEY": BAZARR_KEY})


def seerr(path, method="GET", body=None):
    return http(method, f"{SEERR_URL}/api/v1{path}", {"X-Api-Key": SEERR_KEY}, body, timeout=30)


def seerr_requests():
    """Todos os pedidos do Seerr (cache de 5 min). Erro sobe para quem chamou."""
    return cached("seerr_requests", lambda: seerr("/request?take=1000&filter=all&sort=added").get("results", []))


def seerr_requests_for(provider):
    """Pedidos não recusados do título 'tvdb:123' / 'tmdb:456'."""
    prov, pid = provider.split(":")
    return [r for r in seerr_requests()
            if r.get("status") != 3 and str((r.get("media") or {}).get(f"{prov}Id")) == pid]  # 3 = recusado


def request_login(r):
    """Usuário (login do Jellyfin/Seerr) de um pedido do Seerr, em minúsculas."""
    u = r.get("requestedBy") or {}
    return (u.get("jellyfinUsername") or u.get("username") or u.get("email") or "").lower()


def request_name(r):
    """Nome para mostrar de quem fez um pedido do Seerr."""
    u = r.get("requestedBy") or {}
    return u.get("displayName") or u.get("jellyfinUsername") or u.get("username") or u.get("email")


def jellyfin_link(kind, title, provider):
    """Link direto para a série (kind 'ep') ou filme no Jellyfin; sem chave/achado, cai na busca."""
    if JELLYFIN_KEY and provider:
        try:
            prov, pid = provider.split(":")
            t = "Series" if kind == "ep" else "Movie"
            q = urllib.parse.urlencode({"searchTerm": title, "IncludeItemTypes": t, "Recursive": "true",
                                        "Fields": "ProviderIds", "Limit": 20})
            res = http("GET", f"{JELLYFIN_URL}/Items?{q}", {"Authorization": f'MediaBrowser Token="{JELLYFIN_KEY}"'})
            for it in res.get("Items", []):
                if str((it.get("ProviderIds") or {}).get(prov.capitalize())) == pid:
                    return f"{JELLYFIN_PUBLIC}/web/#/details?id={it['Id']}"
        except Exception as e:
            log.warning("jellyfin: %s", e)
    return jellyfin_search(title)


def jellyfin_search(title):
    return f"{JELLYFIN_PUBLIC}/web/#/search?query={urllib.parse.quote(title or '')}"


def image(images, kind="poster"):
    for i in images or []:
        if i.get("coverType") == kind:
            return i.get("remoteUrl") or i.get("url")
    return None
