"""원본 파일 → 테이블 리니지. Impala 는 앱이 만든 임시 폴더만 보므로, 진짜 원본은 앱이 Atlas 에 따로 남긴다."""
from __future__ import annotations

import hashlib
import posixpath
import re

from governance import GovError
from i18n import tr

MARK = ".om_load."                          # 이 앱이 등록한 적재 작업의 표시: db.table.om_load.<지문>@클러스터
PATH = re.compile(r"(hdfs://[\w.\-]+(:\d+)?|ofs://[\w.\-]+(:\d+)?)?(/[^\s@,/][^\s@,]*)")


def clean(uri: str) -> str:
    m = PATH.fullmatch(str(uri or "").strip().rstrip("/"))
    if not m or ".." in m[4].split("/"):
        raise GovError(tr("원본 경로는 /폴더/파일 또는 ofs://서비스ID/볼륨/버킷/파일 형식으로 적으세요."))
    return m[0]


def register(atlas, table: str, uris: list) -> bool:
    """테이블이 아직 Atlas 에 없으면 False. 같은 원본을 다시 등록해도 하나만 남는다."""
    guid = next((g for n, g in atlas.find_tables(table + "@", 5) if n == table), None)
    if not guid:
        return False
    uris = sorted({clean(u) for u in uris})
    ent = next(e for e in atlas.entities([guid])["entities"] if e["guid"] == guid)
    cluster = str(ent["attributes"]["qualifiedName"]).rpartition("@")[2]
    paths = []
    for i, u in enumerate(uris):
        path = re.sub(r"^\w+://[^/]+", "", u)
        paths.append({"typeName": "fs_path" if u.startswith("ofs://") else "hdfs_path", "guid": f"-{i + 1}", "attributes": {
            "qualifiedName": f"{u}@{cluster}", "name": path, "path": u, **({} if u.startswith("ofs://") else {"clusterName": cluster})}})
    key = hashlib.sha256("\n".join(uris).encode()).hexdigest()[:12]
    atlas.save_entities([*paths, {"typeName": "Process", "guid": f"-{len(uris) + 1}", "attributes": {
        "qualifiedName": f"{table}{MARK}{key}@{cluster}", "name": f"load {table}",
        "description": "Cloudera Ontology Manager: " + ", ".join(posixpath.basename(u) for u in uris),
        "inputs": [{"typeName": p["typeName"], "guid": p["guid"]} for p in paths],
        "outputs": [{"typeName": ent.get("typeName") or "hive_table", "guid": guid}]}}])
    return True


def sources(atlas, tables: list) -> list:
    """그래프에 그릴 원본 → [{id, uri, table}]"""
    want, found = set(tables), {}
    for db in sorted({t.split(".")[0] for t in tables}):
        for name, guid in atlas.find_processes(db + "."):
            table, mark, _ = name.partition(MARK)
            if mark and table in want:
                found[guid] = table
    links, guids = [], list(found)
    for i in range(0, len(guids), 25):
        for e in atlas.entities(guids[i:i + 25]).get("entities") or []:
            if e.get("status", "ACTIVE") == "ACTIVE":
                links += [(x["guid"], found[e["guid"]]) for x in (e.get("attributes") or {}).get("inputs") or [] if x.get("guid")]
    names, ids = {}, sorted({g for g, _ in links})
    for i in range(0, len(ids), 25):
        for e in atlas.entities(ids[i:i + 25]).get("entities") or []:
            names[e["guid"]] = str((e.get("attributes") or {}).get("path") or (e.get("attributes") or {}).get("name") or "")
    return [{"id": "src:" + names[g], "uri": names[g], "table": t} for g, t in sorted(set(links), key=lambda x: (x[1], names.get(x[0], ""))) if names.get(g)]
