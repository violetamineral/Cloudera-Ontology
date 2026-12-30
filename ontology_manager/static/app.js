'use strict';
// ------------------------------------------------------------ 도구
const $ = s => document.querySelector(s);
function h(tag, attrs, ...kids) {            // 문자열은 항상 텍스트로 넣는다 (HTML 로 해석하지 않음)
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (k === 'value' || k === 'checked' || k === 'disabled') e[k] = v;
    else e.setAttribute(k, v === true ? '' : v);
  }
  add(e, kids);
  if (tag === 'select' && attrs && attrs.value != null) e.value = attrs.value;
  return e;
}
function add(e, kids) { for (const k of kids.flat(9)) if (k != null && k !== false) e.append(k.nodeType ? k : String(k)); return e; }
const put = (e, ...kids) => { e.replaceChildren(); return add(e, kids); };
async function api(path, data, method) {
  const form = data instanceof FormData;
  const r = await fetch('api/' + path, {
    method: method || (data === undefined ? 'GET' : 'POST'), headers: { 'X-OM': '1', 'X-OM-Lang': LANG, ...(data && !form ? { 'Content-Type': 'application/json' } : {}) },
    body: data === undefined ? undefined : form ? data : JSON.stringify(data) });
  let d; try { d = await r.json(); } catch { d = { error: T`서버 응답 오류 (HTTP ${r.status}). 새로고침해 보세요.` }; }
  if (!r.ok) throw Object.assign(new Error(d.error || T('오류')), { samples: d.samples || [] });
  return d;
}
async function runJob(p, box) {              // 진행 상황을 box 에 보여주며 끝날 때까지 기다린다
  const label = h('span', {}, T('시작')); if (box) put(box, h('div', { class: 'msg job' }, h('span', { class: 'spin' }), label));
  const { job } = await p;
  for (let wait = 300; ; wait = Math.min(wait + 200, 1500)) {
    const j = await api('jobs/' + job); label.textContent = j.step;
    if (j.done) { if (box) put(box); if (j.error) throw Object.assign(new Error(j.error), { samples: j.samples }); return j.result; }
    await new Promise(r => setTimeout(r, wait));
  }
}
function toast(m) { const t = $('#toast'); t.textContent = m; t.className = 'show'; clearTimeout(toast.t); toast.t = setTimeout(() => t.className = '', 2600); }
const msg = (kind, ...t) => h('div', { class: 'msg ' + kind, role: kind === 'bad' ? 'alert' : null }, t);
function fail(box, e) { put(box, msg('bad', e.message), samples(e.samples)); }
const btn = (label, onclick, o = {}) => h('button', { type: 'button', class: 'btn ' + (o.cls || ''), disabled: o.disabled, onclick: async ev => {
  const b = ev.currentTarget; b.disabled = true;
  try { await onclick(ev); } catch (e) { o.box ? fail(o.box, e) : toast(e.message); } finally { b.disabled = !!o.disabled; } } }, label);
const card = (title, body, right) => h('section', { class: 'card' }, h('h2', {}, title, right && h('span', { class: 'right' }, right)), h('div', { class: 'in' }, body));
const field = (label, el, wide) => h('label', { class: 'f' + (wide ? ' w' : '') }, h('span', {}, label), el);
const sel = (opts, value, onchange) => h('select', { value, onchange: onchange && (e => onchange(e.target.value)) },
  (Array.isArray(opts) ? opts.map(o => [o, o]) : Object.entries(opts)).map(([v, t]) => h('option', { value: v }, t)));
const text = (value, o = {}) => h('input', { type: 'text', value: value ?? '', ...o });
const check = (label, checked, onchange) => { const i = h('input', { type: 'checkbox', checked, onchange: onchange && (e => onchange(e.target.checked)) }); const l = h('label', { class: 'chk' }, i, label); l.input = i; return l; };
const table = (heads, rows) => h('div', { class: 'scroll' }, h('table', {}, h('thead', {}, h('tr', {}, heads.map((x, i) => h('th', { class: rows[0] && rows[0][i] && rows[0][i].className === 'n' ? 'n' : null }, x)))), h('tbody', {}, rows.map(r => h('tr', {}, r.map(c => c && c.tagName === 'TD' ? c : h('td', {}, c)))))));
const num = n => h('td', { class: 'n' }, n == null ? '' : Number(n).toLocaleString());
const size = n => n < 1024 ? n + ' B' : n < 1048576 ? (n / 1024).toFixed(1) + ' KB' : (n / 1048576).toFixed(1) + ' MB';
const more = (label, ...b) => h('details', {}, h('summary', {}, label), b);
const badge = s => h('span', { class: 'tag ' + ({ 완료: 'ok', 준비됨: 'ok', '이미 있음': '', 건너뜀: '', 실패: 'bad', 오류: 'bad', 미실행: 'warn', '확인 필요': 'warn' }[s] ?? '') }, T(s));
function samples(list) { return list && list.length ? more(T`변환하지 못한 값 ${list.length}건`, table(Object.keys(list[0]).map(k => T(k)), list.map(s => Object.keys(list[0]).map(k => String(s[k]))))) : null; }

// ------------------------------------------------------------ 상태와 틀
const S = { me: null, works: [], work: null, conn: '', menu: 'load', tab: {}, stage: {} };
const settingsPage = part => box => pageSettings(box, part);
const MENUS = {
  load: [T('데이터 적재'), { bulk: [T('일괄 적재'), pageBulk], single: [T('단건 적재'), pageSingle], docs: [T('문서 적재'), pageDocs] }],
  auto: [T('온톨로지 자동 생성'), { gen: [T('테이블로 자동 생성'), pageAuto], now: [T('적용 현황'), pageStatus] }],
  onto: [T('온톨로지 구성'), { map: [T('업무지시서 매핑'), pageMap], now: [T('적용 현황'), pageStatus] }],
  perm: [T('권한 설정'), { make: [T('정책 만들기'), pagePolicy], list: [T('정책 현황'), pagePolicies], docs: [T('문서 권한'), pageDocAccess] }],
  graph: [T('온톨로지 그래프'), { view: [T('그래프'), pageGraph], rel: [T('관계 연결'), pageRelations] }],
  admin: [T('관리'), { base: [T('기본 설정'), settingsPage('base')], adv: [T('고급 설정'), pageAdvanced] }] };
const ADVANCED = { impala: ['Impala', settingsPage('impala')], store: [T('스토리지'), settingsPage('store')], docs: [T('문서 검색'), settingsPage('docs')], gov: [T('온톨로지'), settingsPage('gov')], llm: ['LLM', settingsPage('llm')], work: [T('작업'), pageWorks] };
const PAGES = {};                             // 탭을 오가도 입력이 남도록 화면을 보관한다
// 화면 설정은 이 브라우저에만 저장한다. [이름, 기본값, 최소, 최대, 단위]
const VIEW = { sidew: [T('왼쪽 메뉴 너비'), 220, 160, 360, 'px'], pagew: [T('본문 너비'), 1180, 900, 2000, 'px'], gsidew: [T('그래프 상세 창 너비'), 330, 260, 720, 'px'], graphh: [T('그래프 높이'), 62, 35, 85, 'vh'] };
const store = (k, v) => { try { if (v === undefined) return localStorage.getItem(k); v === null ? localStorage.removeItem(k) : localStorage.setItem(k, v); } catch { return null; } };
const viewVal = k => { const [, d, lo, hi] = VIEW[k], n = Number(store('om_' + k)); return n ? Math.min(hi, Math.max(lo, n)) : d; };
function setView(k, n) {
  const [, , lo, hi, u] = VIEW[k];
  if (n !== undefined) store('om_' + k, n === null ? null : Math.round(Math.min(hi, Math.max(lo, n))));
  const v = viewVal(k); document.documentElement.style.setProperty('--' + k, v + u);
  const i = document.querySelector(`.vmenu [data-k=${k}]`); if (i) { i.value = v; i.previousElementSibling.textContent = v + u.replace('vh', '%'); }
}
function grip(cls, k, dir) {                  // 끌거나 ←→ 키로 너비를 바꾸고, 두 번 누르면 기본값
  const g = h('div', { class: cls, role: 'separator', tabindex: 0, 'aria-orientation': 'vertical', 'aria-label': VIEW[k][0] + T(' 조절'), title: T('끌어서 너비 조절 (두 번 누르면 기본값)'), ondblclick: () => setView(k, null),
    onkeydown: e => { const s = { ArrowLeft: -1, ArrowRight: 1 }[e.key]; if (s) { e.preventDefault(); setView(k, viewVal(k) + s * dir * 20); } },
    onpointerdown: e => {
      e.preventDefault(); const x = e.clientX, w = viewVal(k); g.setPointerCapture(e.pointerId); g.classList.add('on'); document.body.classList.add('drag');
      const move = m => { if (Math.abs(m.clientX - x) > 2) setView(k, w + (m.clientX - x) * dir); }, end = () => { g.removeEventListener('pointermove', move); g.classList.remove('on'); document.body.classList.remove('drag'); };
      g.addEventListener('pointermove', move); g.addEventListener('pointerup', end, { once: true }); g.addEventListener('pointercancel', end, { once: true }); } });
  return g;
}
function setLang(l) {                          // 문구는 화면을 열 때 정해지므로 다시 연다. 보던 작업과 화면은 그대로 이어진다
  if (l === LANG_PICK) return;
  store('om_lang', l === 'auto' ? null : l); try { sessionStorage.setItem('omBack', JSON.stringify({ work: S.work && S.work.id, conn: S.conn, menu: S.menu, tab: S.tab, adv: S.adv, scope: G.scope })); } catch { /* 첫 화면으로 열린다 */ }
  const u = new URL(location.href); u.searchParams.delete('lang'); if (l !== 'auto' && store('om_lang') !== l) u.searchParams.set('lang', l);
  if (u.href === location.href) location.reload(); else location.replace(u.href);
}
function viewTools() {
  const icon = d => { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), p = document.createElementNS('http://www.w3.org/2000/svg', 'path'); for (const [k, v] of Object.entries({ viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', 'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true' })) s.setAttribute(k, v); p.setAttribute('d', d); s.append(p); return s; };
  const langs = h('div', { class: 'vlang' }, h('span', { id: 'vlang' }, T('화면 언어')), h('div', { class: 'seg', role: 'group', 'aria-labelledby': 'vlang' }, Object.entries({ auto: T('브라우저'), ko: '한국어', en: 'English' }).map(([k, t]) => h('button', { type: 'button', lang: k === 'auto' ? null : k, 'aria-pressed': String(k === LANG_PICK), onclick: () => setLang(k) }, t))), h('small', {}, T("'브라우저' 는 브라우저 언어를 따릅니다. 바꾸면 화면을 다시 열고, 저장하지 않은 입력은 지워집니다.")));
  const menu = h('div', { class: 'vmenu', hidden: true }, langs, Object.entries(VIEW).map(([k, [t, , lo, hi, u]]) => h('label', {}, t, h('b', {}, viewVal(k) + u.replace('vh', '%')), h('input', { type: 'range', min: lo, max: hi, step: u === 'px' ? 10 : 1, 'data-k': k, value: viewVal(k), oninput: e => setView(k, Number(e.target.value)) }))),
    h('button', { type: 'button', class: 'reset', onclick: () => Object.keys(VIEW).forEach(k => setView(k, null)) }, T('기본값으로')));
  const gear = h('button', { type: 'button', class: 'ico', title: T('화면 설정'), 'aria-label': T('화면 설정'), 'aria-expanded': 'false', onclick: () => { menu.hidden = !menu.hidden; gear.setAttribute('aria-expanded', String(!menu.hidden)); } }, icon('M4 6h10M18 6h2M4 12h2M10 12h10M4 18h8M16 18h4M16 4v4M8 10v4M14 16v4'));
  const dark = h('button', { type: 'button', class: 'ico', title: T('밝게 / 어둡게'), 'aria-label': T('어두운 테마'), 'aria-pressed': String(document.documentElement.classList.contains('dark')), onclick: () => { const on = document.documentElement.classList.toggle('dark'); store('omDark', on ? '1' : null); dark.setAttribute('aria-pressed', String(on)); } }, icon('M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z'));
  return [h('div', { class: 'vwrap' }, gear, menu), dark];
}
Object.keys(VIEW).forEach(k => setView(k)); $('#side').after(grip('sgrip', 'sidew', 1));
document.addEventListener('pointerdown', e => { const m = $('.vmenu'); if (m && !m.hidden && !e.target.closest('.vwrap')) { m.hidden = true; m.previousElementSibling.setAttribute('aria-expanded', 'false'); } });
document.addEventListener('keydown', e => { const m = $('.vmenu'); if (e.key === 'Escape' && m) m.hidden = true; });
function frame() {
  const w = S.work, m = S.me; frame.logo = frame.logo || h('span', {}, h('img', { src: 'brand-logo', alt: 'CLOUDERA', onerror: e => e.target.replaceWith(h('span', { class: 'word' }, 'CLOUDERA')) }));
  put($('#top'), h('div', { class: 'brand' }, frame.logo, h('span', {}, T('온톨로지'))), h('span', { class: 'grow' }),
    h('label', {}, h('span', {}, T('작업')), h('select', { 'aria-label': T('작업'), value: w ? w.id : '', onchange: e => openWork(e.target.value) }, S.works.map(x => h('option', { value: x.id }, x.name)))),
    h('button', { type: 'button', onclick: newWork }, T('새 작업')),
    m.conns.length ? h('label', {}, h('span', {}, 'Impala'), sel(m.conns, S.conn, v => { S.conn = v; dbCache = null; })) : null,
    h('button', { type: 'button', class: m.login ? 'on' : '', onclick: loginDialog }, m.auth === 'kerberos' ? 'Kerberos' + (m.login ? '' : T(' (관리자 전용)')) : m.login ? T('로그인: ') + m.login : AUTH_NAME[m.auth]), viewTools());
  if (w) $('#top select').value = w.id;
  const c = { load: w ? w.tables.length : 0, auto: w && w.auto && w.auto.done ? w.auto.tags.filter(t => t.use).length : 0, onto: w ? w.applied.length : 0, perm: w ? w.policies.length : 0 }, unit = { load: T('테이블'), auto: T('태그'), onto: T('태그'), perm: T('정책') };
  put($('#side'), Object.entries(MENUS).map(([k, [t]], i) => [k === 'admin' && h('hr'), h('button', { type: 'button', title: t, 'aria-current': S.menu === k ? 'page' : null, onclick: () => go(k) },
    h('span', { class: 'no' + (c[k] ? ' done' : '') }, k === 'admin' ? '⚙' : i + 1), h('span', { class: 't' }, t), c[k] ? h('span', { class: 'cnt' }, `${unit[k]} ${c[k]}`) : null)]),
    h('div', { class: 'who', title: m.user }, h('span', { class: 'av' }, m.user.slice(0, 1).toUpperCase()), h('span', { class: 't' }, m.user)));
}
function go(menu, tab, fresh) {
  if (menu === 'admin' && ADVANCED[tab]) { S.adv = tab; tab = 'adv'; }      // 고급 설정 안의 항목은 이름만으로 바로 연다
  S.menu = menu; const tabs = MENUS[menu][1]; tab = S.tab[menu] = tab || S.tab[menu] || Object.keys(tabs)[0];
  frame();
  put($('#tabs'), Object.entries(tabs).map(([k, [t]]) => h('button', { type: 'button', role: 'tab', 'aria-selected': String(k === tab), onclick: () => go(menu, k) }, t)));
  const key = menu + '/' + tab, live = menu !== 'load';
  if (fresh || !PAGES[key] || live) { PAGES[key] = h('div'); const box = PAGES[key]; Promise.resolve().then(() => tabs[tab][1](box)).catch(e => fail(box, e)); }
  $('#page').className = 'page' + (key === 'graph/view' ? ' wide' : ''); put($('#page'), PAGES[key]);
}
async function openWork(id, scope) { S.work = await api('works/' + id); for (const k in PAGES) delete PAGES[k]; S.stage = {}; G.data = null; G.scope = scope; go(S.menu); }
const workName = () => { const t = new Date(), p = n => String(n).padStart(2, '0'); return { name: T`작업 ${p(t.getMonth() + 1)}-${p(t.getDate())} ${p(t.getHours())}:${p(t.getMinutes())}` }; };   // 서버가 아니라 쓰는 사람의 시각으로
async function newWork() { const w = await api('works', workName()); S.works = await api('works'); await openWork(w.id); toast(T('새 작업을 만들었습니다')); }
async function reload() { G.data = null; S.work = await api('works/' + S.work.id); frame(); }
function needTables(box, what) { put(box, card(what, h('div', { class: 'empty' }, T('이 작업에 테이블이 없습니다. 적재하거나 이미 있는 테이블을 골라 주세요.'), h('div', { style: 'margin-top:10px' }, btn(T('데이터 적재로 이동'), () => go('load')), ' ', btn(T('온톨로지에서 테이블 고르기'), () => go('onto', 'map')))))); }
function dialog(title, ...kids) { const d = h('dialog', { onclose: () => d.remove() }, h('h2', {}, title), h('div', { class: 'in' }, kids)); document.body.append(d); d.showModal(); return d; }
const AUTH_NAME = { kerberos: 'Kerberos', basic: T('Atlas·Ranger 로그인'), knox: T('Knox 인증') };
function loginDialog() {
  const kind = S.me.auth;
  if (kind === 'kerberos') { const d = dialog(T('Atlas·Ranger 연결'), h('div', {}, S.me.login ? T`앱 배포자의 Kerberos 티켓으로 Atlas 와 Ranger 에 접속합니다. 따로 로그인하지 않아도 됩니다.` : T('앱 배포자의 Kerberos 권한을 쓰는 방식이라 앱 관리자(ADMIN_USERS)만 사용할 수 있습니다.')), h('div', { class: 'next' }, btn(T('닫기'), () => d.close()))); return; }
  const id = text(S.me.user, { autocomplete: 'off' }), pw = h('input', { type: 'password', autocomplete: 'off' }), tok = h('textarea', { rows: 3, autocomplete: 'off' }), pc = h('input', { type: 'password', autocomplete: 'off' }), err = h('div');
  const send = async d => { S.me.login = (await api('login', d)).name; dlg.close(); G.scopes = G.data = null; toast(T('로그인했습니다')); go(S.menu); };
  const dlg = dialog(AUTH_NAME[kind], h('div', { class: 'lead', style: 'margin:0' }, kind === 'knox' ? T`Atlas 와 Ranger 는 ${S.me.user} 님의 권한으로 사용합니다. 비밀번호는 저장하지 않고, 토큰은 앱이 켜져 있는 동안만 메모리에 둡니다.` : T('입력한 계정의 권한으로 Atlas 와 Ranger 를 사용합니다. 파일에는 저장하지 않고, 최대 8시간 동안 앱 메모리에만 둡니다.')), err,
    kind === 'basic' ? field(T('아이디'), id) : null, field(kind === 'knox' ? T`${S.me.user} 비밀번호` : T('비밀번호'), pw), h('div', {}, btn(T('로그인'), () => send({ user: id.value, password: pw.value }), { cls: 'pri', box: err })),
    kind === 'knox' ? more(T('토큰을 직접 붙여 넣기'), field(T('Knox 토큰'), tok), field(T('Passcode (선택)'), pc), h('div', { style: 'margin-top:8px' }, btn(T('토큰 사용'), () => send({ token: tok.value, passcode: pc.value }), { box: err }))) : null,
    h('div', { class: 'next' }, S.me.login && btn(T('로그아웃'), async () => { await api('login', undefined, 'DELETE'); S.me.login = null; G.scopes = G.data = null; dlg.close(); go(S.menu); }), btn(T('닫기'), () => dlg.close())));
}

// ------------------------------------------------------------ 적재 공통
const STORAGE = { hdfs: 'HDFS', ozone: 'Ozone' }, CONFLICT = { rename: T('새 이름으로 저장'), overwrite: T('덮어쓰기'), fail: T('중단') }, BAD = { fail: T('적재 중단'), null: T('NULL 로 바꾸고 계속') };
let dbCache = null;
function dbInput(value, onchange) {
  if (S.me.dbs.length) return sel(S.me.dbs, value, onchange);
  const id = 'dl' + Math.random().toString(36).slice(2), list = h('datalist', { id });
  const fill = async () => { try { dbCache = dbCache || api('dbs?conn=' + encodeURIComponent(S.conn)); put(list, (await dbCache).map(d => h('option', { value: d }))); } catch { dbCache = null; } };
  const i = text(value, { list: id, onfocus: fill, onchange: e => onchange && onchange(e.target.value.trim().toLowerCase()) });
  const w = h('span', {}, i, list); w.input = i; return w;
}
const val = e => (e.input || e).value;
function picker(o) {                          // 폴더 + 파일 올리기 / 저장소의 기존 파일 고르기
  const kind = o.key, st = S.stage[kind] = S.stage[kind] || { stage: '', files: [] }, stamp = new Date(Date.now() - new Date().getTimezoneOffset() * 6e4).toISOString().slice(0, 16).replace(/\D/g, '');
  const list = h('div', { style: 'margin-top:10px' }), note = h('div', { style: 'margin-top:10px' }), browse = h('div');
  const base = s => { const b = S.me.folders[s]; return b && o.multi ? b.replace(/\/$/, '') + '/bulk_' + stamp : b; };
  const storage = sel(STORAGE, 'hdfs', v => { folder.value = base(v) || ''; folder.placeholder = v === 'ozone' ? T('/볼륨/버킷/폴더') : '/data/...'; put(browse); });
  const folder = text(base('hdfs')), conflict = sel(CONFLICT, 'rename');
  const set = async d => { st.stage = d.stage; st.files = d.files; draw(); await o.changed(st); };
  const send = async fs => {
    if (!fs.length) return;
    const total = [...fs].reduce((a, f) => a + f.size, 0); if (total > S.me.max_mb * 1048576) throw new Error(T`한 번에 ${S.me.max_mb.toLocaleString()}MB 까지 올릴 수 있습니다. 더 큰 파일은 저장소에 먼저 넣고 '폴더의 파일 쓰기' 를 이용하세요.`);
    put(note, h('div', { class: 'msg job' }, h('span', { class: 'spin' }), T`${fs.length}개 파일 올리는 중 (${size(total)})`));
    const f = new FormData(); f.append('stage', o.multi ? st.stage : ''); for (const x of fs) f.append('files', x, x.name);
    try { const d = await api('stage', f); put(note, d.skipped.length ? msg('warn', T('지원하지 않는 파일은 뺐습니다: ') + d.skipped.slice(0, 10).join(', ')) : null); await set(d); } catch (e) { fail(note, e); }
  };
  const input = (dir) => h('input', { type: 'file', hidden: true, multiple: o.multi, webkitdirectory: dir || null, accept: dir ? null : [...S.me.ext, ...(o.multi ? S.me.ddl_ext : [])].map(x => '.' + x).join(','), onchange: e => { const fs = [...e.target.files]; e.target.value = ''; send(fs).catch(x => fail(note, x)); } });
  const one = input(), dir = input(true);
  const drop = h('div', { class: 'drop', ondragover: e => { e.preventDefault(); drop.classList.add('over'); }, ondragleave: () => drop.classList.remove('over'), ondrop: e => { e.preventDefault(); drop.classList.remove('over'); send([...e.dataTransfer.files].slice(0, o.multi ? undefined : 1)).catch(x => fail(note, x)); } },
    h('div', { style: 'margin-bottom:8px' }, o.multi ? T('데이터 파일(CSV, TSV, TXT, JSON, Parquet, XLSX)과 DDL 파일(SQL, DDL)을 여기에 함께 끌어 놓으세요') : T('데이터 파일 하나를 여기에 끌어 놓으세요 (CSV, TSV, TXT, JSON, Parquet, XLSX)')), one, dir,
    btn(T('파일 선택'), () => one.click()), o.multi && btn(T('폴더째 선택'), () => dir.click()), btn(T('저장소 폴더의 파일 쓰기'), look, { box: note }));
  async function look() {
    const d = await api('folder', { storage: storage.value, folder: folder.value });
    const ok = d.items.filter(i => i.ok && (o.multi || !S.me.ddl_ext.includes(i.name.split('.').pop().toLowerCase())));
    if (!ok.length) { put(browse, msg('', d.exists ? T('이 폴더에는 적재할 수 있는 파일이 없습니다.') : T('아직 없는 폴더입니다. 파일을 올리면 만들어집니다.'))); return; }
    const pick = ok.map(i => { const c = h('input', { type: o.multi ? 'checkbox' : 'radio', name: 'pick' + kind, checked: o.multi, 'aria-label': i.name }); return [c, i]; });
    put(browse, h('div', { style: 'margin-top:12px' }), table(['', T('파일'), T('크기'), T('수정 시각')], pick.map(([c, i]) => [c, i.name, num(i.size), i.time])),
      h('div', { style: 'margin-top:8px' }, btn(T('고른 파일 불러오기'), async () => {
        const names = pick.filter(([c]) => c.checked).map(([, i]) => i.name); if (!names.length) throw new Error(T('파일을 고르세요.'));
        const r = await runJob(api('folder/fetch', { stage: '', storage: storage.value, folder: folder.value, names }), note); put(browse); await set(r); }, { box: note })));
  }
  function draw() {
    put(list, st.files.length ? table([T('파일'), T('종류'), T('크기'), ''], st.files.map(f => [f.name, f.ddl ? 'DDL' : f.remote ? T('저장소의 파일') : T('데이터'), h('td', {}, size(f.size)),
      btn(T('빼기'), async () => set(await api('stage/remove', { stage: st.stage, id: f.id })), { cls: 'sm' })])) : null);
  }
  draw();
  return { st, el: h('div', {}, h('div', { class: 'row', style: 'margin-bottom:12px' }, field(T('저장소'), storage), field(o.multi ? T('폴더 (없으면 새로 만듭니다)') : T('원본을 저장할 폴더'), folder, true), field(T('같은 파일이 있으면'), conflict)), drop, note, browse, list),
    opt: () => ({ storage: storage.value, folder: folder.value, on_conflict: conflict.value }) };
}
function results(box, res) {
  const n = {}; res.forEach(r => n[r.status] = (n[r.status] || 0) + 1);
  const sql = res.flatMap(r => r.report ? r.report.sql : []);
  put(box, card(T('적재 결과'), [msg(n['실패'] ? 'bad' : 'ok', Object.entries(n).map(([k, v]) => T`${T(k)} ${v}개`).join(', ')),
    table([T('상태'), T('테이블'), T('적재한 행'), T('전체 행'), T('내용')], res.map(r => [badge(r.status), r.table, num(r.report && r.report.file_rows), num(r.report && r.report.table_rows),
      h('td', {}, r.message, [...r.warnings, ...(r.report ? r.report.warnings : [])].map(w => h('div', { class: 'quote' }, w)),
        r.report && Object.keys(r.report.nulled).length ? h('div', { class: 'quote' }, T('NULL 로 바꾼 값: ') + Object.entries(r.report.nulled).map(([k, v]) => T`${k} ${v}건`).join(', ')) : null, samples(r.report ? r.report.samples : r.samples))])),
    sql.length ? more(T('실행한 SQL'), h('pre', {}, sql.join(';\n\n') + ';')) : null]),
    h('div', { class: 'next' }, btn(T('업무지시서로 온톨로지 구성'), () => go('onto', 'map'), { disabled: !S.work.tables.length }), btn(T('다음: 온톨로지 자동 생성'), () => go('auto', 'gen'), { cls: 'pri', disabled: !S.work.tables.length })));
}

// ------------------------------------------------------------ 적재: 일괄
function pageBulk(box) {
  const step2 = h('div'), step3 = h('div'), out = h('div');
  const p = picker({ key: 'bulk', multi: true, changed: inspect });
  put(box, h('p', { class: 'lead' }, T('폴더에 데이터 파일과 DDL 을 한꺼번에 올리고, 지정한 DB 에 Iceberg v2 테이블을 모두 만듭니다.')), S.me.admin ? null : msg('warn', T('적재는 앱 관리자만 할 수 있습니다.')), card(T('1. 폴더와 파일'), p.el), step2, step3, out);
  if (p.st.files.length) inspect(p.st).catch(e => fail(step2, e));
  async function inspect(st) {
    put(step3); put(out); if (!st.files.length) { put(step2); return; }
    const d = await api('bulk/inspect', { stage: st.stage }), rows = d.data.map(f => ({ ...f, use: true }));
    const stale = () => { put(step3); put(out); };
    const db = dbInput(S.me.db, stale), exists = sel({ skip: T('건너뛰기'), append: T('데이터 추가'), overwrite: T('데이터 교체') }, 'skip', stale), bad = sel(BAD, 'fail', stale), nul = text('NULL, \\N', { onchange: stale }), tz = sel(['Asia/Seoul', 'UTC'], 'Asia/Seoul', stale), loc = text('', { placeholder: T('비우면 DB 기본 위치'), onchange: stale });
    const mk = check(T('DB 가 없으면 만들기'), false, stale), stop = check(T('하나가 실패하면 나머지 중단'), false, stale), head = check(T('첫 행이 헤더'), true, stale);
    put(step2, card(T`2. 테이블 연결과 옵션`, [h('p', { class: 'lead' }, T`DDL 테이블 ${d.ddl_tables.length}개, 데이터 파일 ${rows.length}개. 파일 이름으로 테이블을 찾았습니다. 여러 파일에 같은 이름을 적으면 한 테이블에 함께 넣습니다.`),
      rows.length ? table(['', T('파일'), T('크기'), T('테이블'), 'DDL'], rows.map(r => { const has = h('td', {}); const show = () => put(has, d.ddl_tables.includes(r.table) ? badge('있음') : h('span', { class: 'tag warn' }, T('파일에서 추론'))); show();
        return [h('input', { type: 'checkbox', checked: true, 'aria-label': r.name + T(' 포함'), onchange: e => { r.use = e.target.checked; stale(); } }), r.name, size(r.size), text(r.table, { 'aria-label': r.name + T(' 테이블'), onchange: e => { r.table = e.target.value.trim().toLowerCase(); show(); stale(); } }), has]; })) : null,
      d.ignored.length ? more(T`실행하지 않는 문장 ${d.ignored.length}개 (CREATE TABLE 과 COMMENT ON 만 처리)`, h('pre', {}, d.ignored.join('\n'))) : null,
      h('div', { class: 'row', style: 'margin-top:14px' }, field(T('데이터베이스'), db), field(T('같은 테이블이 이미 있으면'), exists), field(T('타입에 맞지 않는 값'), bad), mk, stop),
      more(T('파일 읽기와 저장 위치'), h('div', { class: 'row' }, field(T('NULL 로 볼 문자열'), nul), field(T('시간대 저장 기준'), tz), field(T('테이블 저장 위치'), loc, true), head)),
      h('div', { class: 'next' }, btn(T('점검'), plan, { cls: 'pri', box: step3 }))]));
    async function plan() {
      put(out);
      const options = { ...p.opt(), db: val(db), exists: exists.value, bad_values: bad.value, nulls: nul.value, timezone: tz.value, location: loc.value, create_db: mk.input.checked, stop_on_error: stop.input.checked, has_header: head.input.checked };
      const r = await runJob(api('bulk/plan', { stage: st.stage, conn: S.conn, assigned: rows.filter(x => x.use).map(x => ({ id: x.id, table: x.table })), options }), step3);
      const err = r.tables.filter(t => t.error).length, conv = r.tables.flatMap(t => t.converted.map(c => `${t.table}: ${c}`)), sure = exists.value === 'overwrite' ? check(T('이미 있는 테이블의 데이터를 교체하는 데 동의합니다'), false, v => runB.disabled = !v) : null;
      const runB = btn(T`${r.tables.length}개 테이블 적재`, async () => {
        const q = await runJob(api('bulk/run', { stage: st.stage, plan: r.plan, work: S.work.id }), out); put(step3); await reload(); results(out, q.results); }, { cls: 'pri', box: out });
      runB.disabled = !!(err || sure);
      put(step3, card(T('3. 점검 결과'), [err ? msg('bad', T`오류가 있는 테이블이 ${err}개 있습니다. 고친 뒤 다시 점검하세요.`) : null,
        table([T('상태'), T('테이블'), T('구조'), T('컬럼'), T('파일'), T('내용')], r.tables.map(t => [badge(t.error ? '오류' : t.notes.length ? '확인 필요' : '준비됨'), t.table, t.origin, num(t.columns), t.files.join(', '), t.error || t.notes.map(n => h('div', {}, n))])),
        conv.length ? more(T`DDL 변환 내역 ${conv.length}건`, h('pre', {}, conv.join('\n'))) : null, more(T('실행할 DDL'), h('pre', {}, r.tables.map(t => t.ddl).filter(Boolean).join('\n\n'))), h('div', { class: 'next' }, sure, runB)]));
    }
  }
}

// ------------------------------------------------------------ 적재: 단건
const TYPES = ['STRING', 'INT', 'BIGINT', 'DOUBLE', 'FLOAT', 'BOOLEAN', 'DATE', 'TIMESTAMP', 'DECIMAL(18,0)', 'DECIMAL(18,2)', 'DECIMAL(18,4)', 'DECIMAL(38,0)', 'DECIMAL(38,6)', 'DECIMAL(38,10)'];
function pageSingle(box) {
  const step2 = h('div'), out = h('div'), read = { has_header: true, nulls: 'NULL, \\N' };
  const p = picker({ key: 'single', multi: false, changed: st => { read.sheet = ''; return profile(st); } });
  put(box, h('p', { class: 'lead' }, T('파일 하나를 보면서 컬럼명과 타입을 정하고 테이블 하나에 넣습니다.')), S.me.admin ? null : msg('warn', T('적재는 앱 관리자만 할 수 있습니다.')), card(T('1. 파일'), p.el), step2, out);
  if (p.st.files.length) profile(p.st).catch(e => fail(step2, e));
  async function profile(st) {
    put(out); const f = st.files[0]; if (!f) { put(step2); return; }
    const r = await runJob(api('single/profile', { stage: st.stage, id: f.id, ...read }), step2).catch(e => { fail(step2, e); return null; }); if (!r) return;
    const again = (k, v) => { read[k] = v; profile(st).catch(e => fail(step2, e)); };
    const cols = r.columns.map(c => ({ ...c, use: true })), area = h('div', { style: 'margin-top:12px' }), db = dbInput(S.me.db), tb = text(r.table), parts = text('', { placeholder: T('예: region, DAY(ordered_at)') }), ddl = h('textarea', { rows: 8, placeholder: 'CREATE TABLE ...' }), bad = sel(BAD, 'fail'), tz = sel(['Asia/Seoul', 'UTC'], 'Asia/Seoul');
    const how = sel({ new: T('파일에 맞춰 새로 만들기'), ddl: T('DDL 로 새로 만들기'), append: T('기존 테이블에 추가'), overwrite: T('기존 테이블 교체') }, 'new', draw), tf = field(T('테이블'), tb), sure = check(T('기존 데이터를 교체하는 데 동의합니다'), false);
    function draw() {
      const v = how.value; tf.hidden = v === 'ddl'; tf.style.display = v === 'ddl' ? 'none' : '';
      put(area, v === 'new' ? [table(['', T('파일 컬럼'), T('컬럼명'), T('타입'), T('설명')], cols.map((c, i) => [h('input', { type: 'checkbox', checked: c.use, 'aria-label': c.name + T(' 포함'), onchange: e => c.use = e.target.checked }), r.headers[i], text(c.name, { onchange: e => c.name = e.target.value.trim().toLowerCase() }), sel([...new Set([...TYPES, c.type])], c.type, x => c.type = x), text(c.comment, { onchange: e => c.comment = e.target.value })])), h('div', { style: 'margin-top:10px' }, field(T('파티션 (선택)'), parts))]
        : v === 'ddl' ? ddl : [msg('', T('파일의 컬럼을 이름이 같은 테이블 컬럼에 넣습니다.')), v === 'overwrite' ? sure : null]);
    }
    draw();
    const req = () => ({ stage: st.stage, id: f.id, work: S.work.id, conn: S.conn, ...read, how: how.value, table: tb.value, columns: cols, partitions: parts.value, ddl: ddl.value, options: { ...p.opt(), ...read, db: val(db), bad_values: bad.value, timezone: tz.value } });
    const pre = h('div', { style: 'margin-top:10px' });
    put(step2, card(T`2. 내용 확인`, [h('div', { class: 'row', style: 'margin-bottom:10px' }, r.sheets.length ? field(T('시트'), sel(r.sheets, read.sheet || r.sheets[0], v => again('sheet', v))) : null,
      r.kind === 'csv' ? [field(T('구분자'), sel({ '': T('자동'), ',': T('쉼표'), '\t': T('탭'), '|': T('파이프'), ';': T('세미콜론') }, read.delimiter || '', v => again('delimiter', v))), field(T`인코딩 (${r.encoding})`, sel({ '': T('자동'), 'utf-8': 'UTF-8', cp949: 'CP949', 'utf-16': 'UTF-16' }, read.encoding || '', v => again('encoding', v)))] : null,
      r.kind !== 'parquet' ? [field(T('NULL 로 볼 문자열'), text(read.nulls, { onchange: e => again('nulls', e.target.value) })), r.kind === 'json' ? null : check(T('첫 행이 헤더'), read.has_header, v => again('has_header', v))] : null, h('span', { class: 'chk' }, T`${r.rows.toLocaleString()}행, ${r.headers.length}개 컬럼${r.records ? T` ('${r.records}' 목록)` : ''}`)),
      more(T('앞부분 보기'), table(r.headers, r.preview.map(x => x.map(v => v == null ? h('td', { class: 'quote' }, 'NULL') : v))))]),
      card(T('3. 테이블'), [h('div', { class: 'row' }, field(T('방식'), how), field(T('데이터베이스'), db), tf, field(T('타입에 맞지 않는 값'), bad), field(T('시간대 저장 기준'), tz)), area, pre,
        h('div', { class: 'next' }, btn(T('DDL 보기'), async () => { if (!['new', 'ddl'].includes(how.value)) { put(pre, msg('', T('기존 테이블에 넣을 때는 DDL 을 실행하지 않습니다.'))); return; } const d = await api('single/run', { ...req(), preview: true }); put(pre, h('pre', {}, d.ddl), d.notes.length ? more(T`변환 내역 ${d.notes.length}건`, h('pre', {}, d.notes.join('\n'))) : null); }, { box: pre }),
          btn(T('적재'), async () => { if (how.value === 'overwrite' && !sure.input.checked) throw new Error(T('데이터 교체에 동의해 주세요.')); const q = await runJob(api('single/run', req()), out); await reload(); results(out, q.results); }, { cls: 'pri', box: out }))]));
  }
}

// ------------------------------------------------------------ 온톨로지: 매핑
function pageAuto(box) { pageMap(box, true); }
function pageMap(box, auto) {                // auto: 업무지시서 없이 테이블만 보고 만든다
  const w = S.work, tbox = h('div'), dbox = h('div'), pbox = h('div'), jbox = h('div'), out = h('div');
  put(box, h('p', { class: 'lead' }, auto ? T('업무지시서나 용어집이 없어도 테이블 이름, 컬럼, 설명을 보고 분류(태그), 업무 용어, 테이블 관계, 권한을 제안합니다. 확인하고 고친 뒤 적용합니다.') : T('업무지시서를 테이블·컬럼과 매핑해 Atlas 분류(태그)와 업무 용어를 제안합니다. 확인하고 고친 뒤 적용합니다.')),
    S.me.login ? null : msg('warn', S.me.auth === 'kerberos' ? T('Atlas 는 앱 관리자만 사용할 수 있습니다.') : T('Atlas 를 쓰려면 먼저 오른쪽 위에서 로그인하세요.')), S.me.llm ? null : msg('', T('LLM 이 설정되지 않아 단순 규칙으로만 매핑합니다. 관리 > LLM 에서 주소와 모델을 넣으면 문맥까지 보고 제안합니다.')), tbox, dbox, jbox, pbox, out);
  drawTables(); (auto ? drawAuto : drawDoc)(); const saved0 = auto ? w.auto : w.plan; if (saved0) drawPlan(saved0);
  function drawAuto() {
    const data = check(T`데이터도 함께 보기 (테이블마다 ${5}행을 LLM 으로 보냅니다)`, false); data.input.disabled = !S.me.admin || !S.me.llm;
    put(dbox, card(T('2. 자동 생성'), [data, h('div', { class: 'quote' }, T('컬럼 설명이 없을 때 켜면 더 정확합니다. 개인정보가 들어 있을 수 있으니 LLM 으로 보내도 되는 데이터인지 먼저 확인하세요.')),
      h('div', { class: 'next' }, btn(w.auto ? T('다시 생성') : T('온톨로지 생성'), async () => { put(pbox); put(out); const p = await runJob(api(`works/${w.id}/auto`, { conn: S.conn, sample: data.input.checked }), jbox); w.auto = p; drawAuto(); drawPlan(p); }, { cls: 'pri', box: jbox }))]));
  }
  function drawTables() {
    const add = h('div'), save = async t => { S.work = await api(`works/${w.id}/tables`, { tables: t }); w.tables = S.work.tables; frame(); drawTables(); };
    put(tbox, card(T('1. 대상 테이블'), [w.tables.length ? h('div', {}, w.tables.map(t => h('span', { class: 'tag' }, t, ' ', h('button', { type: 'button', class: 'btn sm', style: 'border:0;background:none;padding:0 2px', 'aria-label': t + T(' 빼기'), onclick: () => save(w.tables.filter(x => x !== t)).catch(e => toast(e.message)) }, '×')))) : h('div', { class: 'empty' }, T('적재한 테이블이 자동으로 들어옵니다. 이미 있는 테이블도 추가할 수 있습니다.')), add],
      btn(T('이미 있는 테이블 추가'), () => {
        const db = dbInput(S.me.db), list = h('div', { style: 'margin-top:8px;max-height:220px;overflow:auto' }); let picks = [];
        put(add, h('div', { class: 'row', style: 'margin-top:12px' }, field(T('데이터베이스'), db), btn(T('테이블 보기'), async () => { const d = val(db), ts = await api(`tables?conn=${encodeURIComponent(S.conn)}&db=${encodeURIComponent(d)}`); picks = ts.map(t => [d + '.' + t, check(t, w.tables.includes(d + '.' + t))]); put(list, ts.length ? picks.map(([, c]) => h('div', {}, c)) : h('div', { class: 'empty' }, T('테이블이 없습니다.'))); }, { box: list }),
          btn(T('고른 테이블 추가'), () => save([...w.tables, ...picks.filter(([, c]) => c.input.checked).map(([n]) => n)]), { cls: 'pri', box: list })), list);
      }, { cls: 'sm' })));
  }
  function drawDoc() {
    const err = h('div', { style: 'margin-top:8px' }), ta = h('textarea', { rows: 7, placeholder: T('업무지시서 내용을 붙여 넣으세요') });
    const saved = r => { S.work = r; Object.assign(w, r); put(pbox); put(out); drawDoc(); };
    const file = h('input', { type: 'file', hidden: true, multiple: true, accept: S.me.doc_ext.map(x => '.' + x).join(','), onchange: async e => { const fs = [...e.target.files], bad = []; e.target.value = ''; let r = null; for (const x of fs) { const f = new FormData(); f.append('file', x, x.name); try { r = await api(`works/${w.id}/doc`, f); } catch (q) { bad.push(`${x.name}: ${q.message}`); } } if (r) saved(r); if (bad.length) fail(jbox, new Error(bad.join('\n'))); else put(jbox); } });
    const found = d => { const r = d.raw || {}, n = [['terms', T('용어')], ['tags', T('태그')], ['relations', T('관계')], ['policies', T('권한')]].filter(([k]) => (r[k] || []).length).map(([k, t]) => `${t} ${r[k].length}`); return n.length ? n.join(', ') + T(' (표에서 바로 읽음)') : T('LLM 이 글로 읽습니다'); };
    put(dbox, card(T('2. 업무지시서와 정의서'), [file, w.docs.length ? table([T('문서'), T('분량'), T('읽은 내용'), ''], w.docs.map(d => [h('td', {}, h('b', {}, d.name), more(T('내용 보기'), h('pre', { style: 'white-space:pre-wrap' }, d.text.slice(0, 20000)))), d.text.length.toLocaleString() + T('자'), found(d), btn(T('빼기'), async () => saved(await api(`works/${w.id}/doc/remove`, { name: d.name })), { cls: 'sm' })])) : h('div', { class: 'empty' }, T('Word(.docx), Excel(.xlsx), Markdown, 텍스트 파일을 여러 개 올릴 수 있습니다.')),
      more(T('Excel 표를 바로 읽으려면'), h('div', {}, T('시트의 제목 줄에 아래 이름이 있으면 LLM 없이 그대로 옮깁니다.'), h('ul', {}, h('li', {}, T('용어집: 용어, 정의 (선택: 테이블, 컬럼)')), h('li', {}, T('태그 매핑: 테이블, 컬럼, 태그')), h('li', {}, T('권한 정의: 태그, 권한, 대상 (선택: 마스킹방식)')), h('li', {}, T('테이블 관계: 테이블, 컬럼, 참조테이블, 참조컬럼 (선택: 관계명)'))))),
      more(T('직접 입력'), ta, h('div', { class: 'next' }, btn(T('저장'), async () => saved(await api(`works/${w.id}/doc`, { text: ta.value })), { box: err }))), err,
      h('div', { class: 'next' }, btn(T('매핑 제안 만들기'), async () => { put(pbox); put(out); const p = await runJob(api(`works/${w.id}/propose`, { conn: S.conn }), jbox); w.plan = p; drawPlan(p); }, { cls: 'pri', box: jbox, disabled: !w.docs.length }))], btn(T('문서 추가'), () => file.click(), { cls: 'sm' })));
  }
  function drawPlan(p) {
    const cols = Object.fromEntries(p.schema.map(t => [`${t.db}.${t.table}`, t.columns.map(c => c.name)])), proof = x => x.auto ? h('div', { class: 'quote' }, h('span', { class: 'tag ' + (x.sure ? '' : 'warn') }, x.sure ? T('테이블에서 추정') : T('확인 필요')), x.evidence) : x.proven ? h('div', { class: 'quote' }, h('span', { class: 'tag ok' }, T('문서에 있음')), x.evidence) : x.manual ? h('span', { class: 'tag' }, T('직접 추가')) : h('div', { class: 'quote' }, h('span', { class: 'tag warn' }, T('문서에서 못 찾음')), x.evidence);
    const use = x => h('input', { type: 'checkbox', checked: x.use, 'aria-label': T('적용'), onchange: e => x.use = e.target.checked }), names = () => [...new Set([...p.known, ...p.classifications.map(c => c.name)])];
    const rels = p.relations || [], pols = p.policies || [];
    const cls = h('datalist', { id: 'cls' }), tagBox = h('div'), clsBox = h('div'); const prop = check(T('계보(lineage)를 따라 하위 테이블에도 전파'), false);
    function sync(from, to) { if (from && !p.known.includes(from) && !p.tags.some(t => t.classification === from)) p.classifications = p.classifications.filter(c => c.name !== from); if (to && !names().includes(to)) p.classifications.push({ name: to, parent: '', description: '' }); }
    function drawCls() {
      put(cls, names().map(n => h('option', { value: n })));
      put(clsBox, p.classifications.length ? table([T('새 분류'), T('상위 분류'), T('설명')], p.classifications.map(c => [h('td', { class: 'code' }, c.name), sel({ '': T('(없음)'), ...Object.fromEntries(names().filter(n => n !== c.name).map(n => [n, n])) }, c.parent, v => c.parent = v), text(c.description, { 'aria-label': c.name + T(' 설명'), onchange: e => c.description = e.target.value })])) : h('div', { class: 'empty' }, T('새로 만들 분류가 없습니다. 이미 있는 분류만 사용합니다.')));
    }
    function drawTags() {
      put(tagBox, p.tags.length ? table([T('적용'), T('테이블'), T('컬럼'), T('분류(태그)'), T('근거'), T('이유')], p.tags.map(t => [use(t), sel(Object.keys(cols), t.table, v => { t.table = v; t.column = ''; drawTags(); }), sel({ '': T('(테이블 전체)'), ...Object.fromEntries((cols[t.table] || []).map(c => [c, c])) }, t.column, v => t.column = v),
        h('td', {}, text(t.classification, { list: 'cls', 'aria-label': T('분류'), onchange: e => { const old = t.classification; t.classification = e.target.value.trim(); sync(old, t.classification); drawCls(); } }), h('span', { class: 'tag ' + (p.known.includes(t.classification) ? '' : 'warn') }, p.known.includes(t.classification) ? T('기존') : T('새로 만듦'))), proof(t), t.reason])) : h('div', { class: 'empty' }, auto ? T('태그를 붙일 컬럼을 찾지 못했습니다. 직접 추가할 수 있습니다.') : T('지시서에서 연결할 컬럼을 찾지 못했습니다. 직접 추가할 수 있습니다.')));
    }
    drawCls(); drawTags();
    put(pbox, cls, p.notes.map(n => msg('', n)), card(T`3. 분류(태그) 매핑 ${p.tags.length}건`, tagBox, btn(T('직접 추가'), () => { p.tags.push({ use: true, manual: true, table: Object.keys(cols)[0], column: '', classification: names()[0] || 'NEW_TAG', reason: '', evidence: '' }); sync('', p.tags.at(-1).classification); drawCls(); drawTags(); }, { cls: 'sm' })),
      card(T`4. 새로 만들 분류`, clsBox), p.terms.length ? card(T`5. 업무 용어 ${p.terms.length}건`, table([T('적용'), T('용어'), T('정의'), T('연결 대상'), T('근거')], p.terms.map(t => [use(t), text(t.name, { onchange: e => t.name = e.target.value.trim() }), h('textarea', { rows: 2, value: t.definition, onchange: e => t.definition = e.target.value }), h('td', { class: 'code' }, t.targets.map(x => h('div', {}, x))), proof(t)]))) : null,
      rels.length ? card(T`${p.terms.length ? 6 : 5}. 테이블 관계 ${rels.length}건`, table([T('적용'), T('가리키는 컬럼'), T('기준 컬럼'), T('관계 이름'), T('근거')], rels.map(r => [use(r), h('td', { class: 'code' }, `${r.from_table}.${r.from_column}`), h('td', { class: 'code' }, `${r.to_table}.${r.to_column}`), text(r.label, { 'aria-label': T('관계 이름'), onchange: e => r.label = e.target.value.trim() }), r.guess ? h('span', { class: 'tag' }, T('컬럼 이름이 같아 추정')) : proof(r)]))) : null,
      auto && pols.length ? card(T`권한 제안 ${pols.length}건`, [h('p', { class: 'lead' }, T('고른 권한은 Atlas 에 적용한 뒤 권한 설정 단계에 미리 채워집니다. 대상을 확인하고 거기서 Ranger 에 적용하세요.')), table([T('적용'), T('태그'), T('정책'), T('마스킹 방식'), T('대상'), T('근거')], pols.map(x => [use(x), h('td', { class: 'code' }, x.tag), { allow: T('조회 허용'), deny: T('조회 차단'), mask: T('마스킹') }[x.kind], x.kind === 'mask' ? x.mask : '', x.who || T('(직접 선택)'), proof(x)]))]) : null,
      p.dropped.length ? more(T`맞지 않아 뺀 제안 ${p.dropped.length}건`, h('pre', {}, p.dropped.join('\n'))) : null,
      h('div', { class: 'next' }, prop, btn(T('Atlas 에 적용'), async () => {
        if (!p.tags.some(t => t.use) && !p.terms.some(t => t.use) && !rels.some(t => t.use)) throw new Error(T('적용할 항목을 고르세요.'));
        const r = await runJob(api(`works/${w.id}/apply`, { classifications: p.classifications, tags: p.tags, terms: p.terms, relations: rels, policies: pols, source: auto ? 'auto' : 'plan', propagate: prop.input.checked }), out); await reload(); Object.assign(w, S.work);
        const bad = r.results.filter(x => x.status === '실패').length;
        put(out, card(T('적용 결과'), [msg(bad ? 'bad' : 'ok', bad ? T`${r.results.length}건 중 ${bad}건이 실패했습니다. 실패한 항목을 고친 뒤 다시 적용하면 이미 끝난 항목은 건너뜁니다.` : T`${r.results.length}건을 모두 처리했습니다.`), table([T('상태'), T('종류'), T('대상'), T('내용')], r.results.map(x => [badge(x.status), T(x.kind), h('td', { class: 'code' }, x.target), x.message]))]),
          h('div', { class: 'next' }, btn(T('그래프로 보기'), () => go('graph', 'view')), btn(T('다음: 권한 설정'), () => go('perm', 'make'), { cls: 'pri', disabled: !S.work.applied.length })));
      }, { cls: 'pri', box: out })));
  }
}
async function pageStatus(box) {
  if (!S.work.tables.length) return needTables(box, T('적용 현황'));
  put(box, h('div', { class: 'msg job' }, h('span', { class: 'spin' }), T('Atlas 에서 읽는 중')));
  const d = await api(`works/${S.work.id}/status`), tg = l => l.map(t => h('span', { class: 'tag' }, t));
  put(box, h('p', { class: 'lead' }, T('이 작업의 테이블에 지금 Atlas 에서 붙어 있는 태그와 용어입니다.')), d.map(t => card(t.table, t.found ? table([T('대상'), T('태그'), T('용어')], [[T('테이블 전체'), tg(t.tags), tg(t.terms)], ...t.columns.map(c => [h('td', { class: 'code' }, c.name), tg(c.tags), ''])]) : msg('warn', T('Atlas 에 아직 없습니다. 테이블을 만든 뒤 Atlas 에 나타나기까지 시간이 걸릴 수 있습니다.')))));
}

// ------------------------------------------------------------ 권한
async function pagePolicy(box) {
  put(box, h('div', { class: 'msg job' }, h('span', { class: 'spin' }), T('Ranger 에서 읽는 중')));
  const d = await api('ranger'), w = S.work, prev = h('div'), rows = [], area = h('div');
  const once = new Set(), from = [...(w.plan && w.plan.policies || []), ...(w.auto && w.auto.done ? w.auto.policies.filter(p => p.use) : [])];     // 자동 생성은 적용한 것만 가져온다
  const sug = from.filter(p => { const k = [p.tag, p.kind, p.kind === 'mask' ? p.mask : '', p.who].join('|').toLowerCase(); return !once.has(k) && once.add(k); }).filter(p => w.applied.includes(p.tag) || d.tags.includes(p.tag));
  const named = (k, who) => d.principals[k].filter(n => who.split(/[,/;]/).some(x => x.trim().toLowerCase() === n.toLowerCase()));   // Ranger 에 있는 이름과 똑같을 때만 미리 채운다
  for (const p of sug) rows.push({ tag: p.tag, kind: p.kind, mask: p.mask, roles: named('roles', p.who), groups: named('groups', p.who), users: named('users', p.who), hint: [p.who && T('대상: ') + p.who, p.evidence].filter(Boolean).join(' / ') });
  if (!rows.length) rows.push({ tag: w.applied[0] || '', kind: 'allow', mask: 'MASK', roles: [], groups: [], users: [], hint: '' });
  const ids = { roles: T('역할'), groups: T('그룹'), users: T('사용자') }, tags = [...new Set([...w.applied, ...d.tags])];
  function who(r) {
    const chips = h('div'), kind = sel(ids, 'roles', () => fill()), dl = h('datalist', { id: 'who' + Math.random().toString(36).slice(2) }), name = text('', { list: dl.id, placeholder: T('이름 입력 또는 선택'), onchange: () => addOne() });
    const fill = () => put(dl, d.principals[kind.value].map(n => h('option', { value: n })));
    const show = () => put(chips, Object.keys(ids).flatMap(k => r[k].map(n => h('span', { class: 'tag' }, `${ids[k]} ${n} `, h('button', { type: 'button', class: 'btn sm', style: 'border:0;background:none;padding:0 2px', 'aria-label': n + T(' 빼기'), onclick: () => { r[k] = r[k].filter(x => x !== n); show(); put(prev); } }, '×')))));
    const addOne = () => { const n = name.value.trim(); if (!n) return; if (!d.principals[kind.value].includes(n) && !d.missing.includes(kind.value)) { toast(T`Ranger 에 없는 ${ids[kind.value]}입니다: ${n}`); return; } if (!r[kind.value].includes(n)) r[kind.value].push(n); name.value = ''; show(); put(prev); };
    fill(); show(); return h('td', { style: 'min-width:260px' }, chips, h('div', { class: 'row', style: 'gap:6px;flex-wrap:nowrap' }, kind, name, dl));
  }
  const typesOf = tag => [...new Set([w.plan, w.auto].filter(Boolean).flatMap(p => p.tags.filter(t => t.use && t.classification === tag).flatMap(t => p.schema.filter(x => `${x.db}.${x.table}` === t.table).flatMap(x => x.columns.filter(c => !t.column || c.name === t.column).map(c => c.type.toLowerCase())))))];
  const family = t => /^(string|varchar|char)/.test(t) ? 'string' : /int$/.test(t) ? 'int' : /^(float|double|decimal)/.test(t) ? 'number' : t;
  const SAMPLE_EXPR = { [T('한글까지 모두 가리기')]: "regexp_replace({col}, '.', '*')", [T('이름은 첫 글자만 보이기')]: "concat(regexp_extract({col}, '^.', 0), '**')", [T('이메일 아이디 가리기')]: "regexp_replace({col}, '^[^@]+', '***')", [T('전화번호 가운데 가리기')]: "concat(substr({col}, 1, 3), '-****-', substr({col}, -4))", [T('정한 문구로 바꾸기')]: `'${T('비공개')}'`, [T('숫자를 10 단위로 내림')]: 'CAST(floor({col} / 10) * 10 AS INT)' };
  function custom(r) {                       // Custom 마스킹: 식을 쓰고, 적용하기 전에 예시 값으로 계산해 본다
    const types = typesOf(r.tag), out = h('div'), ex = h('textarea', { rows: 2, class: 'code', value: r.expr || '', 'aria-label': T('마스킹 식'), placeholder: "regexp_replace({col}, '^[^@]+', '***')", oninput: e => { r.expr = e.target.value; put(prev); put(out); } });
    const pick = sel({ '': T('예시 넣기'), ...Object.fromEntries(Object.keys(SAMPLE_EXPR).map(k => [k, k])) }, '', v => { if (v) { r.expr = ex.value = SAMPLE_EXPR[v]; pick.value = ''; put(prev); put(out); } }), val = text('010-1234-5678', { 'aria-label': T('예시 값'), title: T('예시 값') });
    const go = async () => { const q = await api('ranger/try', { expr: r.expr, sample: val.value, types, conn: S.conn }); put(out, q.map(x => x.error ? msg('bad', `${x.type}: ${x.error}`) : h('div', { class: 'tryr' }, h('span', { class: 'code' }, x.sample), ' → ', h('b', { class: 'code' }, x.value === null ? 'NULL' : x.value), h('small', {}, ` ${x.type}`), family(x.type) !== family(x.result) ? msg('warn', T`결과 타입이 ${x.result} 입니다. 컬럼과 같은 ${x.type} 이 되도록 CAST 를 쓰세요.`) : null))); };
    return h('div', { class: 'cust' }, ex, h('small', {}, T('{col} 자리에 컬럼 값이 들어갑니다. Impala 와 Hive 양쪽에 있는 함수를 쓰세요.')), pick, S.me.admin ? h('div', { class: 'row', style: 'gap:6px;flex-wrap:nowrap' }, val, btn(T('시험'), go, { cls: 'sm', box: out })) : null, out);
  }
  function maskCell(r) {
    const td = h('td', { class: 'mask' });
    td.draw = () => { const types = typesOf(r.tag), date = types.filter(t => /^(date|timestamp)/.test(t)).length, on = r.kind === 'mask', m = sel(d.masks, r.mask, v => { r.mask = v; put(prev); td.draw(); }); m.disabled = !on;
      const odd = types.length && (r.mask === 'MASK_DATE_SHOW_YEAR' ? !date : r.mask.startsWith('MASK_SHOW_') && date === types.length);
      put(td, m, !on ? null : r.mask === 'CUSTOM' ? custom(r) : r.mask === 'MASK_NONE' ? h('small', {}, T('다른 마스킹 규칙에서 빼 줄 대상에게 씁니다. 먼저 쓰이도록 정책 맨 위에 넣습니다.')) : odd ? h('small', { class: 'odd' }, T`이 태그가 붙은 컬럼 타입(${types.join(', ')})에는 맞지 않는 방식입니다.`) : /^MASK(_SHOW_.*)?$/.test(r.mask) && (!types.length || types.some(t => family(t) === 'string')) ? h('small', { class: 'odd' }, T('영문과 숫자만 가립니다. Impala 에서 한글은 그대로 보이므로, 한글 값이면 해시값, NULL, Custom 중에서 고르세요.')) : null); };
    td.draw(); return td;
  }
  function draw() {
    put(prev); put(area, table([T('태그'), T('정책'), T('마스킹 방식'), T('대상'), T('근거'), ''], rows.map((r, i) => { if (!d.masks[r.mask]) r.mask = 'MASK'; const m = maskCell(r);
      return [sel({ '': T('(선택)'), ...Object.fromEntries(tags.map(t => [t, t])) }, r.tag, v => { r.tag = v; draw(); }), sel(d.kinds, r.kind, v => { r.kind = v; put(prev); m.draw(); }), m, who(r), h('td', { class: 'quote' }, r.hint), btn(T('빼기'), () => { rows.splice(i, 1); draw(); }, { cls: 'sm' })]; })));
  }
  draw();
  const lines = p => p.items.map(x => h('div', {}, x));
  put(box, h('p', { class: 'lead' }, T`태그를 기준으로 Ranger 정책(${d.service})을 만듭니다. 태그가 붙은 테이블과 컬럼에 모두 적용되므로, 다른 테이블에도 같은 태그가 있는지 확인하세요.`), w.applied.length ? null : msg('', T('이 작업에서 적용한 태그가 아직 없습니다. Atlas 에 있는 태그로도 정책을 만들 수 있습니다.')),
    d.missing.length ? msg('warn', T`Ranger 에서 ${d.missing.map(k => ids[k]).join(', ')} 목록을 읽을 권한이 없습니다. 이름을 직접 입력할 수 있지만 맞는 이름인지 확인하지 못하며, 정책을 적용하려면 Ranger 관리 권한이 필요합니다.`) : null,
    card(T('1. 규칙'), area, btn(T('규칙 추가'), () => { rows.push({ tag: '', kind: 'allow', mask: 'MASK', roles: [], groups: [], users: [], hint: '' }); draw(); }, { cls: 'sm' })),
    h('div', { class: 'next', style: 'margin-bottom:14px' }, btn(T('미리 보기'), async () => {
      const rules = rows.map(({ hint, ...r }) => r); if (!rules.length) throw new Error(T('규칙을 추가하세요.'));
      const r = await api('ranger/plan', { rules }), act = { create: T('새 정책'), append: T('기존 정책에 추가'), none: T('변경 없음') }, notes = r.plans.flatMap(p => p.notes.map(n => ({ ...n, name: p.name }))), sure = notes.some(n => n.self) ? check(T('본인도 조회하지 못하게 되는 것을 확인했습니다.'), false, v => { ap.disabled = !v; }) : null;
      const ap = btn(T('Ranger 에 적용'), async () => { const q = await api('ranger/apply', { rules, sig: r.sig, work: w.id }); await reload(); const bad = q.results.filter(x => x.status === '실패').length;
          put(prev, card(T('적용 결과'), [msg(bad ? 'bad' : 'ok', bad ? T`${bad}건이 실패했습니다.` : T('정책을 적용했습니다. 실제 반영까지 1분쯤 걸릴 수 있습니다.')), table([T('상태'), T('정책'), T('태그'), T('내용')], q.results.map(x => [badge(x.status), x.name, h('td', { class: 'code' }, x.tag), x.message || lines(x)])), h('div', { class: 'next' }, btn(T('다음: 온톨로지 그래프'), () => go('graph', 'view'), { cls: 'pri' }))])); }, { cls: 'pri', box: prev, disabled: !!sure || r.plans.every(p => p.action === 'none') });
      put(prev, card(T('2. 적용할 정책'), [notes.map(n => msg(n.level, `${n.name}: ${n.text}`)), r.plans.some(p => p.action === 'append') ? msg('warn', T('이미 있는 정책에 항목을 더합니다. 기존 항목은 그대로 둡니다.')) : null, rules.some(x => x.kind === 'mask') ? h('p', { class: 'lead' }, T('한 사람이 여러 마스킹 항목에 해당하면 위에 있는 항목이 쓰입니다.')) : null, table([T('처리'), T('정책'), T('태그'), T('종류'), T('적용 후 내용')], r.plans.map(p => [badge(act[p.action]), p.name, h('td', { class: 'code' }, p.tag), p.type, h('td', {}, lines(p))])), sure,
        h('div', { class: 'next' }, ap)]));
    }, { cls: 'pri', box: prev })), prev);
}
async function pagePolicies(box) {
  put(box, h('div', { class: 'msg job' }, h('span', { class: 'spin' }), T('Ranger 에서 읽는 중')));
  const d = await api('ranger'), list = h('div'), only = check(T('이 작업의 태그만'), S.work.applied.length > 0, draw);
  function draw() { const ps = d.policies.filter(p => !only.input.checked || p.tag.split(', ').some(t => S.work.applied.includes(t))); put(list, ps.length ? table(['ID', T('정책'), T('태그'), T('종류'), T('사용'), T('내용')], ps.map(p => [String(p.id), p.name, h('td', { class: 'code' }, p.tag), p.type, p.enabled ? T('켜짐') : T('꺼짐'), h('td', {}, p.items.map(x => h('div', {}, x)))])) : h('div', { class: 'empty' }, T('해당하는 태그 정책이 없습니다.'))); }
  draw(); put(box, card(T`태그 정책 (${d.service})`, list, only));
}

// ------------------------------------------------------------ 관리
async function pageAdvanced(box) {
  const now = S.adv || 'impala', inner = h('div');
  put(box, h('div', { class: 'gtabs', role: 'group', 'aria-label': T('고급 설정') }, Object.entries(ADVANCED).map(([k, [t]]) => h('button', { type: 'button', 'aria-pressed': String(k === now), onclick: () => go('admin', k) }, t))), inner);
  try { await ADVANCED[now][1](inner); } catch (e) { fail(inner, e); }
}
async function pageSettings(box, part) {
  const d = await api('settings'), s = d.settings, ro = !d.editable;
  const save = async (p, m, then) => { await api('settings', p); if (then) await then(); S.me = await api('me'); if (!S.me.conns.includes(S.conn)) S.conn = S.me.conn; dbCache = null; delete PAGES['load/bulk']; delete PAGES['load/single']; toast(m || T('저장했습니다')); go('admin', part); };
  const probe = async (o, what, extra) => { put(o, h('span', { class: 'spin' })); try { const r = await api('test', { what, ...extra }); put(o, h('span', { class: 'tag ok' }, T('정상')), r.message); } catch (e) { put(o, h('span', { class: 'tag bad' }, T('실패')), e.message); } };
  const tester = (what, label, extra) => { const o = h('span', { class: 'result' }); return h('div', { class: 'test' }, btn(label || T('연결 테스트'), () => probe(o, what, extra)), o); };
  const lines = (sec, defs) => {               // 자주 안 쓰는 항목(adv)은 접어 둔다
    const i = Object.fromEntries(defs.map(([k, , o]) => [k, o && o.opts ? sel(o.opts, s[sec][k]) : text(s[sec][k], { placeholder: o && o.ph })])); Object.values(i).forEach(x => x.disabled = ro);
    const row = ([k, l, o]) => h('label', { class: 'line' }, h('span', {}, l), h('span', {}, i[k], o && o.help ? h('small', {}, o.help) : null)), rest = defs.filter(x => x[2] && x[2].adv);
    return { el: [defs.filter(x => !rest.includes(x)).map(row), rest.length ? more(T('세부 옵션'), h('div', { class: 'form', style: 'margin-top:10px' }, rest.map(row))) : null], input: i, get: () => ({ [sec]: Object.fromEntries(Object.entries(i).map(([k, x]) => [k, x.value])) }) };
  };
  const saver = (...parts) => { const err = h('div'); return [err, h('div', { class: 'next' }, btn(T('저장'), () => save(Object.assign({}, ...parts.map(p => p.get()))), { cls: 'pri', box: err, disabled: ro }))]; };
  const form = (sec, defs) => { const l = lines(sec, defs); return h('div', { class: 'form' }, l.el, saver(l)); };
  const limit = k => h('p', { class: 'lead' }, T`허용 범위 (환경변수로만 변경): ${d.limits[k].length ? d.limits[k].join(', ') : T('제한 없음')}`);
  const host = u => (u || '').replace(/^https?:\/\//, '').split('/')[0];
  function llmKey() {
    const st = d.llm_status, cdp = s.llm.auth === 'cdp', err = h('div'), secret = (ph) => h('input', { type: 'password', autocomplete: 'off', placeholder: ph, disabled: ro }), line = (l, i, help) => h('label', { class: 'line' }, h('span', {}, l), h('span', {}, i, help ? h('small', {}, help) : null));
    const has = x => x ? T`지금 값: ${x}. 바꿀 때만 입력하세요.` : T('아직 없습니다.'), id = secret(), key = h('textarea', { rows: 3, autocomplete: 'off', disabled: ro, 'aria-label': 'Private Key' }), tok = h('textarea', { rows: 4, autocomplete: 'off', disabled: ro, 'aria-label': T('토큰') });
    const keep = async pairs => { const v = pairs.filter(([, i]) => i.value.trim()); if (!v.length) throw new Error(T('값을 입력하세요.')); for (const [k, i] of v) await api('secret', { key: k, value: i.value }); toast(T('입력한 값을 적용했습니다')); go('admin', part); };
    const left = st.exp ? T` 만료: ${new Date(st.exp * 1000).toLocaleString(LOCALE)}` : '';
    return cdp ? card('LLM CDP Access Key', h('div', { class: 'form' }, line('Access Key ID', id, has(st.cdp_id)), line('Private Key', key, has(st.cdp_key)), err, h('div', { class: 'next' }, btn(T('적용'), () => keep([['llm:cdp_id', id], ['llm:cdp_key', key]]), { cls: 'pri', box: err, disabled: ro })), h('p', { class: 'lead' }, T('여기 입력한 키는 앱 메모리에만 있어 재시작하면 지워집니다. 계속 쓰려면 앱의 환경변수 CDP_ACCESS_KEY_ID, CDP_PRIVATE_KEY 로 넣으세요.'))))
        : card(T('LLM 토큰 (JWT / Knox)'), h('div', { class: 'form' }, line(T('토큰'), tok, has(st.token) + left), err, h('div', { class: 'next' }, btn(T('적용'), () => keep([['llm:token', tok]]), { cls: 'pri', box: err, disabled: ro })), h('p', { class: 'lead' }, T('토큰은 앱 메모리에만 있어 재시작하면 지워집니다.'))));
  }
  const views = {
    base() {
      const list = [['Impala', s.default_impala, 'impala', 'impala'], ['HDFS', s.hdfs.default_dir, 'hdfs', 'store'], ['Ozone', s.ozone.service && 'ofs://' + s.ozone.service + s.ozone.default_dir, 'ozone', 'store'], ['Atlas', host(s.gov.atlas_url), 'atlas', 'gov'], ['Ranger', host(s.gov.ranger_url), 'ranger', 'gov'], ['LLM', s.llm.model, 'llm', 'llm'], [T('문서 검색'), host(s.docs.url), 'docs', 'docs']]
        .map(r => ({ r, o: h('span', { class: 'result' }, h('span', { class: 'tag' + (r[1] ? '' : ' warn') }, r[1] ? T('확인 전') : T('설정 안 됨'))) }));
      const db = text(s.default_db, { disabled: ro }), conn = sel(Object.fromEntries((s.impala.length ? s.impala.map(p => p.name) : ['']).map(n => [n, n || T('(없음)')])), s.default_impala), err = h('div'); conn.disabled = ro;
      return [card(T('연결 상태'), table([T('서비스'), T('지금 설정'), T('상태'), ''], list.map(({ r, o }) => [h('b', {}, r[0]), h('td', { class: 'code' }, r[1] || ''), o, h('td', { style: 'text-align:right' }, btn(T('설정'), () => go('admin', r[3]), { cls: 'sm' }))])), btn(T('모두 확인'), () => Promise.all(list.filter(x => x.r[1]).map(x => probe(x.o, x.r[2]))), { cls: 'sm' })),
        card(T('기본값'), h('div', { class: 'form' }, h('label', { class: 'line' }, h('span', {}, T('기본 Impala 연결')), h('span', {}, conn)), h('label', { class: 'line' }, h('span', {}, T('기본 DB')), h('span', {}, db)), err, h('div', { class: 'next' }, btn(T('저장'), () => save({ default_impala: conn.value, default_db: db.value.trim().toLowerCase() || 'default' }), { cls: 'pri', box: err, disabled: ro })))),
        s.llm.base_url ? llmKey() : null];
    },
    docs: () => docsSettings(d, ro, lines, save, tester),
    impala() {
      const addBox = h('div'), have = s.impala.map(p => p.name), sdb = text(s.staging_db, { placeholder: T('비우면 대상 DB'), disabled: ro });
      const conns = s.impala.length ? s.impala.map(p => { const pw = h('input', { type: 'password', autocomplete: 'off', placeholder: T('비밀번호') }), base = p.name === s.default_impala;
        return h('div', { class: 'conn' + (base ? ' base' : '') }, h('div', { class: 'who' }, h('b', {}, p.name), base ? h('span', { class: 'tag ok' }, T('기본')) : null, h('small', {}, p.kind === 'cml' ? 'CAI Data Connection' : `${p.host}:${p.port} (${p.auth})`)),
          p.kind === 'direct' && ['LDAP', 'PLAIN'].includes(p.auth) ? h('div', { class: 'test' }, pw, btn(T('비밀번호 사용'), async () => { await api('secret', { key: 'impala:' + p.name, value: pw.value }); pw.value = ''; toast(T('앱이 켜져 있는 동안만 기억합니다')); }, { cls: 'sm', disabled: ro })) : null,
          tester('impala', null, { conn: p.name }), h('div', { class: 'act' }, base ? null : btn(T('기본으로'), () => save({ default_impala: p.name }), { disabled: ro }), btn(T('빼기'), () => save({ impala: s.impala.filter(x => x !== p), default_impala: base ? (s.impala.find(x => x !== p) || { name: '' }).name : s.default_impala }), { disabled: ro }))); }) : h('div', { class: 'empty' }, T('등록된 연결이 없습니다. 연결 추가를 누르세요.'));
      const addConn = () => { const left = d.available.filter(n => !have.includes(n)), n1 = sel({ '': T('(선택)'), ...Object.fromEntries(left.map(n => [n, n])) }, ''), n2 = text('', { placeholder: T('목록에 없으면 이름 입력') }), i = { name: text(''), host: text(''), port: text('21050'), auth: sel(['GSSAPI', 'LDAP', 'PLAIN', 'NOSASL'], 'GSSAPI'), user: text(''), krb_service: text('impala'), ca_cert: text('') }, ssl = check('SSL', true), http = check('HTTP', false), err = h('div', { style: 'margin-top:8px' });
        const push = p => { if (!p.name || (p.kind === 'direct' && !p.host)) throw new Error(T('이름과 호스트를 입력하세요.')); if (have.includes(p.name)) throw new Error(T('같은 이름의 연결이 있습니다.')); return save({ impala: [...s.impala, p], default_impala: s.default_impala || p.name }); };
        put(addBox, h('div', { class: 'row', style: 'margin-top:12px' }, field(T('프로젝트의 Data Connection'), n1), field(T('이름'), n2), btn(T('추가'), () => push({ kind: 'cml', name: n1.value || n2.value.trim() }), { cls: 'pri', box: err })), more(T('직접 접속 추가'), h('div', { class: 'row' }, field(T('이름'), i.name), field(T('호스트'), i.host, true), field(T('포트'), i.port), field(T('인증'), i.auth), field(T('사용자'), i.user), field(T('Kerberos 서비스'), i.krb_service), field(T('CA 인증서 경로'), i.ca_cert), ssl, http, btn(T('추가'), () => push({ kind: 'direct', http_path: 'cliservice', ssl: ssl.input.checked, http: http.input.checked, ...Object.fromEntries(Object.entries(i).map(([k, x]) => [k, x.value.trim()])) }), { cls: 'pri', box: err }))), err); };
      return [card(T('Impala 연결'), [conns, addBox], btn(T('연결 추가'), addConn, { cls: 'sm', disabled: ro })),
        card(T('데이터베이스'), h('div', { class: 'form' }, h('label', { class: 'line' }, h('span', {}, T('스테이징 DB')), h('span', {}, sdb)), h('div', { class: 'next' }, btn(T('저장'), () => save({ staging_db: sdb.value.trim().toLowerCase() }), { cls: 'pri', disabled: ro })))), limit('DB')];
    },
    store() {
      const a = lines('hdfs', [['default_dir', T('기본 업로드 폴더')], ['staging_dir', T('스테이징 폴더'), { help: T('impala 사용자가 읽을 수 있어야 합니다.') }], ['backend', T('접속 방식'), { adv: true, opts: { auto: T('자동'), cli: 'hdfs CLI', webhdfs: 'WebHDFS / Knox' } }], ['webhdfs_url', T('WebHDFS 주소'), { adv: true, ph: 'https://host:14000', help: T('hdfs CLI 를 쓰면 비워 둡니다.') }], ['webhdfs_auth', T('WebHDFS 인증'), { adv: true, opts: { simple: 'simple', basic: 'basic', kerberos: 'kerberos' } }]]);
      const b = lines('ozone', [['service', T('서비스 ID'), { help: T('ofs://서비스ID/볼륨/버킷 의 서비스ID 입니다.') }], ['default_dir', T('기본 업로드 폴더'), { ph: T('/볼륨/버킷/폴더') }], ['staging_dir', T('스테이징 폴더'), { ph: T('비우면 같은 버킷의 iceberg_loader_staging') }]]);
      return [card('HDFS', h('div', { class: 'form' }, a.el, tester('hdfs'), limit('HDFS'))), card('Ozone', h('div', { class: 'form' }, b.el, tester('ozone'), limit('Ozone'))), h('p', { class: 'lead' }, T('저장하면 HDFS 와 Ozone 설정이 함께 저장됩니다. 연결 테스트는 저장된 값으로 합니다.')), saver(a, b)];
    },
    gov: () => [S.me.login ? null : msg('warn', S.me.auth === 'kerberos' ? T('Kerberos 방식은 앱의 ADMIN_USERS 환경변수에 적힌 사용자만 쓸 수 있습니다.') : T('저장한 뒤 오른쪽 위에서 로그인해야 연결을 확인할 수 있습니다.')),
      card(T('Atlas · Ranger 연결'), form('gov', [['auth', T('인증 방식'), { opts: d.auths, help: T('Knox 를 거치지 않는 주소면 Kerberos 나 아이디·비밀번호를 고르세요.') }], ['atlas_url', T('Atlas 주소'), { ph: T('https://호스트:31443'), help: T('브라우저 주소를 그대로 붙여 넣어도 됩니다.') }], ['ranger_url', T('Ranger 주소'), { ph: T('https://호스트:6182') }], ['tag_service', T('Ranger 태그 서비스'), { adv: true }], ['hive_service', T('Ranger Hive 서비스'), { adv: true, help: T('Impala 와 Hive 테이블 권한이 들어 있는 서비스입니다.') }], ['glossary', T('Atlas 용어집 이름')], ['relation_tag', T('관계 태그 이름'), { adv: true, help: T('테이블 사이의 키 관계를 저장할 Atlas 분류입니다. 없으면 만듭니다.') }], ['ca_bundle', T('CA 인증서 경로'), { adv: true, ph: T('필요할 때만 입력') }]])),
      s.gov.auth === 'knox' ? card('Knox', form('gov', [['knox_url', T('Knox Gateway 주소'), { ph: 'https://knox:8443/gateway' }], ['sso_path', T('SSO 경로')], ['token_path', T('토큰 경로')]])) : null,
      card(T('연결 확인'), [tester('atlas', T('Atlas 테스트')), tester('ranger', T('Ranger 테스트'))])],
    llm() {
      const cdp = s.llm.auth === 'cdp';
      return [card(T('LLM 연결 (업무지시서 매핑)'), form('llm', [['base_url', T('엔드포인트 주소'), { ph: 'https://.../v1' }], ['model', T('모델 ID'), { help: T('비워 두면 LLM 없이 단순 규칙으로 매핑합니다.') }], ['auth', T('인증 방식'), { opts: d.llm_auths, help: T('계속 쓰는 앱에는 CDP Access Key 를 권합니다. 토큰은 만료되면 다시 넣어야 합니다. 바꾼 뒤 저장하면 아래 입력란이 바뀝니다.') }], ...(cdp ? [['cdp_url', T('CDP 콘솔 주소'), { ph: T('https://console-cdp.apps.<도메인>') }]] : [])])),
        llmKey(),
        card(T('연결 확인'), tester('llm'))];
    } };
  put(box, h('p', { class: 'lead' }, ro ? T('설정은 앱 관리자만 바꿀 수 있습니다.') : T('여기서 바꾼 설정은 이 앱을 쓰는 모두에게 적용됩니다. 비밀번호와 토큰은 저장하지 않습니다.')), views[part]());
}
async function pageWorks(box) {
  S.works = await api('works');
  put(box, h('p', { class: 'lead' }, T('작업 하나에 적재한 테이블, 업무지시서, 적용한 태그와 정책이 함께 기록됩니다. 본인의 작업만 보입니다.')), card(T('내 작업'), table([T('이름'), T('마지막 변경'), ''], S.works.map(w => [w.name + (w.id === S.work.id ? T(' (현재)') : ''), new Date(w.updated * 1000).toLocaleString(LOCALE), h('td', { style: 'text-align:right' }, btn(T('열기'), async () => { await openWork(w.id); go('onto'); }, { cls: 'sm' }), ' ', btn(T('기록 지우기'), () => { const dl = dialog(T('작업 기록 지우기'), h('div', {}, T`'${w.name}' 의 기록을 지웁니다. 이미 만든 테이블, Atlas 태그, Ranger 정책은 그대로 남습니다.`), h('div', { class: 'next' }, btn(T('취소'), () => dl.close()), btn(T('지우기'), async () => { await api('works/' + w.id, undefined, 'DELETE'); dl.close(); S.works = await api('works'); if (w.id === S.work.id) { if (S.works.length) await openWork(S.works[0].id); else await newWork(); } go('admin', 'work'); }, { cls: 'pri' }))); }, { cls: 'sm' }))])), btn(T('새 작업'), newWork, { cls: 'sm' })));
}

(async () => {
  try {
    S.me = await api('me'); S.conn = S.me.conn; S.works = await api('works');
    if (!S.works.length) { await api('works', workName()); S.works = await api('works'); }
    let back = {}; try { back = JSON.parse(sessionStorage.getItem('omBack')) || {}; sessionStorage.removeItem('omBack'); } catch { /* 첫 화면 */ }      // 언어를 바꾸기 전 화면
    if (MENUS[back.menu]) Object.assign(S, { menu: back.menu, tab: back.tab || {}, adv: back.adv }); if (S.me.conns.includes(back.conn)) S.conn = back.conn;
    await openWork((S.works.find(w => w.id === back.work) || S.works[0]).id, back.scope);
  } catch (e) { fail($('#page'), e); }
})();
