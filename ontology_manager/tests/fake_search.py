"""테스트 전용 가짜 OpenSearch 와 임베딩. 문서 단위 권한은 7.3.2 처럼 _search 에만 걸리고, 필드가 없는 문서는 모두에게 보인다."""
import base64
import copy
import json
import math
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit


def vector(t, dim=64):
    t = re.sub(r"^(query|passage): ", "", t)
    v = [0.0] * dim
    for a, b in zip(t, t[1:]):
        v[(ord(a) * 31 + ord(b)) % dim] += 1
    n = math.sqrt(sum(x * x for x in v)) or 1
    return [x / n for x in v]


class Search:
    def __init__(self):
        self.idx, self.docs, self.calls, self.inputs = {}, {}, [], []
        self.dls, self.roles, self.dim, self.fail_ids = True, ["doc_public", "doc_secret"], 64, lambda op, i: False
        s = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def go(self):
                raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                p = unquote(urlsplit(self.path).path)
                if p.endswith("/embeddings"):
                    b = json.loads(raw)
                    s.inputs.append(b)
                    out = 200, {"data": [{"index": i, "embedding": vector(t, s.dim)} for i, t in reversed(list(enumerate(b["input"])))]}
                elif self.headers.get("Authorization") != "Basic " + base64.b64encode(b"os:ospw").decode():
                    out = 401, {}
                else:
                    s.calls.append((self.command, p))
                    out = s.handle(self.command, p, raw)
                b = json.dumps(out[1]).encode()
                self.send_response(out[0])
                self.send_header("Content-Length", str(len(b)))
                self.end_headers()
                self.wfile.write(b)
            do_GET = do_POST = do_PUT = do_DELETE = go
        srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{srv.server_port}"
        threading.Thread(target=srv.serve_forever, daemon=True).start()

    def seen(self, d):
        r = d.get("ranger_role")
        return not self.dls or r is None or bool(set(r) & set(self.roles))

    def match(self, i, d, q):
        """→ 점수 또는 None"""
        (k, v), = q.items()
        if k == "ids":
            return 1.0 if i in v["values"] else None
        if k == "terms":
            (f, vals), = v.items()
            return 1.0 if set(d.get(f) or []) & set(vals) else None
        if k == "match":
            t = v["text"]
            n = sum(w in d.get("text", "") for w in t["query"].split())
            return n * t.get("boost", 1) if n else None
        if k == "knn":
            w = v["vector"]
            if "filter" in w and self.match(i, d, w["filter"]) is None:
                return None
            return (1 + sum(a * b for a, b in zip(w["vector"], d["vector"]))) / 2
        if k == "bool":
            if any(self.match(i, d, f) is None for f in v.get("filter", [])):
                return None
            got = [x for x in (self.match(i, d, f) for f in v["should"]) if x is not None]
            return sum(got) if len(got) >= v.get("minimum_should_match", 0) else None
        raise AssertionError(k)

    def handle(self, m, p, raw):
        if p == "/":
            return 200, {"version": {"distribution": "opensearch", "number": "2.19.3"}}
        if p == "/_bulk":
            lines, items = [json.loads(x) for x in raw.decode().splitlines()], []
            while lines:
                (op, a), = lines.pop(0).items()
                doc = lines.pop(0) if op != "delete" else None
                ix, i = a["_index"], a["_id"]
                st = 500 if self.fail_ids(op, i) or ix not in self.idx else 200
                if st == 200 and op == "index":
                    dim = (self.idx[ix]["mappings"]["properties"].get("vector") or {}).get("dimension")
                    assert dim is None or len(doc["vector"]) == dim
                    self.docs[ix][i] = doc
                elif st == 200 and i not in self.docs[ix]:
                    st = 404
                elif st == 200 and op == "delete":
                    self.docs[ix].pop(i)
                elif st == 200:
                    self.docs[ix][i].update(doc["doc"])
                items.append({op: {"_index": ix, "_id": i, "status": st, **({"error": {"reason": "rejected"}} if st == 500 else {})}})
            return 200, {"errors": True, "items": items}
        if p == "/_mget":
            out = []
            for d in json.loads(raw)["docs"]:
                s = self.docs.get(d["_index"], {}).get(d["_id"])
                out.append({**d, "found": s is not None, **({"_source": {"ranger_role": s.get("ranger_role")}} if s else {})})
            return 200, {"docs": out}
        ix, _, rest = p.strip("/").partition("/")
        if m == "PUT":
            self.idx[ix], self.docs[ix] = json.loads(raw), {}
            return 200, {}
        if ix not in self.idx:
            return 404, {"error": {"reason": "no such index"}}
        if rest == "_search":
            b, hits = json.loads(raw), []
            for i, d in self.docs[ix].items():
                sc = self.match(i, d, b["query"]) if self.seen(d) else None
                if sc is not None:
                    d = copy.deepcopy(d)
                    d.pop("vector", None)
                    hits.append({"_id": i, "_score": sc, "_source": d})
            return 200, {"hits": {"hits": sorted(hits, key=lambda h: -h["_score"])[:b["size"]]}}
        return 200, {ix: self.idx[ix]}
