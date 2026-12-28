"""온톨로지 그래프: Atlas 의 테이블·컬럼·태그·용어·리니지를 읽어 테이블 사이의 관계로 잇는다."""
from __future__ import annotations

import re
from fnmatch import fnmatchcase

import origins
from governance import GovError
from i18n import tr

MAX_TABLES = 150
STAGING = re.compile(r"\.stg_\d{14}_[0-9a-f]{8}$")      # 적재할 때 잠깐 만들었다 지우는 테이블
KEY_NAME = re.compile(r"(^id$|(_id|_no|_cd|_key|_seq|_code|_num|id)$)", re.I)


def _attr(c: dict, *names) -> str:
    low = {k.lower().replace("_", ""): v for k, v in (c.get("attributes") or {}).items()}
    return next((str(low[n]).strip() for n in names if low.get(n)), "")


def _alive(refs) -> list:
    return [r for r in refs or [] if r.get("guid") and r.get("entityStatus", "ACTIVE") == "ACTIVE" and r.get("relationshipStatus", "ACTIVE") == "ACTIVE"]


def read_nodes(atlas, names: list | None, db: str = "", step=lambda m: None) -> tuple:
    """→ (노드 목록, 상한 때문에 뺀 것이 있는지, Atlas 에 없는 테이블 이름)"""
    step(tr("Atlas 에서 테이블 찾는 중"))
    hits, missing = {}, []
    if names is None:
        found = atlas.find_tables(db + ".", MAX_TABLES + 1)
        hits = {n: g for n, g in found if n.startswith(db + ".") and not STAGING.search(n)}
    else:
        for n in names:
            g = next((g for x, g in atlas.find_tables(n + "@", 5) if x == n), None)
            if g:
                hits[n] = g
            else:
                missing.append(n)
    cut = len(hits) > MAX_TABLES
    guids = [hits[n] for n in sorted(hits)][:MAX_TABLES]
    nodes = []
    for i in range(0, len(guids), 25):
        step(tr("테이블 상세 읽는 중 ({0}/{1})", min(i + 25, len(guids)), len(guids)))
        d = atlas.entities(guids[i:i + 25])
        ref = d.get("referredEntities") or {}
        for e in d.get("entities") or []:
            nodes.append(_node(e, ref))
    return sorted(nodes, key=lambda n: n["id"]), cut, missing


def _tags(e: dict) -> list:
    return [{"name": c["typeName"], "attributes": {k: v for k, v in (c.get("attributes") or {}).items() if v not in (None, "")},
             "own": c.get("entityGuid", e.get("guid")) == e.get("guid")} for c in e.get("classifications") or []]


def _node(e: dict, ref: dict) -> dict:
    a, rel = e.get("attributes") or {}, e.get("relationshipAttributes") or {}
    name = str(a.get("qualifiedName") or a.get("name") or "").split("@")[0].lower()
    cols = []
    for c in _alive(rel.get("columns")) + _alive(rel.get("partitionKeys")):
        ce = ref.get(c["guid"]) or {}
        ca = ce.get("attributes") or {}
        if ce.get("status", "ACTIVE") == "ACTIVE":
            pos = ca.get("position")
            cols.append({"guid": c["guid"], "name": str(ca.get("name") or c.get("displayText") or "").lower(), "type": ca.get("type") or "",
                         "comment": ca.get("comment") or ca.get("description") or "", "tags": _tags(ce),
                         "terms": [m.get("displayText") for m in _alive((ce.get("relationshipAttributes") or {}).get("meanings"))],
                         "pos": pos if isinstance(pos, int) else 9999})
    cols.sort(key=lambda c: c.pop("pos"))
    params = a.get("parameters") if isinstance(a.get("parameters"), dict) else {}
    return {"id": name, "guid": e["guid"], "comment": a.get("comment") or a.get("description") or params.get("comment") or "",
            "owner": a.get("owner") or "", "iceberg": str(params.get("table_type", "")).upper() == "ICEBERG", "tags": _tags(e),
            "terms": [m.get("displayText") for m in _alive(rel.get("meanings"))], "columns": cols,
            "reads": [p["guid"] for p in _alive(rel.get("inputToProcesses"))],       # 이 테이블을 읽는 작업
            "writes": [p["guid"] for p in _alive(rel.get("outputFromProcesses"))]}   # 이 테이블을 만든 작업


def edges(nodes: list) -> tuple:
    """→ (간선, 그래프 밖의 테이블을 가리키는 관계 수)"""
    by, out, outside, seen = {n["id"]: n for n in nodes}, [], 0, set()
    for n in nodes:
        db = n["id"].split(".")[0]
        for c in n["columns"]:
            for t in c["tags"]:
                target, col = _attr(t, "reftable").lower().split("@")[0], _attr(t, "refcolumn").lower()
                if not target or not t["own"]:
                    continue
                target = target if "." in target else f"{db}.{target}"
                if target not in by:
                    outside += 1
                    continue
                col = col or c["name"]
                seen.add((n["id"], c["name"], target, col))
                out.append({"kind": "relation", "from": n["id"], "to": target, "from_column": c["name"], "to_column": col, "tag": t["name"],
                            "label": _attr(t, "relationname", "relation", "label"), "guid": c["guid"]})
    for g in guess(nodes):
        if (g["from"], g["from_column"], g["to"], g["to_column"]) not in seen and not any(
                s[0] == g["from"] and s[1] == g["from_column"] for s in seen):
            out.append({"kind": "guess", **g, "label": ""})
    made: dict = {}
    for n in nodes:
        for p in n["writes"]:
            made.setdefault(p, set()).add(n["id"])
    pairs = sorted({(n["id"], t) for n in nodes for p in n["reads"] for t in made.get(p, ()) if t != n["id"]})
    out += [{"kind": "lineage", "from": a, "to": b, "label": ""} for a, b in pairs]
    return out, outside


def guess(tables: list) -> list:
    """키처럼 생긴 같은 이름·타입의 컬럼을, 그 컬럼이 첫 번째인 유일한 테이블로 잇는다. 확인 전의 추정일 뿐이다."""
    firsts: dict = {}
    for t in tables:
        if t["columns"]:
            c = t["columns"][0]
            firsts.setdefault(c["name"], []).append((t["id"], c["type"]))
    out = []
    for t in tables:
        for c in t["columns"]:
            home = firsts.get(c["name"], [])
            if len(home) == 1 and home[0][0] != t["id"] and home[0][1] == c["type"] and c["name"] != "id" and KEY_NAME.search(c["name"]):
                out.append({"from": t["id"], "from_column": c["name"], "to": home[0][0], "to_column": c["name"]})
    return out


def build(atlas, names, db, step) -> dict:
    nodes, cut, missing = read_nodes(atlas, names, db, step)
    es, outside = edges(nodes)
    step(tr("원본 파일 리니지 읽는 중"))
    src = origins.sources(atlas, [n["id"] for n in nodes])
    es += [{"kind": "lineage", "from": s["id"], "to": s["table"], "label": ""} for s in src]
    for n in nodes:
        del n["reads"], n["writes"]
    return {"nodes": nodes, "edges": es, "sources": [{"id": i, "uri": i[4:]} for i in sorted({s["id"] for s in src})], "cut": cut, "limit": MAX_TABLES, "missing": missing, "outside": outside}


# ---------------------------------------------------------------- 관계 등록/해제
ATTRS = ("refTable", "refColumn", "relationName")


def relate(atlas, tag: str, src: str, src_col: str, dst: str, dst_col: str, label: str = "") -> str | None:
    """컬럼에 관계 태그를 붙인다. 이미 다른 곳에 연결된 컬럼은 바꾸지 않고 알린다."""
    d = atlas.classification(tag)
    if d is None:
        atlas.create_classification(tag, tr("다른 테이블의 키를 가리키는 컬럼"), attributes=ATTRS)
        have = {a.lower(): a for a in ATTRS}
    else:
        have = {a["name"].lower().replace("_", ""): a["name"] for a in d.get("attributeDefs") or []}
        if not {"reftable", "refcolumn"} <= set(have):
            raise GovError(tr("분류 {0} 에 refTable, refColumn 속성이 없습니다. 관리에서 관계 태그 이름을 바꾸세요.", tag))
    nodes, _, _ = read_nodes(atlas, list(dict.fromkeys([src, dst])))
    by = {n["id"]: {c["name"]: c for c in n["columns"]} for n in nodes}
    for t, c in ((src, src_col), (dst, dst_col)):
        if c not in by.get(t, {}):
            raise GovError(tr("Atlas 에 {0}.{1} 이(가) 없습니다. 테이블을 만든 직후라면 잠시 뒤 다시 하세요.", t, c))
    old = next((t for t in by[src][src_col]["tags"] if t["name"] == tag and t["own"]), None)
    if old:
        now = f"{_attr(old, 'reftable')}.{_attr(old, 'refcolumn')}".lower()
        if now in (f"{dst}.{dst_col}", f"{dst.split('.', 1)[1]}.{dst_col}"):
            return "이미 있음"
        raise GovError(tr("{0}.{1} 은(는) 이미 {2} 에 연결되어 있습니다. 먼저 해제하세요.", src, src_col, now))
    values = {have["reftable"]: dst, have["refcolumn"]: dst_col}
    if label and "relationname" in have:
        values[have["relationname"]] = label
    atlas.tag(tag, [by[src][src_col]["guid"]], attributes=values)
    return None


# ---------------------------------------------------------------- 리니지
def lineage(atlas, guid: str, depth: int = 3) -> dict:
    """테이블 단위 상류/하류. 중간의 작업(process)은 선에 이름으로 남긴다."""
    d = atlas.lineage(guid, depth)
    ents, out_, in_ = d.get("guidEntityMap") or {}, {}, {}
    for r in d.get("relations") or []:
        out_.setdefault(r["fromEntityId"], set()).add(r["toEntityId"])
        in_.setdefault(r["toEntityId"], set()).add(r["fromEntityId"])

    def info(g):
        e = ents.get(g) or {}
        a = e.get("attributes") or {}
        return {"guid": g, "type": e.get("typeName") or "", "name": str(a.get("qualifiedName") or a.get("name") or e.get("displayText") or g).split("@")[0],
                "deleted": e.get("status") == "DELETED"}

    def is_process(g):
        return "process" in str((ents.get(g) or {}).get("typeName", "")).lower()

    def walk(side):
        rows, seen, level = [], {guid}, [guid]
        for hop in range(1, depth + 1):
            nxt = []
            for g in level:
                for p in sorted(side.get(g, ())):
                    for t in sorted(side.get(p, ())) if is_process(p) else [p]:
                        if t not in seen:
                            seen.add(t)
                            nxt.append(t)
                            rows.append({**info(t), "hop": hop, "via": (ents.get(p) or {}).get("typeName", "") if is_process(p) else ""})
            level = nxt
        return rows
    return {"up": walk(in_), "down": walk(out_)}


# ---------------------------------------------------------------- 권한 정책
def _hit(p: dict, key: str, value: str) -> bool:
    r = (p.get("resources") or {}).get(key)
    if not r:
        return False
    return any(fnmatchcase(value, str(v).lower()) for v in r.get("values") or []) != bool(r.get("isExcludes"))


def policies_for(name: str, tags: dict, hive: list, tag_policies: list, describe) -> list:
    """tags: {태그: [붙은 곳]}. 이 테이블에 걸리는 리소스 정책과 태그 정책."""
    db, table = name.split(".", 1)
    out = []
    for p in tag_policies:
        got = [t for t in tags if _hit(p, "tag", t.lower())]
        if got:
            out.append({**describe(p), "source": "태그", "target": "; ".join(f"{t} ({', '.join(tags[t][:6])})" for t in got)})
    for p in hive:
        res = p.get("resources") or {}
        if "table" in res and _hit(p, "database", db) and _hit(p, "table", table):
            cols = (res.get("column") or {}).get("values") or ["*"]
            wide = "*" in [str(v) for v in res["table"].get("values") or []]
            out.append({**describe(p), "source": "리소스", "target": (tr("DB 전체") if wide else tr("이 테이블")) + ("" if "*" in cols else tr(" 컬럼 {0}", ', '.join(cols)))})
    return sorted(out, key=lambda x: (x["source"] != "태그", x["target"].startswith(tr("DB 전체"))))


def terms(atlas, glossary_guid: str) -> list:
    out = []
    for t in atlas.terms(glossary_guid).values():
        out.append({"guid": t.get("guid"), "name": t["name"], "definition": t.get("longDescription") or t.get("shortDescription") or "",
                    "abbreviation": t.get("abbreviation") or "", "examples": t.get("examples") or [],
                    "categories": [c.get("displayText") for c in t.get("categories") or [] if c.get("displayText")],
                    "synonyms": [s.get("displayText") for s in t.get("synonyms") or [] if s.get("displayText")],
                    "targets": [e["guid"] for e in t.get("assignedEntities") or [] if e.get("guid")]})
    return sorted(out, key=lambda t: t["name"])
