"""테스트 전용 가짜 Atlas / Ranger / Knox / LLM. 실제 서비스의 검증 규칙 중 앱이 의존하는 것만 흉내 낸다."""
import base64
import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit


def jwt(sub, exp=4102444800):
    enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).decode().rstrip("=")  # noqa: E731
    return f"{enc({'alg': 'none'})}.{enc({'sub': sub, 'exp': exp})}.c2lnbmF0dXJl"


class Gov:
    def __init__(self):
        self.classes = {"PII": {"name": "PII", "description": "개인정보", "superTypes": []}}
        self.tables, self.glossaries, self.terms, self.policies, self.calls, self.llm = {}, [], {}, [], [], {}
        self.extra = {}
        self.hive, self.query = [], {}
        self.files, self.deny_files = [], False
        self.iceberg_type = True
        self.llm_token, self.cdp_public, self.issued = "", None, 0
        g = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def go(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n)
                path = unquote(urlsplit(self.path).path).replace("/api/atlas/", "/atlas/", 1)
                g.query = parse_qs(urlsplit(self.path).query)
                if path == "/iam/generateWorkloadAuthToken":
                    head, sig = (base64.urlsafe_b64decode(x) for x in self.headers["x-altus-auth"].split("."))
                    text = f"POST\napplication/json\n{self.headers['x-altus-date']}\n{path}\ned25519v1".encode()
                    try:
                        g.cdp_public.verify(sig, text)
                        g.issued += 1
                        return self.reply(200, {"token": jwt(f"wl{g.issued}")})
                    except Exception:
                        return self.reply(401, {"message": "bad signature"})
                if path.startswith("/llm") and g.llm_token and self.headers.get("Authorization") != "Bearer " + g.llm_token:
                    return self.reply(401, {})
                if "/knoxsso/" in path:
                    ok = self.headers.get("Authorization") == "Basic " + base64.b64encode(b"me:pw").decode()
                    return self.reply(303 if ok else 401, None, {"Set-Cookie": "hadoop-jwt=sso; Path=/"} if ok else {})
                if "/knoxtoken/" in path:
                    return self.reply(200, {"access_token": jwt("me"), "passcode": "pc"})
                if path.startswith(("/atlas", "/ranger")) and self.headers.get("Authorization") != \
                        "Basic " + base64.b64encode(b"passcode:pc").decode() and self.headers.get("Authorization") != \
                        "Basic " + base64.b64encode(b"admin:adminpw").decode() and self.headers.get("Authorization") != "Negotiate TICKET" and "hadoop-jwt=eyJ" not in (self.headers.get("Cookie") or ""):
                    return self.reply(401, {})
                code, out = g.handle(self.command, path, json.loads(raw) if raw else None)
                self.reply(code, out)

            def reply(self, code, out, headers=None):
                b = b"" if out is None else json.dumps(out).encode()
                self.send_response(code)
                for k, v in {"Content-Type": "application/json", "Content-Length": str(len(b)), **(headers or {})}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(b)
            do_GET = do_POST = do_PUT = do_DELETE = go
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.srv.server_port}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def add_table(self, name, cols, comment="", reads=(), writes=()):
        """cols: 이름 목록 또는 {이름: (타입, 설명)}"""
        info = cols if isinstance(cols, dict) else {c: ("string", "") for c in cols}
        self.tables[name] = {"guid": "t-" + name, "tags": [], "terms": [], "attrs": {}, "comment": comment, "reads": list(reads), "writes": list(writes),
                             "cols": {c: {"guid": f"c-{name}.{c}", "tags": [], "terms": [], "attrs": {}, "type": t, "comment": m} for c, (t, m) in info.items()}}

    def ents(self):
        for t in self.tables.values():
            yield t
            yield from t["cols"].values()

    def handle(self, m, p, b):
        self.calls.append((m, p, b))
        tags = lambda e: [{"typeName": t, "entityGuid": e["guid"], "attributes": e["attrs"].get(t, {})} for t in e["tags"]]  # noqa: E731
        if p == "/llm/v1/chat/completions":
            return 200, {"choices": [{"message": {"content": "<think>{}</think>```json\n" + json.dumps(self.llm, ensure_ascii=False) + "\n```"}}]}
        if p == "/atlas/v2/types/typedefs" and m == "GET":
            return 200, {"classificationDefs": list(self.classes.values())}
        if p == "/atlas/v2/types/typedefs":
            for c in b["classificationDefs"]:
                if c["name"] in self.classes or any(s not in self.classes for s in c["superTypes"]):
                    return 409, {"errorMessage": "type exists or unknown super type"}
                self.classes[c["name"]] = c
            return 200, b
        if p.startswith("/atlas/v2/types/classificationdef/name/"):
            c = self.classes.get(p.rsplit("/", 1)[1])
            return (200, c) if c else (404, {"errorMessage": "not found"})
        if p == "/atlas/v2/entity/bulk" and m == "POST":
            ids = {}
            for e in b["entities"]:
                q = e["attributes"]["qualifiedName"]
                old = next((g for g, x in self.extra.items() if x["attributes"]["qualifiedName"] == q), None)
                ids[e["guid"]] = old or f"x{len(self.extra)}"
                self.extra[ids[e["guid"]]] = {**e, "guid": ids[e["guid"]], "status": "ACTIVE"}
            for e in b["entities"]:
                for r in e["attributes"].get("inputs") or []:
                    r["guid"] = ids[r["guid"]]
            return 200, {}
        if p == "/atlas/v2/entity/bulk" and self.query["guid"][0] in self.extra:
            return 200, {"entities": [self.extra[g] for g in self.query["guid"]]}
        if p == "/atlas/v2/search/basic" and b["typeName"] == "Process":
            want = b["entityFilters"]["criterion"][0]["attributeValue"]
            return 200, {"entities": [x for x in self.extra.values() if x["typeName"] == "Process" and x["attributes"]["qualifiedName"].startswith(want)]}
        if p == "/atlas/v2/entity/bulk":
            ts = [(n, t) for n, t in self.tables.items() if t["guid"] in self.query["guid"]]
            ref = lambda g: {"guid": g, "entityStatus": "ACTIVE", "relationshipStatus": "ACTIVE", "displayText": g}  # noqa: E731
            return 200, {"entities": [{"guid": t["guid"], "attributes": {"qualifiedName": n + "@cm", "comment": t["comment"], "owner": "etl", "parameters": {"table_type": "ICEBERG"}},
                                       "classifications": tags(t), "relationshipAttributes": {
                                           "columns": [ref(c["guid"]) for c in t["cols"].values()], "partitionKeys": [], "inputToProcesses": [ref(x) for x in t["reads"]],
                                           "outputFromProcesses": [ref(x) for x in t["writes"]], "meanings": [{**ref("m-" + x), "displayText": x} for x in t["terms"]]}} for n, t in ts],
                         "referredEntities": {c["guid"]: {"guid": c["guid"], "status": "ACTIVE", "classifications": tags(c), "relationshipAttributes": {"meanings": [{**ref("m-" + x), "displayText": x} for x in c["terms"]]},
                                                          "attributes": {"name": n, "type": c["type"], "comment": c["comment"], "position": i}} for _, t in ts for i, (n, c) in enumerate(t["cols"].items())}}
        if p.startswith("/atlas/v2/lineage/"):
            ents, rels = {}, []
            for n, t in self.tables.items():
                ents[t["guid"]] = {"typeName": "hive_table", "attributes": {"qualifiedName": n + "@cm"}, "status": "ACTIVE"}
                for x in t["reads"]:
                    ents[x] = {"typeName": "impala_process", "attributes": {}}
                    rels.append({"fromEntityId": t["guid"], "toEntityId": x})
                for x in t["writes"]:
                    ents[x] = {"typeName": "impala_process", "attributes": {}}
                    rels.append({"fromEntityId": x, "toEntityId": t["guid"]})
            return 200, {"guidEntityMap": ents, "relations": rels}
        if m == "DELETE" and "/classification/" in p:
            guid, name = p.split("/")[5], p.rsplit("/", 1)[1]
            e = next(e for e in self.ents() if e["guid"] == guid)
            e["tags"].remove(name)
            e["attrs"].pop(name, None)
            return 204, None
        if p == "/atlas/v2/search/basic" and b["typeName"] == "hive_db":
            return 200, {"entities": [{"guid": d, "attributes": {"name": d}} for d in sorted({n.split(".")[0] for n in self.tables})][b["offset"]:]}
        if p == "/atlas/v2/types/entitydef/name/iceberg_table":
            return (200, {"name": "iceberg_table"}) if self.iceberg_type else (404, {})
        if p == "/atlas/v2/search/basic" and b["typeName"] != ("iceberg_table" if self.iceberg_type else "hive_table"):
            return 200, {}
        if p == "/atlas/v2/search/basic":
            want = b["entityFilters"]["criterion"][0]["attributeValue"]
            return 200, {"entities": [{"guid": t["guid"], "attributes": {"qualifiedName": n + "@cm"}} for n, t in self.tables.items() if (n + "@cm").startswith(want)][b.get("offset", 0):][:b["limit"]]}
        if p.startswith("/atlas/v2/entity/guid/"):
            t = next(t for t in self.tables.values() if t["guid"] == p.rsplit("/", 1)[1])
            return 200, {"entity": {"guid": t["guid"], "classifications": tags(t), "relationshipAttributes": {
                "columns": [{"guid": c["guid"]} for c in t["cols"].values()], "meanings": [{"displayText": x} for x in t["terms"]]}},
                "referredEntities": {c["guid"]: {"guid": c["guid"], "status": "ACTIVE", "attributes": {"name": n}, "classifications": tags(c)} for n, c in t["cols"].items()}}
        if p == "/atlas/v2/entity/bulk/classification":
            name = b["classification"]["typeName"]
            for e in self.ents():
                if e["guid"] in b["entityGuids"]:
                    if name in e["tags"] or name not in self.classes:
                        return 400, {"errorMessage": "already associated or unknown"}
                    e["tags"].append(name)
                    e["attrs"][name] = b["classification"].get("attributes") or {}
            return 204, None
        if p == "/atlas/v2/glossary":
            if m == "POST":
                self.glossaries.append({**b, "guid": f"g{len(self.glossaries)}"})
                return 200, self.glossaries[-1]
            return 200, self.glossaries
        if re.fullmatch(r"/atlas/v2/glossary/g\d+/terms", p):
            return 200, list(self.terms.values())
        if p == "/atlas/v2/glossary/term":
            if "@" in b["name"] or "." in b["name"]:
                return 400, {"errorMessage": "invalid term name"}
            t = self.terms[b["name"]] = {**b, "guid": "m-" + b["name"], "assignedEntities": []}
            return 200, t
        if p.startswith("/atlas/v2/glossary/terms/"):
            t = next(t for t in self.terms.values() if t["guid"] == p.split("/")[5])
            t["assignedEntities"] += b
            for e in self.ents():
                if {"guid": e["guid"]} in b:
                    e["terms"].append(t["name"])
            return 204, None
        if p == "/ranger/service/public/v2/api/service/cm_tag/policy":
            return 200, self.policies
        if p == "/ranger/service/public/v2/api/service/cm_hive/policy":
            return 200, self.hive
        if p in ("/ranger/service/public/v2/api/service/cm_hdfs/policy", "/ranger/service/public/v2/api/service/cm_ozone/policy"):
            return 200, [x for x in self.files if x["service"] == p.split("/")[-2]]
        if p.startswith("/ranger/service/public/v2/api/policy") and (b or {}).get("service") in ("cm_hdfs", "cm_ozone"):
            if self.deny_files:
                return 403, {"msgDesc": "denied"}
            if m == "POST":
                self.files.append({**b, "id": 900 + len(self.files)})
                return 200, self.files[-1]
            self.files = [b if x["id"] == int(p.rsplit("/", 1)[1]) else x for x in self.files]
            return 200, b
        if p == "/ranger/service/public/v2/api/roles":
            return 200, [{"name": "analyst"}, {"name": "steward"}]
        if p == "/ranger/service/xusers/groups":
            return 200, {"vXGroups": [{"name": "sales"}]}
        if p == "/ranger/service/xusers/users":
            return 200, {"vXUsers": [{"name": "me", "groupNameList": ["field"]}, {"name": "kim"}]}
        if p == "/ranger/service/public/v2/api/roles/user/me":
            return 200, ["steward"]
        if p == "/ranger/service/public/v2/api/policy":
            if any(x["resources"] == b["resources"] and x["policyType"] == b["policyType"] for x in self.policies):
                return 400, {"msgDesc": "Another policy already exists for matching resource"}
            self.policies.append({**b, "id": len(self.policies) + 1})
            return 200, self.policies[-1]
        if m == "PUT" and p.startswith("/ranger/service/public/v2/api/policy/"):
            i = int(p.rsplit("/", 1)[1]) - 1
            self.policies[i] = b
            return 200, b
        return 404, {"errorMessage": f"{m} {p}"}


DOC = """고객 관리 업무지시서
고객명과 전화번호는 개인정보이므로 일반 분석가에게는 마스킹하여 제공한다.
우수고객이란 최근 1년 구매금액이 1백만원 이상인 고객을 말한다.
주문금액은 대외비로 관리하며 영업 그룹만 조회할 수 있다."""
LLM = {"classifications": [{"name": "CUST_CONTACT", "parent": "PII", "description": "고객 연락처"}, {"name": "CONFIDENTIAL", "parent": "", "description": "대외비"}, {"name": "UNUSED", "parent": "", "description": ""}],
       "tags": [{"table": "db.customers", "column": "name", "classification": "PII", "reason": "고객명", "evidence": "고객명과 전화번호는 개인정보이므로 일반 분석가에게는 마스킹하여 제공한다."},
                {"table": "db.customers", "column": "phone", "classification": "CUST_CONTACT", "reason": "전화번호", "evidence": "고객명과 전화번호는 개인정보이므로"},
                {"table": "db.orders", "column": "amount", "classification": "CONFIDENTIAL", "reason": "주문금액", "evidence": "주문금액은 대외비로 관리하며"},
                {"table": "db.orders", "column": "order_id", "classification": "CONFIDENTIAL", "reason": "추측", "evidence": "주문번호는 비밀이다"},
                {"table": "db.orders", "column": "ghost", "classification": "PII", "reason": "", "evidence": ""}],
       "terms": [{"name": "우수고객", "definition": "최근 1년 구매금액이 1백만원 이상인 고객", "targets": ["db.customers", "db.nope"], "evidence": "우수고객이란 최근 1년 구매금액이 1백만원 이상인 고객을 말한다."}],
       "policies": [{"classification": "CUST_CONTACT", "kind": "mask", "mask": "MASK_SHOW_LAST_4", "who": "일반 분석가", "evidence": "일반 분석가에게는 마스킹하여 제공한다"},
                    {"classification": "CONFIDENTIAL", "kind": "allow", "mask": "", "who": "영업 그룹", "evidence": "영업 그룹만 조회할 수 있다"}]}
