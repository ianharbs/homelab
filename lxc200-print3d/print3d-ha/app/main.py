"""FarolPrint -> MQTT (Home Assistant). No FarolPrint só altera o preço do kWh (tarifa.py);
no Spoolman só o Local dos rolos (posicoes.py). Não manda comandos à impressora. Também grava os arquivos da página (portal.py)."""
import http.cookiejar, json, os, socket, struct, threading, time, urllib.error, urllib.request

import portal
import posicoes
import tarifa

SEG = {}
for linha in open('/run/secrets.env'):
    if '=' in linha:
        k, v = linha.rstrip('\n').split('=', 1)
        SEG[k] = v
FAROL, MQTT_HOST = os.environ['FAROL_URL'], os.environ['MQTT_HOST']
INTERVALO, CUSTOS_CADA, TARIFA_CADA, TARIFA_ERRO = 60, 240, 6 * 3600, 1800
DISP = {'identifiers': ['print3d_ha'], 'name': 'Impressão 3D', 'manufacturer': 'print3d-ha', 'model': 'FarolPrint'}


class Farol:
    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.req('/api/auth/sign-in/email', {'email': SEG['FAROL_EMAIL'], 'password': SEG['FAROL_PASSWORD']})

    def req(self, p, corpo=None, metodo=None):
        r = urllib.request.Request(FAROL + p, method=metodo, data=json.dumps(corpo).encode() if corpo is not None else None,
                                   headers={'Content-Type': 'application/json', 'Origin': FAROL})
        return json.loads(self.op.open(r, timeout=15).read() or 'null')

    def bruto(self, p):
        with self.op.open(FAROL + p, timeout=15) as r:
            return r.headers.get('content-type', ''), r.read(5_000_000)


def _s(x):
    b = x.encode()
    return struct.pack('>H', len(b)) + b


def _pacote(tipo, corpo):
    n, tam = len(corpo), b''
    while True:
        n, d = divmod(n, 128)
        tam += bytes([d | (128 if n else 0)])
        if not n:
            return bytes([tipo]) + tam + corpo


def publicar(msgs):
    """Publica [(tópico, dict, reter)] em QoS 1 e espera a confirmação de cada mensagem."""
    with socket.create_connection((MQTT_HOST, 1883), 10) as s:
        f = s.makefile('rb')
        s.sendall(_pacote(0x10, _s('MQTT') + b'\x04\xc2' + struct.pack('>H', 60) + _s('print3d-ha')
                          + _s(SEG['MQTT_USER']) + _s(SEG['MQTT_PASSWORD'])))
        r = f.read(4)
        if len(r) != 4 or r[0] != 0x20 or r[3] != 0:
            raise OSError('MQTT recusou a conexão (código %s)' % (r[3] if len(r) == 4 else '?'))
        for i, (t, d, reter) in enumerate(msgs, 1):
            s.sendall(_pacote(0x32 | (1 if reter else 0), _s(t) + struct.pack('>H', i) + json.dumps(d, ensure_ascii=False).encode()))
            if f.read(4)[:2] != b'\x40\x02':
                raise OSError('MQTT não confirmou ' + t)
        s.sendall(b'\xe0\x00')


# chave, nome, tópico, extras
S = [
    ('ace_umidade', 'ACE umidade interna', 'live', {'unit_of_measurement': '%', 'device_class': 'humidity', 'state_class': 'measurement'}),
    ('ace_alvo', 'ACE alvo da secagem', 'live', {'unit_of_measurement': '°C', 'device_class': 'temperature'}),
    ('ace_restante', 'ACE tempo restante', 'live', {'unit_of_measurement': 'min', 'device_class': 'duration'}),
    ('ace_materiais', 'ACE materiais', 'live', {'icon': 'mdi:printer-3d-nozzle'}),
    ('rolos', 'Rolos carregados', 'live', {'icon': 'mdi:palette-swatch', 'json_attributes_topic': 'print3d_ha/live',
                                           'json_attributes_template': "{{ {'rolos': value_json.lista} | tojson }}"}),
    ('estoque', 'Filamento em estoque', 'estoque', {'unit_of_measurement': 'g', 'device_class': 'weight', 'state_class': 'measurement', 'icon': 'mdi:printer-3d-nozzle',
                                                    'json_attributes_topic': 'print3d_ha/estoque',
                                                    'json_attributes_template': "{{ {'rolos': value_json.rolos, 'avisos': value_json.avisos} | tojson }}"}),
    ('tarifa', 'Tarifa de energia', 'custos', {'unit_of_measurement': 'R$/kWh', 'icon': 'mdi:cash', 'state_class': 'measurement',
                                                'json_attributes_topic': 'print3d_ha/custos', 'json_attributes_template': '{{ value_json.tarifa_info | tojson }}'}),
    ('preco_kg', 'Preço do filamento', 'custos', {'unit_of_measurement': 'R$/kg', 'icon': 'mdi:cash'}),
    ('impressoes_30d', 'Impressões em 30 dias', 'custos', {'icon': 'mdi:printer-3d', 'state_class': 'measurement'}),
    ('falhas_30d', 'Canceladas ou com erro em 30 dias', 'custos', {'icon': 'mdi:alert-circle-outline', 'state_class': 'measurement'}),
    ('horas_30d', 'Horas impressas em 30 dias', 'custos', {'unit_of_measurement': 'h', 'state_class': 'measurement', 'icon': 'mdi:clock-outline'}),
    ('filamento_30d', 'Filamento em 30 dias', 'custos', {'unit_of_measurement': 'g', 'device_class': 'weight', 'state_class': 'measurement'}),
    ('sem_preco_30d', 'Filamento sem preço em 30 dias', 'custos', {'unit_of_measurement': 'g', 'device_class': 'weight'}),
    ('custo_filamento_30d', 'Custo do filamento em 30 dias', 'custos', {'unit_of_measurement': 'BRL', 'icon': 'mdi:cash'}),
    ('custo_energia_30d', 'Custo da energia das impressões em 30 dias', 'custos', {'unit_of_measurement': 'BRL', 'icon': 'mdi:cash'}),
    ('custo_30d', 'Custo das impressões em 30 dias', 'custos', {'unit_of_measurement': 'BRL', 'state_class': 'measurement', 'icon': 'mdi:cash-multiple'}),
    ('ultima', 'Última impressão', 'custos', {'icon': 'mdi:cube-outline', 'json_attributes_topic': 'print3d_ha/custos',
                                              'json_attributes_template': '{{ value_json.ultima_info | tojson }}'}),
    ('ultima_custo', 'Custo da última impressão', 'custos', {'unit_of_measurement': 'BRL', 'icon': 'mdi:cash'}),
    ('ultima_horas', 'Duração da última impressão', 'custos', {'unit_of_measurement': 'h', 'icon': 'mdi:clock-outline'}),
    ('ultima_kwh', 'Energia da última impressão', 'custos', {'unit_of_measurement': 'kWh', 'icon': 'mdi:lightning-bolt'}),
]


def descoberta():
    out = []
    for chave, nome, top, extra in S:
        cfg = {'name': nome, 'unique_id': 'print3d_ha_' + chave, 'default_entity_id': 'sensor.impressao_3d_' + chave,
               'state_topic': 'print3d_ha/' + top, 'value_template': '{{ value_json.%s }}' % chave,
               'expire_after': 1200 if top == 'custos' else 600, 'device': DISP, **extra}
        out.append(('homeassistant/sensor/print3d_ha/%s/config' % chave, cfg, True))
    out.append(('homeassistant/binary_sensor/print3d_ha/ace_secando/config',
                {'name': 'ACE secando', 'unique_id': 'print3d_ha_ace_secando', 'default_entity_id': 'binary_sensor.impressao_3d_ace_secando',
                 'state_topic': 'print3d_ha/live', 'value_template': '{{ value_json.ace_secando }}', 'device_class': 'running',
                 'expire_after': 600, 'device': DISP}, True))
    return out


def live(f, imp):
    l = imp['live']
    ace = {s['globalIndex'] for s in l['amsSlots'] if s['boxId'] >= 0}
    lista = []
    for s in f.req('/api/v1/printers/%s/filament/slots' % imp['id']):
        carregado = s['status'] == 'loaded'
        lista.append({'posicao': s['slotIndex'] + 1, 'local': 'ACE' if s['slotIndex'] in ace else 'Direto', 'carregado': carregado,
                      'material': (s['material'].strip() or 'Desconhecido') if carregado else '', 'cor': s['colorHex'] if carregado else ''})
    no_ace = sorted({r['material'] for r in lista if r['local'] == 'ACE' and r['carregado']})
    d = l['aceDrying']
    return {'ace_umidade': d['humidity'], 'ace_secando': 'ON' if d['status'] == 1 else 'OFF', 'ace_alvo': d['targetTemp'],
            'ace_restante': d['remainTime'], 'ace_materiais': ', '.join(no_ace)[:250] or 'Vazio',
            'rolos': sum(r['carregado'] for r in lista), 'lista': lista}


def estoque(f, imp):
    """Rolos ativos do Spoolman (lidos pelo FarolPrint), com R$/kg pela mesma regra do custo por impressão."""
    spools = f.req('/api/v1/spoolman/spools')
    mapa, avisos = posicoes.sincronizar(f, imp, spools)
    pos = {v: int(k) + 1 for k, v in mapa.items()}
    rolos = []
    for s in spools:
        fil = s['filament']
        preco = s['price'] if s.get('price') is not None else fil.get('price')
        peso = s['initial_weight'] if s.get('initial_weight') is not None else fil.get('weight')
        rolos.append({'id': s['id'], 'fabricante': (fil.get('vendor') or {}).get('name') or '', 'nome': fil.get('name') or '',
                      'material': fil.get('material') or '', 'cor': '#' + (fil.get('color_hex') or '9E9E9E')[:6],
                      'preco_kg': round(preco / peso * 1000, 2) if preco and peso else None,
                      'resta': round(s['remaining_weight']) if s.get('remaining_weight') is not None else None, 'posicao': pos.get(s['id'])})
    rolos.sort(key=lambda x: (x['posicao'] is None, x['posicao'] or 0, x['material'], x['nome']))
    return {'estoque': sum(x['resta'] or 0 for x in rolos), 'rolos': rolos[:40], 'avisos': avisos}


def custos(f, imp, info):
    cfg, st = f.req('/api/v1/settings'), f.req('/api/v1/stats?days=30&printerId=' + imp['id'])
    fim = [j for j in f.req('/api/v1/history?limit=20&printerId=' + imp['id']) if j['status'] != 'printing']
    u = fim[0] if fim else None
    c = (u or {}).get('cost') or {}
    return {'tarifa': cfg['costs']['energyPricePerKwh'], 'tarifa_info': info, 'preco_kg': cfg['filamentPricePerKg'],
            'impressoes_30d': st['totalJobs'], 'falhas_30d': st['cancelled'] + st['errored'],
            'horas_30d': round(st['totalDurationSec'] / 3600, 1), 'filamento_30d': round(st['totalFilamentG'], 1),
            'sem_preco_30d': round(st['unpricedG'], 1), 'custo_filamento_30d': st['filamentCost'],
            'custo_energia_30d': st['energyCost'], 'custo_30d': st['totalCost'],
            'ultima': (u['filename'] if u else 'Nenhuma')[:250], 'ultima_custo': c.get('total'),
            'ultima_horas': round((u['durationSec'] or 0) / 3600, 2) if u else None, 'ultima_kwh': u['energyKwh'] if u else None,
            'ultima_info': {'status': u['status'], 'inicio': u['startedAt'], 'fim': u['finishedAt'], 'custo_filamento': c.get('filamento', c.get('filament')),
                            'custo_energia': c.get('energy')} if u else {}}


def atualizar_tarifa(f):
    valor, info = tarifa.consultar()
    if abs(f.req('/api/v1/settings')['costs']['energyPricePerKwh'] - valor) > 0.00005:
        f.req('/api/v1/settings', {'costs': {'energyPricePerKwh': valor}}, 'PATCH')
        print(time.strftime('%F %T'), 'tarifa no FarolPrint:', valor, info['bandeira'], 'PIS/COFINS de', info['tributos_mes'])
    return info


def main():
    f, t_custos, t_desc, t_tarifa, info, ok, estoque_ok = None, 0, 0, 0, {}, None, None
    while True:
        try:
            f = f or Farol()
            imp = f.req('/api/v1/printers')[0]
            if time.time() > t_tarifa:
                try:
                    info, t_tarifa = atualizar_tarifa(f), time.time() + TARIFA_CADA
                except Exception as e:  # mantém o último preço no FarolPrint
                    t_tarifa = time.time() + TARIFA_ERRO
                    info = {**info, 'erro': str(e)[:200], 'erro_em': time.strftime('%d/%m/%Y %H:%M')}
                    print(time.strftime('%F %T'), 'tarifa não atualizada:', str(e)[:200])
            msgs = []
            if time.time() - t_desc > 3600:
                publicar(descoberta())
                t_desc = time.time()
                time.sleep(5)  # dá tempo de o HA assinar os tópicos antes do primeiro estado
            if imp['live']['connected']:
                msgs.append(('print3d_ha/live', live(f, imp), False))
            try:
                est = estoque(f, imp)
                msgs.append(('print3d_ha/estoque', est, False))
                portal.CACHE['estoque'] = est
                estoque_ok = True
            except Exception as e:  # Spoolman fora não pode parar os dados do ACE
                if estoque_ok is not False:
                    print(time.strftime('%F %T'), 'estoque não lido:', type(e).__name__, str(e)[:200])
                estoque_ok = False
            if time.time() - t_custos > CUSTOS_CADA:
                c = custos(f, imp, info)
                msgs.append(('print3d_ha/custos', c, False))
                portal.CACHE['custos'] = c
            if msgs:
                publicar(msgs)
            agora = time.time()
            t_custos = agora if any(m[0].endswith('/custos') for m in msgs) else t_custos
            if ok is not True:
                print(time.strftime('%F %T'), 'publicando; impressora conectada:', imp['live']['connected'])
            ok = True
        except Exception as e:  # rede/sessão: registra uma vez e entra de novo no próximo ciclo
            if ok is not False:
                print(time.strftime('%F %T'), 'falha:', type(e).__name__, str(e)[:200])
            ok, f = False, None
        time.sleep(INTERVALO)


threading.Thread(target=portal.laco, args=(Farol, live), daemon=True).start()
main()
