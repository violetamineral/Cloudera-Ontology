"""문서 원본 폴더(HDFS, Ozone)의 Ranger 정책을 문서 등급의 역할과 맞춘다. 정책 JSON 을 만들고 비교하는 일만 한다."""
from __future__ import annotations

import copy
from fnmatch import fnmatchcase
from urllib.parse import quote

from governance import GovError, Ranger
from i18n import tr

MARK = "OM docs "                       # 이 앱이 만든 정책 이름의 앞부분
# 앱 계정은 원본을 넣고 옮기고 지울 수 있어야 한다
MINE = {"hdfs": ("read", "write", "execute"), "ozone": ("all", "read", "write", "create", "list", "delete")}
KIND = {"hdfs": ("cm_hdfs", ("read", "execute")), "ozone": ("cm_ozone", ("read", "list"))}


def resource(storage: str, path: str) -> dict:
    def one(v, deep=False):
        return {"values": [v], "isExcludes": False, "isRecursive": deep}
    if storage == "hdfs":
        return {"path": one(path, True)}
    vol, bucket, key = path.strip("/").split("/", 2)
    return {"volume": one(vol), "bucket": one(bucket), "key": one(key, True)}


def policies(r: Ranger, services: dict, storage: str) -> list:
    return r.call("GET", f"/public/v2/api/service/{quote(services[storage])}/policy", params={"pageSize": 5000}) or []


def _res(p: dict) -> dict:
    return {k: (sorted(v.get("values") or []), bool(v.get("isExcludes")), bool(v.get("isRecursive"))) for k, v in (p.get("resources") or {}).items()}


def _covers(p: dict, storage: str, path: str) -> bool:
    """이 정책의 자원이 폴더를 포함하는가 (위쪽 폴더의 하위 포함 정책, 와일드카드)"""
    want = {"hdfs": {"path": path}}.get(storage) or dict(zip(("volume", "bucket", "key"), path.strip("/").split("/", 2)))
    got = p.get("resources") or {}
    if set(got) != set(want):
        return False
    for k, v in want.items():
        hit = any(fnmatchcase(v, x) or fnmatchcase(v + "/x", x) or (got[k].get("isRecursive") and (v + "/").startswith(x.rstrip("/*") + "/")) for x in got[k].get("values") or [])
        if hit == bool(got[k].get("isExcludes")):
            return False
    return True


def _who(items: list, need: str) -> list:
    out = []
    for i in items or []:
        if any(a.get("type") in (need, "all") and a.get("isAllowed", True) for a in i.get("accesses") or []):
            out += [f"{label} {n}" for k, label in (("roles", tr("역할")), ("groups", tr("그룹")), ("users", tr("사용자"))) for n in i.get(k) or []]
    return list(dict.fromkeys(out))


def plan(existing: list, service: str, storage: str, path: str, cls: str, roles: list, me: str = "", only: bool = False) -> dict:
    """→ {action: none|create|update|append, policy, others}. 앱이 만든 정책은 역할을 그대로 맞추고(뺀 역할도 지운다), 남이 만든 같은 폴더의 정책에는 항목만 더한다.
    only: 역할과 앱 계정(me)만 남기고 다른 정책이 연 접근까지 거부한다 (Ranger 의 Deny all other accesses)."""
    acc = KIND[storage][1]
    item = {"accesses": [{"type": a, "isAllowed": True} for a in acc], "users": [], "groups": [], "roles": sorted(roles), "conditions": [], "delegateAdmin": False}
    items_new = [item] + ([{**item, "roles": [], "users": [me], "accesses": [{"type": a, "isAllowed": True} for a in MINE[storage]]}] if me else [])
    want = resource(storage, path)
    old = next((p for p in existing if p.get("policyType", 0) == 0 and _res(p) == _res({"resources": want})), None)
    others = [{"name": p.get("name", ""), "who": who} for p in existing if p is not old and p.get("isEnabled", True) and p.get("policyType", 0) == 0 and _covers(p, storage, path)
              for who in [_who(p.get("policyItems"), "read")] if who]
    if not old:
        return {"action": "create", "others": others, "only": False, "policy": {
            "service": service, "name": f"{MARK}{cls} {path}"[:250], "policyType": 0, "isEnabled": True, "isAuditEnabled": True,
            "description": tr("Cloudera Ontology Manager 에서 생성"), "resources": want, "policyItems": items_new, "denyPolicyItems": [], "allowExceptions": [], "denyExceptions": [], "isDenyAllElse": only}}
    p, items = copy.deepcopy(old), old.get("policyItems") or []

    def same(i):
        return (sorted(i.get("roles") or []) == item["roles"] and not i.get("users") and not i.get("groups") and
                {a["type"] for a in i.get("accesses") or [] if a.get("isAllowed", True)} == set(acc))
    if str(old.get("name", "")).startswith(MARK):
        def norm(x):
            return sorted((sorted(i.get("roles") or []), sorted(i.get("groups") or []), sorted(i.get("users") or []), sorted(a["type"] for a in i.get("accesses") or [] if a.get("isAllowed", True))) for i in x)
        shut = bool(old.get("isDenyAllElse"))
        # 앱 계정을 모르면(화면에 보여 줄 때) 앱 계정 항목은 비교하지 않는다
        now = items if me else [i for i in items if i.get("roles")]
        if (me or not only or len(now) < len(items)) and norm(now) == norm(items_new) and old.get("isEnabled", True) and shut == only:
            return {"action": "none", "policy": p, "others": [] if shut else others, "only": shut}
        p.update(policyItems=items_new, isEnabled=True, isDenyAllElse=only)
        return {"action": "update", "policy": p, "others": [] if shut else others, "only": shut}
    extra = [w for w in _who(items, "read") if w not in [f"{tr('역할')} {n}" for n in roles]]
    if extra:
        others.insert(0, {"name": old.get("name", ""), "who": extra})
    if any(same(i) for i in items):
        return {"action": "none", "policy": p, "others": others, "only": False}
    p["policyItems"] = [*items, item]
    return {"action": "append", "policy": p, "others": others, "only": False}


def put(r: Ranger, got: dict) -> None:
    if got["action"] == "none":
        return
    p = got["policy"]
    if got["action"] == "create":
        r.call("POST", "/public/v2/api/policy", body=p)
    else:
        r.call("PUT", f"/public/v2/api/policy/{int(p['id'])}", body=p)


def sync(r: Ranger, services: dict, storage: str, path: str, cls: str, roles: list, me: str, only: bool) -> str:
    if only and not me:
        raise GovError(tr("앱이 쓰는 저장소 계정을 알 수 없어 다른 접근을 막는 정책을 만들지 않았습니다."))
    if not roles:
        raise GovError(tr("{0} 등급에 연결된 역할이 없습니다.", cls))
    got = plan(policies(r, services, storage), services[storage], storage, path, cls, roles, me, only)
    put(r, got)
    return got["action"]
