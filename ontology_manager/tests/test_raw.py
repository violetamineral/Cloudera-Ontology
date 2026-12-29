"""문서 원본을 HDFS, Ozone 에 보관하는 기능"""
import os
import stat

import pytest

import fake_gov
import originals as O
from test_app import cluster, web  # noqa: F401
from test_docs import PLAN, all_docs, docs, docx  # noqa: F401

DIR = "/data/unstructured"


@pytest.fixture(autouse=True)
def signed_in(web):  # noqa: F811
    web("login", {"token": fake_gov.jwt("me")})


def files(sub=""):
    root = os.environ["FAKE_HDFS_ROOT"] + sub
    return {os.path.relpath(os.path.join(d, f), root): open(os.path.join(d, f), "rb").read() for d, _, fs in os.walk(root) for f in fs}


def test_original_goes_to_level_folder_and_follows_level(docs):  # noqa: F811
    body = docx(PLAN)
    r = docs.put({"점검 지침[1].docx": body}, raw="hdfs", raw_dir=DIR)["results"][0]
    p = DIR + "/기밀/docs_t/점검_지침_1_.docx"
    assert r["status"] == "완료" and r["raw"] == p and files() == {p[1:]: body}
    assert stat.S_IMODE(os.stat(os.environ["FAKE_HDFS_ROOT"] + DIR + "/기밀").st_mode) == 0o700
    text = [d for d in docs.os.docs["docs_t"].values()]
    assert {d["source_uri"] for d in text} == {p}
    row = docs("docs")["docs"][0]
    assert row["raw"] == p
    assert docs("docs/access", {"ids": [row["id"]], "classification": "공개"})["results"][0]["status"] == "완료"
    q = p.replace("기밀", "공개")
    assert files() == {q[1:]: body} and docs("docs")["docs"][0]["raw"] == q
    assert {d["source_uri"] for d in docs.os.docs["docs_t"].values()} == {q}


def test_replace_and_no_foreign_overwrite(docs):  # noqa: F811
    docs.put({"a.txt": "처음".encode()}, raw="hdfs", raw_dir=DIR)
    docs.put({"a.txt": "둘째".encode()}, raw="hdfs", raw_dir=DIR)
    assert files() == {"data/unstructured/기밀/docs_t/a.txt": "둘째".encode()}
    docs.put({"a.txt": "셋째".encode()}, cls="공개", raw="hdfs", raw_dir=DIR)       # 등급을 바꿔 다시 넣으면 예전 등급 폴더에 남지 않는다
    assert files() == {"data/unstructured/공개/docs_t/a.txt": "셋째".encode()}
    mine = os.environ["FAKE_HDFS_ROOT"] + DIR + "/공개/docs_t/b.txt"
    open(mine, "w").write("남의 파일")
    r = docs.put({"b.txt": "넷째".encode()}, cls="공개", raw="hdfs", raw_dir=DIR)["results"][0]
    assert open(mine).read() == "남의 파일" and r["raw"].startswith(DIR + "/공개/docs_t/b_")
    r = docs.put({"a.txt": "다섯째".encode()}, cls="공개")["results"][0]
    assert not r["raw"] and "남아" in r["notes"][-1]


def test_failure_leaves_no_original(docs):  # noqa: F811
    docs.put({"a.txt": "처음".encode()}, raw="hdfs", raw_dir=DIR)
    docs.os.fail_ids = lambda op, i: op == "index"
    assert docs.put({"a.txt": "둘째".encode()}, raw="hdfs", raw_dir=DIR)["results"][0]["status"] == "실패"
    assert files() == {"data/unstructured/기밀/docs_t/a.txt": "처음".encode()}
    docs.os.fail_ids = lambda op, i: False
    n = len(all_docs(docs.os))
    docs("settings", {"ozone": {"service": "svc"}})
    os.makedirs(os.environ["FAKE_HDFS_ROOT"] + "/ofs")
    r = docs.put({"c.txt": "본문".encode()}, raw="ozone", raw_dir="/v/b/raw")                    # 버킷이 없다
    assert "버킷" in r["error"] and len(all_docs(docs.os)) == n


def test_ozone_and_delete(docs):  # noqa: F811
    docs("settings", {"ozone": {"service": "svc"}})
    os.makedirs(os.environ["FAKE_HDFS_ROOT"] + "/ofs/v/b")
    r = docs.put({"c.txt": "본문".encode()}, raw="ozone", raw_dir="/v/b/raw")["results"][0]
    assert r["raw"] == "ofs://svc/v/b/raw/기밀/docs_t/c.txt" and list(files("/ofs")) == ["v/b/raw/기밀/docs_t/c.txt"]
    assert "남아" in docs("docs/delete", {"ids": [docs("docs")["docs"][0]["id"]]})["results"][0]["notes"][0] and files("/ofs")
    docs.put({"d.txt": "본문".encode()}, raw="ozone", raw_dir="/v/b/raw")
    docs("docs/delete", {"ids": [docs("docs")["docs"][0]["id"]], "raw": True})
    assert list(files("/ofs")) == ["v/b/raw/기밀/docs_t/c.txt"]


def test_bad_folder_and_missing_token_stop_first(docs):  # noqa: F811
    for bad in ("", "/", "data/x", "/a/../b"):
        docs.put({"a.txt": "본문".encode()}, code=400, raw="hdfs", raw_dir=bad)
    docs("secret", {"key": "docs:embed_token", "value": ""})
    r = docs.put({"a.txt": "본문".encode()}, raw="hdfs", raw_dir=DIR)
    assert "토큰" in r["error"] and not files()


def test_check_explains_why(docs):  # noqa: F811
    r = docs("docs/check", {})
    assert r["user"] == "os" and r["ranger"] is False
    docs.os.plugins = {"ranger-opensearch-plugin"}
    assert docs("docs/check", {})["ranger"] is True


def who(g):
    """{폴더: 읽을 수 있는 역할} (앱이 만든 정책)"""
    out = {}
    for p in g.files:
        r = p["resources"]
        path = r["path"]["values"][0] if "path" in r else "/".join(["", *(r[k]["values"][0] for k in ("volume", "bucket", "key"))])
        out[path] = sorted(x for i in p["policyItems"] for x in i["roles"])
    return out


def test_policy_is_set_before_the_file_and_follows_roles(docs):  # noqa: F811
    docs.put({"a.txt": "본문".encode()}, raw="hdfs", raw_dir=DIR)
    assert who(docs.gov) == {DIR + "/기밀": ["doc_secret"]}
    p = docs.gov.files[0]
    assert p["isDenyAllElse"] and p["policyItems"][1]["users"] == ["appsvc"] and "write" in [a["type"] for a in p["policyItems"][1]["accesses"]]
    assert p["resources"]["path"]["isRecursive"] and [a["type"] for a in p["policyItems"][0]["accesses"]] == ["read", "execute"]
    docs("docs/classes", {"classes": [{"name": "공개", "roles": ["doc_public"]}, {"name": "기밀", "roles": ["ceo"]}, {"name": "미정", "roles": []}]})
    v = docs("docs/raw")
    assert v["place"] == {"storage": "hdfs", "folder": DIR, "only": True} and {r["cls"]: r["action"] for r in v["rows"]} == {"공개": "create", "기밀": "update", "미정": "norole"}
    assert [r["status"] for r in docs("docs/raw/sync", {})["results"]] == ["완료", "완료"]
    assert who(docs.gov) == {DIR + "/기밀": ["ceo"], DIR + "/공개": ["doc_public"]}          # 뺀 역할은 정책에서도 빠진다
    assert {r["action"] for r in docs("docs/raw")["rows"]} == {"none", "norole"}
    docs("docs/raw", {"raw": "hdfs", "raw_dir": DIR, "only": False})
    assert {r["action"] for r in docs("docs/raw")["rows"]} == {"update", "norole"}
    docs("docs/raw/sync", {})
    assert not any(p["isDenyAllElse"] for p in docs.gov.files) and {r["action"] for r in docs("docs/raw")["rows"]} == {"none", "norole"}


def test_changing_level_opens_target_policy_first(docs):  # noqa: F811
    docs.put({"a.txt": "본문".encode()}, raw="hdfs", raw_dir=DIR)
    rid = docs("docs")["docs"][0]["id"]
    docs.gov.deny_files = True
    r = docs("docs/access", {"ids": [rid], "classification": "공개"})["results"][0]
    assert r["status"] == "실패" and list(files()) == ["data/unstructured/기밀/docs_t/a.txt"]
    docs.gov.deny_files = False
    assert docs("docs/access", {"ids": [rid], "classification": "공개"})["results"][0]["status"] == "완료"
    assert who(docs.gov)[DIR + "/공개"] == ["doc_public"] and list(files()) == ["data/unstructured/공개/docs_t/a.txt"]


def test_no_original_when_policy_fails_but_optional(docs):  # noqa: F811
    docs.gov.deny_files = True
    r = docs.put({"a.txt": "본문".encode()}, raw="hdfs", raw_dir=DIR)
    assert r.get("error") and not files() and not all_docs(docs.os)
    assert docs.put({"a.txt": "본문".encode()}, raw="hdfs", raw_dir=DIR, raw_sync=False)["results"][0]["status"] == "완료" and not docs.gov.files


def test_foreign_policies_are_kept_and_reported():
    path = "/data/u/기밀"
    mine = {"id": 1, "name": "team", "policyType": 0, "resources": O.resource("hdfs", path), "policyItems": [{"groups": ["g"], "accesses": [{"type": "read", "isAllowed": True}]}]}
    wide = {"id": 2, "name": "all - path", "resources": {"path": {"values": ["/*"], "isRecursive": True}}, "policyItems": [{"users": ["hdfs"], "accesses": [{"type": "read", "isAllowed": True}]}]}
    up = {"id": 3, "name": "data", "resources": {"path": {"values": ["/data"], "isRecursive": True}}, "policyItems": [{"groups": ["public"], "accesses": [{"type": "read", "isAllowed": True}]}]}
    other = {"id": 4, "name": "no", "resources": {"path": {"values": ["/data/uu"], "isRecursive": True}}, "policyItems": up["policyItems"]}
    got = O.plan([mine, wide, up, other], "cm_hdfs", "hdfs", path, "기밀", ["r"])
    assert got["action"] == "append" and got["policy"]["policyItems"][0] == mine["policyItems"][0] and len(got["policy"]["policyItems"]) == 2 and len(mine["policyItems"]) == 1
    assert [o["name"] for o in got["others"]] == ["team", "all - path", "data"]
    oz = {"id": 5, "name": "all - volume, bucket, key", "resources": {k: {"values": ["*"]} for k in ("volume", "bucket", "key")}, "policyItems": up["policyItems"]}
    got = O.plan([oz], "cm_ozone", "ozone", "/v/b/raw/기밀", "기밀", ["r"])
    assert got["action"] == "create" and got["others"][0]["name"].startswith("all") and got["policy"]["resources"]["key"] == {"values": ["raw/기밀"], "isExcludes": False, "isRecursive": True}


def test_app_never_locks_itself_out():
    with pytest.raises(O.GovError):
        O.sync(None, {}, "hdfs", "/a/b", "기밀", ["r"], "", True)
    made = O.plan([], "s", "hdfs", "/a/b", "기밀", ["r"], "app", True)["policy"] | {"id": 1}
    assert O.plan([made], "s", "hdfs", "/a/b", "기밀", ["r"], "app", True)["action"] == O.plan([made], "s", "hdfs", "/a/b", "기밀", ["r"], "", True)["action"] == "none"
    made["policyItems"].pop()                   # 누군가 앱 계정을 뺐으면 다시 맞춰야 한다
    assert O.plan([made], "s", "hdfs", "/a/b", "기밀", ["r"], "", True)["action"] == "update"


def test_browse_and_create_folder(docs):  # noqa: F811
    os.makedirs(os.environ["FAKE_HDFS_ROOT"] + "/data/a b")
    assert docs("docs/dirs", {"storage": "hdfs"})["dirs"] == ["data"]
    r = docs("docs/dirs", {"storage": "hdfs", "path": "/data", "make": "비정형"})
    assert r["path"] == "/data/비정형" and r["dirs"] == [] and docs("docs/dirs", {"path": "/data"})["dirs"] == ["a b", "비정형"]
    for bad in ("비정형", "x/y", "..", "a*"):
        docs("docs/dirs", {"storage": "hdfs", "path": "/data", "make": bad}, 400)
    docs("settings", {"ozone": {"service": "svc"}})
    os.makedirs(os.environ["FAKE_HDFS_ROOT"] + "/ofs/v/b")
    assert docs("docs/dirs", {"storage": "ozone"})["dirs"] == ["v"]
    docs("docs/dirs", {"storage": "ozone", "path": "/v", "make": "newbucket"}, 400)
    assert docs("docs/dirs", {"storage": "ozone", "path": "/v/b", "make": "raw"})["depth"] == 3
    docs("docs/raw", {"raw": "ozone", "raw_dir": "/v/b/raw"})
    docs("docs/raw/sync", {})
    assert who(docs.gov) == {"/v/b/raw/공개": ["doc_public"], "/v/b/raw/기밀": ["doc_secret"]}


def test_raw_admin_only(docs):  # noqa: F811
    other = docs.new("kim")
    for p, b in (("docs/dirs", {}), ("docs/raw", None), ("docs/raw", {}), ("docs/raw/sync", {})):
        assert other.raw(p, b).status_code == 403, p


def test_ls_without_group():
    from hdfs import LS
    for line, want in (("drwxrwxrwx   - prashant.singh          0 2023-11-09 11:52 ofs://o3service1/lake", ("d", "prashant.singh", "0", "ofs://o3service1/lake")),
                       ("drwxr-xr-x   - soheepark soheepark          0 2025-06-16 23:35 /user/soheepark/a b", ("d", "soheepark", "0", "/user/soheepark/a b")),
                       ("-rw-r--r--   3 me domain users         12 2025-06-16 23:35 /x/2024-01-01 10:00 r.txt", ("-", "me", "12", "/x/2024-01-01 10:00 r.txt")),
                       ("drwxrwxrwt+  - hdfs supergroup          0 2026-12-29 06:04 /tmp", ("d", "hdfs", "0", "/tmp"))):
        m = LS.fullmatch(line)
        assert m and (m[1], m[2], m[3], m[6]) == want
    assert not LS.fullmatch("Found 4 items")
