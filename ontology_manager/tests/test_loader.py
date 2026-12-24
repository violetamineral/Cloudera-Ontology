import datetime as dt
import decimal
import http.server
import os
import sys
import threading
from urllib.parse import parse_qs, urlsplit

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

sys.path[:0] = [os.path.dirname(os.path.dirname(os.path.abspath(__file__))), os.path.dirname(os.path.abspath(__file__))]
import fake_cluster  # noqa: E402
import files  # noqa: E402
import hdfs  # noqa: E402
import impala_client  # noqa: E402
import services  # noqa: E402
from config import Settings  # noqa: E402
from ddl import Column, DdlError, TableSpec, build_ddl, normalize_names, parse_ddl  # noqa: E402

D = decimal.Decimal


def write(tmp_path, text, name="a.csv", enc="utf-8"):
    p = tmp_path / name
    p.write_bytes(text.encode(enc))
    return files.open_source(str(p), name)


# ---------------------------------------------------------------- 파일
def test_infer_types(tmp_path):
    s = write(tmp_path, "id,code,amt,rate,d,ts,flag,memo,empty,big\n"
                        '1,00123,"1,234.50",1e3,2024-01-02,2024-01-02 03:04:05,true,"줄\n바꿈",,123456789012345678901\n'
                        "2,00007,5,2.5,2024/02/03,2024-01-02,FALSE,,,1\n")
    p = files.profile(s, [])
    assert p.rows == 2
    assert p.types == ["BIGINT", "STRING", "DECIMAL(18,2)", "DOUBLE", "DATE", "TIMESTAMP", "BOOLEAN", "STRING",
                       "STRING", "DECIMAL(38,0)"]


@pytest.mark.parametrize("enc", ["utf-8", "utf-8-sig", "cp949", "utf-16"])
def test_encodings(tmp_path, enc):
    s = write(tmp_path, "이름;값\n홍길동;1\n", enc=enc)
    assert s.headers == ["이름", "값"] and s.delimiter == ";"
    assert files.profile(s, []).preview == [["홍길동", "1"]]


def test_late_bad_value_changes_type(tmp_path):
    s = write(tmp_path, "a\n" + "1\n" * 200_000 + "x\n")
    assert files.profile(s, []).types == ["STRING"]


def test_duplicate_headers_and_bad_structure(tmp_path):
    s = write(tmp_path, "a,a\n1,x\n")
    assert files.profile(s, []).types == ["BIGINT", "STRING"]
    with pytest.raises(files.FileError):
        files.profile(write(tmp_path, "a,b\n1,2\n1,2,3\n"), [])


def conv(values, t, null_tokens=()):
    out, bad, _ = files.convert_column(pa.array(values), t, list(null_tokens), "")
    return out.to_pylist(), [i for i, b in enumerate(bad.to_pylist()) if b]


def test_strict_conversion():
    assert conv(["1", " +2 ", "3.0", "1,000", "", "x", "99999999999"], "INT") == ([1, 2, 3, 1000, None, None, None], [5, 6])
    assert conv(["1.500", ".5", "-.5", "1.234", "12345678901"], "DECIMAL(10,2)") == (
        [D("1.50"), D("0.50"), D("-0.50"), None, None], [3, 4])
    d = dt.date
    assert conv(["2024-1-5", "20240105", "2024.01.05", "2024-01-05 00:00:00", "2024-02-30", "2024-01-05 10:00"], "DATE") == (
        [d(2024, 1, 5)] * 4 + [None, None], [4, 5])
    t = dt.datetime(2024, 1, 5, 9, 5)
    assert conv(["2024-01-05 9:05", "2024/1/5 09:05:00.0000009", "20240105090500", "2024-01-05T09:05:00Z", "0000-00-00 00:00:00"],
                "TIMESTAMP") == ([t] * 3 + [None, None], [3, 4])
    assert conv(["Y", "0", "maybe"], "BOOLEAN") == ([True, False, None], [2])
    assert conv(["NULL", "a"], "STRING", ["NULL"]) == ([None, "a"], [])
    assert conv([1.0, float("nan"), 1.5], "BIGINT") == ([1, None, None], [2])
    assert conv(["1e400", "1.5"], "DOUBLE") == ([None, 1.5], [0])


def test_parquet_source_roundtrip(tmp_path):
    p = str(tmp_path / "s.parquet")
    pq.write_table(pa.table({
        "ts": pa.array([dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc)], pa.timestamp("ns", "UTC")),
        "far": pa.array([dt.datetime(9999, 12, 31, 23, 59, 59)], pa.timestamp("us")),
        "lst": [[1, 2]], "u": pa.array([2**64 - 1], pa.uint64()),
        "dic": pa.array(["a"]).dictionary_encode(), "tm": pa.array([dt.time(1, 2)])}), p)
    s = files.open_source(p, "s.parquet")
    prof = files.profile(s, [])
    assert prof.has_tz and prof.types == ["TIMESTAMP", "TIMESTAMP", "STRING", "DECIMAL(20,0)", "STRING", "STRING"]
    out = str(tmp_path / "o.parquet")
    r = files.convert(s, [(n, t, i) for i, (n, t) in enumerate(zip(s.headers, prof.types))] + [("x", "INT", None)],
                      out, [], "Asia/Seoul")
    assert r.rows == 1 and not r.error_counts
    assert pq.ParquetFile(out).schema.column(0).physical_type == "INT96"
    row = pq.read_table(out, coerce_int96_timestamp_unit="us").to_pylist()[0]
    assert row["ts"] == dt.datetime(2024, 1, 1, 9) and row["far"] == dt.datetime(9999, 12, 31, 23, 59, 59)
    assert row["lst"] == "[1, 2]" and row["dic"] == "a" and row["x"] is None


def test_xlsx(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    for r in [["id", "일자", "금액"], [1, dt.datetime(2024, 1, 2), 1.5], [2, None, 3], [None] * 3]:
        wb.active.append(r)
    wb.save(tmp_path / "a.xlsx")
    s = files.open_source(str(tmp_path / "a.xlsx"), "a.xlsx")
    p = files.profile(s, [])
    assert p.rows == 2 and p.types == ["BIGINT", "DATE", "DECIMAL(18,1)"]


# ---------------------------------------------------------------- DDL
def test_oracle_ddl():
    s = parse_ddl("""-- 주문
    CREATE TABLE SALES.ORDERS (
      ORDER_ID NUMBER(10) NOT NULL, NAME VARCHAR2(50 CHAR) DEFAULT 'a,b;(', AMT NUMBER(12,2), /* x */ TS TIMESTAMP(6),
      CONSTRAINT PK PRIMARY KEY (ORDER_ID)
    ) TABLESPACE USERS;
    COMMENT ON COLUMN SALES.ORDERS.NAME IS '고객''s 이름';
    CREATE INDEX I ON SALES.ORDERS(NAME);""", "default")
    assert (s.db, s.table) == ("sales", "orders")
    assert [(c.name, c.type) for c in s.columns] == [
        ("order_id", "DECIMAL(10,0)"), ("name", "STRING"), ("amt", "DECIMAL(12,2)"), ("ts", "TIMESTAMP")]
    assert s.columns[1].comment == "고객's 이름"
    out = build_ddl(s)
    assert "STORED BY ICEBERG" in out and "'format-version'='2'" in out and r"고객\'s 이름" in out
    assert any("TABLESPACE" in n for n in s.notes) and any("INDEX" in n for n in s.notes)


def test_impala_ddl_keeps_clauses():
    s = parse_ddl("""CREATE EXTERNAL TABLE IF NOT EXISTS t (id BIGINT COMMENT 'k (1)', ts TIMESTAMP)
      PARTITIONED BY SPEC (DAY(ts), BUCKET(16, id)) COMMENT 'tbl' STORED AS ICEBERG LOCATION 'hdfs://ns1/w/t'
      TBLPROPERTIES ('format-version'='1', 'write.parquet.compression-codec'='zstd')""", "db1")
    out = build_ddl(s)
    assert "PARTITIONED BY SPEC (DAY(`ts`), BUCKET(16, `id`))" in out
    assert "TBLPROPERTIES ('format-version'='2', 'write.parquet.compression-codec'='zstd')" in out
    assert "EXTERNAL" not in out and s.location == "hdfs://ns1/w/t" and s.comment == "tbl"
    assert build_ddl(parse_ddl(out, "db1")) == out


def test_hive_and_mysql_ddl():
    s = parse_ddl("CREATE TABLE a.b (x INT) PARTITIONED BY (dt STRING) STORED AS PARQUET", "d")
    assert s.partitions == ["dt"] and [c.name for c in s.columns] == ["x", "dt"]
    s = parse_ddl("CREATE TABLE `b` (`id` int(11) unsigned NOT NULL AUTO_INCREMENT, `n` varchar(9) COMMENT '이름', "
                  "PRIMARY KEY (`id`)) ENGINE=InnoDB COMMENT='표'", "d")
    assert [(c.type, c.comment) for c in s.columns] == [("BIGINT", ""), ("STRING", "이름")] and s.comment == "표"


@pytest.mark.parametrize("sql", [
    "DROP TABLE x", "CREATE TABLE a AS SELECT 1", "CREATE TABLE a (x ARRAY<INT>)", "CREATE TABLE a (x BLOB)",
    "CREATE TABLE a (x INT); CREATE TABLE b (x INT)", "CREATE TABLE a (x INT, x INT)", "CREATE TABLE a (x INT",
    "CREATE TABLE a (x DECIMAL(50,2))", "CREATE TABLE a (한글 INT)",
    "CREATE TABLE a (x DOUBLE) PARTITIONED BY SPEC (BUCKET(3, x))"])
def test_ddl_rejects(sql):
    with pytest.raises(DdlError):
        parse_ddl(sql, "d")


def test_normalize_names():
    assert normalize_names(["고객명", "Order ID", "order-id", "2024", ""]) == ["col_1", "order_id", "order_id_2", "c_2024", "col_5"]


# ---------------------------------------------------------------- HDFS
def test_paths():
    assert hdfs.check_allowed("/data//in/", ["/data"]) == "/data/in"
    for bad in ["rel", "/a/../b", "/a/*", "/", "/database"]:
        with pytest.raises(hdfs.HdfsError):
            hdfs.check_allowed(bad, ["/data"])
    assert hdfs.safe_filename("../매출 (1월).csv") == "매출_1월_.csv"


def test_webhdfs(tmp_path):
    fs, dirs = {}, []

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass

        def reply(self, code, body=b"{}", **h):
            self.send_response(code)
            for k, v in h.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def handle_any(self):
            u = urlsplit(self.path); q = parse_qs(u.query); p = u.path.replace("/webhdfs/v1", ""); op = q["op"][0]
            if op == "MKDIRS": dirs.append(p); self.reply(200, b'{"boolean":true}')
            elif op == "CREATE" and "data" not in q:
                self.reply(307, Location=f"http://127.0.0.1:{self.server.server_port}{self.path}&data=true")
            elif op == "CREATE":
                assert q["user.name"] == ["me"]
                fs[p] = self.rfile.read(int(self.headers["Content-Length"])); self.reply(201)
            elif op == "GETFILESTATUS": self.reply(200 if p in fs else 404)
            elif op == "DELETE": self.reply(403, b'{"RemoteException":{"message":"Permission denied"}}')
        do_GET = do_PUT = do_DELETE = handle_any

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    c = hdfs.get_hdfs(Settings(webhdfs_url=f"http://127.0.0.1:{srv.server_port}", hdfs_user="me"))
    (tmp_path / "f").write_bytes(b"abc")
    c.mkdirs("/d")
    c.put(str(tmp_path / "f"), "/d/f")
    assert fs["/d/f"] == b"abc" and c.exists("/d/f") and not c.exists("/d/g") and dirs == ["/d"]
    with pytest.raises(hdfs.HdfsError, match="Permission denied"):
        c.delete_dir("/d")
    srv.shutdown()


# ---------------------------------------------------------------- 파이프라인
@pytest.fixture
def cluster(tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", os.environ["PATH"])
    monkeypatch.setenv("FAKE_HDFS_ROOT", "")
    fake_cluster.install(str(tmp_path / "cl"))
    imp = fake_cluster.FakeImpala()
    monkeypatch.setattr(impala_client, "connect", lambda cfg: imp)
    imp.root = tmp_path / "cl" / "fs"
    return imp


def request(tmp_path, **kw):
    s = write(tmp_path, "id,v\n1,a\n2,b\n")
    spec = TableSpec("db", "t", [Column("id", "BIGINT"), Column("v", "STRING")])
    return services.LoadRequest(s, "a.csv", "/data/in", spec, {"id": 0, "v": 1}, **kw)


def left(imp):
    stg = imp.root / "tmp/iceberg_loader/staging"
    return [k for k in imp.tables if k[1].startswith("stg_")], list(stg.iterdir()) if stg.exists() else []


def test_create_append_overwrite(tmp_path, cluster):
    r = services.load(Settings(), request(tmp_path))
    assert (r.file_rows, r.table_rows, r.format_version, r.hdfs_path, r.warnings) == (2, 2, "2", "/data/in/a.csv", [])
    assert (cluster.root / "data/in/a.csv").read_text() == "id,v\n1,a\n2,b\n"
    with pytest.raises(services.LoadError, match="이미"):
        services.load(Settings(), request(tmp_path))
    r = services.load(Settings(), request(tmp_path, mode="append"))
    assert r.table_rows == 4 and r.hdfs_path != "/data/in/a.csv" and r.warnings == []
    assert services.load(Settings(), request(tmp_path, mode="overwrite")).table_rows == 2
    assert left(cluster) == ([], [])


def test_bad_values_touch_nothing(tmp_path, cluster):
    q = request(tmp_path)
    q.spec.columns[1].type = "INT"
    with pytest.raises(services.LoadError) as e:
        services.load(Settings(), q)
    assert e.value.samples[0] == {"데이터 행": 1, "컬럼": "v", "값": "a", "대상 타입": "INT"}
    assert cluster.tables == {} and not (cluster.root / "data").exists()
    q.bad_values = "null"
    assert services.load(Settings(), q).nulled == {"v": 2}


@pytest.mark.parametrize("where", ["CREATE EXTERNAL", "CREATE TABLE", "INSERT"])
def test_failure_cleans_staging(tmp_path, cluster, where):
    cluster.fail_on = where
    with pytest.raises(services.LoadError, match="injected"):
        services.load(Settings(), request(tmp_path))
    assert left(cluster) == ([], [])


def test_cleanup_failure_is_reported(tmp_path, cluster):
    cluster.fail_on = "`stg_"
    with pytest.raises(services.LoadError) as e:
        services.load(Settings(), request(tmp_path))
    assert "지우지 못했습니다" in e.value.warnings[0]


def test_guards(tmp_path, cluster):
    with pytest.raises(services.LoadError):
        services.load(Settings(allowed_dbs=["x"]), request(tmp_path))
    with pytest.raises(hdfs.HdfsError):
        services.load(Settings(allowed_hdfs=["/other"]), request(tmp_path))
    cluster.tables[("db", "t")] = {"rows": [], "cols": [("id", "bigint")], "ver": "1"}
    with pytest.raises(services.LoadError, match="v1"):
        services.load(Settings(), request(tmp_path, mode="append"))


def test_match_columns():
    c = [Column("cust", "STRING", "고객명"), Column("order_id", "INT"), Column("z", "INT")]
    h = ["Order ID", "고객명"]
    assert services.match_columns(c, h, normalize_names(h)) == {"cust": 1, "order_id": 0, "z": None}
    assert services.match_columns(c[:2], ["a", "b"], ["a", "b"]) == {"cust": 0, "order_id": 1}
