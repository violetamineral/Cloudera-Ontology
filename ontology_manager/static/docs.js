'use strict';
// 문서 적재, 문서 권한, 문서 검색 설정. 공통 도구(h, put, api ...)는 app.js 에 있다
const docRoles = v => v.split(/[,\n]/).map(x => x.trim()).filter(Boolean);
const docText = t => t.replace(/!\[[^\]]*\]\(\/doc-image\/[^)]*\)/g, '').trim();
const BYPASS = ['admin', 'kibanaserver', 'opensearch'];      // Cloudera 의 Ranger 플러그인이 문서 권한을 건너뛰는 계정
const docResults = (title, list) => card(title, table([T('상태'), T('문서'), T('내용')], list.map(r => [badge(r.status), r.name,
  h('td', {}, r.error || (r.chunks == null ? '' : T`조각 ${r.chunks}개, 이미지 ${r.images}개${r.skipped ? T`, 뺀 이미지 ${r.skipped}개` : ''}${r.replaced ? T('. 예전 내용을 교체했습니다') : ''}`), r.raw ? h('div', { class: 'code' }, T('원본: ') + r.raw) : null, (r.notes || []).map(n => h('div', { class: 'quote' }, n)))])));
// 그림과 쪽수, 설명, 읽은 특징과 목록 정보를 함께 보여 준다
const figure = (m, name) => h('figure', { class: 'fig' }, h('a', { href: '.' + m.url, target: '_blank', rel: 'noopener' }, h('img', { src: '.' + m.url, alt: m.caption || name + T(' 이미지'), loading: 'lazy' })),
  h('figcaption', {}, h('b', {}, m.page ? T`${m.page}쪽` : name), m.caption ? h('p', {}, m.caption) : null, (m.info || []).length ? h('dl', {}, m.info.map(([k, v]) => [h('dt', {}, k), h('dd', {}, v)])) : null));
function dlsBox(d, changed) {                 // 문서 단위 권한이 실제로 켜져 있는지 확인
  const o = h('div');
  const why = s => s.on || !('ranger' in s) ? null : h('ul', { class: 'why' }, s.user ? h('li', {}, T`OpenSearch 가 알아본 계정: ${s.user}`, BYPASS.includes(s.user) ? T(' - 문서 권한을 항상 건너뛰는 계정입니다. 다른 계정을 쓰세요.') : '') : null,
    h('li', {}, s.ranger === null ? T('이 계정으로는 플러그인 목록을 볼 수 없습니다. OpenSearch 관리자에게 Ranger 플러그인이 있는지 물어보세요.') : s.ranger ? T('Ranger 플러그인은 설치되어 있습니다. Ranger 의 OpenSearch 서비스에 Document Level Security 탭이 있으면 docs_* 인덱스의 정책이 있는지 확인하세요. 이 계정에 Ranger 역할이 하나도 없어도 걸러지지 않을 수 있습니다.') : T('Ranger 플러그인이 설치되어 있지 않습니다. 모든 OpenSearch 노드에 설치해야 문서 권한이 걸립니다.')));
  const draw = s => put(o, s ? msg(s.on ? 'ok' : 'warn', s.on ? T('문서 단위 권한이 적용되고 있습니다. 볼 수 없는 역할로 넣은 확인용 문서가 검색되지 않았습니다.')
    : T('문서 단위 권한이 적용되지 않습니다. 볼 수 없어야 할 확인용 문서가 검색되었습니다. OpenSearch 에 Ranger 플러그인이 켜져 있는지, 앱 계정이 관리 계정(admin 등)은 아닌지 확인하세요.'), why(s))
    : msg('warn', T('문서 단위 권한이 켜져 있는지 아직 확인하지 않았습니다.')));
  draw(d.dls);
  return h('div', {}, o, h('div', { style: 'margin-top:8px' }, btn(T('권한 적용 확인'), async () => { d.dls = await api('docs/check', {}); draw(d.dls); if (changed) changed(); }, { box: o })));
}

// 원본을 둘 저장소와 폴더. 폴더는 직접 적거나, 창에서 찾아 들어가고 새로 만들 수 있다
function rawPicker(kind, dir, none) {
  const home = { hdfs: `/user/${S.me.user}/unstructured`, ozone: S.me.folders.ozone ? S.me.folders.ozone.replace(/\/$/, '') + '/unstructured' : '' }, note = h('p', { class: 'lead', style: 'margin:6px 0 0' });
  const path = text(dir || home[kind] || '', { 'aria-label': T('원본 폴더') }), k = sel({ hdfs: 'HDFS', ozone: 'Ozone', ...(none ? { none: T('보관 안 함') } : {}) }, kind, v => { path.value = v === kind && dir || home[v] || ''; draw(); });
  const pick = btn(T('폴더 찾기·만들기'), () => browse());
  const o = { el: h('div', {}, h('div', { class: 'row' }, field(T('원본 보관'), k), field(T('원본 폴더'), path, true), pick), note), kind: () => k.value, path: () => path.value.trim(), on: () => {} };
  const draw = () => { const off = k.value === 'none'; path.disabled = pick.disabled = off; path.placeholder = k.value === 'ozone' ? T('/볼륨/버킷/unstructured') : ''; put(note, off ? T('원본은 따로 보관하지 않습니다.') : T('이 폴더 아래에 등급/인덱스 폴더를 만들어 원본을 넣습니다. 없는 폴더는 저장할 때 만듭니다.')); o.on(); };
  async function browse() {
    const list = h('div', { class: 'dirs' }), err = h('div'), at = h('div', { class: 'crumbs' }), name = text('', { placeholder: T('새 폴더 이름'), onkeydown: e => e.key === 'Enter' && make.click() }); let cur = null;
    const open = async (p, mk) => { put(err); const r = cur = await api('docs/dirs', { storage: k.value, path: p, make: mk || '' }), parts = r.path.split('/').filter(Boolean), go = p => open(p).catch(x => fail(err, x));
      put(at, h('button', { type: 'button', onclick: () => go('/') }, k.value === 'ozone' ? 'Ozone' : 'HDFS'), parts.map((x, i) => [' / ', h('button', { type: 'button', onclick: () => go('/' + parts.slice(0, i + 1).join('/')) }, x)]));
      put(list, r.dirs.length ? r.dirs.map(x => h('button', { type: 'button', onclick: () => go((r.path === '/' ? '' : r.path) + '/' + x) }, x)) : h('div', { class: 'empty' }, T('하위 폴더가 없습니다.')));
      const deep = k.value !== 'ozone' || r.depth >= 2; use.disabled = r.path === '/' || k.value === 'ozone' && r.depth < 3; make.disabled = !deep; name.disabled = !deep; name.value = ''; };
    const make = btn(T('새 폴더 만들기'), async () => { if (!name.value.trim()) throw new Error(T('폴더 이름을 입력하세요.')); await open(cur.path, name.value.trim()); toast(T('폴더를 만들었습니다')); }, { box: err });
    const use = btn(T('이 폴더 사용'), () => { path.value = cur.path; dlg.close(); o.on(); }, { cls: 'pri' });
    const dlg = dialog(T('원본 폴더 고르기'), at, list, h('div', { class: 'row', style: 'margin-top:10px' }, name, make), k.value === 'ozone' ? h('p', { class: 'lead', style: 'margin:8px 0 0' }, T('볼륨과 버킷은 여기서 만들 수 없습니다. 버킷 안의 폴더를 고르거나 만드세요.')) : null, err, h('div', { class: 'next' }, btn(T('취소'), () => dlg.close()), use));
    put(list, h('span', { class: 'spin' })); const first = path.value.trim() || '/';
    await open(first).catch(() => open(first.split('/').slice(0, -1).join('/') || '/')).catch(() => open('/')).catch(x => fail(err, x));
  }
  draw(); return o;
}
function rawAccess(d) {                       // 등급마다 검색 권한과 원본 폴더 권한을 나란히 보여 주고 맞춘다
  const box = h('div'), out = h('div'), place = rawPicker(d.place.storage || 'hdfs', d.place.folder), STATE = { none: [T('같음'), 'ok'], create: [T('정책 없음'), 'bad'], update: [T('다름'), 'bad'], append: [T('정책 없음'), 'bad'], norole: [T('역할 없음'), 'bad'], error: [T('확인 못 함'), 'bad'] };
  const load = async () => { put(box, h('span', { class: 'spin' })); const r = await api('docs/raw');
    put(box, r.rows.length ? table([T('등급'), T('검색과 원본을 볼 역할'), T('원본 폴더'), T('원본 권한'), T('그 밖에 읽을 수 있는 대상')], r.rows.map(x => [x.cls, h('td', {}, x.roles.map(t => h('span', { class: 'tag' }, t))), h('td', { class: 'code' }, (x.storage === 'ozone' ? 'Ozone ' : 'HDFS ') + x.path), h('td', {}, h('span', { class: 'tag ' + STATE[x.action][1] }, STATE[x.action][0]), x.error ? h('div', { class: 'quote' }, x.error) : null),
      h('td', { class: 'quote' }, x.only ? T('없음 (나머지는 모두 거부)') : x.others.slice(0, 4).map(o => h('div', {}, `${o.name}: ${o.who.slice(0, 6).join(', ')}${o.who.length > 6 ? ' …' : ''}`)), x.others.length > 4 ? T`외 ${x.others.length - 4}개` : null)])) : h('div', { class: 'empty' }, T('원본을 둘 위치를 먼저 정하세요.')),
      r.rows.some(x => x.others.length) ? msg('warn', T('다른 정책이 이 폴더를 열어 두어 역할이 없는 사람도 원본을 읽을 수 있습니다. 위의 "역할이 없는 사람은 모두 막기" 를 켜고 권한을 맞추세요.')) : null,
      r.rows.some(x => x.storage === 'ozone') ? msg('', T('Ozone 은 볼륨과 버킷의 읽기 권한이 따로 필요합니다. 원본을 볼 역할에 두 권한이 없으면 Ranger 의 Ozone 정책에서 더하세요.')) : null,
      h('div', { class: 'next' }, btn(T('원본 권한을 등급의 역할과 맞추기'), async () => { const q = await runJob(api('docs/raw/sync', {}), out); put(out, docResults(T('원본 폴더 권한 결과'), q.results)); await load(); }, { cls: 'pri', box: out, disabled: !r.rows.some(x => ['create', 'update', 'append'].includes(x.action)) }))); };
  const err = h('div'), only = check(T('역할이 없는 사람은 모두 막기 (다른 Ranger 정책이 열어 둔 접근도 거부)'), d.place.only !== false); load().catch(x => fail(box, x));
  return card(T('2. 원본 폴더 권한'), [h('p', { class: 'lead' }, T('검색은 OpenSearch 의 문서 권한이, 원본 파일은 HDFS·Ozone 의 Ranger 정책이 막습니다. 위에서 정한 등급별 역할을 두 곳에 똑같이 적용합니다.')), place.el, only, err, h('div', { class: 'next', style: 'margin-bottom:12px' }, btn(T('위치 저장'), async () => { await api('docs/raw', { raw: place.kind(), raw_dir: place.path(), only: only.input.checked }); toast(T('저장했습니다')); await load(); }, { box: err })), box, out]);
}

async function pageDocs(box) {
  const d = await api('docs'), st = S.stage.docs = S.stage.docs || { stage: '', files: [] };
  const list = h('div'), note = h('div', { style: 'margin-top:10px' }), step2 = h('div'), step3 = h('div'), out = h('div');
  const send = async fs => {
    if (!fs.length) return;
    const f = new FormData(); f.append('stage', st.stage); for (const x of fs) f.append('files', x, x.name);
    put(note, h('div', { class: 'msg job' }, h('span', { class: 'spin' }), T`${fs.length}개 문서 올리는 중`));
    const r = await api('docs/stage', f); st.stage = r.stage; st.files = r.files; put(step2); put(step3); put(out); draw();
    put(note, r.skipped.length ? msg('warn', T`지원하지 않는 파일은 뺐습니다: ${r.skipped.slice(0, 10).join(', ')}${r.skipped.some(n => /\.hwp$/i.test(n)) ? T('. 한글 문서는 HWPX 로 저장해 올려 주세요.') : ''}`) : null);
  };
  const draw = () => put(list, st.files.length ? table([T('문서'), T('크기'), ''], st.files.map(f => [f.name, size(f.size), h('td', { style: 'text-align:right' }, btn(T('빼기'), async () => { const r = await api('stage/remove', { stage: st.stage, id: f.id }); st.files = r.files; put(step2); put(step3); draw(); }, { cls: 'sm' }))])) : null,
    st.files.length ? h('div', { class: 'row', style: 'margin-top:12px' }, field(T('조각 크기 (글자)'), csize), field(T('겹침 (글자)'), cover), btn(T('내용 확인'), inspect, { cls: 'pri', box: step2 })) : null);
  const stale = () => { put(step2); put(step3); };
  const csize = h('input', { type: 'number', value: 500, min: 100, max: 4000, step: 50, onchange: stale }), cover = h('input', { type: 'number', value: 80, min: 0, max: 2000, step: 10, onchange: stale });
  const inp = h('input', { type: 'file', hidden: true, multiple: true, accept: d.ext.map(x => '.' + x).join(','), onchange: e => { const fs = [...e.target.files]; e.target.value = ''; send(fs).catch(x => fail(note, x)); } });
  const drop = h('div', { class: 'drop', ondragover: e => { e.preventDefault(); drop.classList.add('over'); }, ondragleave: () => drop.classList.remove('over'), ondrop: e => { e.preventDefault(); drop.classList.remove('over'); send([...e.dataTransfer.files]).catch(x => fail(note, x)); } },
    h('div', { style: 'margin-bottom:8px' }, T('문서나 이미지를 여기에 끌어 놓으세요 (PDF, Word, PowerPoint, 한글 HWPX, TXT, MD, PNG, JPG). 이미지 목록(엑셀, CSV)을 함께 올리면 파일 이름으로 맞춰 정보를 붙입니다.')), inp, btn(T('파일 선택'), () => inp.click()));
  put(box, h('p', { class: 'lead' }, T('문서의 글과 이미지를 꺼내 검색할 수 있게 저장하고, 문서마다 볼 수 있는 역할을 붙입니다.')),
    d.ready ? null : h('div', { class: 'msg warn' }, T('OpenSearch 와 임베딩 연결이 아직 없습니다. '), btn(T('연결 설정'), () => go('admin', 'docs'), { cls: 'sm' })), card(T('1. 문서'), [drop, note, list]), step2, step3, out);
  draw();

  async function inspect() {
    put(step3); put(out);
    const r = await runJob(api('docs/inspect', { stage: st.stage, size: csize.value, overlap: cover.value }), step2), good = r.files.filter(f => !f.error), miss = r.files.filter(f => f.picture && !f.listed);
    put(step2, card(T('2. 내용 확인'), [r.lists.map(l => l.error ? msg('bad', l.name + ': ' + l.error) : msg('ok', T`${l.name}: ${l.rows}줄을 읽었습니다.`)),
      r.rows ? msg(miss.length ? 'warn' : '', T`목록 ${r.rows}줄 중 ${r.used}줄이 올린 파일과 맞습니다.` + (miss.length ? T` 목록에 없는 이미지: ${miss.slice(0, 10).map(f => f.name).join(', ')}` : '')) : null,
      r.files.length ? table([T('상태'), T('문서'), T('쪽'), T('글자'), T('조각'), T('이미지'), T('내용')], r.files.map(f => [badge(f.error ? '오류' : f.notes.length ? '확인 필요' : '준비됨'), f.name, num(f.pages), num(f.chars), num(f.chunks), num(f.images),
      h('td', {}, f.error, (f.notes || []).map(n => h('div', {}, n)), f.skipped ? h('div', { class: 'quote' }, T`작거나 반복되거나 읽을 수 없는 이미지 ${f.skipped}개는 뺐습니다`) : null, (f.meta || []).length ? h('div', { class: 'quote' }, f.meta.map(([k, v]) => k + ': ' + v).join(' / ')) : null)])) : null,
      good.map(f => more(T`${f.name} 미리 보기`, f.thumbs.length ? h('div', { class: 'thumbs' }, f.thumbs.map((t, i) => h('div', {}, h('img', { src: t.src, alt: T`${f.name} 이미지 ${i + 1}` }), t.page ? h('small', {}, T`${t.page}쪽`) : null))) : null,
        table([T('쪽'), T('조각'), T('이미지')], f.sample.map(c => [num(c.page), h('td', { class: 'chunk' }, c.text), num(c.images)]))))]));
    if (good.length) access(good);
  }

  function access(good, last) {
    const place = rawPicker(last ? last.raw : store('om_raw') === 'none' ? 'none' : d.place.storage || 'hdfs', last ? last.dir : d.place.folder, true), sync = check(T('원본 폴더도 이 등급의 역할만 읽도록 Ranger 정책을 맞춥니다'), last ? last.sync : true);
    place.on = () => { sync.hidden = place.kind() === 'none'; }; place.on();
    const names = Object.keys(d.classes), roleBox = h('div', { class: 'who2' }), idx = text(last ? last.idx : d.indexes[0] || 'docs_main', { list: 'docidx' }), cls = sel({ '': T('(선택)'), ...Object.fromEntries(names.map(n => [n, n])) }, last ? last.cls : '', show);
    const cap = check(T('이미지 읽기 (LLM 이 내용, 카테고리, 색상, 모양, 글자, 상태를 읽어 검색에 넣음, 시간이 더 걸림)'), last ? last.cap : good.some(f => f.picture)), agree = check(T('문서 권한이 적용되지 않는 상태로 넣는 데 동의합니다'), !!last && last.agree, () => show()), listed = good.filter(f => f.cls), byList = check(T('파일마다 목록에 적힌 등급을 사용'), last ? last.byList : true), dup = good.filter(f => d.docs.some(x => x.name === f.name));
    const run = btn(T`문서 ${good.length}개 저장`, async () => {
      const r = await runJob(api('docs/load', { stage: st.stage, files: good.map(f => f.id), index: idx.value.trim(), classification: cls.value, size: csize.value, overlap: cover.value, caption: cap.input.checked, confirm: agree.input.checked, raw: place.kind(), raw_dir: place.path(), raw_sync: sync.input.checked, list_class: !!listed.length && byList.input.checked }), out);
      store('om_raw', place.kind() === 'none' ? 'none' : null);
      const bad = good.filter(f => r.results.some(x => x.name === f.name && x.status === '실패')), keep = { cls: cls.value, idx: idx.value, cap: cap.input.checked, agree: agree.input.checked, raw: place.kind(), dir: place.path(), sync: sync.input.checked, byList: byList.input.checked };
      Object.assign(d, await api('docs')); put(step3); if (bad.length) access(bad, keep);        // 실패한 문서는 고른 값 그대로 다시 저장할 수 있게 남긴다
      put(out, docResults(T('저장 결과'), r.results), bad.length ? msg('warn', T('실패한 문서는 원인을 고친 뒤 위의 저장 버튼을 다시 누르면 됩니다. 문서를 다시 올릴 필요는 없습니다.')) : null, h('div', { class: 'next' }, btn(T('다음: 문서 권한 확인'), () => go('perm', 'docs'), { cls: bad.length ? '' : 'pri' })));
    }, { cls: 'pri', box: out });
    function show() {
      const on = d.dls && d.dls.on, r = d.classes[cls.value] || []; agree.hidden = !!on;
      put(roleBox, !cls.value ? T('등급을 고르면 볼 수 있는 역할이 정해집니다.') : r.length ? [T('볼 수 있는 역할: '), r.map(x => h('span', { class: 'tag' }, x))] : [h('span', { class: 'tag bad' }, T('역할 없음')), T(' 이 등급에 연결된 역할이 없어 저장할 수 없습니다. '), btn(T('역할 연결'), () => go('perm', 'docs'), { cls: 'sm' })]);
      run.disabled = !r.length || !(on || agree.input.checked);
    }
    put(step3, card(T('3. 권한과 저장'), [dlsBox(d, show), h('div', { class: 'row', style: 'margin-top:14px' }, field(T('문서 등급'), cls), field(T('저장할 인덱스'), h('span', {}, idx, h('datalist', { id: 'docidx' }, d.indexes.map(x => h('option', { value: x }))))), cap), roleBox, listed.length ? h('div', { style: 'margin-top:10px' }, byList, h('div', { class: 'quote' }, Object.entries(listed.reduce((a, f) => ({ ...a, [f.cls]: (a[f.cls] || 0) + 1 }), {})).map(([k, n]) => T`${k} ${n}개`).join(', ') + T('. 목록에 등급이 없는 파일은 위에서 고른 등급으로 저장합니다.'))) : null, h('div', { style: 'margin-top:12px' }, place.el), sync,
      dup.length ? msg('', T`같은 이름의 문서는 같은 인덱스에 넣으면 교체합니다: ${dup.map(f => f.name).join(', ')}`) : null, h('div', { class: 'next' }, agree, run)]));
    show();
  }
}

async function pageDocAccess(box) {
  const d = await api('docs'), out = h('div'), picked = new Set(), err = h('div'), dl = h('datalist', { id: 'docroles' }), hint = h('p', { class: 'lead', style: 'margin:8px 0 0' });
  const again = () => go('perm', 'docs');
  // 등급별 역할
  const rows = Object.entries(d.classes).map(([name, roles]) => ({ name: text(name, { 'aria-label': T('등급 이름') }), roles: text(roles.join(', '), { 'aria-label': name + T(' 역할'), placeholder: T('역할을 쉼표로 구분'), list: 'docroles' }) }));
  const cbox = h('div'), drawC = () => put(cbox, table([T('등급'), T('볼 수 있는 Ranger 역할'), ''], rows.map(r => [r.name, h('td', { style: 'width:60%' }, r.roles), h('td', { style: 'text-align:right' }, btn(T('빼기'), () => { rows.splice(rows.indexOf(r), 1); drawC(); }, { cls: 'sm' }))])));
  drawC();
  api('docs/roles').then(r => { put(dl, r.roles.map(x => h('option', { value: x }))); put(hint, r.error ? T('지금 계정으로는 Ranger 역할 목록을 볼 수 없어 이름이 맞는지 확인하지 못합니다. Ranger 의 역할 이름과 똑같이 적어 주세요.') : T`Ranger 역할 ${r.roles.length}개 중에서 고를 수 있습니다.`); }).catch(() => {});
  const classes = card(T('1. 등급별 역할'), [cbox, dl, hint, err, h('div', { class: 'next' }, btn(T('등급 추가'), () => { rows.push({ name: text('', { 'aria-label': T('등급 이름') }), roles: text('', { 'aria-label': T('새 등급 역할'), list: 'docroles' }) }); drawC(); }), btn(T('저장'), async () => { await api('docs/classes', { classes: rows.map(r => ({ name: r.name.value, roles: docRoles(r.roles.value) })) }); toast(T('저장했습니다. 이미 넣은 문서에는 아래에서 적용하세요')); again(); }, { cls: 'pri', box: err }))]);
  // 문서 목록
  const cls = sel(Object.keys(d.classes), Object.keys(d.classes)[0]), act = h('div', { class: 'row', style: 'margin-top:12px' });
  const need = () => { if (!picked.size) throw new Error(T('문서를 고르세요.')); return [...picked]; };
  const finish = async (p, t) => { const r = await runJob(p, out), fresh = await api('docs'); d.docs = fresh.docs; picked.clear(); drawD(); put(out, docResults(t, r.results)); };
  add(act, [field(T('바꿀 등급'), cls), btn(T('고른 문서에 적용'), () => finish(api('docs/access', { ids: need(), classification: cls.value }), T('권한 변경 결과')), { cls: 'pri', box: out }), btn(T('고른 문서 지우기'), () => {
    const ids = need(), e = h('div'), kept = d.docs.filter(x => ids.includes(x.id) && x.raw).length, also = check(T`HDFS·Ozone 의 원본 ${kept}개도 지우기`, false), dlg = dialog(T('문서 지우기'), h('div', {}, T`문서 ${ids.length}개의 글과 이미지를 검색에서 지웁니다. 되돌릴 수 없으며 다시 쓰려면 문서를 새로 넣어야 합니다.`), kept ? also : null, e, h('div', { class: 'next' }, btn(T('취소'), () => dlg.close()), btn(T('지우기'), async () => { dlg.close(); await finish(api('docs/delete', { ids, raw: !!kept && also.input.checked }), T('지운 결과')).catch(x => fail(out, x)); }, { cls: 'pri' }))); })]);
  const dbox = h('div'), same = x => { const now = d.classes[x.classification]; return now && now.slice().sort().join() === x.roles.slice().sort().join(); };
  const drawD = () => put(dbox, d.docs.length ? table(['', T('상태'), T('문서'), T('등급'), T('볼 수 있는 역할'), T('조각'), T('이미지'), T('인덱스'), T('넣은 때')], d.docs.map(x => [h('input', { type: 'checkbox', 'aria-label': x.name + T(' 선택'), onchange: e => e.target.checked ? picked.add(x.id) : picked.delete(x.id) }),
    badge(x.state === 'ok' ? '완료' : '확인 필요'), h('td', {}, x.name, x.raw ? h('div', { class: 'quote code' }, x.raw) : null), x.classification, h('td', {}, x.roles.map(r => h('span', { class: 'tag' }, r)), same(x) ? null : h('div', { class: 'quote' }, T('등급의 역할이 바뀌었습니다. 다시 적용하세요.'))), num(x.chunks), num(x.images), x.index, new Date(x.at * 1000).toLocaleString(LOCALE, { dateStyle: 'short', timeStyle: 'short' })])) : h('div', { class: 'empty' }, T('아직 넣은 문서가 없습니다.'), h('div', { style: 'margin-top:10px' }, btn(T('문서 적재로 이동'), () => go('load', 'docs')))), d.docs.length ? act : null);
  drawD();
  // 확인
  const q = text('', { placeholder: T('예: 출금 접수 마감 시간'), onkeydown: e => e.key === 'Enter' && find.click() }), idx = sel(d.indexes.length ? d.indexes : ['docs_main'], d.indexes[0]), as = sel({ '': T('앱 계정 그대로'), ...Object.fromEntries([...new Set(Object.values(d.classes).flat())].map(r => [r, r + T(' 역할이라고 가정')])) }, ''), res = h('div', { style: 'margin-top:12px' });
  const find = btn(T('검색'), async () => {
    put(res, h('span', { class: 'spin' })); const r = await api('docs/search', { index: idx.value, q: q.value, roles: as.value ? [as.value] : [] }), way = { keyword: T('키워드'), vector: T('텍스트 벡터'), image: T('이미지 벡터') };
    put(res, r.note ? msg('warn', r.note) : null, as.value ? msg('', T`저장된 권한 값으로 '${as.value}' 역할이 보게 될 결과를 계산했습니다. 실제 사용자로 접속한 결과는 아닙니다.`) : null, r.hits.length ? r.hits.map(x => h('div', { class: 'hit' }, h('div', { class: 'ht' }, h('b', {}, x.doc_name + (x.page ? T` ${x.page}쪽` : '')), h('span', { class: 'tag' }, x.classification), x.ranger_role.map(t => h('span', { class: 'tag' }, t)), h('small', {}, T`점수 ${x.score}`, ' · ', Object.entries(x.ranks).map(([k, n]) => T`${way[k]} ${n}위`).join(', '))),
      h('div', { class: 'chunk' }, docText(x.text)), x.images.length ? h('div', { class: 'figs' }, x.images.map(m => figure(m, x.doc_name))) : null)) : h('div', { class: 'empty' }, T('볼 수 있는 결과가 없습니다.')));
  }, { cls: 'pri', box: res });
  put(box, h('p', { class: 'lead' }, T('문서마다 볼 수 있는 Ranger 역할을 정합니다. 역할을 바꿔도 임베딩은 다시 하지 않습니다.')), classes, rawAccess(d), card(T('3. 문서'), [dbox]), out,
    card(T('4. 권한 확인'), [dlsBox(d), h('div', { class: 'row', style: 'margin-top:14px' }, field(T('찾을 내용'), q, true), field(T('인덱스'), idx), field(T('누구로'), as), find), res]));
}

function docsSettings(d, ro, lines, save, tester) {
  const s = d.settings, st = d.docs_status, secret = () => h('input', { type: 'password', autocomplete: 'off', disabled: ro }), has = x => x ? T`지금 값: ${x}. 바꿀 때만 입력하세요.` : T('아직 없습니다.');
  const line = (l, i, help) => h('label', { class: 'line' }, h('span', {}, l), h('span', {}, i, h('small', {}, help))), pw = secret(), tok = secret(), et = secret(), mt = secret();
  // 주소와 비밀번호를 한 번에 저장한다. 주소가 바뀌면 서버가 예전 비밀번호를 지우므로 설정을 먼저 보낸다
  const block = (title, l, secrets, ...tests) => { const err = h('div'); return card(title, h('div', { class: 'form' }, l.el, secrets.map(x => x[2]), h('p', { class: 'lead' }, T('비밀번호와 토큰은 앱 메모리에만 있어 재시작하면 지워집니다.')), err,
    h('div', { class: 'next' }, btn(T('저장'), async () => { const v = secrets.filter(([, i, el]) => !el.hidden && i.value.trim()); await save(l.get(), null, async () => { for (const [k, i] of v) await api('secret', { key: k, value: i.value }); }); }, { cls: 'pri', box: err, disabled: ro })), tests)); };
  const os = lines('docs', [['url', T('OpenSearch 주소'), { ph: T('https://호스트:9200'), help: T('Knox 를 거치면 https://knox:8443/gateway/cdp-proxy-token/opensearch 처럼 적습니다. 아이디와 비밀번호로 접속하면 보통 cdp-proxy-api 를 씁니다.') }], ['auth', T('인증 방식'), { opts: st.auths }], ['user', T('아이디')]]);
  const cert = () => { const out = h('div'), ask = async (body, tell) => { const r = await api('docs/cert', body || {}), date = x => { const t = new Date(x); return isNaN(t) ? x : t.toLocaleDateString(LOCALE); };
      put(out, h('div', { class: 'cert' }, r.problem ? msg('warn', T`앱이 아직 신뢰하지 않는 인증서입니다 (${r.problem}). 아래 지문이 이 클러스터의 CA 와 같으면 신뢰하세요.`) : msg('ok', r.added ? T('등록한 CA 로 인증서를 확인했습니다.') : T('이미 신뢰하는 인증서입니다. 따로 할 일이 없습니다.')),
        h('dl', {}, [[T('서버'), r.host], [T('인증서 대상'), T`${r.server.subject} (만료 ${date(r.server.until)})`], [T('발급한 CA'), r.server.issuer], [T('CA 만료'), date(r.ca.until)], [T('CA 지문 (SHA-256)'), h('span', { class: 'code' }, r.ca.sha256.match(/../g).join(':'))]].map(([k, x]) => [h('dt', {}, k), h('dd', {}, x)])),
        h('small', {}, T('등록한 CA 는 이 OpenSearch 연결에만 쓰고, 서버 주소를 바꾸면 지워집니다.')),
        h('div', { class: 'next' }, r.added ? btn(T('신뢰 해제'), () => ask({ forget: true }, T('CA 를 지웠습니다')), { cls: 'sm', box: out, disabled: ro }) : null, r.problem ? btn(T('이 CA 신뢰'), () => ask({ trust: r.ca.sha256 }, T('CA 를 등록했습니다')), { cls: 'pri', box: out, disabled: ro }) : null))); if (tell) toast(tell); };
    return h('div', {}, h('div', { class: 'test' }, btn(T('서버 인증서 확인'), () => ask(), { box: out })), out); };
  const need = { basic: [line(T('OpenSearch 비밀번호'), pw, has(st.password))], knox: [line(T('OpenSearch Knox 토큰'), tok, has(st.token) + (st.exp ? T` 만료: ${new Date(st.exp * 1000).toLocaleString(LOCALE)}` : ''))] };
  const show = () => { const a = os.input.auth.value; os.input.user.closest('.line').hidden = need.basic[0].hidden = a !== 'basic'; need.knox[0].hidden = a !== 'knox'; };
  os.input.auth.addEventListener('change', show); show();
  return [block(T('OpenSearch 연결'), os, [['docs:password', pw, need.basic[0]], ['docs:token', tok, need.knox[0]]], tester('docs', T('OpenSearch 테스트')), /^https:/.test(s.docs.url) ? cert() : null),
    block(T('임베딩 모델'), lines('docs', [['embed_url', T('엔드포인트 주소'), { ph: 'https://.../v1' }], ['embed_model', T('모델 ID'), { help: T('한 인덱스에는 한 모델만 씁니다. 모델을 바꾸면 새 인덱스에 다시 넣어야 합니다.') }], ['embed_input', T('입력 방식'), { opts: st.inputs, help: T('모델 설명에 맞춰 고르세요. 검색하는 쪽도 같은 방식이어야 합니다.') }]]),
      [['docs:embed_token', et, line(T('임베딩 토큰'), et, st.embed_token ? has(st.embed_token) : s.llm.auth === 'cdp' ? T('비워 두면 LLM 의 CDP Access Key 를 함께 씁니다.') : T('비워 두면 LLM 과 같은 서버일 때만 LLM 토큰을 씁니다.'))]], tester('embed', T('임베딩 테스트'))),
    block(T('이미지 임베딩과 리랭커 (선택)'), lines('docs', [['image_model', T('이미지 모델 ID'), { help: T('비우면 이미지 벡터를 만들지 않습니다. 바꾸면 새 인덱스에 다시 넣어야 합니다.') }], ['image_url', T('이미지 엔드포인트 주소'), { ph: 'https://.../v1', help: T('비우면 텍스트 임베딩과 같은 주소를 씁니다.') }],
      ['rerank_model', T('리랭커 모델 ID'), { help: T('비우면 순위 결합까지만 합니다.') }], ['rerank_url', T('리랭커 엔드포인트 주소'), { ph: 'https://.../v1', help: T('비우면 텍스트 임베딩과 같은 주소를 씁니다.') }], ['rerank_top', T('다시 정렬할 후보 수'), { help: T('1~100. CPU 로 돌리면 10 안팎을 권합니다.') }]]),
      [['docs:model_token', mt, line(T('이미지·리랭커 토큰'), mt, st.model_token ? has(st.model_token) : T('텍스트 임베딩과 다른 서버일 때만 입력하세요.'))]], tester('image', T('이미지 임베딩 테스트')), tester('rerank', T('리랭커 테스트')))];
}
