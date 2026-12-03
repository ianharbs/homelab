"""Utilidades compartilhadas (só biblioteca padrão): segredos, HTTP, banco, texto."""
import json
import logging
import os
import re
import sqlite3
import threading
import time
import unicodedata
import urllib.request
from datetime import datetime


def load_secrets(path):
    """Segredos ficam fora do git, em /state/secrets.env (lido aqui, não por env_file do compose)."""
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    if not os.environ.get(k.strip()):  # variável de ambiente tem prioridade
                        os.environ[k.strip()] = v.strip()
    except FileNotFoundError:
        pass


load_secrets(os.environ.get("SECRETS_FILE", "/state/secrets.env"))
E = os.environ.get
log = logging.getLogger("midia-notify")
DB_PATH = E("DB_PATH", "/state/notify.db")

_schemas_ok = set()
_schemas_lock = threading.Lock()


def db(schema="CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT)"):
    """Conexão com o SQLite do /state. Cada módulo passa o CREATE das suas tabelas (roda 1x por processo)."""
    c = sqlite3.connect(DB_PATH)
    c.row_factory = sqlite3.Row
    if schema not in _schemas_ok:
        with _schemas_lock:
            c.executescript(schema)
            _schemas_ok.add(schema)
    return c


def kv_get(k, default=None):
    with db() as c:
        r = c.execute("SELECT v FROM kv WHERE k=?", (k,)).fetchone()
    return r[0] if r else default


def kv_set(k, v):
    with db() as c:
        c.execute("INSERT INTO kv VALUES (?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))


def http(method, url, headers=None, body=None, timeout=20, raw=False):
    data = None
    headers = dict(headers or {})
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        content = r.read()
    if raw:
        return content
    return json.loads(content) if content.strip() else None


def multipart(url, fields, file_field, file_bytes, headers=None, timeout=60):
    """POST multipart/form-data com um arquivo JPEG (capas). fields = [(nome, valor), ...]."""
    boundary = os.urandom(16).hex()
    parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields]
    if file_bytes:
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{file_field}"; filename="capa.jpg"\r\n'
                     f"Content-Type: image/jpeg\r\n\r\n".encode() + file_bytes + b"\r\n")
    parts.append(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(url, data=b"".join(parts), method="POST",
                                 headers={**(headers or {}), "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


_cache = {}


def cached(key, fn, ttl=300):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    val = fn()
    _cache[key] = (time.time(), val)
    return val


def parse_iso(s):
    """Data ISO 8601 (com Z) -> datetime, ou None."""
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    except ValueError:
        return None


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def norm(s):
    """minúsculas, sem acento e sem pontuação (para comparar títulos)."""
    s = re.sub(r"[‐-―−]", "-", str(s or ""))  # hífens tipográficos (Anti‐Flag) viram espaço
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return " ".join("".join(c if c.isalnum() else " " for c in s).split())


def kv_pairs(s):  # "a=1,b=2" -> {"a": "1", "b": "2"}  (chaves em minúsculas)
    return {k.strip().lower(): v.strip() for k, v in (p.split("=", 1) for p in s.split(",") if "=" in p)}
