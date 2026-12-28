"""화면 언어에 맞는 메시지 (Messages in the language of the browser: Korean or English).

소스의 한국어 문장이 곧 번역 키다. 영어는 messages_en.json 에 있고, 없는 문장은 한국어 그대로 보인다.
상태값('완료', '실패' 등)은 코드로 쓰이므로 번역하지 않고 보내며, 화면(static/i18n.js)이 바꿔 보여 준다.
"""
from __future__ import annotations

import contextvars
import json
import os

LANGS = ("ko", "en")
_lang: contextvars.ContextVar = contextvars.ContextVar("lang", default="ko")
with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "messages_en.json"), encoding="utf-8") as _f:
    EN: dict = json.load(_f)


def pick(header: str, accept: str = "") -> str:
    """화면이 보낸 언어(X-OM-Lang)를 쓰고, 없으면 Accept-Language 의 첫 언어로 정한다. 둘 다 없으면 한국어."""
    if header in LANGS:
        return header
    first = accept.split(",")[0].strip().lower()
    return "en" if first and first != "*" and first.split("-")[0].split(";")[0] != "ko" else "ko"


def set_lang(lang: str) -> None:
    _lang.set(lang if lang in LANGS else "ko")


def lang() -> str:
    return _lang.get()


def tr(text: str, *args) -> str:
    """tr("{0} 테이블이 없습니다.", name) 처럼 쓴다. 인자가 없으면 중괄호를 해석하지 않는다."""
    out = EN.get(text, text) if _lang.get() == "en" else text
    return out.format(*args) if args else out


def tr_values(d: dict) -> dict:
    return {k: tr(v) for k, v in d.items()}
