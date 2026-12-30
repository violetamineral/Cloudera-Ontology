import io
import time
import zipfile

import pytest

import fake_gov
import governance
import ontology
import test_loader  # noqa: F401  (sys.path 준비)
from test_loader import cluster  # noqa: F401


@pytest.fixture
def web(tmp_path, monkeypatch, cluster):  # noqa: F811
    import app as A
    g = fake_gov.Gov()
    g.llm = fake_gov.LLM
    for k, v in {"ATLAS_URL": g.url, "RANGER_URL": g.url + "/ranger", "KNOX_GATEWAY_URL": g.url, "LLM_BASE_URL": g.url + "/llm/v1",
                 "LLM_MODEL": "m", "LLM_API_KEY": "k"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(A.store, "PATH", str(tmp_path / "st" / "settings.json"))
    monkeypatch.setattr(A, "DATA", str(tmp_path / "data"))
    monkeypatch.setenv("ATLAS_RANGER_AUTH", "knox")
    for d in (A.CREDS, A.STAGES, A.JOBS):
        d.clear()

    class C:
        gov, imp = g, cluster

        def __init__(self, name="me"):
            self.c, self.h = A.app.test_client(), {"Remote-User": name, "X-OM": "1"}

        def raw(self, path, data=None, method=None, **kw):
            return self.c.open("/api/" + path, method=method or ("GET" if data is None and not kw else "POST"), json=data, headers=self.h, **kw)

        def __call__(self, path, data=None, code=200, **kw):
            r = self.raw(path, data, **kw)
            assert r.status_code == code, r.get_json()
            d = r.get_json()
            while isinstance(d, dict) and "job" in d:
                j = self.c.get("/api/jobs/" + d["job"], headers=self.h).get_json()
                if j["done"]:
                    return j["result"] if not j["error"] else {"error": j["error"], "samples": j["samples"]}
                time.sleep(0.02)
            return d

        def upload(self, files, stage=""):
            return self("stage", data=None, **{"content_type": "multipart/form-data"}) if not files else self.c.post(
                "/api/stage", data={"stage": stage, "files": [(io.BytesIO(t.encode()), n) for n, t in files.items()]}, headers=self.h).get_json()
    C.new = C
    return C()


FILES = {"schema.sql": "CREATE TABLE s.customers (id INT, name VARCHAR(20), phone VARCHAR(20)); CREATE TABLE s.orders (order_id INT, amount NUMBER(12,2));",
         "customers.csv": "id,name,phone\n1,홍길동,010-1111-2222\n", "orders_1.csv": "order_id,amount\n1,10\n", "orders_2.csv": "order_id,amount\n2,20\n", "x.exe": "?"}


def load_all(web, work):
    s = web.upload(FILES)
    assert s["skipped"] == ["x.exe"]
    d = web("bulk/inspect", {"stage": s["stage"]})
    assert d["ddl_tables"] == ["customers", "orders"]
    p = web("bulk/plan", {"stage": s["stage"], "assigned": d["data"], "options": {"db": "db", "folder": "/d/1"}})
    assert [t["error"] for t in p["tables"]] == ["", ""]
    run = {"stage": s["stage"], "plan": p["plan"], "work": work}
    r = web("bulk/run", run)
    web("bulk/run", run, code=400)                     # 같은 점검 결과로 두 번 실행할 수 없다
    for t in ("customers", "orders"):
        web.gov.add_table("db." + t, [c for c, _ in web.imp.tables[("db", t)]["cols"]])
    return r


def test_three_steps(web):
    w = web("works", {})["id"]
    r = load_all(web, w)
    assert [(x["table"], x["status"], x["report"]["table_rows"]) for x in r["results"]] == [("customers", "완료", 1), ("orders", "완료", 2)]
    assert web(f"works/{w}")["tables"] == ["db.customers", "db.orders"]

    web(f"works/{w}/doc", {"text": fake_gov.DOC})
    assert "로그인" in web.raw(f"works/{w}/propose", {}).get_json()["error"]
    web("login", {"password": "bad"}, code=400)
    assert web("login", {"password": "pw"})["name"] == "me"
    p = web(f"works/{w}/propose", {})
    assert [(t["column"], t["classification"], t["use"], t["proven"]) for t in p["tags"]] == [
        ("name", "PII", True, True), ("phone", "CUST_CONTACT", True, True), ("amount", "CONFIDENTIAL", True, True), ("order_id", "CONFIDENTIAL", False, False)]
    assert [c["name"] for c in p["classifications"]] == ["CUST_CONTACT", "CONFIDENTIAL"] and len(p["dropped"]) == 1
    assert p["terms"][0]["targets"] == ["db.customers"]

    r = web(f"works/{w}/apply", {"tags": p["tags"], "terms": p["terms"], "classifications": p["classifications"]})["results"]
    assert {x["status"] for x in r} == {"완료"}, r
    assert web.gov.classes["CUST_CONTACT"]["superTypes"] == ["PII"]
    assert web.gov.tables["db.customers"]["cols"]["phone"]["tags"] == ["CUST_CONTACT"]
    assert web.gov.tables["db.orders"]["cols"]["order_id"]["tags"] == []
    again = web(f"works/{w}/apply", {})["results"]
    assert {x["status"] for x in again if x["kind"] in ("태그", "용어")} == {"이미 있음"}
    st = web(f"works/{w}/status")
    assert st[0]["terms"] == ["우수고객"] and {c["name"] for c in st[0]["columns"]} == {"name", "phone"}

    rules = [{"tag": "CUST_CONTACT", "kind": "mask", "mask": "MASK_SHOW_LAST_4", "roles": ["analyst"]},
             {"tag": "CONFIDENTIAL", "kind": "allow", "groups": ["sales"]}]
    v = web("ranger/plan", {"rules": rules})
    assert [x["action"] for x in v["plans"]] == ["create", "create"] and web.gov.policies == []
    a = web("ranger/apply", {"rules": rules, "sig": v["sig"], "work": w})["results"]
    assert [x["status"] for x in a] == ["완료", "완료"]
    m = web.gov.policies[0]
    assert m["policyType"] == 1 and m["dataMaskPolicyItems"][0]["dataMaskInfo"]["dataMaskType"] == "hive:MASK_SHOW_LAST_4"
    # 같은 태그의 정책이 있으면 새로 만들지 않고 항목만 더한다. 기존 항목은 남는다
    more = [{"tag": "CONFIDENTIAL", "kind": "allow", "users": ["kim"]}, rules[0]]
    v = web("ranger/plan", {"rules": more})
    assert [x["action"] for x in v["plans"]] == ["append", "none"]
    web.gov.policies[1]["description"] = "그 사이 바뀜"
    web("ranger/apply", {"rules": more, "sig": v["sig"]}, code=400)
    v = web("ranger/plan", {"rules": more})
    web("ranger/apply", {"rules": more, "sig": v["sig"]})
    assert [i["groups"] + i["users"] for i in web.gov.policies[1]["policyItems"]] == [["sales"], ["kim"]] and len(web.gov.policies) == 2
    assert len(web(f"works/{w}")["policies"]) == 2


def test_apply_continues_after_failure(web):
    w = web("works", {})["id"]
    load_all(web, w)
    web("login", {"token": fake_gov.jwt("me")})
    web(f"works/{w}/doc", {"text": fake_gov.DOC})
    p = web(f"works/{w}/propose", {})
    web.gov.tables.pop("db.orders")
    r = web(f"works/{w}/apply", {"tags": p["tags"]})["results"]
    assert [x["status"] for x in r if x["kind"] == "태그"] == ["완료", "완료", "실패"]
    assert web(f"works/{w}")["applied"] == ["PII", "CUST_CONTACT"]
    bad = [{**p["tags"][0], "column": "x"}]
    web(f"works/{w}/apply", {"tags": bad}, code=400)


def test_isolation_and_guards(web):
    w = web("works", {})["id"]
    other = web.new("kim")
    other(f"works/{w}", code=404)
    assert other("works") == []
    other("login", {"token": fake_gov.jwt("me")}, code=400)            # 남의 토큰은 쓸 수 없다
    assert web.c.post("/api/works", json={}, headers={"Remote-User": "me"}).status_code == 403
    assert web.c.get("/api/me").status_code == 401
    s = web.upload({"a.csv": "x\n1\n"})
    other("bulk/inspect", {"stage": s["stage"]}, code=404)
    web("login", {"token": fake_gov.jwt("me", 1)})        # 만료된 토큰은 쓰지 않는다
    assert "로그인" in web.raw("ranger").get_json()["error"]


def test_admin_only(web, monkeypatch):
    monkeypatch.setenv("PROJECT_OWNER", "me")
    kim = web.new("kim")
    assert not kim("me")["admin"] and web("me")["admin"]
    kim("settings", {"default_db": "x"}, code=403)
    kim("bulk/plan", {}, code=403)


def test_settings_roundtrip(web):
    web("settings", {"gov": {"glossary": "용어"}, "impala": [{"name": "a", "kind": "cml", "evil": 1}], "default_impala": "a"})
    s = web("settings")["settings"]
    assert s["gov"]["glossary"] == "용어" and s["impala"] == [{"name": "a", "kind": "cml"}]
    web("settings", {"gov": {"atlas_url": "http://plain"}}, code=400)


def test_single(web):
    w = web("works", {})["id"]
    s = web.upload({"고객.csv": "번호,이름\n1,가\nx,나\n"})
    f = {"stage": s["stage"], "id": s["files"][0]["id"], "work": w, "options": {"db": "db", "folder": "/d"}}
    p = web("single/profile", f)
    assert p["columns"][0] == {"name": "col_1", "type": "STRING", "comment": "번호"}
    cols = [{**p["columns"][0], "use": True, "name": "no", "type": "INT"}, {**p["columns"][1], "use": True, "name": "nm"}]
    q = {**f, "how": "new", "table": "cust", "columns": cols, "partitions": "BUCKET(4, no)"}
    assert "PARTITIONED BY SPEC (BUCKET(4, `no`))" in web("single/run", {**q, "preview": True})["ddl"]
    r = web("single/run", q)
    assert "바꿀 수 없는" in r["error"] and r["samples"][0]["값"] == "x"
    cols[0]["type"] = "STRING"
    assert web("single/run", q)["results"][0]["report"]["table_rows"] == 2
    r = web("single/run", {**q, "how": "append"})["results"][0]       # 이름이 하나도 안 맞으면 순서대로 넣고 알린다
    assert r["report"]["table_rows"] == 4 and "순서대로" in r["message"]
    assert web(f"works/{w}")["tables"] == ["db.cust"]


def test_xlsx_upload(web, tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    for r in (["id", "nm"], [1, "가"], [2, "나"]):
        wb.active.append(r)
    wb.save(tmp_path / "a.xlsx")
    w = web("works", {})["id"]
    with open(tmp_path / "a.xlsx", "rb") as f:
        s = web.c.post("/api/stage", data={"files": [(f, "a.xlsx")]}, headers=web.h).get_json()
    p = web("bulk/plan", {"stage": s["stage"], "assigned": [{"id": s["files"][0]["id"], "table": "x"}], "options": {"db": "db", "folder": "/d"}})
    assert p["tables"][0]["error"] == ""
    assert web("bulk/run", {"stage": s["stage"], "plan": p["plan"], "work": w})["results"][0]["report"]["table_rows"] == 2


def test_docx_and_rules(tmp_path):
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    x = f"<w:document {ns}><w:body><w:p><w:r><w:t>고객명은 </w:t></w:r><w:r><w:t>개인정보이다.</w:t></w:r></w:p><w:tbl><w:tr><w:tc><w:p><w:r><w:t>amount</w:t></w:r></w:p></w:tc><w:tc><w:p><w:r><w:t>대외비</w:t></w:r></w:p></w:tc></w:tr></w:tbl></w:body></w:document>"
    p = tmp_path / "d.docx"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("word/document.xml", x)
    doc = ontology.read_doc(str(p), "d.docx")
    assert doc == "고객명은 개인정보이다.\namount | 대외비"
    t = [{"db": "d", "table": "t", "columns": [{"name": "nm", "type": "string", "comment": "고객명"}, {"name": "amount", "type": "int", "comment": ""}]}]
    r = ontology.propose({}, "", [{"name": "d", "text": doc}], t, [{"name": "PII", "description": ""}])
    assert [(x["column"], x["classification"], x["use"]) for x in r["tags"]] == [("nm", "PII", True), ("amount", "SENSITIVE", True)]
    with pytest.raises(ontology.OntologyError):
        ontology.read_doc(str(p), "d.pdf")


def test_policy_guard():
    with pytest.raises(governance.GovError, match="하나 이상"):
        governance.plan_policies([{"tag": "A", "kind": "allow"}], [], "cm_tag")


def pii_policy(**kw):
    """모두를 차단하고 예외만 열어 둔 태그 정책 (클러스터에 흔히 있는 모양)."""
    acc = [{"type": t, "isAllowed": True} for t in ("hive:select", "hdfs:read")]
    item = lambda **w: {"accesses": acc, "conditions": [], "users": [], "groups": [], "roles": [], **w}  # noqa: E731
    return {"id": 1, "name": "access: PII", "service": "cm_tag", "policyType": 0, "isEnabled": True, "resources": {"tag": {"values": ["PII"]}},
            "policyItems": [item(groups=["hr"])], "denyPolicyItems": [item(groups=["public"])], "denyExceptions": [item(groups=["hr"])], **kw}


def test_allow_opens_deny_exceptions(web):
    web("login", {"token": fake_gov.jwt("me")})
    web.gov.policies.append(pii_policy())
    rules = [{"tag": "PII", "kind": "allow", "users": ["me"], "groups": ["hr"]}]
    v = web("ranger/plan", {"rules": rules})
    p = v["plans"][0]
    assert p["action"] == "append" and "차단 예외: 사용자 me" in p["items"] and [n["level"] for n in p["notes"]] == ["warn"] and p["notes"][0]["text"].endswith(": me")
    web("ranger/apply", {"rules": rules, "sig": v["sig"]})
    got = web.gov.policies[0]
    assert got["denyExceptions"][0] == pii_policy()["denyExceptions"][0]                    # 있던 예외는 그대로
    assert [(i["users"], i["groups"], [a["type"] for a in i["accesses"]]) for i in got["denyExceptions"][1:]] == [(["me"], [], ["hive:select"])]
    assert web("ranger/plan", {"rules": rules})["plans"][0]["action"] == "none"            # 여러 번 적용해도 쌓이지 않는다
    # 허용에는 있는데 예외가 빠진 정책도 고친다
    web.gov.policies[0] = {**got, "denyExceptions": pii_policy()["denyExceptions"]}
    assert web("ranger/plan", {"rules": rules})["plans"][0]["action"] == "append"


def test_allow_without_effect_and_self_block(web):
    web("login", {"token": fake_gov.jwt("me")})
    plan = lambda *r: web("ranger/plan", {"rules": list(r)})["plans"][0]  # noqa: E731
    deny = lambda **w: {"tag": "PII", "kind": "deny", **w}  # noqa: E731
    # 모두를 허용하면 차단이 통째로 풀리므로 예외에 넣지 않고 알리기만 한다
    web.gov.policies.append(pii_policy())
    p = plan({"tag": "PII", "kind": "allow", "groups": ["public"]})
    assert [n["level"] for n in p["notes"]] == ["bad"] and not any("차단 예외" in x and "public" in x for x in p["items"])
    # 이름을 짚어 막은 사람은 예외로 돌리지 않는다
    web.gov.policies[:] = [pii_policy(denyPolicyItems=[{**pii_policy()["denyPolicyItems"][0], "groups": [], "users": ["kim"]}])]
    p = plan({"tag": "PII", "kind": "allow", "users": ["kim"]})
    assert "kim" in p["notes"][0]["text"] and not any(x == "차단 예외: 사용자 kim" for x in p["items"])
    # 본인, 본인의 그룹이나 역할, public 을 막으면 알린다. 예외에 있으면 알리지 않는다
    web.gov.policies.clear()
    for w in ({"users": ["me"]}, {"groups": ["field"]}, {"roles": ["steward"]}, {"groups": ["public"]}):
        assert [n.get("self") for n in plan(deny(**w))["notes"]] == [True], w
    assert plan(deny(users=["kim"]))["notes"] == []
    assert plan(deny(groups=["public"]), {"tag": "PII", "kind": "allow", "users": ["me"]})["notes"][0]["level"] == "warn"
    # 테이블 조회와 상관없는 항목은 그렇게 적는다
    web.gov.policies.append(pii_policy(denyPolicyItems=[{"accesses": [{"type": "hdfs:read", "isAllowed": True}], "groups": ["public"]}]))
    assert "조회 차단 (테이블 조회 제외): 그룹 public" in web("ranger")["policies"][0]["items"]


def test_llm_auth(web, monkeypatch):
    import base64

    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    import app as A
    monkeypatch.delenv("LLM_API_KEY")
    A.SECRETS.clear()
    ontology._issued.clear()
    g = web.gov
    test = lambda: web.raw("test", {"what": "llm"}).get_json()  # noqa: E731
    assert "토큰이 없습니다" in test()["error"]
    web("secret", {"key": "llm:token", "value": fake_gov.jwt("me", 1)}, code=400)
    g.llm_token = fake_gov.jwt("me")
    web("secret", {"key": "llm:token", "value": "Bearer " + g.llm_token + "\n"})
    assert test() == {"message": ""}
    s = web("settings")
    assert s["llm_status"]["token"] == "입력함" and g.llm_token not in str(s)
    # CDP Access Key: 서명해서 토큰을 받고, 재사용하고, 401 이면 새로 받는다
    sk = Ed25519PrivateKey.generate()
    g.cdp_public, g.llm_token = sk.public_key(), fake_gov.jwt("wl1")
    monkeypatch.setenv("CDP_ENDPOINT_URL", g.url)
    monkeypatch.setenv("LLM_AUTH", "cdp")
    web("secret", {"key": "llm:cdp_id", "value": "kid"})
    web("secret", {"key": "llm:cdp_key", "value": "garbage"})
    assert "Private Key" in test()["error"]
    web("secret", {"key": "llm:cdp_key", "value": base64.b64encode(sk.private_bytes_raw()).decode()})
    assert test() == {"message": ""} and test() == {"message": ""} and g.issued == 1
    g.llm_token = fake_gov.jwt("wl2")
    assert test() == {"message": ""} and g.issued == 2
    web("secret", {"key": "x", "value": "y"}, code=400)
    A.SECRETS.clear()
