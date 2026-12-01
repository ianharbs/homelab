"""Associação rolo/posição do FarolPrint -> campo "Local" do rolo no Spoolman.

O FarolPrint manda (e só é lido aqui): rolo associado vai para "Posição N (ACE|direta)"; rolo que estava em uma posição
e não está mais associado volta para "Estoque". Outros locais (ex.: "Armário") ficam como estão. Só altera o Local:
o peso usado é informado pelo próprio FarolPrint no fim da impressão.
"""
import json
import os
import re
import time
import urllib.request

SPOOLMAN = os.environ.get('SPOOLMAN_URL', 'http://spoolman:8000')
ESTOQUE = 'Estoque'
PADRAO = re.compile(r'^posi[çc][ãa]o\s*\d+', re.I)


def _mudar_local(sid, local):
    r = urllib.request.Request('%s/api/v1/spool/%d' % (SPOOLMAN, sid), method='PATCH',
                               data=json.dumps({'location': local}).encode(), headers={'Content-Type': 'application/json'})
    urllib.request.urlopen(r, timeout=15).read()


def _familia(m):
    m = (m or '').upper().strip()
    return next((x for x in ('PETG', 'PLA', 'ABS', 'ASA', 'TPU', 'PVA', 'HIPS', 'PA', 'PC') if m.startswith(x)), m)


def sincronizar(f, imp, spools, mudar=_mudar_local):
    mapa = {int(k): v for k, v in f.req('/api/v1/printers/%s/spoolman' % imp['id'])['slotSpools'].items()}
    slots = {s['globalIndex']: s for s in imp['live']['amsSlots']}
    avisos, por_id = [], {s['id']: s for s in spools}
    onde = {}
    for i, sid in sorted(mapa.items()):
        onde.setdefault(sid, []).append(i)
        if sid not in por_id:
            avisos.append('Posição %d: o rolo %d não está ativo no Spoolman' % (i + 1, sid))
    for sid, idx in onde.items():
        if len(idx) > 1:
            avisos.append('Rolo %d está em mais de uma posição no FarolPrint: %s' % (sid, ', '.join(str(i + 1) for i in idx)))
    if slots:  # sem dados da impressora não dá para saber se a posição é do ACE
        for s in spools:
            idx, atual = onde.get(s['id'], []), (s.get('location') or '').strip()
            if len(idx) > 1:
                continue
            if idx:
                sl = slots.get(idx[0])
                if not sl:
                    continue
                certo = 'Posição %d (%s)' % (idx[0] + 1, 'ACE' if sl['boxId'] >= 0 else 'direta')
            elif PADRAO.match(atual):
                certo = ESTOQUE
            else:
                continue
            if atual != certo:
                mudar(s['id'], certo)
                print(time.strftime('%F %T'), 'Spoolman: rolo %d (%s) de "%s" para "%s"' % (s['id'], s['filament'].get('name'), atual, certo))
    for i, sid in sorted(mapa.items()):
        sl, sp = slots.get(i), por_id.get(sid)
        if sl and sp and sl['status'] == 5 and sl['type'] and _familia(sl['type']) != _familia(sp['filament'].get('material')):
            avisos.append('Posição %d: %s no Spoolman, %s na impressora' % (i + 1, sp['filament'].get('material'), sl['type']))
    return mapa, avisos
