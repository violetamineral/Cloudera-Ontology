import pytest

import fake_gov
import governance as gov
from test_app import cluster, web  # noqa: F401


@pytest.fixture(autouse=True)
def signed_in(web):  # noqa: F811
    web("login", {"token": fake_gov.jwt("me")})


def rule(mask, who, **kw):
    return {"tag": "PII", "kind": "mask", "mask": mask, "roles": [who], **kw}


def apply(web, rules):  # noqa: F811
    v = web("ranger/plan", {"rules": rules})
    return v, web("ranger/apply", {"rules": rules, "sig": v["sig"]})["results"]


def test_every_ranger_mask_type(web):  # noqa: F811
    kinds = ["MASK", "MASK_SHOW_LAST_4", "MASK_SHOW_FIRST_4", "MASK_HASH", "MASK_NULL", "MASK_NONE", "MASK_DATE_SHOW_YEAR", "CUSTOM"]
    assert set(web("ranger")["masks"]) == set(kinds) and set(gov.AUTO_MASKS) == set(kinds) - {"MASK_NONE", "CUSTOM"}
    e = "concat(substr({col}, 1, 3), ';(--')"
    apply(web, [rule(k, k.lower(), expr=f" {e} ") for k in kinds])
    items = web.gov.policies[0]["dataMaskPolicyItems"]
    assert {i["dataMaskInfo"]["dataMaskType"] for i in items} == {"hive:" + k for k in kinds}
    assert [i["dataMaskInfo"]["valueExpr"] for i in items if "valueExpr" in i["dataMaskInfo"]] == [e]
    assert items[0]["dataMaskInfo"]["dataMaskType"] == "hive:MASK_NONE"         # 예외가 먼저 쓰인다


def test_custom_is_compared_by_expression_and_exception_goes_first(web):  # noqa: F811
    apply(web, [rule("CUSTOM", "a", expr="upper({col})"), rule("MASK", "all")])
    assert apply(web, [rule("CUSTOM", "a", expr="upper({col})")])[0]["plans"][0]["action"] == "none"
    v, _ = apply(web, [rule("CUSTOM", "a", expr="lower({col})"), rule("MASK_NONE", "boss")])
    assert v["plans"][0]["action"] == "append" and "Custom: lower({col})" in "".join(v["plans"][0]["items"])
    assert [i["roles"][0] for i in web.gov.policies[0]["dataMaskPolicyItems"]] == ["boss", "a", "all", "a"]


@pytest.mark.parametrize("bad", ["", "  ", "upper({col}", ")x(", "{col}; drop table t", "{col} -- x", "/* x */ {col}", "concat('a, {col})", "x" * 1001], ids=list("abcdefghi"))
def test_bad_expression_is_refused(web, bad):  # noqa: F811
    assert "Custom" in web("ranger/plan", {"rules": [rule("CUSTOM", "a", expr=bad)]}, 400)["error"]


def test_try_expression(web, monkeypatch):  # noqa: F811
    r = web("ranger/try", {"expr": "upper({col})", "sample": "a'b\\", "types": ["string", "int", "int", "x); drop"]})
    assert [(x["type"], x["value"], x["result"]) for x in r] == [("string", "ok", "string"), ("int", "ok", "string")]
    assert "upper(CAST('a\\'b\\\\' AS STRING))" in web.imp.log[-2]
    n = len(web.imp.log)
    web("ranger/try", {"expr": "(SELECT max(pay) FROM hr.pay)"}, 400)
    monkeypatch.setenv("ADMIN_USERS", "boss")
    web("ranger/try", {"expr": "upper({col})"}, 403)
    assert len(web.imp.log) == n
    monkeypatch.setenv("ADMIN_USERS", "me")
    web.imp.fail_on = "nofn"
    assert "injected" in web("ranger/try", {"expr": "nofn({col})"})[0]["error"]
