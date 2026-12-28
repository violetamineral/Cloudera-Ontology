'use strict';
// 화면 언어: 크롬 언어가 한국어면 한국어, 그 밖에는 영어. 주소 끝에 ?lang=ko 또는 ?lang=en 을 붙이면 그 언어로 연다.
// Display language: Korean when Chrome is set to Korean, English otherwise. Add ?lang=ko or ?lang=en to force one.
const LANG = (q => ['ko', 'en'].includes(q) ? q : /^ko\b/i.test(navigator.language || '') ? 'ko' : 'en')(new URLSearchParams(location.search).get('lang'));
const LOCALE = LANG === 'ko' ? 'ko-KR' : /^en\b/i.test(navigator.language || '') ? navigator.language : 'en-US';
document.documentElement.lang = LANG;
// 한국어 문장이 곧 번역 키다. T('문장') 또는 T`값이 ${x} 인 문장` (키에서는 {0}, {1} 로 적는다). 번역이 없으면 한국어로 보인다
function T(s, ...v) {
  if (typeof s === 'string') return LANG === 'en' ? EN[s] ?? s : s;
  const key = s.reduce((a, x, i) => a + `{${i - 1}}` + x), out = LANG === 'en' ? EN[key] ?? key : key;
  return out.replace(/\{(\d+)\}/g, (_, i) => v[i]);
}
