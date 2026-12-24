import sys
import types

import openpyxl
import pytest

import fake_gov
import files
import governance
import graph
import ontology
from test_app import web  # noqa: F401
from test_loader import cluster  # noqa: F401


def securities(g):
    """첨부 화면과 비슷한 증권 영업 테이블"""
    s, n = "string", "decimal(18,2)"
    g.add_table("sec.tb_org", {"org_cd": (s, "조직코드"), "org_nm": (s, "조직명"), "up_org_cd": (s, "상위조직")}, "조직")
    g.add_table("sec.tb_emp", {"emp_no": (s, "직원번호"), "org_cd": (s, "소속조직"), "emp_nm": (s, "직원명")}, "직원")
    g.add_table("sec.tb_cust", {"cust_no": (s, "고객번호"), "cust_nm": (s, "고객명"), "emp_no": (s, "담당직원")}, "고객")
    g.add_table("sec.tb_acnt", {"acnt_no": (s, "계좌번호"), "cust_no": (s, "고객번호"), "org_cd": (s, "관리조직")}, "계좌")
    g.add_table("sec.tb_isu", {"isu_cd": (s, "종목코드"), "isu_nm": (s, "종목명")}, "종목")
    g.add_table("sec.tb_prdt", {"prdt_cd": (s, "상품코드"), "prdt_nm": (s, "상품명")}, "금융상품")
    g.add_table("sec.tb_ord", {"ord_no": (s, "주문번호"), "acnt_no": (s, "계좌번호"), "isu_cd": (s, "종목코드")}, "주문")
    g.add_table("sec.tb_exec", {"exec_no": (s, "체결번호"), "ord_no": (s, "주문번호"), "exec_amt": (n, "약정금액")}, "체결")
    g.add_table("sec.tb_bal_d", {"base_dt": (s, "기준일"), "acnt_no": (s, "계좌번호"), "eval_amt": (n, "평가금액")}, "일별잔고", reads=["p1"])
    g.add_table("sec.tb_bal_m", {"base_ym": (s, "기준월"), "acnt_no": (s, "계좌번호"), "tot_amt": (n, "예탁자산")}, "월말잔고", writes=["p1"])
    g.add_table("sec.tb_cash_flow", {"trx_no": (s, "거래번호"), "acnt_no": (s, "계좌번호")}, "자금흐름")
    g.add_table("sec.tb_fprd_sale", {"sale_no": (s, "판매번호"), "acnt_no": (s, "계좌번호"), "prdt_cd": (s, "상품코드"), "emp_no": (s, "판매직원")}, "금융상품판매")
    g.add_table("sec.tb_biz_day", {"base_day": (s, "영업일")}, "영업일")
    g.classes["JOIN_KEY"] = {"name": "JOIN_KEY", "superTypes": [], "attributeDefs": [{"name": x} for x in ("refTable", "refColumn", "relationName")]}

    def key(t, c, rt, rc, label):
        e = g.tables["sec." + t]["cols"][c]
        e["tags"].append("JOIN_KEY")
        e["attrs"]["JOIN_KEY"] = {"refTable": rt.upper(), "refColumn": rc.upper(), "relationName": label}       # DB 이름 없이, 대문자로 적힌 값도 읽는다
    key("tb_org", "up_org_cd", "tb_org", "org_cd", "상위 조직")
    key("tb_cust", "emp_no", "tb_emp", "emp_no", "담당 직원")
    key("tb_acnt", "cust_no", "tb_cust", "cust_no", "소유 고객")
    key("tb_ord", "acnt_no", "tb_acnt", "acnt_no", "발주한 계좌")
    key("tb_exec", "ord_no", "tb_ord", "ord_no", "체결된 주문")
    g.tables["sec.tb_cust"]["cols"]["cust_nm"]["tags"].append("PII")
    g.tables["sec.tb_acnt"]["tags"].append("PII")
    g.glossaries.append({"guid": "g0", "name": "업무 용어집"})
    for name, cat, text, at in [("예탁자산", "지표", "고객이 맡긴 자산의 평가금액 합계", "c-sec.tb_bal_m.tot_amt"), ("약정금액", "지표", "체결된 거래 금액의 합계", "c-sec.tb_exec.exec_amt"),
                                ("신규 고객", "개념", "최근 3개월 안에 처음 계좌를 만든 고객", "t-sec.tb_cust"), ("영업일", "기간 표현", "휴장일을 뺀 날", "t-sec.tb_biz_day")]:
        g.terms[name] = {"guid": "m-" + name, "name": name, "longDescription": text, "categories": [{"displayText": cat}], "assignedEntities": [{"guid": at}]}
        next(e for e in g.ents() if e["guid"] == at)["terms"].append(name)
    who = lambda **k: [{"accesses": [{"type": "select", "isAllowed": True}], **k}]  # noqa: E731
    res = lambda d, t, c="*": {"database": {"values": [d]}, "table": {"values": [t]}, "column": {"values": [c]}}  # noqa: E731
    g.hive += [{"id": 11, "name": "sec all", "policyType": 0, "resources": res("sec", "*"), "policyItems": who(groups=["sales"])},
               {"id": 12, "name": "acnt filter", "policyType": 2, "resources": res("SEC", "tb_ac*"), "rowFilterPolicyItems": [{**who(roles=["analyst"])[0], "rowFilterInfo": {"filterExpr": "org_cd = '10'"}}]},
               {"id": 13, "name": "other db", "policyType": 0, "resources": res("hr", "*"), "policyItems": who(users=["kim"])},
               {"id": 14, "name": "not acnt", "policyType": 0, "resources": {**res("sec", "tb_acnt"), "table": {"values": ["tb_acnt"], "isExcludes": True}}, "policyItems": who(users=["kim"])}]
    g.policies.append({"id": 1, "name": "PII mask", "policyType": 1, "resources": {"tag": {"values": ["PII"]}},
                       "dataMaskPolicyItems": [{"accesses": [{"type": "hive:select", "isAllowed": True}], "roles": ["analyst"], "dataMaskInfo": {"dataMaskType": "hive:MASK"}}]})


def edge(d, kind):
    return {(e["from"][4:] + "." + e.get("from_column", ""), e["to"][4:] + "." + e.get("to_column", "")) for e in d["edges"] if e["kind"] == kind}


def test_graph(web):  # noqa: F811
    securities(web.gov)
    web("login", {"password": "pw"})
    s = web("graph/scopes")
    assert s["dbs"] == ["sec"] and s["glossaries"] == [{"guid": "g0", "name": "업무 용어집"}]
    d = web("graph", {"db": "sec"})
    assert len(d["nodes"]) == 13 and not d["cut"] and d["outside"] == 0
    assert edge(d, "relation") == {("tb_org.up_org_cd", "tb_org.org_cd"), ("tb_cust.emp_no", "tb_emp.emp_no"), ("tb_acnt.cust_no", "tb_cust.cust_no"),
                                   ("tb_ord.acnt_no", "tb_acnt.acnt_no"), ("tb_exec.ord_no", "tb_ord.ord_no")}
    g = edge(d, "guess")
    assert ("tb_bal_d.acnt_no", "tb_acnt.acnt_no") in g and ("tb_ord.isu_cd", "tb_isu.isu_cd") in g and ("tb_ord.acnt_no", "tb_acnt.acnt_no") not in g
    assert [(e["from"], e["to"]) for e in d["edges"] if e["kind"] == "lineage"] == [("sec.tb_bal_d", "sec.tb_bal_m")]
    acnt = next(n for n in d["nodes"] if n["id"] == "sec.tb_acnt")
    assert acnt["comment"] == "계좌" and acnt["iceberg"] and [c["name"] for c in acnt["columns"]] == ["acnt_no", "cust_no", "org_cd"]
    p = web("graph/policies", {"table": "sec.tb_acnt", "tags": {"PII": ["테이블"]}})
    assert [(x["name"], x["source"]) for x in p] == [("PII mask", "태그"), ("acnt filter", "리소스"), ("sec all", "리소스")]
    assert p[1]["items"] == ["행 필터 (org_cd = '10'): 역할 analyst"]
    ln = web("graph/lineage?guid=t-sec.tb_bal_m")
    assert [(x["name"], x["via"]) for x in ln["up"]] == [("sec.tb_bal_d", "impala_process")] and ln["down"] == []
    t = {x["name"]: x for x in web("graph/terms?glossary=g0")}
    assert t["예탁자산"]["categories"] == ["지표"] and t["예탁자산"]["targets"] == ["c-sec.tb_bal_m.tot_amt"]


def test_relate_and_remove(web):  # noqa: F811
    securities(web.gov)
    web("login", {"password": "pw"})
    r = {"from": "sec.tb_bal_d", "from_column": "acnt_no", "to": "sec.tb_acnt", "to_column": "acnt_no", "label": "소속된 계좌"}
    assert web("graph/relation", r)["status"] == "완료" and web("graph/relation", r)["status"] == "이미 있음"
    d = web("graph", {"db": "sec"})
    e = next(e for e in d["edges"] if e["from"] == "sec.tb_bal_d" and e["kind"] == "relation")
    assert e["label"] == "소속된 계좌" and ("tb_bal_d.acnt_no", "tb_acnt.acnt_no") not in edge(d, "guess")
    assert "이미" in web.raw("graph/relation", {**r, "to": "sec.tb_cust", "to_column": "cust_no"}).get_json()["error"]
    web("graph/relation", {**r, "from_column": "ghost"}, code=400)
    web("graph/relation/remove", {"tag": "PII", "guid": e["guid"]}, code=400)            # 다른 태그는 뗄 수 없다
    web("graph/relation/remove", {"tag": "JOIN_KEY", "guid": e["guid"]})
    assert ("tb_bal_d.acnt_no", "tb_acnt.acnt_no") in edge(web("graph", {"db": "sec"}), "guess")
    web.gov.classes.pop("JOIN_KEY")                     # 분류가 없으면 속성까지 만들어 쓴다
    web.gov.add_table("x.a", ["k_id"])
    web.gov.add_table("x.b", ["n", "k_id"])
    web("graph/relation", {"from": "x.b", "from_column": "k_id", "to": "x.a", "to_column": "k_id"})
    assert [a["name"] for a in web.gov.classes["JOIN_KEY"]["attributeDefs"]] == ["refTable", "refColumn", "relationName"]


def test_limits(web, monkeypatch):  # noqa: F811
    monkeypatch.setattr(graph, "MAX_TABLES", 3)
    for i in range(5):
        web.gov.add_table(f"big.t{i}", ["a"])
    web("login", {"password": "pw"})
    d = web("graph", {"db": "big"})
    assert d["cut"] and len(d["nodes"]) == 3


def book(path, **sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for n, rows in sheets.items():
        ws = wb.create_sheet(n)
        for r in rows:
            ws.append(r)
    wb.save(path)
    return str(path)


SHEETS = dict(용어집=[["2026년 용어집"], [], ["No", "용어명", "정의", "테이블명", "컬럼명"], [1, "예탁자산", "평가금액 합계", "tb_bal", "amt"], [2, "우수고객", "1억 이상", None, None]],
              태그=[["테이블", "컬럼", "분류(태그)"], ["TB_ACNT", "ACNT_NO", "PII"], ["tb_none", "x", "PII"]],
              권한정의=[["태그", "권한", "대상", "마스킹 방식"], ["PII", "마스킹", "analyst", "뒤 4자리"], ["PII", "조회 허용", "sales", None]],
              관계=[["테이블", "컬럼", "참조 테이블", "참조 컬럼", "관계명"], ["tb_bal", "acnt_no", "tb_acnt", "acnt_no", "소속된 계좌"]],
              메모=[["아무 말이나 적은 시트"]])


def test_excel(tmp_path):
    p = book(tmp_path / "정의.xlsx", **SHEETS)
    text, raw = ontology.read_doc(p, "정의.xlsx"), ontology.read_sheets(p)
    assert "[시트: 용어집]" in text and "1 | 예탁자산 | 평가금액 합계 | tb_bal | amt" in text and "아무 말이나" in text
    col = lambda *n: [{"name": x, "type": "string", "comment": ""} for x in n]  # noqa: E731
    tables = [{"db": "sec", "table": "tb_acnt", "columns": col("acnt_no")}, {"db": "sec", "table": "tb_bal", "columns": col("dt", "acnt_no", "amt")}]
    r = ontology.propose({}, "", [{"name": "정의.xlsx", "text": text, "raw": raw}], tables, [{"name": "PII", "description": ""}])
    assert [(t["table"], t["column"], t["use"]) for t in r["tags"]] == [("sec.tb_acnt", "acnt_no", True)]
    assert [(t["name"], t["targets"], t["proven"]) for t in r["terms"]] == [("예탁자산", ["sec.tb_bal.amt"], True), ("우수고객", [], True)]
    assert [(x["kind"], x["mask"], x["who"]) for x in r["policies"]] == [("mask", "MASK_SHOW_LAST_4", "analyst"), ("allow", "MASK", "sales")]
    assert [(x["from_table"], x["to_table"], x["label"], x["use"]) for x in r["relations"]] == [("sec.tb_bal", "sec.tb_acnt", "소속된 계좌", True)]
    assert len(r["dropped"]) == 1 and "4" not in r["dropped"][0]
    (tmp_path / "bad.xlsx").write_text("x")
    with pytest.raises(files.FileError):
        ontology.read_doc(str(tmp_path / "bad.xlsx"), "bad.xlsx")


def test_many_docs_and_relations(web, tmp_path):  # noqa: F811
    web.gov.add_table("db.a", ["k_no"])
    web.gov.add_table("db.b", ["n", "k_no"])
    for n, c in (("a", ["k_no"]), ("b", ["n", "k_no"])):
        web.imp.tables[("db", n)] = {"rows": [], "cols": [(x, "STRING") for x in c], "ver": "2"}
    w = web("works", {})["id"]
    web(f"works/{w}/tables", {"tables": ["db.a", "db.b"]})
    p = book(tmp_path / "관계.xlsx", 관계=[["테이블", "컬럼", "참조테이블", "관계"], ["b", "k_no", "a", "가리킴"]])
    with open(p, "rb") as f:
        r = web.c.post(f"/api/works/{w}/doc", data={"file": (f, "관계.xlsx")}, headers=web.h).get_json()
    web(f"works/{w}/doc", {"text": fake_gov.DOC})
    assert [d["name"] for d in web(f"works/{w}")["docs"]] == ["관계.xlsx", "직접 입력"] and r["docs"][0]["raw"]["relations"]
    web("login", {"password": "pw"})
    plan = web(f"works/{w}/propose", {})
    assert [(x["label"], x["use"]) for x in plan["relations"]] == [("가리킴", True)]
    res = web(f"works/{w}/apply", {})["results"]
    assert ("관계", "완료") in {(x["kind"], x["status"]) for x in res}, res
    assert web("graph", {"work": w})["edges"][0]["label"] == "가리킴"
    web(f"works/{w}/doc/remove", {"name": "직접 입력"})
    assert len(web(f"works/{w}")["docs"]) == 1


def test_auth_modes(web, monkeypatch):  # noqa: F811
    securities(web.gov)
    krb = types.SimpleNamespace(GSSError=type("GSSError", (Exception,), {}), authGSSClientInit=lambda s: (1, s), authGSSClientStep=lambda c, x: 1,
                                authGSSClientResponse=lambda c: "TICKET" if c == "HTTP@127.0.0.1" else "BAD")
    monkeypatch.setitem(sys.modules, "kerberos", krb)
    web("settings", {"gov": {"auth": "kerberos"}})
    assert web("me")["login"] is None                   # 관리자를 정하지 않으면 배포자의 티켓을 아무에게도 열지 않는다
    web("graph/scopes", code=400)
    monkeypatch.setenv("ADMIN_USERS", "me")
    assert web("graph/scopes")["dbs"] == ["sec"] and web("me")["login"] == "me"
    assert "관리자" in web.new("kim").raw("graph/scopes").get_json()["error"]
    web("settings", {"gov": {"auth": "basic"}})
    web("login", {"user": "admin", "password": "no"}, code=400)
    assert web("me")["login"] is None
    assert web("login", {"user": "admin", "password": "adminpw"})["name"] == "admin" and web("graph/scopes")["dbs"] == ["sec"]
    web("settings", {"gov": {"ranger_url": "https://elsewhere"}})
    assert web("me")["login"] is None                   # 주소가 바뀌면 비밀번호를 다시 받는다


def test_clean_url():
    c = governance.clean_url
    assert c("https://h:6182/login.jsp") == "https://h:6182" and c("https://h:31443/", "/api/atlas") == "https://h:31443/api/atlas"
    assert c("https://h:31443/index.html#!/search", "/api/atlas") == "https://h:31443/api/atlas" and c("h:6182") == "https://h:6182"
    k = "https://k:8443/gateway/cdp-proxy-api/atlas/api/atlas"
    assert c(k, "/api/atlas") == k and c("") == ""


def test_iceberg_table_type():
    """Iceberg 테이블이 iceberg_table 로 등록된 Atlas 와, 그 타입이 없는 옛 Atlas 모두에서 찾는다."""
    from governance import Atlas

    class A(Atlas):
        def __init__(self, ice):
            self.ice = ice

        def call(self, m, path, body=None, params=None, ok=()):
            if "entitydef" in path:
                return {"name": "iceberg_table"} if self.ice else None
            rows = {"iceberg_table": [("d.t", "i1")], "hive_table": [("d.t", "h1"), ("d.old", "h2")]}[body["typeName"]]
            return {"entities": [{"guid": g, "attributes": {"qualifiedName": n + "@cm"}} for n, g in rows]}
    assert dict(A(True).find_tables("d.", 10)) == {"d.t": "i1", "d.old": "h2"}
    assert dict(A(False).find_tables("d.", 10)) == {"d.t": "h1", "d.old": "h2"}
