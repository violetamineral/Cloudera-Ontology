import json
import os

import pytest

import bulk
import hdfs
import settings_store as store
from bulk import Entry, Options
from config import Settings, detect_ozone_service
from test_loader import cluster  # noqa: F401  (fixture)

DDL = """-- 원본: Oracle
DROP TABLE SRC.ORDERS;
CREATE TABLE SRC.ORDERS (ID NUMBER(10) NOT NULL, AMT NUMBER(12,2), MEMO VARCHAR2(20)) TABLESPACE X
/
COMMENT ON COLUMN SRC.ORDERS.MEMO IS '메모; 비고';
CREATE TABLE SRC.CUSTOMERS (ID NUMBER(10), NAME VARCHAR2(50)) LOCATION '/old/place';
CREATE TABLE SRC.EMPTY_T (A INT)
GO
"""


def entry(tmp_path, name, text, enc="utf-8"):
    p = tmp_path / f"in_{len(list(tmp_path.iterdir()))}"
    p.write_bytes(text.encode(enc))
    return Entry(name, str(p), p.stat().st_size)


def sample(tmp_path):
    return [entry(tmp_path, "schema.sql", DDL, "cp949"),
            entry(tmp_path, "orders_part1.csv", "id,amt,memo\n1,10.5,a\n2,3,b\n"),
            entry(tmp_path, "orders_part2.csv", "memo,id,amt\nc,3,7\n"),
            entry(tmp_path, "customers.csv", "ID,NAME\n1,홍길동\n", "cp949"),
            entry(tmp_path, "extra.csv", "k,v\n1,2024-01-01\n")]


def prepare(cfg, entries, opt):
    ddls = [i for e in entries if e.is_ddl for i in bulk.split_ddl(bulk.read_sql(e.local), e.name)[0]]
    names = [d.table for d in ddls]
    data = [(e, bulk.guess_table(e.name, names)) for e in entries if not e.is_ddl]
    return bulk.make_plans(cfg, ddls, data, opt)


def rows(imp, t):
    return imp.tables[("db", t)]["rows"]


def test_split_ddl():
    items, ignored = bulk.split_ddl(DDL, "s.sql")
    assert [i.table for i in items] == ["orders", "customers", "empty_t"]
    assert "비고" in items[0].sql and "비고" not in items[1].sql and ignored == ["DROP TABLE SRC.ORDERS"]


def test_guess_table():
    t = ["orders", "order", "tb_cust"]
    for n, want in {"orders.csv": "orders", "SALES.ORDERS.csv": "orders", "orders_20240101.csv": "orders",
                    "orders-part-02.parquet": "orders", "ORDER.csv": "order", "tb_cust1.csv": "tb_cust",
                    "orders_items.csv": "orders_items", "new file.csv": "new_file"}.items():
        assert bulk.guess_table(n, t) == want, n
    assert bulk.guess_table("매출.csv", t, 3) == "table_3"


@pytest.mark.parametrize("storage,folder,root", [
    ("hdfs", "/data/bulk", "data/bulk"), ("ozone", "/vol/bkt/bulk", "ofs/vol/bkt/bulk"),
    ("ozone", "ofs://svc/vol/bkt/bulk", "ofs/vol/bkt/bulk")])
def test_bulk_end_to_end(tmp_path, cluster, storage, folder, root):  # noqa: F811
    (cluster.root / "ofs/vol/bkt").mkdir(parents=True)
    cfg, opt = Settings(ozone_service="svc"), Options("db", storage, folder)
    (tmp_path / "x").mkdir()
    es = sample(tmp_path / "x")
    plans = prepare(cfg, es, opt)
    assert [(p.table, len(p.parts), p.error) for p in plans] == [
        ("orders", 2, ""), ("customers", 1, ""), ("empty_t", 0, ""), ("extra", 1, "")]
    res = bulk.run(cfg, es, plans, opt)
    assert [(r.table, r.status) for r in res] == [(p.table, "완료") for p in plans], [r.message for r in res]
    assert [r["memo"] for r in rows(cluster, "orders")] == ["a", "b", "c"]
    assert [r["id"] for r in rows(cluster, "orders")] == [1, 2, 3]
    assert rows(cluster, "customers")[0]["name"] == "홍길동" and rows(cluster, "empty_t") == []
    assert sorted(p.name for p in (cluster.root / root).iterdir()) == sorted(e.name for e in es)
    assert res[0].report.file_rows == res[0].report.table_rows == 3 and res[0].report.warnings == []
    assert not [k for k in cluster.tables if k[1].startswith("stg_")]
    ext = [s for s in cluster.log if s.startswith("CREATE EXTERNAL")]
    assert all(("LOCATION 'ofs://svc/vol/bkt/iceberg_loader_staging/" in s) == (storage == "ozone") for s in ext)
    stg = cluster.root / ("ofs/vol/bkt/iceberg_loader_staging" if storage == "ozone" else "tmp/iceberg_loader/staging")
    assert list(stg.iterdir()) == []
    # 원본은 파일마다가 아니라 한 번에 올린다
    calls = (cluster.root.parent / "calls.log").read_text().splitlines()
    assert sum("-put" in c and "schema.sql" in c and "extra.csv" in c for c in calls) == 1


def test_existing_policies(tmp_path, cluster):  # noqa: F811
    (tmp_path / "x").mkdir()
    es, cfg = sample(tmp_path / "x"), Settings()

    def go(policy):
        opt = Options("db", folder="/d", exists=policy)
        return bulk.run(cfg, es, prepare(cfg, es, opt), opt)
    go("skip")
    assert {r.status for r in go("skip")} == {"건너뜀"} and len(rows(cluster, "orders")) == 3
    assert go("append")[0].status == "완료" and len(rows(cluster, "orders")) == 6
    assert go("overwrite")[0].status == "완료" and len(rows(cluster, "orders")) == 3


def test_one_failure_does_not_stop_others(tmp_path, cluster):  # noqa: F811
    (tmp_path / "x").mkdir()
    es = sample(tmp_path / "x")
    es[1] = entry(tmp_path / "x", "orders_part1.csv", "id,amt,memo\nabc,1,a\n")
    opt = Options("db", folder="/d")
    res = bulk.run(Settings(), es, prepare(Settings(), es, opt), opt)
    assert [r.status for r in res] == ["실패", "완료", "완료", "완료"]
    assert res[0].error.samples[0]["파일"] == "orders_part1.csv" and ("db", "orders") not in cluster.tables
    opt = Options("db", folder="/d", exists="append", stop_on_error=True)
    assert [r.status for r in bulk.run(Settings(), es, prepare(Settings(), es, opt), opt)] == ["실패"] + ["미실행"] * 3


def test_plan_errors(tmp_path):
    a, b = entry(tmp_path, "a.csv", "x,y\n1,2\n"), entry(tmp_path, "b.csv", "x,z\n1,2\n")
    opt = Options("db")
    assert "다릅니다" in bulk.make_plans(Settings(), [], [(a, "t"), (b, "t")], opt)[0].error
    d = bulk.split_ddl("CREATE TABLE t (p INT, q INT, r INT); CREATE TABLE u (x INT); CREATE TABLE u (x INT)", "f")[0]
    ps = {p.table: p.error for p in bulk.make_plans(Settings(), d, [(a, "t")], opt)}
    assert "맞는 컬럼이 없" in ps["t"] and "2개" in ps["u"]
    with pytest.raises(bulk.LoadError):
        bulk.run(Settings(), [a], bulk.make_plans(Settings(), d, [(a, "t")], opt), opt)
    assert bulk.make_plans(Settings(), [], [(a, "")], opt)[0].error


def test_infer_merges_types(tmp_path):
    a, b = entry(tmp_path, "a.csv", "x,y,z\n1,1.5,q\n"), entry(tmp_path, "b.csv", "x,y,z\n99999,abc,\n")
    p = bulk.make_plans(Settings(), [], [(a, "t"), (b, "t")], Options("db"))[0]
    assert [c.type for c in p.spec.columns] == ["BIGINT", "STRING", "STRING"]


def test_missing_db_uploads_nothing(tmp_path, cluster):  # noqa: F811
    e = entry(tmp_path, "a.csv", "x\n1\n")
    opt = Options("newdb", folder="/d")
    with pytest.raises(bulk.LoadError, match="데이터베이스가 없습니다"):
        bulk.run(Settings(), [e], prepare(Settings(), [e], opt), opt)
    assert not (cluster.root / "d").exists()
    opt.create_db = True
    assert bulk.run(Settings(), [e], prepare(Settings(), [e], opt), opt)[0].status == "완료"


def test_remote_files_and_name_conflicts(tmp_path, cluster):  # noqa: F811
    (cluster.root / "in").mkdir()
    (cluster.root / "in/a.csv").write_text("x\n1\n")
    s = hdfs.get_store(Settings())
    s.get("/in/a.csv", str(tmp_path / "local"))
    e = Entry("a.csv", str(tmp_path / "local"), 4, "/in/a.csv")
    opt = Options("db", folder="/in")
    r = bulk.run(Settings(), [e], prepare(Settings(), [e], opt), opt)[0]
    assert r.status == "완료" and r.report.hdfs_path == "/in/a.csv" and len(list((cluster.root / "in").iterdir())) == 1
    es = [entry(tmp_path, "a.csv", "x\n1\n"), entry(tmp_path, "a.csv", "x\n2\n")]
    done = bulk.upload_all(s, es, "/in", "rename")
    assert len(set(done.values())) == 2 and len(list((cluster.root / "in").iterdir())) == 3


def test_ozone_guards(tmp_path, cluster):  # noqa: F811
    cfg = Settings(ozone_service="svc", allowed_ozone=["/vol/bkt"])
    for bad in ["/vol/bkt", "/vol/other/x", "ofs://else/vol/bkt/x"]:
        with pytest.raises(hdfs.HdfsError):
            hdfs.check_folder(cfg, "ozone", bad)
    (cluster.root / "ofs").mkdir()
    with pytest.raises(hdfs.HdfsError, match="버킷이 없습니다"):
        bulk.upload_all(hdfs.get_store(cfg, "ozone"), [entry(tmp_path, "a.csv", "x\n")], "/vol/bkt/x", "rename")
    assert hdfs.check_location(cfg, "ofs://svc/vol/bkt/t") == "ofs://svc/vol/bkt/t"
    with pytest.raises(hdfs.HdfsError):
        hdfs.get_store(Settings(), "ozone")


def test_detect_ozone(tmp_path, monkeypatch):
    (tmp_path / "ozone-site.xml").write_text("<configuration><property><name>ozone.om.service.ids</name>"
                                             "<value>o3a,o3b</value></property></configuration>")
    monkeypatch.setenv("OZONE_CONF_DIR", str(tmp_path))
    assert detect_ozone_service() == "o3a"


def test_settings(tmp_path):
    env = Settings(impala_host="h1", impala_password="pw", webhdfs_url="http://a", hdfs_password="hp")
    path = str(tmp_path / "s" / "settings.json")
    data = store.load(env, path)
    assert store.effective(env, data) == env
    data["impala"] += [{"name": "vw", "kind": "cml"},
                       {"name": "other", "kind": "direct", "host": "evil", "port": 21050, "auth": "LDAP", "user": "u"}]
    data["hdfs"]["webhdfs_url"] = "http://evil"
    data["ozone"]["service"] = "svc"
    store.save(data, path)
    assert oct(os.stat(path).st_mode)[-3:] == "600" and "pw" not in json.dumps(json.load(open(path)))
    data = store.load(env, path)
    got = store.effective(env, data, "other")
    # 환경변수의 비밀번호는 화면에서 바꾼 서버로 보내지 않는다
    assert (got.impala_host, got.impala_password, got.hdfs_password, got.ozone_service) == ("evil", "", "", "svc")
    assert store.effective(env, data, "other", {"impala:other": "x"}).impala_password == "x"
    assert store.effective(env, data, "vw").impala_connection == "vw"
