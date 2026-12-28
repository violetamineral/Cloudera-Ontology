'use strict';
// 화면 언어: 기본은 브라우저 언어(한국어면 한국어, 그 밖에는 영어)다. 화면 설정에서 직접 고른 언어나 주소의 ?lang=ko|en 이 있을 때만 그것을 쓴다.
// Display language: the browser's language by default (Korean, or English for the rest). Only a choice in Display settings or ?lang=ko|en in the address overrides it.
const LANG_PICK = (() => { let v = null; try { v = localStorage.getItem('om_lang'); } catch { /* 저장소를 못 쓰면 브라우저 언어 */ } return [new URLSearchParams(location.search).get('lang'), v].find(x => ['ko', 'en'].includes(x)) || 'auto'; })();
const LANG = LANG_PICK !== 'auto' ? LANG_PICK : /^ko\b/i.test(navigator.language || '') ? 'ko' : 'en';
const LOCALE = LANG === 'ko' ? 'ko-KR' : /^en\b/i.test(navigator.language || '') ? navigator.language : 'en-US';
document.documentElement.lang = LANG;
// 한국어 문장이 곧 번역 키다. T('문장') 또는 T`값이 ${x} 인 문장` (키에서는 {0}, {1} 로 적는다). 번역이 없으면 한국어로 보인다
function T(s, ...v) {
  if (typeof s === 'string') return LANG === 'en' ? EN[s] ?? s : s;
  const key = s.reduce((a, x, i) => a + `{${i - 1}}` + x), out = LANG === 'en' ? EN[key] ?? key : key;
  return out.replace(/\{(\d+)\}/g, (_, i) => v[i]);
}
