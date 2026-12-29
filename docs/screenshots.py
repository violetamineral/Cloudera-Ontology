"""README 화면 만들기: 가짜 Impala, Atlas, Ranger, LLM 으로 앱을 띄워 찍습니다 (실제 데이터와 계정은 쓰지 않습니다).
실행: pip install playwright openpyxl python-docx && playwright install chromium && python docs/screenshots.py
크롬이 따로 있으면 CHROME=/usr/bin/google-chrome 처럼 경로를 줍니다."""
import io
import os
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [os.path.join(ROOT, "ontology_manager"), os.path.join(ROOT, "ontology_manager", "tests")]
import fake_cluster  # noqa: E402
import fake_gov  # noqa: E402

TMP = tempfile.mkdtemp()
fake_cluster.install(TMP)
G = fake_gov.Gov()
os.environ.update(HOME=TMP, ADMIN_USERS="demo", IMPALA_CONNECTION_NAME="default-impala", IMPALA_DATABASE="ash_mfg", ATLAS_URL=G.url, RANGER_URL=G.url + "/ranger", ATLAS_RANGER_AUTH="kerberos",
                  LLM_BASE_URL=G.url + "/llm/v1", LLM_MODEL="demo", LLM_API_KEY="k", LLM_AUTH="token")
import app as A  # noqa: E402
import governance  # noqa: E402
import impala_client  # noqa: E402
import requests  # noqa: E402
from docx import Document  # noqa: E402
from openpyxl import Workbook  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402
from werkzeug.serving import make_server  # noqa: E402

IMP = fake_cluster.FakeImpala()
IMP.dbs.append("ash_mfg")
impala_client.connect = lambda cfg: IMP
governance.negotiate = lambda host: "Negotiate TICKET"
A.DATA, A.store.PATH = os.path.join(TMP, "data"), os.path.join(TMP, "settings.json")
srv = make_server("127.0.0.1", 0, A.app, threaded=True)
threading.Thread(target=srv.serve_forever, daemon=True).start()
URL = f"http://127.0.0.1:{srv.server_port}/"
H = {"Remote-User": "demo", "X-OM": "1"}

COLS = {"mfg_product": ("제품 기준정보", [("product_id", "제품 코드", "STRING"), ("product_name", "제품명", "STRING"), ("line_cd", "생산 라인", "STRING"), ("unit_cost", "제조 원가 (대외비)", "DECIMAL(12,2)")]),
        "mfg_worker": ("작업자 기준정보", [("worker_id", "작업자 사번", "STRING"), ("worker_name", "작업자 성명", "STRING"), ("phone", "휴대폰 번호", "STRING")]),
        "mfg_production": ("생산 실적", [("lot_no", "생산 LOT 번호", "STRING"), ("product_id", "제품 코드", "STRING"), ("worker_id", "작업자 사번", "STRING"), ("prod_dt", "생산 일자", "DATE"),
                                     ("plan_qty", "계획 수량", "INT"), ("prod_qty", "생산 수량", "INT"), ("status_cd", "상태", "STRING")]),
        "mfg_inspection": ("품질 검사 결과", [("insp_no", "검사 번호", "STRING"), ("lot_no", "생산 LOT 번호", "STRING"), ("insp_dt", "검사 일자", "DATE"), ("defect_qty", "불량 수량", "INT"),
                                        ("result_cd", "검사 결과", "STRING"), ("remark", "비고", "STRING")])}
ROWS = {"mfg_product": ["P001,구동 모터,L1,15200", "P002,감속기,L1,28400", "P003,제어 보드,L2,9700"], "mfg_worker": ["W01,김가람,010-0000-0001", "W02,이나래,010-0000-0002"],
        "mfg_production": ["LOT001,P001,W01,2026-12-01,100,98,DONE", "LOT002,P002,W02,2026-12-02,80,80,DONE", "LOT003,P003,W01,2026-12-03,120,60,RUN"],
        "mfg_inspection": ["Q001,LOT001,2026-12-02,2,PASS,", "Q002,LOT002,2026-12-03,0,PASS,", "Q003,LOT003,2026-12-04,5,FAIL,재작업"]}
FILES = {"mfg_schema.sql": "\n".join(f"CREATE TABLE {t} (\n" + ",\n".join(f"  {c} {k} COMMENT '{m}'" for c, m, k in cs) + f"\n) COMMENT '{d}';" for t, (d, cs) in COLS.items())}
FILES.update({t + ".csv": ",".join(c for c, _, _ in COLS[t][1]) + "\n" + "\n".join(r) + "\n" for t, r in ROWS.items()})
D = "ash_mfg."
REL = [("mfg_production", "product_id", "mfg_product", "생산제품_참조"), ("mfg_production", "worker_id", "mfg_worker", "작업자_참조"), ("mfg_inspection", "lot_no", "mfg_production", "생산LOT_참조")]
AUTO = {"classifications": [{"name": "MANUFACTURING", "description": "제조 업무"}, {"name": "PII_NAME", "description": "성명"}, {"name": "PII_MOBILE", "description": "휴대폰 번호"}, {"name": "SENSITIVE", "description": "대외비"}],
        "tags": [{"table": D + t, "column": "", "classification": "MANUFACTURING", "reason": d + " 테이블", "confidence": "high"} for t, (d, _) in COLS.items()] +
                [{"table": D + t, "column": c, "classification": n, "reason": r, "confidence": "high"} for t, c, n, r in (
                    ("mfg_product", "unit_cost", "SENSITIVE", "설명에 대외비 명시"), ("mfg_worker", "worker_name", "PII_NAME", "컬럼명과 설명의 성명"), ("mfg_worker", "phone", "PII_MOBILE", "컬럼명과 설명의 휴대폰 번호"))],
        "relations": [{"from": f"{D}{a}.{c}", "to": f"{D}{b}.{c}", "label": n, "reason": "키 컬럼 이름이 같음", "confidence": "high"} for a, c, b, n in REL],
        "terms": [{"name": n, "definition": n, "targets": [D + x for x in ts], "reason": "테이블과 컬럼 설명", "confidence": "high"} for n, ts in (
            ("제품", ["mfg_product"]), ("제품 코드", ["mfg_product.product_id", "mfg_production.product_id"]), ("제조 원가", ["mfg_product.unit_cost"]), ("작업자", ["mfg_worker"]),
            ("작업자 사번", ["mfg_worker.worker_id", "mfg_production.worker_id"]), ("생산 실적", ["mfg_production"]), ("생산 LOT 번호", ["mfg_production.lot_no", "mfg_inspection.lot_no"]),
            ("품질 검사", ["mfg_inspection"]), ("검사 결과", ["mfg_inspection.result_cd"]))],
        "policies": [{"classification": "PII_NAME", "kind": "mask", "mask": "MASK_HASH", "who": "analyst", "reason": "개인 식별 가능 정보 보호", "confidence": "high"},
                     {"classification": "PII_MOBILE", "kind": "mask", "mask": "MASK_SHOW_LAST_4", "who": "analyst", "reason": "개인 연락처 정보 보호", "confidence": "high"},
                     {"classification": "SENSITIVE", "kind": "deny", "mask": "", "who": "analyst", "reason": "제조 원가 등 대외비 정보 접근 제한", "confidence": "high"}]}


ALLOW = [{"accesses": [{"type": "select", "isAllowed": True}], "groups": ["sales"]}]
G.hive.append({"id": 11, "name": "ash_mfg read", "policyType": 0, "policyItems": ALLOW, "resources": {"database": {"values": ["ash_mfg"]}, "table": {"values": ["*"]}, "column": {"values": ["*"]}}})
handle = G.handle


def with_files(m, p, b):
    """가짜 Atlas 의 리니지에 이 앱이 등록한 원본 파일을 더한다."""
    code, out = handle(m, p, b)
    if p.startswith("/atlas/v2/lineage/"):
        guid = {n: t["guid"] for n, t in G.tables.items()}
        for x in [x for x in G.extra.values() if x["typeName"] == "Process"]:
            out["guidEntityMap"][x["guid"]] = x
            for i in x["attributes"]["inputs"]:
                out["guidEntityMap"][i["guid"]] = G.extra[i["guid"]]
                out["relations"].append({"fromEntityId": i["guid"], "toEntityId": x["guid"]})
            out["relations"].append({"fromEntityId": x["guid"], "toEntityId": guid[x["attributes"]["qualifiedName"].split(".om_load.")[0]]})
        for n, g in guid.items():               # Impala 가 남기는 임시 폴더, 임시 테이블, 저장 위치
            stamp, chain = "20261201090000_0a1b2c3d", [("hdfs_path", "/tmp/iceberg_loader/stage/{0}"), ("hive_table", "ash_mfg.stg_{0}"), ("hdfs_path", "hdfs://demo/warehouse/" + n.replace(".", ".db/"))]
            ids = [f"tmp{i}-{g}" for i in range(3)]
            for i, (kind, name) in enumerate(chain):
                out["guidEntityMap"][ids[i]] = {"typeName": kind, "attributes": {"qualifiedName": name.format(stamp)}, "status": "ACTIVE" if i == 2 else "DELETED"}
            for a, b2 in ((ids[0], ids[1]), (ids[1], g), (ids[2], g)):
                out["guidEntityMap"]["p-" + a] = {"typeName": "impala_process", "attributes": {}}
                out["relations"] += [{"fromEntityId": a, "toEntityId": "p-" + a}, {"fromEntityId": "p-" + a, "toEntityId": b2}]
    return code, out


G.handle = with_files


def call(path, data=None, **kw):
    r = requests.request("POST" if data is not None or kw else "GET", URL + "api/" + path, json=data, headers=H, **kw)
    assert r.ok, (path, r.text)
    d = r.json()
    while isinstance(d, dict) and "job" in d:
        j = requests.get(URL + "api/jobs/" + d["job"], headers=H).json()
        if j["done"]:
            assert not j["error"], j["error"]
            return j["result"]
        time.sleep(.05)
    return d


def books():
    wb = Workbook()
    ws = wb.active
    ws.title = "용어집"
    for r in [("용어", "정의", "테이블", "컬럼")] + [(t["name"], t["definition"], t["targets"][0].split(".")[1], (t["targets"][0].split(".") + [""])[2]) for t in AUTO["terms"]]:
        ws.append(r)
    ws = wb.create_sheet("태그 매핑")
    for r in [("테이블", "컬럼", "태그", "설명"), ("mfg_product", "", "MFG_MASTER", "제조 기준정보"), ("mfg_worker", "", "MFG_MASTER", "제조 기준정보"), ("mfg_production", "", "MFG_PRODUCTION", "생산 실적"),
              ("mfg_inspection", "", "MFG_QUALITY", "품질 검사"), ("mfg_worker", "worker_name", "PII", "작업자 성명"), ("mfg_worker", "phone", "PII", "휴대폰 번호"), ("mfg_product", "unit_cost", "MFG_COST", "제조 원가")]:
        ws.append(r)
    ws = wb.create_sheet("테이블 관계")
    for r in [("테이블", "컬럼", "참조테이블", "참조컬럼", "관계명")] + [(a, c, b, c, n) for a, c, b, n in REL]:
        ws.append(r)
    x, y = io.BytesIO(), io.BytesIO()
    wb.save(x)
    d = Document()
    for t in ("제조 데이터 업무지시서", "작업자 성명과 휴대폰 번호는 개인정보이므로 마스킹하여 제공한다.", "제조 원가는 대외비로 관리한다."):
        d.add_paragraph(t)
    d.save(y)
    return {"제조 비즈니스 용어집.xlsx": x.getvalue(), "제조 업무지시서.docx": y.getvalue()}


def prepare(name):
    w = call("works", {"name": name})["id"]
    st = call("stage", files=[("files", (n, t.encode())) for n, t in FILES.items()])
    d = call("bulk/inspect", {"stage": st["stage"]})
    if ("ash_mfg", "mfg_product") not in IMP.tables:
        p = call("bulk/plan", {"stage": st["stage"], "assigned": d["data"], "options": {"db": "ash_mfg", "folder": "/tmp/iceberg_loader/files/demo"}})
        r = call("bulk/run", {"stage": st["stage"], "plan": p["plan"], "work": w})
        assert all(x["status"] == "완료" for x in r["results"]), r
        for t, (c, cs) in COLS.items():
            G.add_table(D + t, {a: (k.lower(), m) for a, m, k in cs}, c)
    call(f"works/{w}/tables", {"tables": [D + t for t in COLS]})
    G.llm = AUTO
    p = call(f"works/{w}/auto", {})
    call(f"works/{w}/apply", {k: p[k] for k in ("classifications", "tags", "terms", "relations", "policies")} | {"source": "auto"})
    G.llm = {**AUTO, "tags": [], "classifications": [], "policies": [], "relations": []}
    for n, raw in books().items():
        call(f"works/{w}/doc", files={"file": (n, raw)})
    call(f"works/{w}/propose", {})
    call("graph", {"work": w})
    return w


def shoot(b, lang, name):
    prepare(name)
    c = b.new_context(viewport={"width": 1100, "height": 1000}, extra_http_headers={"Remote-User": "demo"}, locale="ko-KR" if lang == "ko" else "en-US")
    g, bad = c.new_page(), []
    g.on("pageerror", lambda e: bad.append(str(e)))
    g.goto(URL + "?lang=" + lang)
    g.wait_for_selector("#side button")

    def menu(i):
        g.locator("#side button").nth(i).click()
        g.wait_for_timeout(1200)
        g.mouse.move(5, 700)

    def snap(n, h):
        g.set_viewport_size({"width": 1100, "height": h})
        g.wait_for_timeout(400)
        g.screenshot(path=os.path.join(ROOT, "docs", "images", f"{lang}-{n}.jpg"), type="jpeg", quality=88)
        g.set_viewport_size({"width": 1100, "height": 1000})
    g.locator("input[type=file][multiple]").first.set_input_files([{"name": n, "mimeType": "text/plain", "buffer": t.encode()} for n, t in FILES.items()])
    g.wait_for_timeout(2000)
    snap("1-load", 1000)
    menu(1)
    snap("2-auto", 1000)
    menu(2)
    snap("3-setup", 1000)
    menu(3)
    snap("4-access", 620)
    menu(4)
    g.locator(".gn", has_text="mfg_productio").first.click()
    g.wait_for_timeout(1000)
    snap("5-graph", 640)
    g.locator(".gside").evaluate("e => { e.scrollTop = 0; e.querySelectorAll('details').forEach(x => x.open = false); }")
    g.set_viewport_size({"width": 1100, "height": 1240})
    g.wait_for_timeout(400)
    g.locator(".gside").evaluate("e => e.scrollTop = e.scrollHeight")
    snap("6-detail", 1240)
    assert not bad, bad
    return g


if __name__ == "__main__":
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=os.environ.get("CHROME") or None, args=["--no-sandbox"])
        for lang, name in (("ko", "제조 데이터 예시"), ("en", "Manufacturing demo")):
            shoot(b, lang, name)
