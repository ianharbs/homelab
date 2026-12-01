'use strict';
const $ = id => document.getElementById(id);
const ESTADOS = {free:'Livre',busy:'Ocupada',printing:'Imprimindo',preheating:'Aquecendo',auto_leveling:'Nivelando',updated:'Preparando',pausing:'Pausando',paused:'Pausada',pause:'Pausada',resuming:'Retomando',resumed:'Imprimindo',stopping:'Parando',stoped:'Parada',finished:'Concluída',failed:'Com erro',canceled:'Cancelada',offline:'Desligada'};
const FINAIS = {printing:'Imprimindo',completed:'Concluída',cancelled:'Cancelada',error:'Com erro'};
const num = (v, d = 0) => v == null ? '—' : Number(v).toLocaleString('pt-BR', {minimumFractionDigits: d, maximumFractionDigits: d});
const reais = v => v == null ? '—' : Number(v).toLocaleString('pt-BR', {style: 'currency', currency: 'BRL'});
const hora = (t, dia) => new Date(t).toLocaleString('pt-BR', dia ? {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'} : {hour: '2-digit', minute: '2-digit', second: '2-digit'});
const tempo = s => { const m = Math.round((s || 0) / 60), h = Math.floor(m / 60); return h ? `${h} h ${String(m % 60).padStart(2, '0')} min` : `${m} min`; };
const graus = (a, b) => a == null ? '—' : `${num(a)} °C` + (b ? ` → ${num(b)}` : '');

// Sempre textContent: nomes de arquivos e pedidos vêm de fora e nunca viram HTML.
function el(tag, texto, classe) { const e = document.createElement(tag); if (texto != null) e.textContent = texto; if (classe) e.className = classe; return e; }
function linha(titulo, sub, valor, classe, cor) {
  const li = el('li');
  if (cor) {
    const ns = 'http://www.w3.org/2000/svg', s = document.createElementNS(ns, 'svg'), c = document.createElementNS(ns, 'circle');
    s.setAttribute('viewBox', '0 0 18 18'); s.setAttribute('class', 'cor'); s.setAttribute('aria-hidden', 'true');
    for (const [k, v] of [['cx', 9], ['cy', 9], ['r', 8], ['fill', /^#[0-9a-f]{6}$/i.test(cor) ? cor : '#9e9e9e']]) c.setAttribute(k, v);
    s.append(c); li.append(s);
  }
  const d = el('div'); d.append(el('b', titulo)); if (sub) d.append(el('span', sub)); li.append(d);
  if (valor != null) li.append(el('span', valor, 'v ' + (classe || '')));
  return li;
}
function preencher(id, itens, vazio) { $(id).replaceChildren(...(itens.length ? itens : [linha(vazio)])); }
async function ler(nome) { const r = await fetch('dados/' + nome, {cache: 'no-store'}); if (!r.ok) throw new Error(nome + ' ' + r.status); return r.json(); }

let camUrl = null, camVista = 0, miniUrl = null, miniArq = null;
async function imagem(nome) { const r = await fetch('dados/' + nome, {cache: 'no-store'}); if (!r.ok) throw new Error(nome); return URL.createObjectURL(await r.blob()); }
async function imagens(s) {
  try {
    if (s.camera_em && s.camera_em !== camVista) { const u = await imagem('camera.jpg'); $('camera').src = u; if (camUrl) URL.revokeObjectURL(camUrl); camUrl = u; camVista = s.camera_em; }
  } catch { /* mantém a última imagem; a legenda mostra a hora dela */ }
  const tem = Boolean(s.camera_em && camUrl);
  $('camera').hidden = !tem; $('semcamera').hidden = tem; $('camhora').textContent = tem ? 'Câmera às ' + hora(camVista * 1000) : '';
  const arq = s.miniatura && s.impressora.imprimindo ? s.impressora.arquivo : null;
  if (arq && arq !== miniArq) { try { const u = await imagem('miniatura.png'); $('mini').src = u; if (miniUrl) URL.revokeObjectURL(miniUrl); miniUrl = u; miniArq = arq; } catch { miniArq = null; } }
  $('mini').hidden = !(arq && miniArq === arq);
}

function status(s) {
  const p = s.impressora, velho = Date.now() / 1000 - s.atualizado > 120;
  $('hora').textContent = 'Atualizado às ' + hora(s.atualizado * 1000);
  $('alerta').hidden = !velho; if (velho) $('alerta').textContent = 'Os dados pararam de atualizar. O que aparece abaixo pode estar desatualizado.';
  const nome = !p.conectada ? 'Sem conexão' : ESTADOS[p.estado] || p.estado;
  $('chip').textContent = nome; $('chip').className = 'chip ' + (!p.conectada || p.estado === 'failed' ? 'erro' : p.imprimindo ? 'marca' : 'ok');
  const rolos = (s.estoque && s.estoque.rolos) || [], uso = rolos.find(r => r.posicao && r.posicao === p.posicao_em_uso);
  $('arquivo').textContent = p.imprimindo ? p.arquivo || 'Impressão em andamento' : nome;
  $('detalhe').textContent = p.imprimindo ? [p.camadas ? `Camada ${p.camada} de ${p.camadas}` : '', uso ? `${uso.nome} (posição ${uso.posicao})` : p.posicao_em_uso ? `Posição ${p.posicao_em_uso}` : ''].filter(Boolean).join(' · ')
    : s.historico.length ? 'Última: ' + s.historico[0].arquivo : 'Nenhuma impressão registrada ainda';
  $('prog').hidden = !p.imprimindo; $('pct').textContent = num(p.progresso) + '%'; $('barra').value = p.progresso;
  $('fim').textContent = p.resta_s > 0 ? `faltam ${tempo(p.resta_s)} · termina ${hora(Date.now() + p.resta_s * 1000, true)}` : '';
  $('bico').textContent = p.conectada ? graus(p.bico, p.bico_alvo) : '—'; $('mesa').textContent = p.conectada ? graus(p.mesa, p.mesa_alvo) : '—';
  const a = s.ace;
  $('ace').textContent = a && a.ace_umidade != null ? num(a.ace_umidade) + '% de umidade' : '—';
  $('seca').textContent = !a ? '—' : a.ace_secando === 'ON' ? `${num(a.ace_alvo)} °C, até ${tempo(a.ace_restante * 60)}` : 'Desligada';
  preencher('rolos', rolos.map(r => linha(r.nome, [r.fabricante, r.posicao ? 'Posição ' + r.posicao : 'Estoque', r === uso ? 'carregado no bico' : '', r.preco_kg != null ? reais(r.preco_kg) + '/kg' : ''].filter(Boolean).join(' · '), r.resta == null ? '—' : num(r.resta) + ' g', r.resta != null && r.resta < 200 ? 'baixo' : '', r.cor)), 'Sem dados do Spoolman');
  $('avisos').replaceChildren(...((s.estoque && s.estoque.avisos) || []).map(t => el('li', t)));
  preencher('hist', s.historico.slice(0, 6).map(h => linha(h.arquivo, [FINAIS[h.status] || h.status, hora(h.inicio, true), h.duracao_s ? tempo(h.duracao_s) : ''].filter(Boolean).join(' · '), reais(h.custo), h.status === 'error' ? 'baixo' : '')), 'Nenhuma impressão registrada ainda');
  const c = s.custos || {};
  $('custos').replaceChildren(...[['Filamento + energia', reais(c.custo_30d)], ['Impressões', num(c.impressoes_30d)], ['Horas', num(c.horas_30d, 1)], ['Com falha', num(c.falhas_30d)], ['Filamento usado', c.filamento_30d == null ? '—' : num(c.filamento_30d) + ' g'], ['Energia/kWh', c.tarifa == null ? '—' : 'R$ ' + num(c.tarifa, 4)]].map(([t, v]) => { const d = el('div'); d.append(el('dt', t), el('dd', v)); return d; }));
}

function pedidos(p) {
  $('pedhora').textContent = 'às ' + hora(p.atualizado * 1000, true);
  $('pedidos').replaceChildren(...p.colunas.map(c => {
    const li = el('li', null, c.total ? '' : 'vazio'); li.append(el('strong', num(c.total)), el('span', c.nome));
    for (const i of c.itens.slice(0, 4)) { const t = el('p', i.titulo); if (i.prazo) t.append(el('small', 'Prazo: ' + new Date(i.prazo).toLocaleDateString('pt-BR'))); li.append(t); }
    return li;
  }));
  preencher('compras', p.compras.map(t => linha(t.replace(/^Comprar:\s*/, ''))), 'Nada para comprar');
}

let ocupado = false;
async function atualizar() {
  if (ocupado || document.hidden) return;
  ocupado = true;
  const [s, p] = await Promise.allSettled([ler('status.json'), ler('pedidos.json')]);
  try {
    if (s.status === 'fulfilled') { status(s.value); await imagens(s.value); }
    else { $('alerta').hidden = false; $('alerta').textContent = 'Não consegui carregar os dados da impressora. Vou tentar de novo em instantes.'; }
    if (p.status === 'fulfilled') pedidos(p.value); else $('pedhora').textContent = 'não carregou';
  } finally { ocupado = false; }
}
atualizar();
setInterval(atualizar, 15000);
document.addEventListener('visibilitychange', atualizar);
