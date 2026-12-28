"""한국어·영어 화면: 번역 누락, 자리표시자, 요청 언어."""
import ast
import glob
import json
import os
import re

import pytest

import i18n
from test_app import load_all, web  # noqa: F401
from test_loader import cluster  # noqa: F401

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HANGUL = re.compile("[가-힣]")


@pytest.fixture(autouse=True)
def korean():
    yield
    i18n.set_lang("ko")


def screen():
    s = open(os.path.join(HERE, "static", "en.js"), encoding="utf-8").read()
    return json.loads(s[s.index("{"):s.rindex("}") + 1])


def test_server_messages_translated():
    used = set()
    for f in glob.glob(os.path.join(HERE, "*.py")):
        for n in ast.walk(ast.parse(open(f, encoding="utf-8").read())):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "tr" and isinstance(n.args[0], ast.Constant):
                used.add(n.args[0].value)
    assert len(used) > 250 and not used - set(i18n.EN)


def test_dict_labels_translated():
    import governance
    import ontology
    import vectors
    for d in (governance.AUTH, governance.MASKS, governance.KINDS, ontology.LLM_AUTH, vectors.AUTH, vectors.INPUT):
        i18n.set_lang("en")
        assert not HANGUL.search(json.dumps(i18n.tr_values(d), ensure_ascii=False))


def test_screen_strings_translated():
    en = screen()
    for f in ("app.js", "docs.js", "graph.js"):
        s = open(os.path.join(HERE, "static", f), encoding="utf-8").read()
        assert not {m for m in re.findall(r"\bT\('([^']*)'\)", s)} - set(en)
        for m in re.findall(r"\bT`((?:[^`$]|\$\{[^{}`]*\})*)`", s):       # 안에 다른 템플릿이 없는 문장
            i = iter(range(99))
            assert re.sub(r"\$\{[^{}`]*\}", lambda _: "{%d}" % next(i), m) in en, m


@pytest.mark.parametrize("en", [i18n.EN, screen()], ids=["server", "screen"])
def test_placeholders_match(en):
    for k, v in en.items():
        assert sorted(re.findall(r"\{\d[^}]*\}", k)) == sorted(re.findall(r"\{\d[^}]*\}", v)), k
        assert not HANGUL.search(v), v


def test_pick_language():
    assert i18n.pick("en", "ko-KR") == "en" and i18n.pick("ko", "en-US") == "ko"
    assert i18n.pick("", "ko-KR,ko;q=0.9,en;q=0.8") == "ko" and i18n.pick("", "en-US,ko;q=0.5") == "en"
    assert i18n.pick("", "") == "ko" and i18n.pick("xx", "ja") == "en"


def test_reply_in_request_language(web):  # noqa: F811
    assert HANGUL.search(web("works/zzz", code=404)["error"])
    web.h["X-OM-Lang"] = "en"
    assert web("works/zzz", code=404)["error"] == "Task not found."
    w = web("works", {})
    assert w["name"].startswith("Task ")
    s = web.upload({"a.csv": "id\n1\n"})                      # 스레드에서 도는 작업도 요청한 언어를 따른다
    r = web("folder/fetch", {"stage": s["stage"], "storage": "hdfs", "folder": "/data/none", "names": ["no.csv"]})
    assert r.get("error") and not HANGUL.search(r["error"])
    web.h["X-OM-Lang"] = "ko"
    assert HANGUL.search(web("works/zzz", code=404)["error"])


def test_load_in_english(web):  # noqa: F811
    web.h["X-OM-Lang"] = "en"
    w = web("works", {"name": "w"})
    out = load_all(web, w["id"])
    assert out is None or not HANGUL.search(re.sub("완료|건너뜀|홍길동", "", json.dumps(out, ensure_ascii=False)))


def test_rules_find_english_words():
    import ontology
    t = [{"db": "s", "table": "customers", "columns": [{"name": "phone", "type": "STRING", "comment": ""}]}]
    text = "The phone column is personal information and must be masked"
    i18n.set_lang("en")
    p = ontology.propose({}, "", [{"name": "d", "text": text}], t, [])
    assert {x["classification"] for x in p["tags"]} == {"PII", "MASKING_REQUIRED"} and not HANGUL.search(json.dumps(p, ensure_ascii=False))
