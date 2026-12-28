'use strict';
// 화면 언어: 주소의 ?lang=ko|en, 화면 설정에서 고른 언어, 크롬 언어(한국어면 한국어, 그 밖에는 영어) 순서로 정한다.
// Display language: ?lang=ko|en in the address, then the choice in Display settings, then Chrome's language (Korean, or English for the rest).
const SAVED_LANG = (() => { try { return localStorage.getItem('omLang'); } catch { return null; } })();
const LANG = [new URLSearchParams(location.search).get('lang'), SAVED_LANG].find(x => ['ko', 'en'].includes(x)) || (/^ko\b/i.test(navigator.language || '') ? 'ko' : 'en');
const LOCALE = LANG === 'ko' ? 'ko-KR' : /^en\b/i.test(navigator.language || '') ? navigator.language : 'en-US';
document.documentElement.lang = LANG;
// 한국어 문장이 곧 번역 키다. T('문장') 또는 T`값이 ${x} 인 문장` (키에서는 {0}, {1} 로 적는다). 번역이 없으면 한국어로 보인다
function T(s, ...v) {
  if (typeof s === 'string') return LANG === 'en' ? EN[s] ?? s : s;
  const key = s.reduce((a, x, i) => a + `{${i - 1}}` + x), out = LANG === 'en' ? EN[key] ?? key : key;
  return out.replace(/\{(\d+)\}/g, (_, i) => v[i]);
}
