"""원본 파일 → 테이블 리니지."""
import pytest

import fake_gov
import governance
import origins
from test_app import load_all, web  # noqa: F401
from test_loader import cluster  # noqa: F401


def test_load_records_sources(web, monkeypatch):  # noqa: F811
    import app as A
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    real, now = A.record_sources, []
    monkeypatch.setattr(A, "record_sources", lambda *a: real(*a[:4], 0) if len(a) > 3 else real(*a))
    w = web("works", {})["id"]
    r = load_all(web, w)["results"]
    assert all(any("다시 시도" in x for x in t["report"]["warnings"]) for t in r)       # 로그인 전이라 나중으로 미룬다
    assert sorted(web(f"works/{w}")["sources"]) == ["db.customers", "db.orders"] and not web.gov.extra
    web("login", {"token": fake_gov.jwt("me")})
    for now in range(2):                                    # 두 번 열어도 하나만 남는다
        d = web("graph", {"work": w})
        got = {(e["from"].rsplit("/", 1)[1], e["to"]) for e in d["edges"] if e["kind"] == "lineage"}
        assert got == {("customers.csv", "db.customers"), ("orders_1.csv", "db.orders"), ("orders_2.csv", "db.orders")}
        assert len(d["sources"]) == 3 and len([x for x in web.gov.extra.values() if x["typeName"] == "Process"]) == 2
    assert not web(f"works/{w}")["sources"]


def test_connect_existing(web):  # noqa: F811
    w = web("works", {})["id"]
    load_all(web, w)
    web("login", {"token": fake_gov.jwt("me")})
    web("graph/source", {"table": "db.orders", "path": "/d/1/none.csv"}, code=400)
    web("graph/source", {"table": "db.none", "path": "/d/1/customers.csv"}, code=400)
    web("graph/source", {"table": "db.orders", "path": "/d/1/customers.csv"})
    assert ("src:/d/1/customers.csv", "db.orders") in {(e["from"], e["to"]) for e in web("graph", {"db": "db"})["edges"]}


def test_paths():
    assert origins.clean(" /a/b.csv ") == "/a/b.csv" and origins.clean("ofs://o3/v/b/f.csv") == "ofs://o3/v/b/f.csv"
    for bad in ("", "a.csv", "/", "/a/../b", "http://x/a", "/a b", "/a@b"):
        with pytest.raises(governance.GovError):
            origins.clean(bad)
