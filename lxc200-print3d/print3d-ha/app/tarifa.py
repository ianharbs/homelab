"""Tarifa CELESC B1 Residencial Normal com tributos e bandeira (fontes oficiais, só consulta).

Base (TUSD+TE) e bandeira: dados abertos da ANEEL. PIS/COFINS do mês: página de tarifas da CELESC.
Fórmula da CELESC: (tarifa + bandeira) / (1 - PIS - COFINS) / (1 - ICMS).
"""
import datetime as dt, html, json, os, re, urllib.parse, urllib.request

ANEEL = 'https://dadosabertos.aneel.gov.br/api/3/action/datastore_search?'
TARIFAS, BANDEIRAS = 'fcf2906c-7c32-4b9b-a637-054e7a5234f4', '0591b8f6-fe54-437b-b72b-1aa2efd46e42'
CELESC = 'https://www.celesc.com.br/tarifas-de-energia'
ICMS = float(os.environ.get('ICMS_PCT', '17'))
FILTRO = {'SigAgente': 'CELESC', 'DscSubGrupo': 'B1', 'DscModalidadeTarifaria': 'Convencional', 'DscClasse': 'Residencial',
          'DscSubClasse': 'Residencial', 'DscDetalhe': 'Não se aplica', 'DscBaseTarifaria': 'Tarifa de Aplicação',
          'NomPostoTarifario': 'Não se aplica'}


def _num(x):
    return float(x.replace('.', '').replace(',', '.'))


def _get(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=40).read().decode('utf8', 'replace')


def _aneel(**q):
    return json.loads(_get(ANEEL + urllib.parse.urlencode(q)))['result']['records']


def consultar():
    hoje = dt.date.today()
    mes = hoje.strftime('%Y-%m')
    vig = [r for r in _aneel(resource_id=TARIFAS, filters=json.dumps(FILTRO), sort='DatInicioVigencia desc', limit=10)
           if r['DatInicioVigencia'][:10] <= hoje.isoformat() <= r['DatFimVigencia'][:10] and r['DscUnidadeTerciaria'] == 'MWh']
    if len(vig) != 1:
        raise ValueError('ANEEL: %d tarifas B1 vigentes (esperado 1)' % len(vig))
    tusd, te = _num(vig[0]['VlrTUSD']) / 1000, _num(vig[0]['VlrTE']) / 1000
    band = [r for r in _aneel(resource_id=BANDEIRAS, sort='DatCompetencia desc', limit=6) if r['DatCompetencia'][:7] <= mes]
    if not band:
        raise ValueError('ANEEL: sem bandeira')
    adicional = _num(band[0]['VlrAdicionalBandeira']) / 1000
    txt = re.sub(r'<(script|style)[\s\S]*?</\1>|<[^>]+>', ' ', _get(CELESC))
    trib = {}
    for m, a, p, c in re.findall(r'\b(\d\d)/(20\d\d)\s+(\d+,\d+)\s*%\s+(\d+,\d+)\s*%', html.unescape(txt)):
        trib.setdefault(a + '-' + m, (_num(p), _num(c)))
    ref = max((k for k in trib if k <= mes), default=None)
    if not ref:
        raise ValueError('CELESC: tabela de PIS/COFINS não encontrada')
    pis, cofins = trib[ref]
    total = (tusd + te + adicional) / (1 - (pis + cofins) / 100) / (1 - ICMS / 100)
    if not (0.3 < tusd + te < 2 and 0 <= adicional < 0.3 and 0 <= pis + cofins < 15 and 0.4 < total < 3):
        raise ValueError('valores fora do esperado: base %.5f, bandeira %.5f, PIS+COFINS %.2f%%, total %.4f' % (tusd + te, adicional, pis + cofins, total))
    return round(total, 4), {
        'classe': 'CELESC B1 Residencial Normal', 'sem_tributos': round(tusd + te, 5), 'tusd': round(tusd, 5), 'te': round(te, 5),
        'bandeira': band[0]['NomBandeiraAcionada'], 'bandeira_adicional': round(adicional, 5), 'bandeira_mes': band[0]['DatCompetencia'][:7],
        'pis_pct': pis, 'cofins_pct': cofins, 'tributos_mes': ref, 'icms_pct': ICMS, 'resolucao': vig[0]['DscREH'],
        'vigencia_fim': vig[0]['DatFimVigencia'][:10], 'consultado_em': dt.datetime.now().strftime('%d/%m/%Y %H:%M')}
