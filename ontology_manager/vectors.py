"""OpenSearch(Semantic Search) 저장과 임베딩 호출. 문서마다 볼 수 있는 역할(ranger_role)을 함께 저장한다.

화면에 내용을 돌려줄 때는 문서 단위 권한이 반드시 걸리는 _search 만 쓴다. _mget 은 저장된 역할을 확인하는 데에만 쓴다.
_mget 에도 권한이 걸리는 버전이 있어, 앱 계정이 볼 수 없는 문서는 저장되어 있어도 빠질 수 있다."""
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
LINK = re.compile(r"!\[[^\]]*\]\(/doc-image/[^)]*\)")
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


# ---------------------------------------------------------------- 임베딩과 리랭커
def model_token(docs: dict, llm: dict, ca: str, secrets: dict, base: str) -> tuple:
    """→ (토큰, 자동 발급인지). 토큰은 입력할 때 정한 서버로만 보낸다."""
    host = urlsplit(base).netloc
    if host == urlsplit(docs["embed_url"]).netloc:
        if secrets.get("docs:embed_token"):
            return secrets["docs:embed_token"], False
        if os.environ.get("EMBED_API_KEY") and docs["embed_url"].rstrip("/") == os.environ.get("EMBED_BASE_URL", "").strip().rstrip("/"):
            return os.environ["EMBED_API_KEY"], False
    elif secrets.get("docs:model_token"):
        return secrets["docs:model_token"], False
    if llm.get("auth") == "cdp":
        return ontology.cdp_token(llm, ca, secrets), True
    if host == urlsplit(llm["base_url"]).netloc:
        return ontology._fixed_token(llm, secrets), False      # LLM 토큰은 LLM 과 같은 서버로만 보낸다
    raise GovError(tr("임베딩 토큰이 없습니다. 관리 > 문서 검색 에서 토큰을 입력하거나, LLM 인증을 CDP Access Key 로 바꾸세요."))


def model_post(docs: dict, llm: dict, ca: str, secrets: dict, base: str, path: str, body: dict):
    base = base.rstrip("/")
    if not base.startswith("https://") and not local(base):
        raise GovError(tr("임베딩 주소는 https:// 로 시작해야 합니다."))
    tok, auto = model_token(docs, llm, ca, secrets, base)

    def post(url, t):
        return requests.post(url + path, json=body, headers={"Authorization": f"Bearer {t}"}, timeout=180,
                             verify=ca_verify(ca), allow_redirects=False)
    try:
        r = post(base, tok)
        if r.status_code == 401 and auto:
            tok = ontology.cdp_token(llm, ca, secrets, force=True)
            r = post(base, tok)
        if r.status_code == 404 and base.endswith("/v1") and not base.endswith("/openai/v1"):
            again = post(base[:-3] + "/openai/v1", tok)
            r = again if again.status_code != 404 else r
    except requests.RequestException as e:
        raise GovError(tr("임베딩 연결 실패: {0}", type(e).__name__)) from e
    if r.status_code in (301, 302, 303, 307, 401, 403):
        raise GovError(tr("임베딩 인증 실패 (HTTP {0}): 토큰이 만료되었거나 이 엔드포인트에 권한이 없습니다.", r.status_code))
    if r.status_code != 200:
        raise GovError(tr("임베딩 호출 실패 (HTTP {0}): {1}", r.status_code, r.text[:300]))
    try:
        return r.json()
    except ValueError as e:
        raise GovError(tr("임베딩 응답 형식이 OpenAI 와 다릅니다. 엔드포인트 주소를 확인하세요.")) from e


def vectors_of(d, n: int) -> list:
    try:
        out = [x["embedding"] for x in sorted(d["data"], key=lambda x: x.get("index", 0))]
        dims = {len(v) for v in out}
    except (ValueError, KeyError, TypeError) as e:
        raise GovError(tr("임베딩 응답 형식이 OpenAI 와 다릅니다. 엔드포인트 주소를 확인하세요.")) from e
    if len(out) != n or len(dims) != 1 or not dims.pop():
        raise GovError(tr("임베딩 개수나 차원이 요청과 맞지 않습니다."))
    return out


def embed(docs: dict, llm: dict, ca: str, secrets: dict, texts: list, query: bool = False) -> list:
    base, model, mode = docs["embed_url"], docs["embed_model"], docs["embed_input"]
    if not base or not model:
        raise GovError(tr("임베딩 엔드포인트 주소와 모델을 관리 > 문서 검색 에서 입력하세요."))
    if mode == "e5":
        texts = [("query: " if query else "passage: ") + t for t in texts]
    body = {"model": model, "input": texts, "encoding_format": "float"}
    if mode == "nvidia":
        body.update(input_type="query" if query else "passage", truncate="END")
    return vectors_of(model_post(docs, llm, ca, secrets, base, "/embeddings", body), len(texts))


def embed_image(docs: dict, llm: dict, ca: str, secrets: dict, text: str = "", image: str = "") -> list:
    """이미지(data URL)나 글을 이미지 모델의 벡터로 바꾼다. vLLM 의 멀티모달 임베딩과 같은 형식으로 보낸다."""
    part = {"type": "image_url", "image_url": {"url": image}} if image else {"type": "text", "text": text}
    body = {"model": docs["image_model"], "messages": [{"role": "user", "content": [part]}], "encoding_format": "float"}
    return vectors_of(model_post(docs, llm, ca, secrets, docs["image_url"] or docs["embed_url"], "/embeddings", body), 1)[0]


def rerank(docs: dict, llm: dict, ca: str, secrets: dict, query: str, texts: list) -> list:
    """→ 글마다의 관련도 점수 (texts 와 같은 순서)"""
    d = model_post(docs, llm, ca, secrets, docs["rerank_url"] or docs["embed_url"], "/rerank", {"model": docs["rerank_model"], "query": query, "documents": texts})
    try:
        got = {int(x["index"]): float(x["relevance_score"]) for x in d["results"]}
        return [got[i] for i in range(len(texts))]
    except (KeyError, TypeError, ValueError) as e:
        raise GovError(tr("리랭커 응답 형식이 다릅니다. 엔드포인트 주소와 모델을 확인하세요.")) from e


# ---------------------------------------------------------------- 인덱스 구조와 순위 결합
POOL = 100                          # 검색 방법마다 가져올 후보 수
OVER = 8                            # 벡터 검색은 권한을 적용하기 전에 후보를 뽑으므로 여유 있게 요청한다
RRF_K = 60
ANALYZERS = ("nori+icu", "nori", "cjk")
IMAGE_WORDS = re.compile(r"이미지|사진|그림|도면|도표|도식|화면|차트|그래프|색상|색깔|모양|생김새|\b(image|photo|picture|figure|drawing|diagram|chart)s?\b", re.I)


def analysis(kind: str) -> dict:
    """본문용(om_text)과 코드용(om_ident) 분석기. 코드는 RJ-104 처럼 쪼개지 않고 통째로 색인한다."""
    chars = ["icu_normalizer"] if "icu" in kind else []
    text = {"type": "custom", "char_filter": chars, "tokenizer": "om_nori", "filter": ["nori_part_of_speech", "lowercase"]} if "nori" in kind else {"type": "cjk"}
    return {"analyzer": {"om_text": text, "om_ident": {"type": "custom", "char_filter": chars, "tokenizer": "om_ident", "filter": ["lowercase"]}},
            "tokenizer": {**({"om_nori": {"type": "nori_tokenizer", "decompound_mode": "mixed"}} if "nori" in kind else {}),
                          "om_ident": {"type": "pattern", "pattern": r"(?=[A-Za-z_./-]*\d)[A-Za-z0-9]+(?:[-_./][A-Za-z0-9]+)*", "group": 0}}}


def knn_field(dim: int) -> dict:
    return {"type": "knn_vector", "dimension": dim, "method": {"name": "hnsw", "engine": "lucene", "space_type": "cosinesimil"}}


def rrf(ranked: list) -> dict:
    """[(이름, [id, ...])] → {id: (합산 점수, {이름: 순위})}. 점수의 크기가 서로 다른 검색 결과를 순위만으로 합친다."""
    out: dict = {}
    for name, keys in ranked:
        for n, k in enumerate(dict.fromkeys(keys), 1):
            s, r = out.get(k, (0.0, {}))
            out[k] = (s + 1 / (RRF_K + n), {**r, name: n})
    return out


# ---------------------------------------------------------------- OpenSearch
def weave(pics: list, words: list) -> list:
    """그림을 찾는 질문이면 이미지 결과와 글 결과를 번갈아 놓는다. 순위를 그냥 합치면 그림만 맞는 문서가 글 순위에 밀려 사라진다."""
    out: dict = {}
    for n in range(max(len(pics), len(words))):
        out.update(dict.fromkeys(pics[n:n + 1] + words[n:n + 1]))
    return list(out)


class Search(Rest):
    name = "OpenSearch"

    def _untrusted(self) -> str:
        return tr("OpenSearch 서버의 인증서를 아직 신뢰하지 않습니다. 관리 > 문서 검색 에서 '서버 인증서 확인' 을 누르세요.")

    @staticmethod
    def _message(r) -> str:
        """이유가 비어 있는 서버 오류도 있어, 그때는 오류 종류와 바깥 원인을, 그것도 없으면 응답 원문을 보여 준다."""
        try:
            e, out = r.json().get("error"), []
            if isinstance(e, str):
                return e[:400]
            for x in [e, *(e.get("root_cause") or []), e.get("caused_by")]:
                while isinstance(x, dict):
                    t = ": ".join(str(x[k]) for k in ("type", "reason") if x.get(k))
                    out += [t] if t and t not in out else []
                    x = x.get("caused_by")
            if e.get("reason") and len(out) < 2:
                return str(e["reason"])[:400]
            return (" / ".join(out) or r.text)[:600]
        except (ValueError, AttributeError):
            return Rest._message(r) or r.text[:400]

    def index(self, name: str) -> dict | None:
        d = self.call("GET", f"/{name}", ok=(404,))
        return d.get(name) or next(iter(d.values()), None) if d else None

    def ensure(self, name: str, dim: int, model: str, mode: str, image_model: str = "", image_dim: int = 0) -> str:
        """본문용과 이미지용 인덱스를 준비한다. 이미 있으면 모델과 구조가 맞는지 확인한다. 새로 만들었으면 쓴 분석기 이름을 돌려준다."""
        old, made = self.index(name), ""
        if old:
            m = old.get("mappings") or {}
            prop, meta = m.get("properties") or {}, (m.get("_meta") or {}).get("om") or {}
            if (prop.get(ROLE) or {}).get("type") != "keyword" or (prop.get("vector") or {}).get("type") != "knn_vector" or not meta:
                raise GovError(tr("{0} 은 이 앱이 만든 인덱스가 아닙니다. 다른 이름을 쓰세요.", name))
            if meta.get("v") != 2:
                raise GovError(tr("{0} 은 예전 구조의 인덱스라 이미지 벡터와 코드 검색을 쓸 수 없습니다. 새 인덱스 이름으로 다시 넣으세요.", name))
            if prop["vector"].get("dimension") != dim or meta.get("model") != model or meta.get("input") != mode:
                raise GovError(tr("{0} 은 다른 임베딩 설정({1}, {2}차원)으로 만들었습니다. 새 인덱스를 쓰세요.", name, meta.get('model'), prop['vector'].get('dimension')))
            if (meta.get("image_model") or "") != image_model:
                raise GovError(tr("{0} 은 다른 이미지 모델({1})로 만들었습니다. 새 인덱스를 쓰세요.", name, meta.get("image_model") or "-"))
        else:
            made = self._create(name, dim, {"model": model, "input": mode, "image_model": image_model, "v": 2})
        img = self.index(name + "_images")
        props = ((img or {}).get("mappings") or {}).get("properties") or {}
        if img and (props.get(ROLE) or {}).get("type") != "keyword":
            raise GovError(tr("{0}_images 에 권한 필드가 없습니다. 다른 이름을 쓰세요.", name))
        if img and image_model and (props.get("image_vector") or {}).get("dimension") != image_dim:
            raise GovError(tr("{0}_images 에 이미지 벡터를 넣을 수 없습니다. 새 인덱스를 쓰세요.", name))
        if not img:
            key = {"type": "keyword"}
            self.call("PUT", f"/{name}_images", body={
                "settings": {"index": {"number_of_shards": 1, **({"knn": True} if image_model else {})}},
                "mappings": {"dynamic": False, "properties": {ROLE: key, "doc_id": key, "doc_name": key, "classification": key, "mime": key,
                                                              "page": {"type": "integer"}, "data": {"type": "binary"},
                                                              **({"image_vector": knn_field(image_dim)} if image_model else {})}}})
        return made

    def _create(self, name: str, dim: int, meta: dict) -> str:
        """nori 와 ICU 플러그인이 없으면 있는 것만으로 만든다."""
        key, off = {"type": "keyword"}, {"type": "object", "enabled": False}
        for kind in ANALYZERS:
            text = {"type": "text", "analyzer": "om_text", "fields": {"ident": {"type": "text", "analyzer": "om_ident"}}}
            try:
                self.call("PUT", f"/{name}", body={
                    "settings": {"index": {"knn": True, "number_of_shards": 1}, "analysis": analysis(kind)},
                    "mappings": {"dynamic": False, "_meta": {"om": {**meta, "analyzer": kind}}, "properties": {
                        ROLE: key, "doc_id": key, "doc_name": key, "doc_type": key, "classification": key, "version": key, "sha256": key,
                        "chunk_no": {"type": "integer"}, "page": {"type": "integer"}, "loaded_at": {"type": "date", "format": "epoch_second"},
                        "title": text, "text": text, "images": off, "image_ids": key, "vector": knn_field(dim)}}})
                return kind
            except GovError as e:
                if kind == ANALYZERS[-1] or not re.search(r"nori|icu|tokenizer|analy[sz]er|char_filter", str(e), re.I):
                    raise
        return ""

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

    def meta(self, name: str) -> dict:
        return (((self.index(name) or {}).get("mappings") or {}).get("_meta") or {}).get("om") or {}

    def _hits(self, name: str, query: dict, size: int, source) -> list:
        d = self.call("POST", f"/{name}/_search", body={"size": size, "_source": source, "query": query}) or {}
        return (d.get("hits") or {}).get("hits") or []

    def search(self, name: str, text: str, vector: list, k: int = 8, roles: list | None = None, image_vector: list | None = None, scorer=None, top: int = 30) -> list:
        """키워드, 텍스트 벡터, 이미지 벡터를 따로 검색해 RRF 로 합치고, scorer(질문, [글]) 가 있으면 앞의 top 개를 다시 정렬한다.
        이미지 벡터가 있으면 이미지 결과와 글 결과를 번갈아 놓는다.
        OpenSearch 의 hybrid 질의는 문서 권한이 걸린 사용자에게 오류가 날 수 있어 쓰지 않는다. 모든 질의가 _search 라 권한이 각각 걸린다."""
        flt = {"terms": {ROLE: roles}} if roles else None
        only = {"filter": [flt]} if flt else {}

        def near(field, v):
            return {"knn": {field: {"vector": v, "k": POOL * OVER, **({"filter": flt} if flt else {})}}}
        src, docs, ranked = {"excludes": ["vector"]}, {}, []
        for leg, q in (("keyword", {"bool": {**only, "must": [{"multi_match": {"query": text, "type": "most_fields", "fields": ["text", "title^2", "text.ident^3", "title.ident^3"]}}]}}),
                       ("vector", near("vector", vector))):
            hits = self._hits(name, q, POOL, src)
            docs.update({h["_id"]: h["_source"] for h in hits})
            ranked.append((leg, [h["_id"] for h in hits]))
        if image_vector:
            ids = [h["_id"] for h in self._hits(name + "_images", near("image_vector", image_vector), POOL, False)]
            if ids:                         # 찾은 이미지가 붙어 있는 조각을 이미지 순위대로 놓는다
                pos = {i: n for n, i in enumerate(ids)}
                hits = self._hits(name, {"bool": {**only, "must": [{"terms": {"image_ids": ids}}]}}, 500, src)
                hits.sort(key=lambda h: min(pos.get(i, len(ids)) for i in h["_source"].get("image_ids") or [""]))
                docs.update({h["_id"]: h["_source"] for h in hits})
                for h in hits:              # 조각에 그림이 여럿이면 질문과 가까운 그림부터 보여 준다
                    (h["_source"].get("images") or []).sort(key=lambda x: pos.get(x["id"], len(ids)))
                ranked.append(("image", [h["_id"] for h in hits]))
        full = rrf(ranked)
        pics = dict(ranked).get("image", [])
        # 글 순위: 키워드와 텍스트 벡터만 합치고, 리랭커는 글만 읽으므로 여기에만 쓴다
        words = [i for i, _ in sorted(rrf([x for x in ranked if x[0] != "image"]).items(), key=lambda x: -x[1][0])][:POOL]
        done = {}
        if scorer and words:
            head = words[:max(k, top)]
            done = dict(zip(head, scorer(text, [f"{docs[i]['doc_name']}\n{LINK.sub('', docs[i]['text'])}" for i in head])))
            words = sorted(head, key=lambda i: -done[i])
        order = weave(pics, words)[:k]
        return [{"score": round(done.get(i, full[i][0]), 4), "reranked": i in done, "ranks": full[i][1], **docs[i]} for i in order]

    def image(self, name: str, iid: str):
        d = self.call("POST", f"/{name}_images/_search", body={"size": 1, "query": {"ids": {"values": [iid]}}}, ok=(404,)) or {}
        hit = next(iter((d.get("hits") or {}).get("hits") or []), None)
        if not hit:
            return None
        s = hit["_source"]
        return (base64.b64decode(s["data"]), s["mime"]) if s.get("mime") in ("image/png", "image/jpeg") else None

    def whoami(self) -> dict:
        """문서 권한이 안 걸릴 때 원인을 찾을 정보. 볼 권한이 없으면 None 으로 둔다.
        user: OpenSearch 가 알아본 계정, ranger: Ranger 플러그인이 설치되어 있는지"""
        out = {"user": None, "ranger": None}
        try:
            d = self.call("GET", "/_plugins/_security/authinfo")
            out["user"] = str(d["user_name"])
        except (GovError, KeyError, TypeError):
            pass
        try:
            rows = self.call("GET", "/_cat/plugins", params={"format": "json"})
            if isinstance(rows, list) and rows:
                out["ranger"] = any("ranger" in str(x.get("component", "")).lower() for x in rows)
        except (GovError, AttributeError):
            pass
        return out

    def enforced(self, roles: list) -> dict:
        """확인용 문서를 둘 넣고 이 계정으로 검색한다. 하나는 아무도 갖지 않는 역할, 하나는 등급에 정한 역할(roles)이다.
        앞의 것이 검색되면 권한이 꺼진 것이고, 뒤의 것만 검색되면 켜진 것이다. 둘 다 안 보이면 켜졌다고 하지 않는다."""
        name, i, ok = PREFIX + "om_probe", uuid.uuid4().hex, uuid.uuid4().hex
        if not self.index(name):
            self.call("PUT", f"/{name}", body={"settings": {"index": {"number_of_shards": 1}}, "mappings": {"dynamic": False, "properties": {ROLE: {"type": "keyword"}}}})
        try:
            bad = self.bulk([("index", name, i, {ROLE: [NOBODY + uuid.uuid4().hex[:8]]}), ("index", name, ok, {ROLE: roles})])
            if bad:
                raise GovError(tr("확인용 문서를 저장하지 못했습니다. {0}", bad[0][1]))
            seen = {h["_id"] for h in self._hits(name, {"ids": {"values": [i, ok]}}, 2, False)}
            if not seen:
                raise GovError(tr("앱 계정이 볼 수 있어야 할 확인용 문서도 검색되지 않습니다. 앱 계정에 다음 역할을 주고, Ranger 의 문서 권한 정책에 이 역할이 있는지 확인하세요: {0}", ", ".join(roles)))
            return {"on": i not in seen, "at": time.time(), **self.whoami()}
        finally:
            try:
                self.bulk([("delete", name, x, None) for x in (i, ok)])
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
