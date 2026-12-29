'use strict';
// 문서 적재, 문서 권한, 문서 검색 설정. 공통 도구(h, put, api ...)는 app.js 에 있다
const docRoles = v => v.split(/[,\n]/).map(x => x.trim()).filter(Boolean);
const docText = t => t.replace(/!\[[^\]]*\]\(\/doc-image\/[^)]*\)/g, '').trim();
const docResults = (title, list) => card(title, table([T('상태'), T('문서'), T('내용')], list.map(r => [badge(r.status), r.name,
  h('td', {}, r.error || (r.chunks == null ? '' : T`조각 ${r.chunks}개, 이미지 ${r.images}개${r.skipped ? T`, 뺀 이미지 ${r.skipped}개` : ''}${r.replaced ? T('. 예전 내용을 교체했습니다') : ''}`), (r.notes || []).map(n => h('div', { class: 'quote' }, n)))])));
function dlsBox(d, changed) {                 // 문서 단위 권한이 실제로 켜져 있는지 확인
  const o = h('div');
  const draw = s => put(o, s ? msg(s.on ? 'ok' : 'warn', s.on ? T('문서 단위 권한이 적용되고 있습니다. 볼 수 없는 역할로 넣은 확인용 문서가 검색되지 않았습니다.')
    : T('문서 단위 권한이 적용되지 않습니다. 볼 수 없어야 할 확인용 문서가 검색되었습니다. OpenSearch 에 Ranger 플러그인이 켜져 있는지, 앱 계정이 관리 계정(admin 등)은 아닌지 확인하세요.'))
    : msg('warn', T('문서 단위 권한이 켜져 있는지 아직 확인하지 않았습니다.')));
  draw(d.dls);
  return h('div', {}, o, h('div', { style: 'margin-top:8px' }, btn(T('권한 적용 확인'), async () => { d.dls = await api('docs/check', {}); draw(d.dls); if (changed) changed(); }, { box: o })));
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
    h('div', { style: 'margin-bottom:8px' }, T('문서를 여기에 끌어 놓으세요 (PDF, Word, PowerPoint, 한글 HWPX, TXT, MD)')), inp, btn(T('문서 선택'), () => inp.click()));
  put(box, h('p', { class: 'lead' }, T('문서의 글과 이미지를 꺼내 검색할 수 있게 저장하고, 문서마다 볼 수 있는 역할을 붙입니다.')),
    d.ready ? null : h('div', { class: 'msg warn' }, T('OpenSearch 와 임베딩 연결이 아직 없습니다. '), btn(T('연결 설정'), () => go('admin', 'docs'), { cls: 'sm' })), card(T('1. 문서'), [drop, note, list]), step2, step3, out);
  draw();

  async function inspect() {
    put(step3); put(out);
    const r = await runJob(api('docs/inspect', { stage: st.stage, size: csize.value, overlap: cover.value }), step2), good = r.files.filter(f => !f.error);
    put(step2, card(T('2. 내용 확인'), [table([T('상태'), T('문서'), T('쪽'), T('글자'), T('조각'), T('이미지'), T('내용')], r.files.map(f => [badge(f.error ? '오류' : f.notes.length ? '확인 필요' : '준비됨'), f.name, num(f.pages), num(f.chars), num(f.chunks), num(f.images),
      h('td', {}, f.error, (f.notes || []).map(n => h('div', {}, n)), f.skipped ? h('div', { class: 'quote' }, T`작거나 반복되거나 읽을 수 없는 이미지 ${f.skipped}개는 뺐습니다`) : null)])),
      good.map(f => more(T`${f.name} 미리 보기`, f.thumbs.length ? h('div', { class: 'thumbs' }, f.thumbs.map((t, i) => h('img', { src: t, alt: T`${f.name} 이미지 ${i + 1}` }))) : null,
        table([T('쪽'), T('조각'), T('이미지')], f.sample.map(c => [num(c.page), h('td', { class: 'chunk' }, c.text), num(c.images)]))))]));
    if (good.length) access(good);
  }

  function access(good) {
    const names = Object.keys(d.classes), roleBox = h('div', { class: 'who2' }), idx = text(d.indexes[0] || 'docs_main', { list: 'docidx' }), cls = sel({ '': T('(선택)'), ...Object.fromEntries(names.map(n => [n, n])) }, '', show);
    const cap = check(T('이미지 설명 만들기 (LLM 이 이미지를 읽어 검색에 넣음, 시간이 더 걸림)'), false), agree = check(T('문서 권한이 적용되지 않는 상태로 넣는 데 동의합니다'), false, () => show()), dup = good.filter(f => d.docs.some(x => x.name === f.name));
    const run = btn(T`문서 ${good.length}개 저장`, async () => {
      const r = await runJob(api('docs/load', { stage: st.stage, files: good.map(f => f.id), index: idx.value.trim(), classification: cls.value, size: csize.value, overlap: cover.value, caption: cap.input.checked, confirm: agree.input.checked }), out);
      put(step3); put(out, docResults(T('저장 결과'), r.results), h('div', { class: 'next' }, btn(T('다음: 문서 권한 확인'), () => go('perm', 'docs'), { cls: 'pri' }))); Object.assign(d, await api('docs'));
    }, { cls: 'pri', box: out });
    function show() {
      const on = d.dls && d.dls.on, r = d.classes[cls.value] || []; agree.hidden = !!on;
      put(roleBox, !cls.value ? T('등급을 고르면 볼 수 있는 역할이 정해집니다.') : r.length ? [T('볼 수 있는 역할: '), r.map(x => h('span', { class: 'tag' }, x))] : [h('span', { class: 'tag bad' }, T('역할 없음')), T(' 이 등급에 연결된 역할이 없어 저장할 수 없습니다. '), btn(T('역할 연결'), () => go('perm', 'docs'), { cls: 'sm' })]);
      run.disabled = !r.length || !(on || agree.input.checked);
    }
    put(step3, card(T('3. 권한과 저장'), [dlsBox(d, show), h('div', { class: 'row', style: 'margin-top:14px' }, field(T('문서 등급'), cls), field(T('저장할 인덱스'), h('span', {}, idx, h('datalist', { id: 'docidx' }, d.indexes.map(x => h('option', { value: x }))))), cap), roleBox,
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
    const ids = need(), e = h('div'), dlg = dialog(T('문서 지우기'), h('div', {}, T`문서 ${ids.length}개의 글과 이미지를 검색에서 지웁니다. 되돌릴 수 없으며 다시 쓰려면 문서를 새로 넣어야 합니다.`), e, h('div', { class: 'next' }, btn(T('취소'), () => dlg.close()), btn(T('지우기'), async () => { dlg.close(); await finish(api('docs/delete', { ids }), T('지운 결과')).catch(x => fail(out, x)); }, { cls: 'pri' }))); })]);
  const dbox = h('div'), same = x => { const now = d.classes[x.classification]; return now && now.slice().sort().join() === x.roles.slice().sort().join(); };
  const drawD = () => put(dbox, d.docs.length ? table(['', T('상태'), T('문서'), T('등급'), T('볼 수 있는 역할'), T('조각'), T('이미지'), T('인덱스'), T('넣은 때')], d.docs.map(x => [h('input', { type: 'checkbox', 'aria-label': x.name + T(' 선택'), onchange: e => e.target.checked ? picked.add(x.id) : picked.delete(x.id) }),
    badge(x.state === 'ok' ? '완료' : '확인 필요'), x.name, x.classification, h('td', {}, x.roles.map(r => h('span', { class: 'tag' }, r)), same(x) ? null : h('div', { class: 'quote' }, T('등급의 역할이 바뀌었습니다. 다시 적용하세요.'))), num(x.chunks), num(x.images), x.index, new Date(x.at * 1000).toLocaleString(LOCALE, { dateStyle: 'short', timeStyle: 'short' })])) : h('div', { class: 'empty' }, T('아직 넣은 문서가 없습니다.'), h('div', { style: 'margin-top:10px' }, btn(T('문서 적재로 이동'), () => go('load', 'docs')))), d.docs.length ? act : null);
  drawD();
  // 확인
  const q = text('', { placeholder: T('예: 출금 접수 마감 시간'), onkeydown: e => e.key === 'Enter' && find.click() }), idx = sel(d.indexes.length ? d.indexes : ['docs_main'], d.indexes[0]), as = sel({ '': T('앱 계정 그대로'), ...Object.fromEntries([...new Set(Object.values(d.classes).flat())].map(r => [r, r + T(' 역할이라고 가정')])) }, ''), res = h('div', { style: 'margin-top:12px' });
  const find = btn(T('검색'), async () => {
    put(res, h('span', { class: 'spin' })); const r = await api('docs/search', { index: idx.value, q: q.value, roles: as.value ? [as.value] : [] }), way = { keyword: T('키워드'), vector: T('텍스트 벡터'), image: T('이미지 벡터') };
    put(res, r.note ? msg('warn', r.note) : null, as.value ? msg('', T`저장된 권한 값으로 '${as.value}' 역할이 보게 될 결과를 계산했습니다. 실제 사용자로 접속한 결과는 아닙니다.`) : null, r.hits.length ? r.hits.map(x => h('div', { class: 'hit' }, h('div', { class: 'ht' }, h('b', {}, x.doc_name + (x.page ? T` ${x.page}쪽` : '')), h('span', { class: 'tag' }, x.classification), x.ranger_role.map(t => h('span', { class: 'tag' }, t)), h('small', {}, T`점수 ${x.score}`, ' · ', Object.entries(x.ranks).map(([k, n]) => T`${way[k]} ${n}위`).join(', '))),
      h('div', { class: 'chunk' }, docText(x.text)), x.images.length ? h('div', { class: 'thumbs' }, x.images.map(m => h('a', { href: '.' + m.url, target: '_blank', rel: 'noopener' }, h('img', { src: '.' + m.url, alt: m.caption || x.doc_name + T(' 이미지'), loading: 'lazy' })))) : null)) : h('div', { class: 'empty' }, T('볼 수 있는 결과가 없습니다.')));
  }, { cls: 'pri', box: res });
  put(box, h('p', { class: 'lead' }, T('문서마다 볼 수 있는 Ranger 역할을 정합니다. 역할을 바꿔도 임베딩은 다시 하지 않습니다.')), classes, card(T('2. 문서'), [dbox]), out,
    card(T('3. 권한 확인'), [dlsBox(d), h('div', { class: 'row', style: 'margin-top:14px' }, field(T('찾을 내용'), q, true), field(T('인덱스'), idx), field(T('누구로'), as), find), res]));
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
