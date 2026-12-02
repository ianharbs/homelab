#!/usr/bin/env python3
"""Análise de som do DroppedNeedle só de madrugada (o pve esquenta: ver cpu-power-limit).

  dn-som.py noite  → liga e despausa   (timer 01:00)
  dn-som.py dia    → pausa              (timer 07:00)
  dn-som.py status → mostra o progresso

Roda no host pve: a chamada é feita de dentro do CT 102 (pct exec), com a senha do DN lida de
/root/.config/droppedneedle/senha (aceita "senha: X").
"""
import json, re, subprocess, sys

CT, PW_FILE = "102", "/root/.config/droppedneedle/senha"
modo = sys.argv[1] if len(sys.argv) > 1 else "status"
pw = re.sub(r"^\s*senha\s*:\s*", "", open(PW_FILE).read().strip(), flags=re.I)
body = {"noite": {"sound_analysis_enabled": True, "sound_analysis_paused": False},
        "dia": {"sound_analysis_enabled": True, "sound_analysis_paused": True}}.get(modo)

remote = r'''
import json, sys, urllib.request, http.cookiejar
pw, body = sys.stdin.read().split("\n", 1)
B = "http://127.0.0.1:8688/api/v3"
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
def req(m, p, b=None):
    r = urllib.request.Request(B + p, method=m, data=json.dumps(b).encode() if b is not None else None,
        headers={"Content-Type": "application/json", "Origin": "http://127.0.0.1:8688"})
    return json.loads(op.open(r, timeout=60).read() or b"null")
req("POST", "/auth/login", {"username": "ianharbs", "password": pw})
b = json.loads(body)
if b: req("PUT", "/settings/library/sound-analysis", b)
s = req("GET", "/settings/library/sound-analysis/status")
print(json.dumps({k: s.get(k) for k in ("state", "tracks", "analysed", "to_go", "not_analysed", "seconds_left")}))
'''
r = subprocess.run(["pct", "exec", CT, "--", "python3", "-c", remote],
                   input=pw + "\n" + json.dumps(body), capture_output=True, text=True)
print(modo, r.stdout.strip() or r.stderr.strip()[-500:])
sys.exit(r.returncode)
