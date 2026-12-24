import pytest

import bulk
import files
from bulk import Options
from config import Settings
from test_bulk import entry, prepare, rows
from test_loader import cluster  # noqa: F401 (fixture)


def src(tmp_path, text, name="a.json", enc="utf-8"):
    e = entry(tmp_path, name, text, enc)
    return files.open_source(e.local, e.name)


def prof(tmp_path, text, name="a.json", enc="utf-8"):
    s = src(tmp_path, text, name, enc)
    p = files.profile(s, ["NULL"])
    return s.headers, p.types, p.preview


def test_types_follow_json(tmp_path):
    h, t, v = prof(tmp_path, '[{"id": 1, "code": "12345", "amt": 10.50, "ok": true, "d": "2024-01-01", "x": {"k": [1, "한"]}},'
                             ' {"id": 2, "at": "2024-01-01T10:00:00", "amt": null}]')
    assert dict(zip(h, t)) == {"id": "BIGINT", "code": "STRING", "amt": "DECIMAL(18,2)", "ok": "BOOLEAN", "d": "DATE",
                               "x": "STRING", "at": "TIMESTAMP"}
    assert v[0] == ["1", "12345", "10.50", "true", "2024-01-01", '{"k": [1, "한"]}', None]


@pytest.mark.parametrize("name,text", [
    ("a.jsonl", '{"a": 1}\n\n{"a": 2}\n'), ("a.ndjson", '{"a": 1}\n{"a": 2}'), ("a.json", '{"a": 1}\n{"a": 2}'),
    ("a.json", '\ufeff[{"a": 1}, {"a": 2}]'), ("a.json", '{"response": {"total": 2, "items": {"item": [{"a": 1}, {"a": 2}]}}}')])
def test_layouts(tmp_path, name, text):
    assert prof(tmp_path, text, name) == (["a"], ["BIGINT"], [["1"], ["2"]])


def test_encoding_and_buffer(tmp_path, monkeypatch):
    assert prof(tmp_path, '[{"이름": "홍길동"}]', enc="cp949")[2] == [["홍길동"]]
    big = "가" * (3 << 20)
    assert prof(tmp_path, '[{"a": "%s"}, {"a": "b"}]' % big)[2] == [[big], ["b"]]
    monkeypatch.setattr(files, "JSON_MAX_ITEM", 1 << 20)
    with pytest.raises(files.FileError, match="너무 큽니다"):
        src(tmp_path, '[{"a": "%s"}]' % big)


@pytest.mark.parametrize("text,want", [
    ("[1, 2]", "객체"), ("[]", "행이 없습니다"), ('[{"a": 1}, {"a": }]', "2번째"), ('[{"a": 1}', "닫히지"),
    ('[{"a": 1} {"a": 2}]', "쉼표"), ('{"x": [{"a": 1}], "y": [{"a": 1}]}', "여러 개")])
def test_bad_files(tmp_path, text, want):
    with pytest.raises(files.FileError, match=want):
        src(tmp_path, text)


def test_bulk_json_to_iceberg_v2(tmp_path, cluster):  # noqa: F811
    (tmp_path / "x").mkdir()
    es = [entry(tmp_path / "x", "s.sql", "CREATE TABLE ORDERS (ID NUMBER(10), AMT NUMBER(12,2), MEMO VARCHAR2(20))"),
          entry(tmp_path / "x", "orders_1.json", '[{"id": 1, "amt": 10.5, "memo": "가"}, {"memo": null, "id": "2"}]'),
          entry(tmp_path / "x", "orders_2.jsonl", '{"amt": 3, "id": 3}\n'),
          entry(tmp_path / "x", "users.json", '{"total": 1, "data": [{"id": 7, "tags": ["a", "b"]}]}')]
    opt = Options("db", folder="/d", has_header=False)
    plans = prepare(Settings(), es, opt)
    assert [(p.table, len(p.parts), p.error) for p in plans] == [("orders", 2, ""), ("users", 1, "")]
    assert any("'data' 목록" in n for n in plans[1].notes)
    res = bulk.run(Settings(), es, plans, opt)
    assert [r.status for r in res] == ["완료", "완료"], [r.message for r in res]
    assert [r["id"] for r in rows(cluster, "orders")] == [1, 2, 3] and rows(cluster, "orders")[0]["memo"] == "가"
    assert rows(cluster, "users")[0]["tags"] == '["a", "b"]'
    ddl = [s for s in res[1].report.sql if "`users`" in s and s.startswith("CREATE TABLE")][0]
    assert "STORED" in ddl and "ICEBERG" in ddl and "'format-version'='2'" in ddl.replace(" ", "")
