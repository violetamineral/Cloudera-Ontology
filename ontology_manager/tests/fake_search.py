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
        self.mget_dls = True             # 실제 CSS 3.6 처럼 _mget 에도 문서 권한이 걸린다
        self.dls, self.roles, self.dim, self.fail_ids = True, ["doc_public", "doc_secret"], 64, lambda op, i: False
        self.pictures, self.reranks, self.plugins = {}, [], ("nori", "icu")
        self.rerank = lambda b: (200, {"results": [{"index": i, "relevance_score": sum(x * y for x, y in zip(vector(b["query"]), vector(t)))} for i, t in enumerate(b["documents"])]})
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
                    if "messages" in b:         # 이미지 모델: 그림이면 등록한 뜻(s.pictures)을, 글이면 글을 벡터로
                        c = b["messages"][0]["content"][0]
                        b = {"input": [c.get("text") or s.pictures.get(c["image_url"]["url"], "?")]}
                    out = 200, {"data": [{"index": i, "embedding": vector(t, s.dim)} for i, t in reversed(list(enumerate(b["input"])))]}
                elif p.endswith("/rerank"):
                    b = json.loads(raw)
                    s.reranks.append(b)
                    out = s.rerank(b)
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
        if k == "multi_match":
            t = d.get("title", "") + " " + d.get("text", "")
            return float(sum(w in t for w in v["query"].split())) or None
        if k == "match":
            t = v["text"]
            n = sum(w in d.get("text", "") for w in t["query"].split())
            return n * t.get("boost", 1) if n else None
        if k == "knn":
            (f, w), = v.items()
            if f not in d:
                return None
            if "filter" in w and self.match(i, d, w["filter"]) is None:
                return None
            return (1 + sum(a * b for a, b in zip(w["vector"], d[f]))) / 2
        if k == "bool":
            if any(self.match(i, d, f) is None for f in v.get("filter", [])):
                return None
            got = [self.match(i, d, f) for f in v["must"]]
            return None if None in got else sum(got)
        raise AssertionError(k)

    def handle(self, m, p, raw):
        if p == "/":
            return 200, {"version": {"distribution": "opensearch", "number": "2.19.3"}}
        if p == "/_plugins/_security/authinfo":
            return 200, {"user_name": "os"}
        if p.startswith("/_cat/plugins"):
            return 200, [{"name": "n1", "component": x} for x in self.plugins]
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
                if s and self.mget_dls and not self.seen(s):
                    s = None
                out.append({**d, "found": s is not None, **({"_source": {"ranger_role": s.get("ranger_role")}} if s else {})})
            return 200, {"docs": out}
        ix, _, rest = p.strip("/").partition("/")
        if m == "PUT":
            for name in ("nori", "icu"):
                if name in json.dumps(json.loads(raw)["settings"]) and name not in self.plugins:
                    return 400, {"error": {"reason": f"Unknown {'tokenizer type [nori_tokenizer]' if name == 'nori' else 'char_filter type [icu_normalizer]'}"}}
            self.idx[ix], self.docs[ix] = json.loads(raw), {}
            return 200, {}
        if ix not in self.idx:
            return 404, {"error": {"reason": "no such index"}}
        if rest == "_search":
            b, hits = json.loads(raw), []
            for i, d in self.docs[ix].items():
                sc = self.match(i, d, b["query"])
                if sc is not None:
                    hits.append((sc, i, d))
            if "knn" in b["query"]:
                hits = sorted(hits, key=lambda h: -h[0])[:next(iter(b["query"]["knn"].values()))["k"]]
            hits = [{"_id": i, "_score": sc, "_source": {a: x for a, x in copy.deepcopy(d).items() if a != "vector"}} for sc, i, d in hits if self.seen(d)]
            return 200, {"hits": {"hits": sorted(hits, key=lambda h: -h["_score"])[:b["size"]]}}
        return 200, {ix: self.idx[ix]}
