"""Grava em /saida os arquivos que a página pública (print3d-portal) só lê: status.json, camera.jpg e miniatura.png."""
import base64, json, os, time

SAIDA = '/saida'
CACHE = {}
CADA = 20


def _grava(nome, dados):
    tmp = os.path.join(SAIDA, '.' + nome + '.tmp')
    with open(tmp, 'wb') as a:
        a.write(dados)
    os.chmod(tmp, 0o644)
    os.replace(tmp, os.path.join(SAIDA, nome))


def _remove(nome):
    try:
        os.remove(os.path.join(SAIDA, nome))
    except FileNotFoundError:
        pass


def _historico(f, pid):
    out = []
    for j in f.req('/api/v1/history?limit=8&printerId=' + pid):
        out.append({'arquivo': j['filename'], 'status': j['status'], 'inicio': j['startedAt'], 'duracao_s': j['durationSec'],
                    'custo': (j.get('cost') or {}).get('total'), 'kwh': j['energyKwh']})
    return out


def _ciclo(f, live, est):
    imp = f.req('/api/v1/printers')[0]
    l = imp['live']
    if time.time() - est.get('hist_em', 0) > 120:
        est['hist'], est['hist_em'] = _historico(f, imp['id']), time.time()
    png = b''
    if l.get('thumbnail'):
        try:
            png = base64.b64decode(l['thumbnail'].split(',')[-1])
        except ValueError:
            pass
    tem_mini = png[:8] == b'\x89PNG\r\n\x1a\n'
    _grava('miniatura.png', png) if tem_mini else _remove('miniatura.png')
    if l['connected']:
        try:
            tipo, jpg = f.bruto('/api/v1/printers/%s/camera/snapshot' % imp['id'])
            if tipo.startswith('image/jpeg') and jpg[:2] == b'\xff\xd8':
                _grava('camera.jpg', jpg)
                est['camera_em'] = int(time.time())
        except Exception:
            pass  # a página mostra a hora da última imagem
    if time.time() - est.get('camera_em', 0) > 600:
        _remove('camera.jpg')
        est['camera_em'] = 0
    c = CACHE.get('custos') or {}
    _grava('status.json', json.dumps({
        'atualizado': int(time.time()), 'camera_em': est['camera_em'], 'miniatura': tem_mini,
        'impressora': {'conectada': l['connected'], 'estado': l['kobraState'], 'imprimindo': l['printState'] in ('printing', 'paused'),
                       'arquivo': l['filename'], 'progresso': round(l['progress'] * 100, 1), 'camada': l['currLayer'], 'camadas': l['totalLayers'],
                       'resta_s': l['remainTimeSec'], 'duracao_s': l['printDurationSec'], 'bico': l['nozzleTemp'], 'bico_alvo': l['nozzleTarget'],
                       'mesa': l['bedTemp'], 'mesa_alvo': l['bedTarget'],
                       'posicao_em_uso': l['amsLoadedSlot'] + 1 if (l.get('amsLoadedSlot') if l.get('amsLoadedSlot') is not None else -1) >= 0 else None},
        'ace': live(f, imp) if l['connected'] else None, 'estoque': CACHE.get('estoque'),
        'custos': {k: c.get(k) for k in ('impressoes_30d', 'falhas_30d', 'horas_30d', 'filamento_30d', 'custo_filamento_30d', 'custo_energia_30d',
                                         'custo_30d', 'tarifa')} if c else None,
        'historico': est['hist']}, ensure_ascii=False).encode())


def laco(Farol, live):
    f, est, ok = None, {'camera_em': 0}, None
    while True:
        try:
            f = f or Farol()
            _ciclo(f, live, est)
            if ok is not True:
                print(time.strftime('%F %T'), 'página: gravando dados')
            ok = True
        except Exception as e:
            if ok is not False:
                print(time.strftime('%F %T'), 'página: falha', type(e).__name__, str(e)[:200])
            ok, f = False, None
        time.sleep(CADA)
