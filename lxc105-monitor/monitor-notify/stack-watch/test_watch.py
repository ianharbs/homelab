"""python3 test_watch.py — check_disks: abre, atualiza a porcentagem, fecha e ignora repetidos."""
import watch as w

w.CFG.update(KOMODO_KEY="x", KOMODO_SECRET="x")
w.STATE = {"problems": {"disk:m:/velho": {"first": 1, "last_alert": 1, "desc": "93%"}}}
used, fail = [95.0], []


def fake(typ, params=None):
    if typ == "ListServers":
        return [{"name": "m", "info": {"state": "Ok"}}]
    if fail:
        raise OSError("sem resposta")
    d = {"used_gb": used[0], "total_gb": 100.0}
    return {"disks": [{"mount": "/data", "file_system": "ext4", **d}, {"mount": "/outro", "file_system": "ext4", **d},
                      {"mount": "/ssh", "file_system": "fuse.sshfs", "used_gb": 99.0, "total_gb": 100.0}]}


w.komodo_read = fake
P = w.STATE["problems"]
w.check_disks()
assert set(P) == {"disk:m:/velho", "disk:m:/data"} and P["disk:m:/velho"]["resolved"], P
used[0] = 92.0
w.check_disks()
assert "92%" in P["disk:m:/data"]["desc"]
used[0] = 89.5
w.check_disks()
assert not P["disk:m:/data"].get("resolved")  # folga de 1 ponto
used[0] = 80.0
fail.append(1)
w.check_disks()
assert not P["disk:m:/data"].get("resolved")  # sem leitura não fecha
fail.clear()
w.check_disks()
assert P["disk:m:/data"]["resolved"]
print("ok")
