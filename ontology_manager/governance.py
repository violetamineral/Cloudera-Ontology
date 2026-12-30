"""Atlas / Ranger REST 와 인증 (Kerberos, 아이디·비밀번호, Knox)."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import re
import socket
import ssl
import tempfile
from urllib.parse import quote, urlsplit, urlunsplit

import requests

from i18n import tr

TIMEOUT = 40


class GovError(RuntimeError):
    pass


class Denied(GovError):
    # 서비스가 권한이 없다고 거부했다 (Ranger 는 400 으로도 답한다)
    pass


def jwt_claims(tok: str) -> dict:
    """서명 검증 없이 본문만 읽는다 (화면 표시용). 검증은 Knox 와 각 서비스가 한다."""
    try:
        part = tok.split(".")[1]
        c = json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
        return c if isinstance(c, dict) else {}
    except Exception:
        return {}


_ca: dict = {}


def ca_verify(extra: str = "", pem: str = ""):
    """requests 는 OS 인증서 저장소를 쓰지 않으므로 certifi + OS CA + 사설 CA 를 합친 파일을 만든다.
    pem: 관리 화면에서 신뢰한 CA 의 내용. 그 연결에만 쓴다."""
    if extra and not os.path.isfile(extra):
        raise GovError(tr("CA 인증서 파일이 없습니다: {0}", extra))
    if (extra, pem) not in _ca:
        import certifi
        parts = [certifi.where(), "/etc/ssl/certs/ca-certificates.crt", "/etc/pki/tls/certs/ca-bundle.crt", extra]
        fd, path = tempfile.mkstemp(prefix="om_ca_", suffix=".pem")
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            for p in parts:
                if p and os.path.isfile(p):
                    with open(p, encoding="utf-8", errors="ignore") as f:
                        out.write(f.read().strip() + "\n")
            out.write(pem)
        _ca[extra, pem] = path
    return _ca[extra, pem]


def tls_problem(host: str, port: int, bundle: str) -> str:
    """이 CA 묶음으로 서버 인증서와 호스트 이름이 맞는지 본다. 맞으면 빈 문자열"""
    try:
        with socket.create_connection((host, port), 15) as s, ssl.create_default_context(cafile=bundle).wrap_socket(s, server_hostname=host):
            return ""
    except ssl.SSLCertVerificationError as e:
        return e.verify_message or type(e).__name__
    except (OSError, ValueError) as e:
        raise GovError(tr("서버에 연결할 수 없습니다: {0}", type(e).__name__)) from e


def server_chain(host: str, port: int) -> list:
    """서버가 보낸 인증서들(서버 → CA). 읽기만 하고 아이디나 비밀번호는 보내지 않는다."""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    try:
        with socket.create_connection((host, port), 15) as raw, ctx.wrap_socket(raw, server_hostname=host) as s:
            get = getattr(s, "get_unverified_chain", None) or s._sslobj.get_unverified_chain     # 3.13 부터 공개된 함수
            ders = [c if isinstance(c, bytes) else ssl.PEM_cert_to_DER_cert(c.public_bytes()) for c in get() or []]
    except (OSError, ValueError) as e:
        raise GovError(tr("서버에 연결할 수 없습니다: {0}", type(e).__name__)) from e
    out = []
    for der in ders:
        pem = ssl.DER_cert_to_PEM_cert(der)
        with tempfile.NamedTemporaryFile("w", suffix=".pem") as f:
            f.write(pem)
            f.flush()
            d = ssl._ssl._test_decode_cert(f.name)
        name = lambda k: ", ".join(v for part in d.get(k) or () for a, v in part if a in ("commonName", "organizationName"))  # noqa: E731,B023
        out.append({"subject": name("subject"), "issuer": name("issuer"), "until": d.get("notAfter", ""), "pem": pem,
                    "sha256": hashlib.sha256(der).hexdigest().upper()})
    return out


# ---------------------------------------------------------------- Knox
def knox_login(gov: dict, user: str, password: str) -> dict:
    """KnoxSSO 로그인 → 토큰 발급. 비밀번호는 어디에도 남기지 않는다."""
    gw = gov["knox_url"].rstrip("/")
    if not gw:
        raise GovError(tr("Knox Gateway 주소가 없습니다. 관리 화면에서 입력하세요."))
    verify, s = ca_verify(gov["ca_bundle"]), requests.Session()
    try:
        r = s.post(f"{gw}/{gov['sso_path']}", params={"originalUrl": f"{gw}/homepage/home/"}, auth=(user, password),
                   verify=verify, allow_redirects=False, timeout=TIMEOUT)
        cookie = s.cookies.get("hadoop-jwt")
        if not cookie:
            raise GovError(tr("Knox 로그인 실패: 아이디와 비밀번호를 확인하세요.") if r.status_code in (401, 403)
                           else tr("Knox 로그인 실패 (HTTP {0})", r.status_code))
        r = requests.get(f"{gw}/{gov['token_path']}", cookies={"hadoop-jwt": cookie}, verify=verify,
                         allow_redirects=False, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise GovError(tr("Knox 연결 실패: {0}", type(e).__name__)) from e
    if r.status_code != 200:
        raise GovError(tr("Knox 토큰 발급 실패 (HTTP {0})", r.status_code))
    d = r.json()
    if not d.get("access_token"):
        raise GovError(tr("Knox 응답에 토큰이 없습니다."))
    return {"token": d["access_token"], "passcode": d.get("passcode") or ""}


AUTH = {"kerberos": "Kerberos (앱 배포자의 티켓)", "basic": "아이디와 비밀번호", "knox": "Knox 토큰"}


def negotiate(host: str) -> str:
    """앱에 있는 Kerberos 티켓으로 SPNEGO 헤더를 만든다. 티켓은 한 번만 쓸 수 있어 요청마다 만든다."""
    try:
        import kerberos
    except ImportError as e:
        raise GovError(tr("이 런타임에는 kerberos 모듈이 없습니다. 관리에서 다른 인증 방식을 고르세요.")) from e
    try:
        _, ctx = kerberos.authGSSClientInit(f"HTTP@{host}")
        kerberos.authGSSClientStep(ctx, "")
        return "Negotiate " + kerberos.authGSSClientResponse(ctx)
    except kerberos.GSSError as e:
        raise GovError(tr("Kerberos 인증 실패: User Settings > Hadoop Authentication 에서 다시 인증한 뒤 앱을 재시작하세요. ({0})", e.args[-1])) from e


def clean_url(url: str, suffix: str = "") -> str:
    """브라우저 주소를 그대로 붙여 넣어도 되도록 로그인 페이지 등을 떼고 API 경로를 붙인다."""
    url = url.strip()
    if not url:
        return ""
    u = urlsplit(url if "://" in url else "https://" + url)
    path = re.sub(r"/[^/]*\.(jsp|html?)$", "", u.path).rstrip("/")
    if suffix and not path.endswith(suffix):
        path += suffix
    return urlunsplit((u.scheme, u.netloc, path, "", ""))


class Rest:
    """Knox 토폴로지마다 받는 인증 방식이 달라, 401 이면 다음 방식으로 다시 시도한다."""
    name = ""

    def __init__(self, base: str, cred: dict | None, ca: str = "", pem: str = ""):
        if not base:
            raise GovError(tr("{0} 주소가 없습니다. 관리 화면에서 입력하세요.", self.name))
        if not cred:
            raise GovError(tr("Atlas·Ranger 로그인이 필요합니다. 오른쪽 위의 로그인 단추를 누르세요."))
        self.base, self.verify = base.rstrip("/"), ca_verify(ca, pem)
        if cred["kind"] == "kerberos":
            self.modes = [{"kerberos": urlsplit(self.base).hostname}]
            return
        if cred["kind"] == "basic":
            self.modes = [{"auth": (cred["user"], cred["password"])}]
            return
        tok = cred["token"]
        self.modes = ([{"auth": ("passcode", cred["passcode"])}] if cred.get("passcode") else []) + [
            {"cookies": {"hadoop-jwt": tok}}, {"headers": {"Authorization": f"Bearer {tok}"}}]

    def call(self, method: str, path: str, params=None, body=None, ok=(), data=None):
        denied = (301, 302, 303, 307, 401)
        for i, mode in enumerate(self.modes):
            headers = {"Accept": "application/json", "X-XSRF-HEADER": "valid", **mode.get("headers", {})}
            if mode.get("kerberos"):
                headers["Authorization"] = negotiate(mode["kerberos"])
            if data is not None:
                headers["Content-Type"] = "application/x-ndjson"
            try:
                r = requests.request(method, self.base + path, params=params, json=body, data=data, headers=headers,
                                     cookies=mode.get("cookies"), auth=mode.get("auth"), verify=self.verify,
                                     timeout=TIMEOUT, allow_redirects=False)
            except requests.exceptions.SSLError as e:
                raise GovError(self._untrusted() if "CERTIFICATE_VERIFY_FAILED" in str(e) else tr("{0} 연결 실패: {1}", self.name, type(e).__name__)) from e
            except requests.RequestException as e:
                raise GovError(tr("{0} 연결 실패: {1}", self.name, type(e).__name__)) from e
            if r.status_code not in denied:
                self.modes = [mode, *self.modes[:i], *self.modes[i + 1:]]
                break
        else:
            raise GovError(tr("{0} 인증 실패 (HTTP {1}): 로그인 정보나 티켓을 확인하세요.", self.name, r.status_code))
        if r.status_code in ok:
            return None
        if r.status_code >= 400:
            raise (Denied if r.status_code in (400, 403) else GovError)(f"{self.name} {tr('권한 없음') if r.status_code == 403 else tr('오류')} "
                           f"(HTTP {r.status_code}): {self._message(r)}")
        try:
            return r.json() if r.content else {}
        except ValueError as e:
            raise GovError(tr("{0} 가 JSON 이 아닌 응답을 보냈습니다. 주소를 확인하세요.", self.name)) from e

    def _untrusted(self) -> str:
        return tr("{0} 서버의 인증서를 신뢰할 수 없습니다. 관리 화면에 CA 인증서 파일을 지정하세요.", self.name)

    @staticmethod
    def _message(r) -> str:
        try:
            d = r.json()
            return str(d.get("errorMessage") or d.get("msgDesc") or d)[:400]
        except (ValueError, AttributeError):
            return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", r.text)).strip()[:300]


# ---------------------------------------------------------------- Atlas
class Atlas(Rest):
    name = "Atlas"
    _types = None

    def classifications(self) -> list:
        d = self.call("GET", "/v2/types/typedefs", params={"type": "classification"}) or {}
        return [{"name": c["name"], "description": c.get("description") or "", "parents": c.get("superTypes") or []}
                for c in d.get("classificationDefs") or []]

    def table(self, db: str, table: str) -> dict | None:
        """테이블 엔터티. qualifiedName 은 db.table@클러스터 라서 이름으로 찾은 뒤 앞부분을 맞춘다."""
        hit = next((g for n, g in self.find_tables(f"{db}.{table}@", 5) if n == f"{db}.{table}"), None)
        if not hit:
            return None
        d = self.call("GET", f"/v2/entity/guid/{quote(hit)}")
        ent, ref = d["entity"], d.get("referredEntities") or {}
        cols = {}
        rel = ent.get("relationshipAttributes") or {}
        for c in rel.get("columns") or (ent.get("attributes") or {}).get("columns") or []:
            ce = ref.get(c["guid"]) or {}
            name = (ce.get("attributes") or {}).get("name") or c.get("displayText")
            if name and ce.get("status", "ACTIVE") == "ACTIVE":
                cols[name.lower()] = {"guid": c["guid"], "tags": self._tags(ce)}
        return {"guid": ent["guid"], "tags": self._tags(ent), "columns": cols,
                "terms": [m.get("displayText") for m in rel.get("meanings") or []]}

    @staticmethod
    def _tags(e: dict) -> list:
        return [c["typeName"] for c in e.get("classifications") or [] if c.get("entityGuid", e.get("guid")) == e.get("guid")]

    def classification(self, name: str) -> dict | None:
        return self.call("GET", f"/v2/types/classificationdef/name/{quote(name)}", ok=(404,))

    def table_types(self) -> list:
        """Atlas 버전에 따라 Iceberg 테이블은 hive_table 이 아니라 별도 타입 iceberg_table 로 등록된다."""
        if self._types is None:
            ice = self.call("GET", "/v2/types/entitydef/name/iceberg_table", ok=(404,))
            self._types = (["iceberg_table"] if ice else []) + ["hive_table"]
        return self._types

    def find_tables(self, prefix: str, limit: int) -> list:
        """qualifiedName 이 prefix 로 시작하는 테이블 → [(db.table, guid)]. 두 타입에 다 있으면 Iceberg 쪽을 쓴다."""
        out: dict = {}
        for kind in self.table_types():
            off, more = 0, True
            while more and len(out) < limit:
                d = self.call("POST", "/v2/search/basic", body={
                    "typeName": kind, "excludeDeletedEntities": True, "limit": 100, "offset": off, "attributes": ["qualifiedName"],
                    "entityFilters": {"condition": "AND", "criterion": [
                        {"attributeName": "qualifiedName", "operator": "startsWith", "attributeValue": prefix}]}}) or {}
                got = d.get("entities") or []
                for e in got:
                    out.setdefault(str((e.get("attributes") or {}).get("qualifiedName", "")).split("@")[0].lower(), e["guid"])
                off, more = off + 100, len(got) == 100
        return list(out.items())[:limit]

    def databases(self) -> list:
        out, off = set(), 0
        while off < 2000:
            d = self.call("POST", "/v2/search/basic", body={"typeName": "hive_db", "excludeDeletedEntities": True, "limit": 200, "offset": off}) or {}
            got = d.get("entities") or []
            out |= {str((e.get("attributes") or {}).get("name") or e.get("displayText") or "").lower() for e in got}
            off += 200
            if len(got) < 200:
                break
        return sorted(out - {""})

    def find_processes(self, prefix: str) -> list:
        """기본 Process 타입만 찾는다 (Hive, Impala 가 남기는 작업은 하위 타입이라 빠진다) → [(이름, guid)]"""
        out, off = [], 0
        while off < 2000:
            d = self.call("POST", "/v2/search/basic", body={
                "typeName": "Process", "includeSubTypes": False, "excludeDeletedEntities": True, "limit": 200, "offset": off, "attributes": ["qualifiedName"],
                "entityFilters": {"condition": "AND", "criterion": [{"attributeName": "qualifiedName", "operator": "startsWith", "attributeValue": prefix}]}}) or {}
            got = d.get("entities") or []
            out += [(str((x.get("attributes") or {}).get("qualifiedName", "")).split("@")[0], x["guid"]) for x in got if x.get("typeName", "Process") == "Process"]
            off += 200
            if len(got) < 200:
                break
        return out

    def save_entities(self, ents: list) -> None:
        self.call("POST", "/v2/entity/bulk", body={"entities": ents})

    def entities(self, guids: list) -> dict:
        return self.call("GET", "/v2/entity/bulk", params={"guid": guids}) or {}

    def lineage(self, guid: str, depth: int) -> dict:
        return self.call("GET", f"/v2/lineage/{quote(guid)}", params={"direction": "BOTH", "depth": depth}) or {}

    def glossaries(self) -> list:
        return [{"guid": g["guid"], "name": g.get("name") or ""} for g in self.call("GET", "/v2/glossary", params={"limit": 200}) or []]

    def untag(self, name: str, guid: str) -> None:
        self.call("DELETE", f"/v2/entity/guid/{quote(guid)}/classification/{quote(name)}")

    def create_classification(self, name: str, description: str, parent: str = "", attributes=()) -> None:
        self.call("POST", "/v2/types/typedefs", body={"classificationDefs": [{
            "category": "CLASSIFICATION", "name": name, "description": description, "typeVersion": "1.0",
            "superTypes": [parent] if parent else [], "attributeDefs": [
                {"name": a, "typeName": "string", "isOptional": True, "cardinality": "SINGLE", "valuesMinCount": 0, "valuesMaxCount": 1,
                 "isUnique": False, "isIndexable": True} for a in attributes]}],
            "entityDefs": [], "enumDefs": [], "structDefs": []})

    def tag(self, name: str, guids: list, propagate: bool = False, attributes: dict | None = None) -> None:
        self.call("POST", "/v2/entity/bulk/classification", body={
            "classification": {"typeName": name, "propagate": propagate, "removePropagationsOnEntityDelete": True,
                               **({"attributes": attributes} if attributes else {})},
            "entityGuids": guids})

    def glossary(self, name: str, create: bool = False) -> dict | None:
        for g in self.call("GET", "/v2/glossary", params={"limit": 200}) or []:
            if g.get("name") == name:
                return g
        return self.call("POST", "/v2/glossary", body={"name": name, "shortDescription": name}) if create else None

    def terms(self, glossary_guid: str) -> dict:
        got = self.call("GET", f"/v2/glossary/{quote(glossary_guid)}/terms", params={"limit": 2000}) or []
        return {t["name"]: t for t in got}

    def create_term(self, glossary_guid: str, name: str, definition: str) -> dict:
        return self.call("POST", "/v2/glossary/term", body={
            "name": name, "shortDescription": definition[:200], "longDescription": definition,
            "anchor": {"glossaryGuid": glossary_guid}})

    def assign_term(self, term_guid: str, guids: list) -> None:
        self.call("POST", f"/v2/glossary/terms/{quote(term_guid)}/assignedEntities", body=[{"guid": g} for g in guids])


# ---------------------------------------------------------------- Ranger
MASKS = {"MASK": "전체 가리기", "MASK_SHOW_LAST_4": "뒤 4자리만 표시", "MASK_SHOW_FIRST_4": "앞 4자리만 표시",
         "MASK_HASH": "해시값", "MASK_NULL": "NULL", "MASK_DATE_SHOW_YEAR": "날짜는 연도만",
         "MASK_NONE": "마스킹 안 함 (원래 값)", "CUSTOM": "직접 입력 (Custom)"}
AUTO_MASKS = [k for k in MASKS if k not in ("MASK_NONE", "CUSTOM")]     # 원래 값 공개와 직접 쓴 식은 LLM 이 제안하지 않고 사람만 고른다
KINDS = {"allow": "조회 허용", "deny": "조회 차단", "mask": "마스킹"}


class Ranger(Rest):
    name = "Ranger"

    def __init__(self, base: str, cred: dict | None, ca: str = "", service: str = "cm_tag", hive: str = "cm_hive"):
        base = base.rstrip("/")
        super().__init__(base + "/service" if base and not base.endswith("/service") else base, cred, ca)
        self.service, self.hive = service, hive

    def policies(self) -> list:
        got = self.call("GET", f"/public/v2/api/service/{quote(self.service)}/policy", params={"pageSize": 1000}) or []
        return [p for p in got if (p.get("resources") or {}).get("tag")]

    def hive_policies(self) -> list:
        return self.call("GET", f"/public/v2/api/service/{quote(self.hive)}/policy", params={"pageSize": 5000}) or []

    def roles(self) -> list:
        return sorted(r["name"] for r in self.call("GET", "/public/v2/api/roles", params={"pageSize": 500}) or [])

    def principals(self) -> dict:
        """목록마다 필요한 권한이 달라 따로 읽는다. 읽지 못한 종류는 missing 에 남긴다."""
        out, self.missing = {}, []
        for kind, path, key in (("roles", "/public/v2/api/roles", ""), ("groups", "/xusers/groups", "vXGroups"), ("users", "/xusers/users", "vXUsers")):
            try:
                got = self.call("GET", path, params={"pageSize": 500}) or {}
                out[kind] = sorted(x["name"] for x in (got.get(key) if key else got) or [])
            except Denied:
                out[kind] = []
                self.missing.append(kind)
        return out

    def me(self, u: str) -> dict:
        """이 사용자에게 걸리는 이름들. 그룹이나 역할을 읽지 못하면 아는 것만 돌려준다."""
        out = {"users": [u], "groups": ["public"], "roles": []}
        try:
            got = (self.call("GET", "/xusers/users", params={"name": u, "pageSize": 100}) or {}).get("vXUsers") or []
            out["groups"] += next((x.get("groupNameList") or [] for x in got if x.get("name") == u), [])
        except GovError:
            pass
        try:
            out["roles"] += [str(x) for x in self.call("GET", f"/public/v2/api/roles/user/{quote(u)}") or []]
        except GovError:
            pass
        return out


def policy_item(rule: dict) -> dict:
    item = {"accesses": [{"type": "hive:select", "isAllowed": True}], "conditions": [], "delegateAdmin": False,
            **{k: list(rule.get(k) or []) for k in ("users", "groups", "roles")}}
    if rule["kind"] == "mask":
        item["dataMaskInfo"] = {"dataMaskType": f"hive:{rule['mask']}", **({"valueExpr": rule["expr"].strip()} if rule["mask"] == "CUSTOM" else {})}
    return item


def bare(expr: str) -> str:
    """식에서 따옴표 안의 글자를 뺀 나머지. 닫히지 않은 따옴표는 그대로 남는다."""
    return re.sub(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"", "''", expr, flags=re.S)


def check_expr(expr) -> str:
    """Custom 마스킹 식. 잘못된 식은 대상자의 조회를 통째로 실패시키므로 뻔한 실수를 먼저 거른다."""
    expr = str(expr or "").strip()
    if not expr:
        raise GovError(tr("Custom 마스킹 식을 입력하세요. 컬럼 자리에는 {col} 을 씁니다."))
    rest = bare(expr)
    depth = low = 0
    for c in rest:
        depth += {"(": 1, ")": -1}.get(c, 0)
        low = min(low, depth)
    if len(expr) > 1000 or depth or low or ";" in rest or "--" in rest or "/*" in rest or re.search(r"['\"]", rest.replace("''", "")):
        raise GovError(tr("Custom 마스킹 식을 확인하세요. 괄호와 따옴표의 짝이 맞아야 하고, 세미콜론과 주석은 쓸 수 없으며, 1000자까지입니다."))
    return expr


def mask_text(item: dict) -> str:
    info = item.get("dataMaskInfo") or {}
    t = str(info.get("dataMaskType", "")).split(":")[-1]
    return f"Custom: {info.get('valueExpr') or ''}" if t == "CUSTOM" else tr(MASKS.get(t, t))


ITEM_KEY = {"allow": "policyItems", "deny": "denyPolicyItems", "mask": "dataMaskPolicyItems"}


def check_rule(rule: dict) -> None:
    if rule.get("kind") not in KINDS:
        raise GovError(tr("정책 종류가 올바르지 않습니다."))
    if not rule.get("tag"):
        raise GovError(tr("태그를 고르세요."))
    if not any(rule.get(k) for k in ("users", "groups", "roles")):
        raise GovError(tr("{0}: 역할, 그룹, 사용자 중 하나 이상을 고르세요.", rule['tag']))
    if rule["kind"] == "mask" and rule.get("mask") not in MASKS:
        raise GovError(tr("{0}: 마스킹 방식을 고르세요.", rule['tag']))
    if rule["kind"] == "mask" and rule["mask"] == "CUSTOM":
        rule["expr"] = check_expr(rule.get("expr"))


WHO = ("roles", "groups", "users")


def _reads(item: dict) -> bool:
    """테이블 조회(hive:select)에 걸리는 항목인가."""
    return any(str(a.get("type")) in ("hive:select", "hive:all") and a.get("isAllowed", True) for a in item.get("accesses") or [])


def _hit(items, who: dict) -> bool:
    return any(_reads(i) and any(set(i.get(k) or []) & set(who.get(k) or []) for k in WHO) for i in items or [])


def _exempt(p: dict, kind: str, name: str) -> bool:
    return any(_reads(i) and not i.get("conditions") and name in (i.get(kind) or []) for i in p.get("denyExceptions") or [])


def open_exceptions(p: dict, rule: dict) -> bool:
    """모두(public)를 차단하는 정책이면 허용한 대상을 차단 예외에도 넣는다. Ranger 는 차단이 허용보다 우선하기 때문이다."""
    if not _hit(p.get("denyPolicyItems"), {"groups": ["public"]}):
        return False
    lack = {k: [n for n in rule.get(k) or [] if not _exempt(p, k, n) and (k, n) != ("groups", "public")] for k in WHO}
    if not any(lack.values()):
        return False
    p["denyExceptions"] = [*(p.get("denyExceptions") or []), policy_item({**rule, **lack})]
    return True


def plan_notes(p: dict, old: dict | None, rules: list, me: dict) -> list:
    """적용하기 전에 알려 줄 것: 함께 바뀌는 차단 예외, 효과가 없는 허용, 본인이 막히는 차단."""
    if p.get("policyType") == 1:
        return []
    tag = p["resources"]["tag"]["values"][0]
    mine, out = [r for r in rules if r.get("tag") == tag], []
    names = [(k, n) for r in mine if r["kind"] == "allow" for k in WHO for n in r.get(k) or []]
    added = [n for k, n in dict.fromkeys(names) if _exempt(p, k, n) and not _exempt(old or {}, k, n)]
    if added:
        out.append({"level": "warn", "text": tr("모든 사용자를 차단하는 정책이라, 허용한 대상을 차단 예외에도 넣습니다: {0}", ", ".join(added))})
    shut = [n for k, n in dict.fromkeys(names) if not _exempt(p, k, n) and _hit(p.get("denyPolicyItems"), {k: [n]})]
    if shut:
        out.append({"level": "bad", "text": tr("차단 항목에도 있는 대상입니다: {0}. 차단이 허용보다 우선하므로, 이 허용은 효과가 없습니다.", ", ".join(shut))})
    if any(r["kind"] == "deny" for r in mine) and _hit(p.get("denyPolicyItems"), me) and not _hit([i for i in p.get("denyExceptions") or [] if not i.get("conditions")], me):
        out.append({"level": "bad", "self": True, "text": tr("적용하면 본인({0})도 {1} 태그가 붙은 데이터를 조회하지 못합니다.", me["users"][0], tag)})
    return out


def plan_policies(rules: list, existing: list, service: str) -> list:
    """규칙 → [(create|append|none, 정책 JSON)]. Ranger 는 같은 태그·종류의 정책을 두 개 둘 수 없어 있으면 항목만 더한다."""
    out: dict = {}
    for r in rules:
        check_rule(r)
        ptype = 1 if r["kind"] == "mask" else 0
        key = (r["tag"], ptype)
        if key not in out:
            old = next((p for p in existing if p.get("policyType", 0) == ptype and
                        (p["resources"]["tag"].get("values") or []) == [r["tag"]] and
                        not p["resources"]["tag"].get("isExcludes")), None)
            if old:
                out[key] = ["none", copy.deepcopy(old)]
            else:
                out[key] = ["create", {
                    "service": service, "name": f"OM {r['tag']} {'masking' if ptype else 'access'}", "policyType": ptype,
                    "isEnabled": True, "isAuditEnabled": True, "description": tr("Cloudera Ontology Manager 에서 생성"),
                    "resources": {"tag": {"values": [r["tag"]], "isExcludes": False, "isRecursive": False}},
                    "policyItems": [], "denyPolicyItems": [], "dataMaskPolicyItems": []}]
        entry, item = out[key], policy_item(r)
        items = entry[1].setdefault(ITEM_KEY[r["kind"]], [])
        if any(_same(item, i) for i in items):
            continue
        at = len(items)
        if r["kind"] == "mask" and r["mask"] == "MASK_NONE":        # 위에서부터 먼저 맞는 항목이 쓰이므로, 예외는 다른 마스킹보다 앞에 둔다
            at = next((n for n, i in enumerate(items) if (i.get("dataMaskInfo") or {}).get("dataMaskType") != "hive:MASK_NONE"), at)
        items.insert(at, item)
        if entry[0] == "none":
            entry[0] = "append"
    for r in rules:                         # 차단 규칙까지 모두 넣은 뒤에 본다
        entry = out[(r["tag"], 1 if r["kind"] == "mask" else 0)]
        if r["kind"] == "allow" and open_exceptions(entry[1], r) and entry[0] == "none":
            entry[0] = "append"
    return [tuple(v) for v in out.values()]


def _same(a: dict, b: dict) -> bool:
    def norm(i):
        return (*(tuple(sorted(i.get(k) or [])) for k in ("users", "groups", "roles")),
                tuple(sorted(x["type"] for x in i.get("accesses") or [])), *((i.get("dataMaskInfo") or {}).get(k) or "" for k in ("dataMaskType", "valueExpr")))
    return norm(a) == norm(b)


def describe(p: dict) -> dict:
    """리소스 정책까지 포함해 '누가 무엇을' 로 풀어 쓴다 (그래프의 정책 목록용)."""
    lines = []
    for key, label in (("policyItems", tr("허용")), ("denyPolicyItems", tr("차단")), ("allowExceptions", tr("허용 예외")), ("denyExceptions", tr("차단 예외")),
                       ("dataMaskPolicyItems", tr("마스킹")), ("rowFilterPolicyItems", tr("행 필터"))):
        for i in p.get(key) or []:
            who = [f"{w} {n}" for k, w in (("roles", tr("역할")), ("groups", tr("그룹")), ("users", tr("사용자"))) for n in i.get(k) or []]
            acc = [str(a["type"]).split(":")[-1] for a in i.get("accesses") or [] if a.get("isAllowed", True)]
            what = f"{label} {', '.join(dict.fromkeys(acc))}"
            if key == "dataMaskPolicyItems":
                what = tr("마스킹 ({0})", mask_text(i))
            if key == "rowFilterPolicyItems":
                what = tr("행 필터 ({0})", (i.get('rowFilterInfo') or {}).get('filterExpr', ''))
            lines.append(f"{what}: {', '.join(who) or tr('없음')}")
    return {"id": p.get("id"), "name": p.get("name"), "enabled": p.get("isEnabled", True), "items": lines,
            "type": {1: tr("마스킹"), 2: tr("행 필터")}.get(p.get("policyType"), tr("접근"))}


def brief(p: dict) -> dict:
    """정책을 화면 표의 한 줄로."""
    lines = []
    for kind, key in (("allow", "policyItems"), (tr("허용 예외"), "allowExceptions"), ("deny", "denyPolicyItems"), (tr("차단 예외"), "denyExceptions"), ("mask", "dataMaskPolicyItems")):
        for i in p.get(key) or []:
            who = [f"{label} {n}" for k, label in (("roles", tr("역할")), ("groups", tr("그룹")), ("users", tr("사용자"))) for n in i.get(k) or []]
            how = tr(KINDS[kind]) if kind in KINDS else kind
            if kind == "mask":
                how += f" ({mask_text(i)})"
            elif not _reads(i):
                how += " " + tr("(테이블 조회 제외)")
            lines.append(f"{how}: {', '.join(who) or tr('없음')}")
    return {"id": p.get("id"), "name": p.get("name"), "tag": ", ".join(p["resources"]["tag"].get("values") or []),
            "type": tr("마스킹") if p.get("policyType") == 1 else tr("접근"), "enabled": p.get("isEnabled", True), "items": lines}
