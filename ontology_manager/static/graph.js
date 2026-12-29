'use strict';
try { if (localStorage.getItem('omDark') === '1') document.documentElement.classList.add('dark'); } catch { /* 저장소를 못 쓰면 밝은 테마 */ }
// 온톨로지 그래프 화면. 공통 도구(h, api, card ...)는 app.js 에 있다.
const NS = 'http://www.w3.org/2000/svg', NW = 138, NH = 46, GX = 70, GY = 14, LANE = 12;
function v(tag, attrs, ...kids) { const e = document.createElementNS(NS, tag); for (const [k, x] of Object.entries(attrs || {})) if (x != null) k.startsWith('on') ? e.addEventListener(k.slice(2), x) : e.setAttribute(k, x); for (const c of kids.flat()) if (c != null) e.append(c); return e; }
const cut = (t, n) => { let w = 0, o = ''; for (const c of t) { w += c.charCodeAt(0) > 255 ? 1.75 : 1; if (w > n) return o + '…'; o += c; } return o; };
const KIND = { relation: T('등록된 관계'), guess: T('추정 (같은 키 이름)'), lineage: T('리니지 (데이터 흐름)') };
const G = { data: null, key: '', scopes: null, terms: {}, pol: {}, lin: {} };
const short = id => id.split('.').slice(1).join('.');
const allTags = n => { const m = {}; n.tags.forEach(t => (m[t.name] = m[t.name] || []).push(T('테이블'))); n.columns.forEach(c => c.tags.forEach(t => (m[t.name] = m[t.name] || []).push(c.name))); return m; };

async function loadGraph(box, scope, fresh) {      // scope: '' 이면 현재 작업의 테이블, 아니면 DB 이름
  const key = scope || 'work:' + S.work.id + ':' + S.work.tables.join(',');
  if (!fresh && G.key === key && G.data) return G.data;
  const d = await runJob(api('graph', scope ? { db: scope } : { work: S.work.id }), box);
  Object.assign(G, { data: d, key, scope, pol: {}, lin: {}, terms: fresh ? {} : G.terms }); return d;
}
function scopeBar(box, scopes, onload) {
  if (G.scope === undefined) G.scope = S.work.tables.length ? '' : (scopes.dbs.includes(S.me.db) ? S.me.db : scopes.dbs[0] || '');
  const pick = sel({ '': T`이 작업의 테이블 (${S.work.tables.length})`, ...Object.fromEntries(scopes.dbs.map(d => [d, 'DB: ' + d])) }, G.scope, x => { G.scope = x; onload(); });
  return [field(T('범위'), pick), btn(T('Atlas 에서 새로 읽기'), () => onload(true))];
}

function layout(nodes, edges) {                     // N→1 방향으로 왼쪽에서 오른쪽. 연결이 없는 테이블은 아래에 모은다
  const link = edges.filter(e => e.from !== e.to), used = new Set(link.flatMap(e => [e.from, e.to])), on = nodes.filter(n => used.has(n.id)), off = nodes.filter(n => !used.has(n.id));
  const next = {}, prev = {}; for (const e of link) { (next[e.from] = next[e.from] || new Set()).add(e.to); (prev[e.to] = prev[e.to] || new Set()).add(e.from); }
  const rank = {}, state = {};                      // 0 없음, 1 방문 중, 2 끝. 순환은 방문 중인 노드로 가는 선을 무시해 끊는다
  const visit = id => { if (state[id] === 2) return rank[id]; if (state[id] === 1) return -1; state[id] = 1; let r = 0; for (const p of prev[id] || []) r = Math.max(r, visit(p) + 1); state[id] = 2; return rank[id] = r; };
  on.forEach(n => visit(n.id));
  const max = Math.max(0, ...Object.values(rank)), cols = Array.from({ length: max + 1 }, () => []);
  on.forEach(n => { if (!prev[n.id]) rank[n.id] = Math.max(0, Math.min(...[...next[n.id]].map(t => rank[t])) - 1); });
  on.forEach(n => cols[rank[n.id]].push(n.id));
  // 여러 칸을 건너는 선은 중간 칸마다 빈 자리(차선)를 잡아 테이블을 피해 지나가게 한다
  const lane = {}, nx = {}, pv = {}, tie = (a, b) => { (nx[a] = nx[a] || []).push(b); (pv[b] = pv[b] || []).push(a); };
  for (const key of new Set(link.map(e => JSON.stringify(rank[e.from] <= rank[e.to] ? [e.from, e.to] : [e.to, e.from])))) {
    const [f, t] = JSON.parse(key), via = []; let last = f;
    for (let k = rank[f] + 1; k < rank[t]; k++) { const id = `~${key}~${k}`; cols[k].push(id); via.push(id); tie(last, id); last = id; }
    tie(last, t); lane[key] = via;
  }
  const idx = {}, note = () => cols.forEach(c => c.forEach((id, i) => idx[id] = i - (c.length - 1) / 2)); note();
  for (let k = 0; k < 12; k++) {
    const side = k % 2 ? nx : pv;
    cols.forEach(c => { const w = Object.fromEntries(c.map(id => { const z = side[id] || []; return [id, z.length ? z.reduce((a, x) => a + idx[x], 0) / z.length : idx[id]]; })); c.sort((a, b) => w[a] - w[b]); }); note();
  }
  const real = cols.filter(c => c.length), size = id => (id[0] === '~' ? LANE : NH) + GY, tall = c => c.reduce((a, id) => a + size(id), 0), H = Math.max(0, ...real.map(tall)), pos = {}, mid = {};
  real.forEach((c, x) => { let y = 34 + (H - tall(c)) / 2; for (const id of c) { if (id[0] === '~') mid[id] = { x: 20 + x * (NW + GX), y: y + LANE / 2 }; else pos[id] = { x: 20 + x * (NW + GX), y }; y += size(id); } });
  const per = Math.max(5, Math.floor((real.length * (NW + GX)) / (NW + 14))), top = on.length ? H + 74 : 34;
  off.forEach((n, i) => pos[n.id] = { x: 20 + (i % per) * (NW + 14), y: top + Math.floor(i / per) * (NH + GY) });
  const xs = Object.values(pos);
  const via = (a, b) => (lane[JSON.stringify([a, b])] || []).map(id => mid[id]);
  return { pos, via, w: Math.max(400, ...xs.map(p => p.x + NW + 60)), h: Math.max(160, ...xs.map(p => p.y + NH + 20)), top: off.length ? top : 0 };
}

// Atlas 의 타입 이름 대신 무슨 작업이었는지로 풀어 쓴다. kind: flow 실제 흐름, place 테이블이 저장된 곳, temp 적재하며 잠깐 만든 것
function lineageWork(r, table, src) {
  const file = ['hdfs_path', 'fs_path'].includes(r.type) || r.type.startsWith('ozone_'), engine = { impala_process: 'Impala', hive_process: 'Hive', spark_process: 'Spark', sqoop_process: 'Sqoop' }[r.via] || '', [db, name] = table.split('.');
  if (/\.stg_\d{14}_[0-9a-f]{8}$/.test(r.name)) return { kind: 'temp', label: T('임시 테이블'), cls: '', note: T('Impala INSERT 로 옮김') };
  if (file && /\/\d{14}_[0-9a-f]{8}$/.test(r.name)) return { kind: 'temp', label: T('임시 폴더'), cls: '', note: T('변환한 Parquet 파일') };
  if (file && r.name.toLowerCase().endsWith(`/${db}.db/${name}`)) return { kind: 'place', label: T('저장 위치'), cls: '', note: T('이 테이블의 데이터 파일이 있는 곳') };
  if (src['src:' + r.name]) return { kind: 'flow', label: T('파일 적재'), cls: 'ok', note: T`${r.name.startsWith('ofs://') ? 'Ozone' : 'HDFS'} 원본 파일을 이 앱으로 적재` };
  if (file) return { kind: 'flow', label: T('폴더 연결'), cls: 'warn', note: engine ? T`${engine} 외부 테이블` : r.via };
  if (engine) return { kind: 'flow', label: engine + ' SQL', cls: 'warn', note: T('쿼리로 데이터를 옮김') };
  return { kind: 'flow', label: r.via && r.via !== 'Process' ? r.via : T('기타 작업'), cls: '', note: r.type };
}

// 원천 → 적재 → 스테이징 → 테이블 → 사용처를 동그라미로 잇고, 누른 단계의 상세를 아래에 보여 준다. 적재와 스테이징은 Atlas 에 기록이 있을 때만 나온다
const STEP = { source: 'M5 2h6l4 4v12H5zM11 2v4h4', load: 'M10 3v9M6 8l4 4 4-4M4 16h12', stage: 'M10 3l7 4-7 4-7-4zM3 11l7 4 7-4', table: 'M3 4h14v12H3zM3 8h14M8 8v8', use: 'M4 10h11M11 6l4 4-4 4' };
function lineageFlow(l, n, src, one) {
  const rows = [...l.up.map(r => [r, 'source']), ...l.down.map(r => [r, 'use'])].map(([r, side]) => { const w = lineageWork(r, n.id, src).kind; return [w === 'temp' ? (r.type.endsWith('_table') ? 'stage' : 'load') : w === 'place' ? 'table' : side, r]; }), of = k => rows.filter(x => x[0] === k).map(x => x[1]);
  const last = r => r.name.split('/').filter(Boolean).at(-1), det = h('div', { class: 'fdet', 'aria-live': 'polite' });
  const steps = [['source', T('원천'), T('이 테이블의 데이터가 온 곳입니다.'), T('기록된 원천이 없습니다.')], ['load', T('적재'), T('원본을 Parquet 파일로 바꿔 잠시 둔 폴더입니다.')], ['stage', T('스테이징'), T('Parquet 폴더를 읽는 임시 테이블입니다. 여기서 대상 테이블로 INSERT 합니다.')],
    ['table', T('테이블'), T('지금 보고 있는 테이블입니다.')], ['use', T('사용처'), T('이 테이블을 읽어 만든 곳입니다.'), T('이 테이블을 읽어 만든 자료가 아직 없습니다.')]].map(([k, t, note, none]) => ({ k, t, note, none, rows: of(k) })).filter(s => s.none || s.k === 'table' || s.rows.length);
  const row = steps.map(s => { const here = s.k === 'table', empty = !here && !s.rows.length;
    return h('button', { type: 'button', class: `fstep ${s.k}${empty ? ' empty' : ''}`, onclick: () => open(s) }, h('span', { class: 'fdot' }, v('svg', { viewBox: '0 0 20 20', width: 18, height: 18, 'aria-hidden': 'true' }, v('path', { d: STEP[s.k] })), !here && s.rows.length > 1 ? h('b', {}, s.rows.length) : null), h('span', { class: 'ft' }, s.t), h('small', {}, here ? short(n.id) : empty ? T('없음') : last(s.rows[0]))); });
  function open(s) {
    row.forEach((b, i) => b.setAttribute('aria-pressed', String(steps[i] === s)));
    put(det, h('b', {}, s.t), h('p', { class: 'quote' }, s.k !== 'table' && !s.rows.length ? s.none : s.note),
      s.k === 'table' ? h('dl', {}, [[T('이름'), n.id], [T('형식'), n.iceberg ? 'Iceberg' : null], [T('소유자'), n.owner], [T('컬럼'), n.columns.length + T('개')], [T('저장 위치'), s.rows.length ? s.rows.map(r => h('div', { class: 'code' }, r.name)) : null]].filter(x => x[1]).map(([k, x]) => [h('dt', {}, k), h('dd', {}, x)])) : s.rows.map(one));
  }
  open(steps[0].rows.length ? steps[0] : steps.find(s => s.k === 'table'));
  return h('div', {}, h('div', { class: 'flow' }, row), det);
}

async function pageGraph(box) {
  const err = h('div'), stage = h('div'); put(box, err, stage);
  try { G.scopes = G.scopes || await api('graph/scopes'); } catch (e) { fail(err, e); return; }
  const show = { relation: true, guess: true, lineage: true }; let zoom = 0;
  await draw();
  async function draw(fresh) {
    if (fresh === true) G.scopes = await api('graph/scopes');
    const bar = h('div', { class: 'row gbar' }), wait = h('div'); put(stage, bar, wait);
    add(bar, scopeBar(bar, G.scopes, x => draw(x).catch(e => fail(wait, e))));
    let d; try { d = await loadGraph(wait, G.scope, fresh === true); } catch (e) { fail(wait, e); return; }
    if (!d.nodes.length) { put(wait, card(T('온톨로지 그래프'), h('div', { class: 'empty' }, G.scope ? T('이 DB 에는 Atlas 에 등록된 테이블이 없습니다.') : T('이 작업의 테이블이 없거나 아직 Atlas 에 나타나지 않았습니다. 위에서 DB 를 골라 볼 수 있습니다.')))); return; }
    const by = Object.fromEntries(d.nodes.map(n => [n.id, n])), side = h('aside', { class: 'gside', 'aria-live': 'polite' }), canvas = h('div', { class: 'gcanvas' }), bottom = h('div');
    const nCols = d.nodes.reduce((a, n) => a + n.columns.length, 0), cnt = k => d.edges.filter(e => e.kind === k).length, srcs = d.sources || [], src = Object.fromEntries(srcs.map(s => [s.id, s]));
    const find = h('input', { type: 'text', placeholder: T('테이블, 컬럼, 태그, 용어 검색'), 'aria-label': T('그래프 검색'), oninput: e => search(e.target.value.trim().toLowerCase()) });
    add(bar, [h('span', { class: 'grow' }), h('span', { class: 'chips' }, [[T('테이블'), d.nodes.length], [T('컬럼'), nCols], [T('관계'), cnt('relation')], [T('리니지'), cnt('lineage')]].map(([t, n]) => h('span', { class: 'pill' }, t, ' ', h('b', {}, n.toLocaleString())))), find]);
    const toggles = Object.entries(KIND).map(([k, t]) => { const c = check('', show[k], x => { show[k] = x; paint(); }); c.append(h('i', { class: 'ln ' + k }), `${t} ${cnt(k)}`); return c; });
    put(wait, d.cut ? msg('warn', T`테이블이 많아 앞의 ${d.limit}개만 표시합니다. 작업에 필요한 테이블만 담아 '이 작업의 테이블' 로 보면 모두 볼 수 있습니다.`) : null, d.missing.length ? msg('warn', T('Atlas 에 아직 없는 테이블: ') + d.missing.join(', ')) : null,
      h('div', { class: 'gwrap' }, h('div', { class: 'gmain' }, h('section', { class: 'card' }, h('div', { class: 'glegend' }, toggles, h('span', { class: 'grow' }), btn('−', () => size(-1), { cls: 'sm' }), btn(T('전체 보기'), () => { zoom = Math.max(.2, Math.min(canvas.clientWidth / lay.w, canvas.clientHeight / lay.h, 1.15)); svg.setAttribute('width', lay.w * zoom); svg.setAttribute('height', lay.h * zoom); }, { cls: 'sm' }), btn('+', () => size(1), { cls: 'sm' })), canvas), bottom), grip('ggrip', 'gsidew', -1), side));
    let seen = 0; new ResizeObserver(() => { if (svg && !zoom && Math.abs(canvas.clientWidth - seen) > 2) { seen = canvas.clientWidth; size(0); } }).observe(canvas);
    let svg, lay, els = {}, picked = null, over = null, term = '', marks = () => {};
    function size(s) { zoom = s ? Math.max(.4, Math.min(2.5, (zoom || Math.min(1.15, Math.max(.82, canvas.clientWidth / lay.w))) * (s > 0 ? 1.2 : 1 / 1.2))) : 0; const k = zoom || Math.min(1.15, Math.max(.82, canvas.clientWidth / lay.w)); svg.setAttribute('width', lay.w * k); svg.setAttribute('height', lay.h * k); }
    function paint() {
      const es = d.edges.filter(e => show[e.kind] && !src[e.from]); lay = layout(d.nodes, es); over = null; els = { n: {}, e: [] };
      const mk = (id, c) => v('marker', { id, viewBox: '0 0 8 8', refX: 7, refY: 4, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' }, v('path', { d: 'M0 0L8 4L0 8z', fill: c }));
      svg = v('svg', { viewBox: `0 0 ${lay.w} ${lay.h}`, role: 'group', 'aria-label': T('온톨로지 그래프'), onclick: e => { if (e.target === svg) guide(); } }, v('defs', {}, mk('a-relation', '#5455f0'), mk('a-guess', '#8a87a8'), mk('a-lineage', '#ec622e')));
      const lines = v('g'), labels = v('g'), few = es.length <= 45, pair = {};
      for (const e of es) {
        const a = lay.pos[e.from], b = lay.pos[e.to], k = [e.from, e.to].sort().join('|'), i = pair[k] = (pair[k] || 0) + 1, dy = (i % 2 ? 1 : -1) * Math.floor(i / 2) * 9; let path, mx, my;
        if (e.from === e.to) { const x = a.x + NW - 34; path = `M${x} ${a.y}C${x - 6} ${a.y - 34},${x + 40} ${a.y - 34},${x + 20} ${a.y}`; mx = x + 12; my = a.y - 27; }
        else if (Math.abs(a.x - b.x) < 1) { const x = a.x + NW, y1 = a.y + NH / 2 + dy, y2 = b.y + NH / 2 + dy; path = `M${x} ${y1}C${x + 52} ${y1},${x + 52} ${y2},${x} ${y2}`; mx = x + 40; my = (y1 + y2) / 2; }
        else {
          const r = b.x > a.x, stops = (r ? lay.via(e.from, e.to) : lay.via(e.to, e.from).slice().reverse()).map(q => r ? [q.x, q.x + NW, q.y + dy] : [q.x + NW, q.x, q.y + dy]);
          let x = r ? a.x + NW : a.x, y = a.y + NH / 2 + dy; const x0 = x, y0 = y; path = `M${x} ${y}`;
          for (const [p1, p2, py] of [...stops, [r ? b.x : b.x + NW, null, b.y + NH / 2 + dy]]) { const m = (p1 - x) / 2; path += `C${x + m} ${y},${p1 - m} ${py},${p1} ${py}`; if (p2 != null) path += `L${p2} ${py}`; x = p2 ?? p1; y = py; }
          if (stops.length) { const q = stops[Math.floor((stops.length - 1) / 2)]; mx = (q[0] + q[1]) / 2; my = q[2]; } else { mx = (x0 + x) / 2; my = (y0 + y) / 2; }
        }
        const click = () => pickEdge(e), line = v('path', { d: path, class: 'gl ' + e.kind, 'marker-end': `url(#a-${e.kind})` }), hit = v('path', { d: path, class: 'ghit', onclick: click }, v('title', {}, `${e.from}${e.from_column ? '.' + e.from_column : ''} → ${e.to}${e.to_column ? '.' + e.to_column : ''}`));
        lines.append(line, hit); const t = e.label || (e.kind === 'lineage' ? '' : e.from_column), lab = t ? v('text', { x: mx, y: my - 4, class: 'glab', 'text-anchor': 'middle', onclick: click }, cut(t, 18)) : null;
        if (lab) { if (!few) lab.classList.add('quiet'); labels.append(lab); } els.e.push([e, line, lab]);
      }
      svg.append(lines);
      if (lay.top) svg.append(v('text', { x: 20, y: lay.top - 12, class: 'gnote' }, T('다른 테이블과 이어지지 않은 테이블')));
      for (const n of d.nodes) {
        const p = lay.pos[n.id], tags = Object.keys(allTags(n)).length, terms = new Set([...n.terms, ...n.columns.flatMap(c => c.terms)]).size, open = () => pickNode(n.id);
        const g = v('g', { class: 'gn' + (terms ? ' has' : ''), transform: `translate(${p.x} ${p.y})`, tabindex: 0, role: 'button', 'aria-label': `${n.id} ${n.comment}`, onclick: open, onkeydown: e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } } }, v('title', {}, n.id + (n.comment ? '\n' + n.comment : '')),
          v('rect', { width: NW, height: NH, rx: 8 }), v('text', { x: 10, y: 19, class: 't1' }, cut(n.comment || short(n.id), n.comment ? 18 : 17)), v('text', { x: 10, y: 37, class: 't2' }, cut(n.comment ? short(n.id) : T`컬럼 ${n.columns.length}`, terms || tags ? 13 : 21)),
          tags || terms ? v('text', { x: NW - 9, y: 37, class: 't3', 'text-anchor': 'end' }, terms ? T`용어 ${terms}` : T`태그 ${tags}`) : null);
        els.n[n.id] = g; svg.append(g);
      }
      svg.append(labels); put(canvas, svg); size(0); if (picked) { light(picked, null, term); if (picked.main) drawSources(picked.main); }
    }
    function drawSources(id) {                  // 테이블 아래에 겹쳐 그려 다른 테이블의 자리는 그대로 둔다
      const mine = show.lineage ? d.edges.filter(e => e.to === id && src[e.from]).map(e => src[e.from]) : [], at = lay.pos[id]; if (!mine.length || !at) return;
      const some = mine.slice(0, 5), y = i => at.y + NH + 30 + i * (NH + 8); over = v('g');
      over.append(v('path', { d: `M${at.x + NW / 2} ${y(0)}L${at.x + NW / 2} ${at.y + NH}`, class: 'gl lineage', 'marker-end': 'url(#a-lineage)' }));
      some.forEach((s, i) => { const parts = s.uri.split('/'), open = () => pickSource(s.id);
        over.append(v('g', { class: 'gn src', transform: `translate(${at.x} ${y(i)})`, tabindex: 0, role: 'button', 'aria-label': T('원본 파일') + ' ' + s.uri, onclick: open, onkeydown: e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); open(); } } }, v('title', {}, s.uri),
          v('rect', { width: NW, height: NH, rx: 3 }), v('text', { x: 10, y: 19, class: 't1' }, cut(parts.at(-1), 17)), v('text', { x: 10, y: 37, class: 't2' }, cut((s.uri.startsWith('ofs://') ? 'Ozone' : 'HDFS') + ' · ' + (parts.at(-2) || '/'), 21)))); });
      if (mine.length > some.length) over.append(v('text', { x: at.x + 10, y: y(some.length) + 8, class: 'gnote' }, T`외 ${mine.length - some.length}개`));
      svg.append(over); const need = y(some.length) + 14; if (need > lay.h) { lay.h = need; svg.setAttribute('viewBox', `0 0 ${lay.w} ${lay.h}`); size(0); }
    }
    function light(set, edges, t) { picked = set; term = t || ''; marks(); if (over) { over.remove(); over = null; } for (const [id, g] of Object.entries(els.n)) { g.classList.toggle('dim', !!set && !set.has(id)); g.classList.toggle('sel', !!set && (set.main === id || !!t && set.has(id))); }
      for (const [e, line, lab] of els.e) { const on = !set || (edges ? edges.includes(e) : set.main ? e.from === set.main || e.to === set.main : set.has(e.from) && set.has(e.to)); line.classList.toggle('dim', !on); if (lab) { lab.classList.toggle('dim', !on); lab.classList.toggle('loud', on && !!set); } } }
    function search(q) { if (!q) { light(null); return; } light(new Set(d.nodes.filter(n => [n.id, n.comment, ...n.terms, ...n.tags.map(t => t.name), ...n.columns.flatMap(c => [c.name, c.comment, ...c.terms, ...c.tags.map(t => t.name)])].some(x => String(x).toLowerCase().includes(q))).map(n => n.id).concat(d.edges.filter(e => src[e.from] && src[e.from].uri.toLowerCase().includes(q)).map(e => e.to)))); }
    const dl = rows => h('dl', {}, rows.filter(([, x]) => x != null && x !== '').map(([k, x]) => [h('dt', {}, k), h('dd', {}, x)]));
    function guide() { light(null); put(side, h('h3', {}, T('읽는 법')), dl([[T('상자'), T('테이블입니다. 누르면 컬럼, 분류(태그), 용어, 권한 정책, 리니지가 나옵니다. 보라색 상자는 업무 용어가 연결된 테이블입니다.')], [T('보라색 선'), T('등록된 키 관계입니다. 화살표는 키가 가리키는 방향(N→1)입니다.')], [T('점선'), T('컬럼 이름과 타입이 같아 추정한 관계입니다. 눌러서 확인한 뒤 등록할 수 있습니다.')], [T('주황색 선'), T('데이터가 흘러간 방향(리니지)입니다.')], [T('점선 상자'), T('적재한 원본 파일입니다. 테이블을 누르면 나옵니다.')]]),
      h('h3', {}, T('등록 현황')), dl([[T('테이블'), d.nodes.length + T('개')], [T('컬럼'), nCols.toLocaleString() + T('개')], [T('태그'), new Set(d.nodes.flatMap(n => Object.keys(allTags(n)))).size + T('종')], [T('관계'), T`등록 ${cnt('relation')} · 추정 ${cnt('guess')}` + (d.outside ? T` · 범위 밖 테이블을 가리키는 관계 ${d.outside}` : '')]])); }
    const tagList = ts => ts.length ? ts.map(t => h('span', { class: 'tag', title: Object.entries(t.attributes).map(([k, x]) => `${k}=${x}`).join(', ') + (t.own ? '' : T(' (전파된 태그)')) }, t.name)) : null;
    function pickSource(id) {
      const to = d.edges.filter(e => e.from === id); side.scrollTop = 0;
      put(side, h('h3', {}, T('원본 파일')), h('div', { class: 'code', style: 'overflow-wrap:anywhere' }, src[id].uri), h('h4', {}, T('적재한 테이블')), to.map(e => h('button', { type: 'button', class: 'glink', onclick: () => pickNode(e.to) }, e.to)));
    }
    function pickNode(id) {
      const n = by[id], near = new Set([id, ...d.edges.filter(e => show[e.kind] && (e.from === id || e.to === id)).flatMap(e => [e.from, e.to])]); near.main = id; light(near); drawSources(id); const from = d.edges.filter(e => e.to === id && src[e.from]);
      const pol = h('div', {}, h('span', { class: 'spin' })), lin = h('div', {}, h('span', { class: 'spin' })), rel = d.edges.filter(e => e.kind !== 'lineage' && (e.from === id || e.to === id));
      put(side, h('h3', {}, n.comment || short(id)), h('div', { class: 'code' }, id), dl([[T('소유자'), n.owner], [T('형식'), n.iceberg ? 'Iceberg' : null]]),
        from.length ? [h('h4', {}, T('원본 파일')), from.map(e => h('button', { type: 'button', class: 'glink', onclick: () => pickSource(e.from) }, src[e.from].uri))] : null,
        h('h4', {}, T('분류 · 태그')), n.tags.length ? tagList(n.tags) : h('p', { class: 'none' }, T('테이블에 직접 붙은 태그가 없습니다.')), h('h4', {}, T('업무 용어')), n.terms.length ? n.terms.map(t => h('span', { class: 'tag ok' }, t)) : h('p', { class: 'none' }, T('연결된 용어가 없습니다.')),
        h('h4', {}, T`컬럼 ${n.columns.length}`), h('div', { class: 'gcols' }, table([T('컬럼'), T('타입'), T('태그 · 용어')], n.columns.map(c => [h('td', {}, h('span', { class: 'code' }, c.name), c.comment ? h('div', { class: 'quote' }, c.comment) : null), h('td', { class: 'code' }, c.type), h('td', {}, tagList(c.tags), c.terms.map(t => h('span', { class: 'tag ok' }, t)))]))),
        h('h4', {}, T`관계 ${rel.length}`), rel.length ? rel.map(e => h('button', { type: 'button', class: 'glink', onclick: () => pickEdge(e) }, h('i', { class: 'ln ' + e.kind }), `${short(e.from)}.${e.from_column} → ${short(e.to)}.${e.to_column}`)) : h('p', { class: 'none' }, T('이 범위에 이어진 테이블이 없습니다.')),
        h('h4', {}, T('권한 정책 (Ranger)')), pol, h('h4', {}, T('리니지')), lin);
      side.scrollTop = 0;
      (G.pol[id] = G.pol[id] || api('graph/policies', { table: id, tags: allTags(n) })).then(ps => put(pol, ps.length ? ps.map(p => h('details', { class: 'gpol', open: p.source === '태그' }, h('summary', {}, h('span', { class: 'tag ' + (p.source === '태그' ? 'warn' : '') }, T(p.source)), p.name, p.enabled ? '' : T(' (꺼짐)')), h('div', { class: 'quote' }, `${p.type} · ${p.target}`), p.items.map(x => h('div', {}, x)))) : h('p', { class: 'none' }, T('이 테이블에 걸리는 정책이 없습니다.')))).catch(e => { delete G.pol[id]; put(pol, msg('bad', e.message)); });
      (G.lin[id] = G.lin[id] || api('graph/lineage?guid=' + encodeURIComponent(n.guid))).then(l => { const one = r => { const k = r.name.toLowerCase(), w = lineageWork(r, id, src);
          return h('div', { class: 'glr', style: 'margin-bottom:6px', title: `Atlas: ${r.type}${r.via ? ' · ' + r.via : ''}` }, w.kind === 'place' ? null : h('span', { class: 'tag ' + w.cls }, w.label), by[k] ? h('button', { type: 'button', class: 'glink', onclick: () => pickNode(k) }, r.name) : h('span', { class: 'code', style: 'min-width:0;overflow-wrap:anywhere' }, r.name), h('span', { class: 'quote' }, w.note + (r.deleted ? T(' · 삭제됨') : ''))); };
        put(lin, l.up.length || l.down.length ? lineageFlow(l, n, src, one) : h('p', { class: 'none' }, T('기록된 데이터 흐름이 없습니다.'))); }).catch(e => { delete G.lin[id]; put(lin, msg('bad', e.message)); });
    }
    function pickEdge(e) {
      light(new Set([e.from, e.to]), [e]); const box2 = h('div');
      put(side, h('h3', {}, e.label || KIND[e.kind]), dl([[T('종류'), KIND[e.kind]], [T('가리키는 쪽'), h('button', { type: 'button', class: 'glink', onclick: () => pickNode(e.from) }, e.from + (e.from_column ? '.' + e.from_column : ''))], [T('기준이 되는 쪽'), h('button', { type: 'button', class: 'glink', onclick: () => pickNode(e.to) }, e.to + (e.to_column ? '.' + e.to_column : ''))], [T('Atlas 태그'), e.tag]]),
        e.kind === 'lineage' ? null : [h('h4', {}, T('조인 조건')), h('pre', {}, `${e.from}.${e.from_column}\n  = ${e.to}.${e.to_column}`)], e.kind === 'guess' ? guessForm(e, box2) : null,
        e.kind === 'relation' && e.tag === G.scopes.relation_tag ? h('div', { style: 'margin-top:12px' }, btn(T('관계 해제'), () => { const dlg = dialog(T('관계 해제'), h('div', {}, T`${e.from}.${e.from_column} 에서 Atlas 태그 ${e.tag} 를 뗍니다. 테이블과 데이터는 바뀌지 않습니다.`), h('div', { class: 'next' }, btn(T('취소'), () => dlg.close()), btn(T('해제'), async () => { await api('graph/relation/remove', { tag: e.tag, guid: e.guid }); dlg.close(); toast(T('관계를 해제했습니다')); await draw(true); }, { cls: 'pri' }))); })) : null, box2);
    }
    function guessForm(e, out) { const name = text('', { placeholder: T('예: 주문한 고객') }); return h('div', { style: 'margin-top:12px' }, field(T('관계 이름 (선택)'), name), h('div', { style: 'margin-top:8px' }, btn(T('관계로 등록'), async () => { await api('graph/relation', { from: e.from, from_column: e.from_column, to: e.to, to_column: e.to_column, label: name.value }); toast(T('Atlas 에 관계를 등록했습니다')); await draw(true); }, { cls: 'pri', box: out }))); }
    paint(); guide(); termBox();
    async function termBox() {
      const gs = G.scopes.glossaries; if (!gs.length) { put(bottom, card(T('업무 용어'), h('div', { class: 'empty' }, T('Atlas 에 용어집이 없습니다.')))); return; }
      if (!gs.some(g => g.guid === G.gl)) G.gl = (gs.find(g => g.name === G.scopes.glossary) || gs[0]).guid;
      const area = h('div', {}, h('span', { class: 'spin' })), pick = sel(Object.fromEntries(gs.map(g => [g.guid, g.name])), G.gl, x => { G.gl = x; termBox(); }); pick.setAttribute('aria-label', T('용어집')); put(bottom, card(T('업무 용어'), area, pick));
      let ts; try { ts = await (G.terms[G.gl] = G.terms[G.gl] || api('graph/terms?glossary=' + encodeURIComponent(G.gl))); } catch (e) { delete G.terms[G.gl]; fail(area, e); return; }
      const where = {}; d.nodes.forEach(n => { where[n.guid] = [n.id, '']; n.columns.forEach(c => where[c.guid] = [n.id, c.name]); });
      const groups = { 전체: ts }; ts.forEach(t => (t.categories.length ? t.categories : []).forEach(c => (groups[c] = groups[c] || []).push(t))); const here = ts.filter(t => t.targets.some(g => where[g])); if (here.length) groups['이 그래프의 용어'] = here;
      marks = () => chips.querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.t === term)));
      const chips = h('div', { class: 'chips wrap' }), nav = h('div', { class: 'gtabs' }), open = k => { put(nav, Object.keys(groups).map(x => h('button', { type: 'button', 'aria-pressed': String(x === k), onclick: () => open(x) }, `${T(x)} ${groups[x].length}`)));
        put(chips, groups[k].map(t => h('button', { type: 'button', class: 'pill' + (t.targets.some(g => where[g]) ? ' in' : ''), 'data-t': t.guid, 'aria-pressed': String(t.guid === term), onclick: () => { if (term === t.guid) { guide(); return; } const at = t.targets.map(g => where[g]).filter(Boolean); light(at.length ? new Set(at.map(x => x[0])) : null, null, t.guid);
          put(side, h('h3', {}, t.name), dl([[T('정의'), t.definition || T('정의가 없습니다.')], [T('약어'), t.abbreviation], [T('동의어'), t.synonyms.join(', ')], [T('분류'), t.categories.join(', ')], [T('예시'), t.examples.join(', ')]]), h('h4', {}, T('연결된 곳')), at.length ? at.map(([n, c]) => h('button', { type: 'button', class: 'glink', onclick: () => pickNode(n) }, n + (c ? '.' + c : ''))) : h('p', { class: 'none' }, t.targets.length ? T`지금 범위 밖의 자료 ${t.targets.length}개에 연결되어 있습니다.` : T('연결된 테이블이 없습니다.'))); } }, t.name))); };
      put(area, nav, chips); open(here.length ? '이 그래프의 용어' : '전체'); if (!ts.length) put(area, h('div', { class: 'empty' }, T('이 용어집에는 용어가 없습니다.')));
    }
  }
}

function sourceCard(d, names) {              // 이 기능이 생기기 전에 적재한 테이블에 원본을 이어 준다
  const have = d.edges.filter(e => e.from.startsWith('src:')), list = h('div'), err = h('div', { style: 'margin-top:8px' }), t = sel(names, names[0]), path = text('', { placeholder: '/tmp/iceberg_loader/files/…/data.csv' });
  const show = () => put(list, have.length ? table([T('원본 파일'), T('테이블')], have.map(e => [h('td', { class: 'code' }, e.from.slice(4)), h('td', { class: 'code' }, e.to)])) : h('div', { class: 'empty' }, T('기록된 원본이 없습니다.'))); show();
  return card(T('원본 파일'), [h('p', { class: 'lead' }, T('새로 적재하면 원본이 자동으로 기록됩니다. 전에 적재한 테이블은 HDFS 나 Ozone 경로를 직접 연결하세요.')), list, S.me.admin ? h('div', { class: 'row', style: 'margin-top:12px' }, field(T('테이블'), t), field(T('원본 경로'), path, true), btn(T('원본 연결'), async () => { await api('graph/source', { table: t.value, path: path.value }); const from = 'src:' + path.value.trim(); if (!have.some(e => e.from === from && e.to === t.value)) have.push({ from, to: t.value }); path.value = ''; G.data = null; show(); put(err); toast(T('원본을 연결했습니다')); }, { cls: 'pri', box: err })) : null, err]);
}
async function pageRelations(box) {
  const err = h('div'), stage = h('div'); put(box, err, stage);
  try { G.scopes = G.scopes || await api('graph/scopes'); } catch (e) { fail(err, e); return; }
  await draw();
  async function draw(fresh) {
    const bar = h('div', { class: 'row gbar' }), wait = h('div'); put(stage, bar, wait); add(bar, scopeBar(bar, G.scopes, x => draw(x).catch(e => fail(wait, e))));
    let d; try { d = await loadGraph(wait, G.scope, fresh === true); } catch (e) { fail(wait, e); return; }
    const by = Object.fromEntries(d.nodes.map(n => [n.id, n])), names = d.nodes.map(n => n.id), out = h('div', { style: 'margin-top:10px' }), rel = d.edges.filter(e => e.kind === 'relation'), gs = d.edges.filter(e => e.kind === 'guess').map(e => ({ e, on: check('', false), name: text('', { placeholder: T('관계 이름 (선택)'), 'aria-label': T('관계 이름') }) }));
    if (names.length < 1) { put(wait, card(T('관계 연결'), h('div', { class: 'empty' }, T('이 범위에 테이블이 없습니다.')))); return; }
    const colSel = t => sel(by[t].columns.map(c => c.name)), side = first => { const t = sel(names, first), slot = h('span', {}); const fill = () => put(slot, colSel(t.value)); t.addEventListener('change', fill); fill(); return { t, slot, get: () => [t.value, slot.firstChild.value] }; };
    const a = side(names[0]), b = side(names[1] || names[0]), label = text('', { placeholder: T('예: 소유 고객') });
    const save = (f, fc, t, tc, l) => api('graph/relation', { from: f, from_column: fc, to: t, to_column: tc, label: l });
    put(wait, h('p', { class: 'lead' }, T`관계는 Atlas 컬럼에 ${G.scopes.relation_tag} 태그(참조 테이블, 참조 컬럼)로 저장됩니다. 테이블과 데이터는 바뀌지 않습니다.`),
      card(T`추정한 관계 ${gs.length}건`, gs.length ? [table([T('등록'), T('가리키는 컬럼'), T('기준 컬럼'), T('관계 이름')], gs.map(g => [g.on, h('td', { class: 'code' }, `${g.e.from}.${g.e.from_column}`), h('td', { class: 'code' }, `${g.e.to}.${g.e.to_column}`), g.name])), out, h('div', { class: 'next' }, btn(T('고른 관계 등록'), async () => {
        const pick = gs.filter(g => g.on.input.checked); if (!pick.length) throw new Error(T('등록할 관계를 고르세요.')); const bad = [];
        for (const g of pick) try { await save(g.e.from, g.e.from_column, g.e.to, g.e.to_column, g.name.value); } catch (x) { bad.push(x.message); }
        await draw(true); toast(T`${pick.length - bad.length}건을 등록했습니다`); if (bad.length) fail(err, new Error(bad.join('\n'))); else put(err); }, { cls: 'pri', box: out }))] : h('div', { class: 'empty' }, T('이름과 타입이 같은 키 컬럼을 찾지 못했습니다.'))),
      card(T('직접 연결'), [h('div', { class: 'row' }, field(T('가리키는 테이블 (N)'), a.t), field(T('컬럼'), a.slot), h('span', { class: 'chk' }, '→'), field(T('기준 테이블 (1)'), b.t), field(T('컬럼'), b.slot), field(T('관계 이름 (선택)'), label, true), btn(T('연결'), async () => { const [f, fc] = a.get(), [t, tc] = b.get(); if (f === t && fc === tc) throw new Error(T('같은 컬럼끼리는 연결할 수 없습니다.')); const r = await save(f, fc, t, tc, label.value); toast(r.status === '이미 있음' ? T('이미 등록된 관계입니다') : T('관계를 등록했습니다')); await draw(true); }, { cls: 'pri', box: err }))]),
      card(T`등록된 관계 ${rel.length}건`, rel.length ? table([T('관계 이름'), T('가리키는 컬럼'), T('기준 컬럼'), T('Atlas 태그')], rel.map(e => [e.label || T('(이름 없음)'), h('td', { class: 'code' }, `${e.from}.${e.from_column}`), h('td', { class: 'code' }, `${e.to}.${e.to_column}`), h('span', { class: 'tag' }, e.tag)])) : h('div', { class: 'empty' }, T('아직 등록된 관계가 없습니다.')), btn(T('그래프로 보기'), () => go('graph', 'view'), { cls: 'sm' })), sourceCard(d, names));
  }
}
