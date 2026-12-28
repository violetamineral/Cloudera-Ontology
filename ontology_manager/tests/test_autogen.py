"""문서 없이 테이블만 보고 만드는 온톨로지."""
import autogen
import fake_gov
import ontology
from test_app import load_all, web  # noqa: F401
from test_loader import cluster  # noqa: F401

AUTO = {"classifications": [{"name": "SALES", "description": "판매"}],
        "tags": [{"table": "db.orders", "column": "", "classification": "SALES", "reason": "주문", "confidence": "high"},
                 {"table": "db.customers", "column": "phone", "classification": "PII", "reason": "전화", "confidence": "low"},
                 {"table": "db.none", "column": "x", "classification": "PII", "reason": "없음"}],
        "terms": [{"name": "고객", "definition": "사는 사람", "targets": ["db.customers"], "reason": "표", "confidence": "high"},
                  {"name": "고객", "definition": "사는 사람", "targets": ["db.customers.name"], "reason": "표"}],
        "policies": [{"classification": "PII", "kind": "mask", "mask": "MASK_HASH", "who": "ANALYST, 없는팀", "reason": "보호", "confidence": "high"}] * 2}


def test_from_tables_to_policies(web):  # noqa: F811
    w = web("works", {})["id"]
    load_all(web, w)
    web(f"works/{w}/apply", {"source": "auto"}, code=400)
    web("login", {"token": fake_gov.jwt("me")})
    web(f"works/{w}/doc", {"text": fake_gov.DOC})
    doc = web(f"works/{w}/propose", {})
    web.gov.llm = AUTO
    p = web(f"works/{w}/auto", {})
    assert [(t["column"], t["classification"], t["use"], t["auto"]) for t in p["tags"]] == [("", "SALES", True, True), ("phone", "PII", False, True)]
    assert len(p["dropped"]) >= 1 and [c["name"] for c in p["classifications"]] == ["SALES"]
    assert [(t["name"], t["targets"]) for t in p["terms"]] == [("고객", ["db.customers", "db.customers.name"])]
    assert [(x["tag"], x["mask"], x["who"]) for x in p["policies"]] == [("PII", "MASK_HASH", "analyst")]
    one = web(f"works/{w}")
    assert one["plan"] == doc and not one["auto"].get("done")          # 업무지시서 제안은 그대로 둔다
    r = web(f"works/{w}/apply", {"source": "auto", "policies": [{**p["policies"][0], "use": False}]})["results"]
    assert {x["status"] for x in r} == {"완료"}, r
    one = web(f"works/{w}")
    assert one["auto"]["done"] and one["applied"] == ["SALES"] and one["auto"]["policies"][0]["use"] is False and "done" not in one["plan"]


T = [{"db": "d", "table": f"t{i}", "columns": [{"name": "email", "type": "string", "comment": "이메일"}] + [{"name": f"c{n}", "type": "int", "comment": ""} for n in range(39)]} for i in range(3)]


def test_without_llm():
    p = autogen.generate({}, "", T, [], {}, {}, {})
    assert p["method"] == "rules" and {(t["column"], t["classification"]) for t in p["tags"]} == {("email", "PII")} and len(p["tags"]) == 3
    assert len(p["terms"]) == 1 and len(p["terms"][0]["targets"]) == 3 and p["policies"][0]["who"] == ""


def test_batches_and_partial_failure(monkeypatch):
    seen = []

    def llm(cfg, ca, m, *a, **k):
        seen.append(m[1]["content"])
        if "d.t1:" in m[1]["content"] and len(seen) > 1:
            raise ontology.OntologyError("끊김")
        return '{"classifications":[{"name":"MAIL","description":"메일"}],"tags":[{"table":"d.t0","column":"email","classification":"MAIL"}]}'
    monkeypatch.setattr("ontology.ask_llm", llm)
    p = autogen.generate({"base_url": "x", "model": "m"}, "", T, [], {}, {"d.t0": [("a@b.c", None)]}, {})
    assert len(seen) == 4 and "a@b.c" in seen[0] and "- MAIL: 메일" in seen[1]
    assert len(p["tags"]) == 1 and any("t1" in n and "끊김" in n for n in p["notes"])


def test_same_policy_listed_once():
    tag = {"table": "d.t0", "column": "email", "classification": "PII", "evidence": "x"}
    pol = {"classification": "PII", "kind": "mask", "mask": "MASK_HASH", "who": "ops"}
    p = ontology.clean({"tags": [tag], "policies": [{**pol, "evidence": "표"}, {**pol, "evidence": "글"}, {**pol, "mask": "MASK"}]}, "", T, [])
    assert [x["mask"] for x in p["policies"]] == ["MASK_HASH", "MASK"]


def test_ranger_lists_denied(web, monkeypatch):  # noqa: F811
    """역할 목록을 볼 권한이 없어도 화면과 자동 생성이 멈추지 않는다."""
    import governance
    old = governance.Ranger.call

    def call(self, m, path, **k):
        if path.endswith("/roles"):
            raise governance.Denied("no")
        return old(self, m, path, **k)
    monkeypatch.setattr(governance.Ranger, "call", call)
    web("login", {"token": fake_gov.jwt("me")})
    d = web("ranger")
    assert d["missing"] == ["roles"] and d["principals"]["roles"] == [] and d["principals"]["groups"]
    rules = [{"tag": "PII", "kind": "mask", "mask": "MASK_HASH", "roles": ["직접입력"]}]
    assert "직접입력" in str(web("ranger/plan", {"rules": rules})["plans"])
