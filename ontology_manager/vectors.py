"""OpenSearch(Semantic Search) 저장과 임베딩 호출. 문서마다 볼 수 있는 역할(ranger_role)을 함께 저장한다.

문서 단위 권한은 OpenSearch 의 _search 와 _count 에만 걸린다. 그래서 화면에 내용을 돌려줄 때는 반드시 _search 를 쓰고,
_mget 은 저장이 잘 되었는지 확인하는 데에만 쓴다 (내용은 돌려주지 않는다)."""
from __future__ import annotations

import base64
import json
import os
import re
import time
import uuid
from urllib.parse import urlsplit

import requests

import ontology
from governance import GovError, Rest, ca_verify
from i18n import tr

ROLE = "ranger_role"                # 7.3.2 문서 단위 권한이 보는 필드. 이름을 바꿀 수 없다
PREFIX = "docs_"
INDEX = re.compile(r"docs_[a-z0-9][a-z0-9_-]{0,60}")
ROLE_NAME = re.compile(r"[\w][\w .@-]{0,127}")
IMAGE_ID = re.compile(r"[0-9a-f]{16}-[0-9a-f]{8}-[0-9a-f]{16}")
AUTH = {"kerberos": "Kerberos (앱 배포자의 티켓)", "basic": "아이디와 비밀번호", "knox": "Knox 토큰"}
INPUT = {"none": "그대로 보냄", "e5": "E5 방식 (query: / passage: 를 앞에 붙임)", "nvidia": "NVIDIA 방식 (input_type 을 함께 보냄)"}
BATCH_BYTES = 5 << 20
NOBODY = "om_nobody_"               # 아무도 갖지 않는 역할. 문서 단위 권한이 켜졌는지 확인할 때 쓴다


def local(url: str) -> bool:
    return urlsplit(url).hostname in ("127.0.0.1", "localhost") and urlsplit(url).scheme == "http"


def index_name(v) -> str:
    v = str(v or "").strip().lower()
    if not INDEX.fullmatch(v) or v.endswith("_images"):
        raise GovError(tr("인덱스 이름은 {0} 로 시작하고 영문 소문자, 숫자, 밑줄, 하이픈만 쓸 수 있습니다 (_images 로 끝나는 이름은 이미지용입니다).", PREFIX))
    return v


def role_names(v) -> list:
    out = list(dict.fromkeys(str(x).strip() for x in v or [] if str(x).strip()))
    bad = [x for x in out if not ROLE_NAME.fullmatch(x)]
    if bad:
        raise GovError(tr("역할 이름에 쓸 수 없는 문자가 있습니다: {0}", ', '.join(bad)[:200]))
    if not out:                     # 역할이 없는 문서는 모두에게 보이므로 어떤 경로로도 저장하지 않는다
        raise GovError(tr("볼 수 있는 역할을 하나 이상 정하세요. 역할이 없는 문서는 인덱스를 쓸 수 있는 모두에게 보이므로 저장하지 않습니다."))
    return out


# ---------------------------------------------------------------- 임베딩
def embed(docs: dict, llm: dict, ca: str, secrets: dict, texts: list, query: bool = False) -> list:
    base, model = docs["embed_url"].rstrip("/"), docs["embed_model"]
    if not base or not model:
        raise GovError(tr("임베딩 엔드포인트 주소와 모델을 관리 > 문서 검색 에서 입력하세요."))
    if not base.startswith("https://") and not local(base):
        raise GovError(tr("임베딩 주소는 https:// 로 시작해야 합니다."))
    auto = False
    if secrets.get("docs:embed_token"):
        tok = secrets["docs:embed_token"]
    elif llm.get("auth") == "cdp":
        tok, auto = ontology.cdp_token(llm, ca, secrets), True
    elif urlsplit(base).netloc == urlsplit(llm["base_url"]).netloc:
        tok = ontology._fixed_token(llm, secrets)       # LLM 토큰은 LLM 과 같은 서버로만 보낸다
    else:
        raise GovError(tr("임베딩 토큰이 없습니다. 관리 > 문서 검색 에서 토큰을 입력하거나, LLM 인증을 CDP Access Key 로 바꾸세요."))
    mode = docs["embed_input"]
    if mode == "e5":
        texts = [("query: " if query else "passage: ") + t for t in texts]
    body = {"model": model, "input": texts, "encoding_format": "float"}
    if mode == "nvidia":
        body.update(input_type="query" if query else "passage", truncate="END")

    def post(url, t):
        return requests.post(url + "/embeddings", json=body, headers={"Authorization": f"Bearer {t}"}, timeout=180,
                             verify=ca_verify(ca), allow_redirects=False)
    try:
        r = post(base, tok)
        if r.status_code == 401 and auto:
            tok = ontology.cdp_token(llm, ca, secrets, force=True)
            r = post(base, tok)
        if r.status_code == 404 and base.endswith("/v1") and not base.endswith("/openai/v1"):
            r = post(base[:-3] + "/openai/v1", tok)
    except requests.RequestException as e:
        raise GovError(tr("임베딩 연결 실패: {0}", type(e).__name__)) from e
    if r.status_code in (301, 302, 303, 307, 401, 403):
        raise GovError(tr("임베딩 인증 실패 (HTTP {0}): 토큰이 만료되었거나 이 엔드포인트에 권한이 없습니다.", r.status_code))
    if r.status_code != 200:
        raise GovError(tr("임베딩 호출 실패 (HTTP {0}): {1}", r.status_code, r.text[:300]))
    try:
        out = [d["embedding"] for d in sorted(r.json()["data"], key=lambda d: d.get("index", 0))]
        dims = {len(v) for v in out}
    except (ValueError, KeyError, TypeError) as e:
        raise GovError(tr("임베딩 응답 형식이 OpenAI 와 다릅니다. 엔드포인트 주소를 확인하세요.")) from e
    if len(out) != len(texts) or len(dims) != 1 or not dims.pop():
        raise GovError(tr("임베딩 개수나 차원이 요청과 맞지 않습니다."))
    return out


# ---------------------------------------------------------------- OpenSearch
class Search(Rest):
    name = "OpenSearch"

    @staticmethod
    def _message(r) -> str:
        try:
            e = r.json().get("error")
            return str(e.get("reason") if isinstance(e, dict) else e)[:400]
        except (ValueError, AttributeError):
            return Rest._message(r)

    def index(self, name: str) -> dict | None:
        d = self.call("GET", f"/{name}", ok=(404,))
        return d.get(name) or next(iter(d.values()), None) if d else None

    def ensure(self, name: str, dim: int, model: str, mode: str) -> bool:
        """본문용과 이미지용 인덱스를 준비한다. 이미 있으면 임베딩 모델과 권한 필드가 맞는지 확인한다."""
        old, made = self.index(name), False
        if old:
            m = old.get("mappings") or {}
            prop, meta = m.get("properties") or {}, (m.get("_meta") or {}).get("om") or {}
            if (prop.get(ROLE) or {}).get("type") != "keyword" or (prop.get("vector") or {}).get("type") != "knn_vector" or not meta:
                raise GovError(tr("{0} 은 이 앱이 만든 인덱스가 아닙니다. 다른 이름을 쓰세요.", name))
            if prop["vector"].get("dimension") != dim or meta.get("model") != model or meta.get("input") != mode:
                raise GovError(tr("{0} 은 다른 임베딩 설정({1}, {2}차원)으로 만들었습니다. 새 인덱스를 쓰세요.", name, meta.get('model'), prop['vector'].get('dimension')))
        else:
            key, off = {"type": "keyword"}, {"type": "object", "enabled": False}
            self.call("PUT", f"/{name}", body={
                "settings": {"index": {"knn": True, "number_of_shards": 1}, "analysis": {"analyzer": {"default": {"type": "cjk"}}}},
                "mappings": {"dynamic": False, "_meta": {"om": {"model": model, "input": mode, "v": 1}}, "properties": {
                    ROLE: key, "doc_id": key, "doc_name": key, "doc_type": key, "classification": key, "version": key, "sha256": key,
                    "chunk_no": {"type": "integer"}, "page": {"type": "integer"}, "loaded_at": {"type": "date", "format": "epoch_second"},
                    "text": {"type": "text"}, "images": off,
                    "vector": {"type": "knn_vector", "dimension": dim, "method": {"name": "hnsw", "engine": "lucene", "space_type": "cosinesimil"}}}}})
            made = True
        img = self.index(name + "_images")
        if img and (((img.get("mappings") or {}).get("properties") or {}).get(ROLE) or {}).get("type") != "keyword":
            raise GovError(tr("{0}_images 에 권한 필드가 없습니다. 다른 이름을 쓰세요.", name))
        if not img:
            key = {"type": "keyword"}
            self.call("PUT", f"/{name}_images", body={
                "settings": {"index": {"number_of_shards": 1}},
                "mappings": {"dynamic": False, "properties": {ROLE: key, "doc_id": key, "doc_name": key, "classification": key, "mime": key,
                                                              "page": {"type": "integer"}, "data": {"type": "binary"}}}})
        return made

    def bulk(self, actions: list) -> list:
        """actions: [(동작, 인덱스, id, 본문|None)] → 실패한 (id, 이유) 목록. 없는 문서 지우기는 실패로 보지 않는다."""
        bad, buf, size = [], [], 0

        def send():
            nonlocal buf, size
            if buf:
                d = self.call("POST", "/_bulk", params={"refresh": "true"}, data=("\n".join(buf) + "\n").encode()) or {}
                for it in d.get("items") or []:
                    (op, v), = it.items()
                    if v.get("status", 500) >= 300 and not (op == "delete" and v.get("status") == 404):
                        e = v.get("error")
                        bad.append((v.get("_id"), str(e.get("reason") if isinstance(e, dict) else e or v.get("result"))[:200]))
            buf, size = [], 0
        for op, idx, i, doc in actions:
            for line in [{op: {"_index": idx, "_id": i}}] + ([] if doc is None else [doc]):
                s = json.dumps(line, ensure_ascii=False)
                buf.append(s)
                size += len(s)
            if size > BATCH_BYTES:
                send()
        send()
        return bad

    def roles_of(self, ids: list) -> dict:
        """[(인덱스, id)] → {(인덱스, id): 역할 목록}. 없는 문서는 빠진다."""
        out = {}
        for k in range(0, len(ids), 500):
            d = self.call("POST", "/_mget", params={"_source_includes": ROLE},
                          body={"docs": [{"_index": x, "_id": i} for x, i in ids[k:k + 500]]}) or {}
            out.update({(x["_index"], x["_id"]): (x.get("_source") or {}).get(ROLE) or [] for x in d.get("docs") or [] if x.get("found")})
        return out

    def search(self, name: str, text: str, vector: list, k: int = 8, roles: list | None = None) -> list:
        knn = {"vector": vector, "k": max(k, 20)}
        flt = [{"terms": {ROLE: roles}}] if roles else []
        if flt:
            knn["filter"] = flt[0]
        d = self.call("POST", f"/{name}/_search", body={
            "size": k, "_source": {"excludes": ["vector"]},
            "query": {"bool": {"filter": flt, "minimum_should_match": 1, "should": [
                {"knn": {"vector": knn}}, {"match": {"text": {"query": text, "boost": .05}}}]}}}) or {}
        return [{"score": round(h.get("_score") or 0, 3), **h["_source"]} for h in (d.get("hits") or {}).get("hits") or []]

    def image(self, name: str, iid: str):
        d = self.call("POST", f"/{name}_images/_search", body={"size": 1, "query": {"ids": {"values": [iid]}}}, ok=(404,)) or {}
        hit = next(iter((d.get("hits") or {}).get("hits") or []), None)
        if not hit:
            return None
        s = hit["_source"]
        return (base64.b64decode(s["data"]), s["mime"]) if s.get("mime") in ("image/png", "image/jpeg") else None

    def enforced(self) -> dict:
        """아무도 갖지 않는 역할로 문서를 하나 넣고, 이 계정으로 검색되는지 본다. 검색되면 문서 단위 권한이 꺼져 있는 것이다."""
        name, i, role = PREFIX + "om_probe", uuid.uuid4().hex, NOBODY + uuid.uuid4().hex[:8]
        if not self.index(name):
            self.call("PUT", f"/{name}", body={"settings": {"index": {"number_of_shards": 1}}, "mappings": {"dynamic": False, "properties": {ROLE: {"type": "keyword"}}}})
        try:
            bad = self.bulk([("index", name, i, {ROLE: [role]})])
            if bad or self.roles_of([(name, i)]).get((name, i)) != [role]:
                raise GovError(tr("확인용 문서를 저장하지 못했습니다. {0}", bad[0][1] if bad else ''))
            d = self.call("POST", f"/{name}/_search", body={"size": 1, "query": {"ids": {"values": [i]}}}) or {}
            return {"on": not (d.get("hits") or {}).get("hits"), "at": time.time()}
        finally:
            try:
                self.bulk([("delete", name, i, None)])
            except GovError:
                pass


# ---------------------------------------------------------------- 문서 목록 (앱이 넣은 것만)
def ids_of(rec: dict) -> list:
    """이 문서가 쓰는 모든 (인덱스, id). 앱 계정도 문서 권한에 걸릴 수 있어 검색으로 찾지 않고 id 로 직접 다룬다."""
    stem = f"{rec['doc_id']}-{rec['version']}"
    return [(rec["index"], f"{stem}-{n}") for n in range(rec["chunks"])] + [(rec["index"] + "_images", i) for i in rec["images"]]


def read_registry(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as e:
        raise GovError(tr("문서 목록 파일을 읽을 수 없습니다: {0}", os.path.basename(path))) from e
