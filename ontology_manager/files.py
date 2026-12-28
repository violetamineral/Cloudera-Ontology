"""정형 파일 읽기 · 타입 추론 · 대상 테이블 타입으로의 엄격한 변환 (배치 단위 처리)."""
from __future__ import annotations

import contextlib
import csv
import datetime as dt
import functools
import itertools
import json
import os
import re
from dataclasses import dataclass, field
from decimal import Decimal

import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from i18n import tr

JSON_EXTENSIONS = ["json", "jsonl", "ndjson"]
EXTENSIONS = ["csv", "tsv", "txt", *JSON_EXTENSIONS, "parquet", "xlsx"]
XLSX_BATCH = 20_000
JSON_MAX_ITEM = 100 << 20
MAX_SAMPLES = 20


class FileError(ValueError):
    pass


@dataclass
class Source:
    path: str
    kind: str                      # csv | parquet | xlsx | json
    encoding: str = "utf-8"
    delimiter: str = ","
    has_header: bool = True
    sheet: str = ""
    headers: list = field(default_factory=list)
    records: tuple = ()  # json: 행 목록이 들어 있는 키의 경로
    text: frozenset = frozenset()  # json: 문자열 값이 있는 컬럼 위치


@dataclass
class Profile:
    rows: int
    types: list                    # 추론한 Impala 타입
    preview: list                  # 앞쪽 몇 행 (list[list])
    has_tz: bool = False


@dataclass
class ConvertResult:
    rows: int
    error_counts: dict             # {컬럼명: 실패 건수}
    samples: list                  # [{"행":, "컬럼":, "값":, "대상 타입":}]


# ---------------------------------------------------------------- 열기
def detect_encoding(path: str) -> str:
    import codecs
    with open(path, "rb") as f:
        head = f.read(4)
    if head[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "utf-16"
    for enc in ("utf-8", "cp949"):
        dec = codecs.getincrementaldecoder(enc)()
        try:
            with open(path, "rb") as f:
                while True:
                    chunk = f.read(1 << 20)
                    dec.decode(chunk, final=not chunk)
                    if not chunk:
                        return enc
        except UnicodeDecodeError:
            continue
    raise FileError(tr("인코딩을 알 수 없습니다. UTF-8, UTF-16 또는 CP949(EUC-KR) 로 저장해 주세요."))


def _text_enc(enc: str) -> str:
    return "utf-8-sig" if enc == "utf-8" else enc


def detect_delimiter(path: str, enc: str) -> str:
    with open(path, encoding=_text_enc(enc), newline="") as f:
        line = re.sub(r'"[^"]*"', "", f.readline())
    best = max([",", "\t", "|", ";"], key=line.count)
    return best if line.count(best) else ","


@contextlib.contextmanager
def workbook(path: str, **kw):
    """올린 파일은 확장자 없이 저장되는데 openpyxl 은 경로의 확장자를 검사하므로 파일 객체로 연다."""
    import openpyxl
    with open(path, "rb") as f:
        try:
            wb = openpyxl.load_workbook(f, read_only=True, **kw)
        except Exception as e:              # openpyxl 은 깨진 파일에 여러 종류의 예외를 낸다
            raise FileError(tr("Excel 파일을 읽을 수 없습니다. .xlsx 형식인지 확인하세요.")) from e
        try:
            yield wb
        finally:
            wb.close()


def sheets(path: str) -> list:
    with workbook(path) as wb:
        return wb.sheetnames


def open_source(path: str, name: str, delimiter: str = "", encoding: str = "",
                has_header: bool = True, sheet: str = "") -> Source:
    if os.path.getsize(path) == 0:
        raise FileError(tr("빈 파일입니다."))
    ext = name.rsplit(".", 1)[-1].lower()
    if ext == "parquet":
        try:
            headers = pq.read_schema(path).names
        except pa.ArrowInvalid as e:
            raise FileError(tr("Parquet 파일이 아닙니다: {0}", e)) from e
        return Source(path, "parquet", headers=headers)
    if ext in JSON_EXTENSIONS:
        enc = encoding or detect_encoding(path)
        records, keys, text = _json_scan(path, enc, ext != "json", os.stat(path).st_mtime_ns)
        return Source(path, "json", enc, headers=list(keys), records=records, text=text)
    if ext == "xlsx":
        src = Source(path, "xlsx", has_header=has_header, sheet=sheet or sheets(path)[0])
        first = next(_xlsx_rows(src, raw=True), None)
    elif ext in ("csv", "tsv", "txt"):
        enc = encoding or detect_encoding(path)
        src = Source(path, "csv", enc, delimiter or detect_delimiter(path, enc), has_header)
        try:
            with open(path, encoding=_text_enc(enc), newline="") as f:
                first = next(csv.reader(f, delimiter=src.delimiter), None)
        except UnicodeError as e:
            raise FileError(tr("{0} 인코딩으로 읽을 수 없습니다.", enc)) from e
    else:
        raise FileError(tr("지원하지 않는 확장자입니다: .{0}", ext))
    if not first:
        raise FileError(tr("첫 행이 비어 있습니다."))
    src.headers = [h if h else tr("(컬럼 {0})", i) for i, h in enumerate(first, 1)] if has_header \
        else [f"col_{i}" for i in range(1, len(first) + 1)]
    return src


# ---------------------------------------------------------------- 배치 읽기 (컬럼은 위치로 다룬다)
def _cell(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, dt.datetime):
        midnight = v.time() == dt.time(0)
        return v.strftime("%Y-%m-%d") if midnight else v.isoformat(sep=" ")
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return str(int(v))
    return str(v)


def _xlsx_rows(src: Source, raw: bool = False):
    with workbook(src.path, data_only=True) as wb:
        ws = wb[src.sheet]
        ws.reset_dimensions()
        rows = ([_cell(v) for v in r] for r in ws.iter_rows(values_only=True))
        if raw:
            for r in rows:
                while r and r[-1] is None:
                    r.pop()
                yield r
            return
        if src.has_header:
            next(rows, None)
        n = len(src.headers)
        for i, r in enumerate(rows, 1):
            if all(v is None for v in r):
                continue
            if any(v is not None for v in r[n:]):
                raise FileError(tr("{0}번째 데이터 행에 헤더({1}개)보다 많은 값이 있습니다.", i, n))
            yield (r + [None] * n)[:n]


# ---------------------------------------------------------------- JSON
def _json_values(path: str, enc: str):
    """최상위 배열의 항목 또는 이어 적은 값(JSON Lines)을 하나씩 낸다 → (배열인지, 값). 파일 전체를 메모리에 올리지 않는다."""
    dec = json.JSONDecoder(parse_float=Decimal, parse_constant=lambda _: None)  # NaN, Infinity 는 NULL
    buf, pos, eof, n, state = "", 0, False, 0, "start"
    array = False
    try:
        with open(path, encoding=_text_enc(enc)) as f:
            while True:
                pos = re.compile(r"[ \t\r\n]*").match(buf, pos).end()
                need = pos == len(buf)
                if not need:
                    c = buf[pos]
                    if state == "start":
                        array = c == "["
                        pos, state = pos + array, "first" if array else "value"
                        continue
                    if state == "end":
                        raise FileError(tr("JSON 배열이 끝난 뒤에 다른 내용이 있습니다."))
                    if c == "]" and state in ("first", "next"):
                        pos, state = pos + 1, "end"
                        continue
                    if state == "next":
                        if c != ",":
                            raise FileError(tr("JSON 형식 오류: {0}번째 항목 뒤에 쉼표가 없습니다.", n))
                        pos, state = pos + 1, "value"
                        continue
                    try:
                        v, pos = dec.raw_decode(buf, pos)
                    except json.JSONDecodeError as e:
                        # 버퍼 끝에서 잘린 것이면 더 읽고, 중간의 오류면 바로 알린다
                        if eof or not (e.msg.startswith("Unterminated") or e.pos >= len(buf) - 16):
                            raise
                        need = True
                    else:
                        n += 1
                        yield array, v
                        state = "next" if array else "value"
                if need:
                    if eof:
                        break
                    if len(buf) - pos > JSON_MAX_ITEM:
                        raise FileError(tr("항목 하나가 너무 큽니다. 최상위를 배열로 두거나 한 줄에 한 건씩(JSON Lines) 저장해 주세요."))
                    chunk = f.read(max(1 << 20, len(buf) - pos))
                    buf, pos, eof = buf[pos:] + chunk, 0, not chunk
        if array and state != "end":
            raise FileError(tr("JSON 배열이 닫히지 않았습니다. 파일이 끝까지 저장됐는지 확인하세요."))
    except FileError:
        raise
    except (ValueError, ArithmeticError, RecursionError) as e:
        raise FileError(tr("JSON 형식 오류: {0}번째 항목을 확인하세요. ({1})", n + 1, getattr(e, 'msg', None) or type(e).__name__)) from e


def _json_lists(v: dict, at: tuple = ()):
    """{"response": {"items": [{...}]}} 처럼 감싼 파일에서 행 목록이 있는 위치를 찾는다."""
    for k, x in v.items():
        if isinstance(x, dict):
            yield from _json_lists(x, (*at, k))
        elif isinstance(x, list) and x and all(isinstance(i, dict) for i in x):
            yield (*at, k)


def _json_rows(path: str, enc: str, records: tuple):
    n = 0
    for _, v in _json_values(path, enc):
        for k in records:
            v = v[k]
        for r in v if records else (v,):
            n += 1
            if not isinstance(r, dict):
                raise FileError(tr("{0}번째 항목이 객체({{...}})가 아닙니다. 행마다 {{\"컬럼\": 값}} 형태여야 합니다.", n))
            yield r


@functools.lru_cache(maxsize=64)
def _json_scan(path: str, enc: str, lines: bool, stamp: int) -> tuple:
    """끝까지 읽어 (행 목록의 위치, 모든 키, 문자열 값이 있는 컬럼 위치) 를 구한다. 행마다 키가 달라도 된다."""
    head, records = list(itertools.islice(_json_values(path, enc), 2)), ()
    if not lines and len(head) == 1 and not head[0][0] and isinstance(head[0][1], dict):
        found = list(_json_lists(head[0][1]))
        if len(found) > 1:
            raise FileError(tr("행으로 읽을 목록이 여러 개입니다 ({0}). 목록 하나만 배열로 저장해 주세요.", ', '.join('.'.join(p) for p in found[:5])))
        records = found[0] if found else ()
    keys: dict = {}
    for r in _json_rows(path, enc, records):
        for k, v in r.items():
            keys[k] = keys.get(k, False) or (isinstance(v, str) and bool(v.strip()))
    if not keys:
        raise FileError(tr("JSON 에 읽을 행이 없습니다."))
    return records, tuple(keys), frozenset(i for i, t in enumerate(keys.values()) if t)


def _json_text(v) -> str:
    """배열과 객체는 JSON 문자열로 남긴다. 숫자는 자릿수를 잃지 않게 적힌 그대로 쓴다."""
    if isinstance(v, dict):
        return "{" + ", ".join(f"{json.dumps(k, ensure_ascii=False)}: {_json_text(x)}" for k, x in v.items()) + "}"
    if isinstance(v, list):
        return "[" + ", ".join(map(_json_text, v)) + "]"
    if isinstance(v, Decimal):
        return format(v, "f") if abs(v.adjusted()) < 40 else str(v)
    return json.dumps(v, ensure_ascii=False)


def _json_cells(src: Source):
    for r in _json_rows(src.path, src.encoding, src.records):
        yield [v if v is None or isinstance(v, str) else _json_text(v) for v in map(r.get, src.headers)]


# ---------------------------------------------------------------- 배치
def iter_batches(src: Source):
    n = len(src.headers)
    if src.kind == "parquet":
        for b in pq.ParquetFile(src.path).iter_batches(batch_size=65536):
            yield b.columns
    elif src.kind in ("xlsx", "json"):
        buf = []
        for r in _xlsx_rows(src) if src.kind == "xlsx" else _json_cells(src):
            buf.append(r)
            if len(buf) == XLSX_BATCH:
                yield [pa.array(c, pa.string()) for c in zip(*buf)]
                buf = []
        if buf:
            yield [pa.array(c, pa.string()) for c in zip(*buf)]
    else:
        names = [f"c{i}" for i in range(n)]
        try:
            reader = pacsv.open_csv(
                src.path,
                read_options=pacsv.ReadOptions(
                    column_names=names, skip_rows_after_names=1 if src.has_header else 0,
                    encoding=src.encoding, block_size=8 << 20),
                parse_options=pacsv.ParseOptions(delimiter=src.delimiter, newlines_in_values=True),
                convert_options=pacsv.ConvertOptions(
                    column_types={c: pa.string() for c in names}, null_values=[""],
                    strings_can_be_null=True, quoted_strings_can_be_null=False))
            for b in reader:
                if b.num_rows:
                    yield b.columns
        except pa.ArrowInvalid as e:
            raise FileError(tr("CSV 구조 오류 — 행마다 컬럼 수와 구분자가 같은지 확인하세요. ({0})", e)) from e


# ---------------------------------------------------------------- 문자열 정규화/판정
_GROUPED = r"^[+-]?\d{1,3}(,\d{3})+(\.\d+)?$"
_D = r"\d{4}[-/.]\d{2}[-/.]\d{2}"
_T = r"\d{2}:\d{2}(:\d{2}(\.\d{1,9})?)?"
_INFER = {
    "BOOLEAN": r"^(?i:true|false)$",
    "BIGINT": r"^-?(0|[1-9]\d{0,17})$",
    "DECIMAL": r"^-?(0|[1-9]\d*)(\.\d+)?$",
    "DOUBLE": r"^-?(0|[1-9]\d*)(\.\d+)?([eE][+-]?\d+)?$",
    "DATE": rf"^{_D}$",
    "TIMESTAMP": rf"^{_D}([ T]{_T})?$",
}


def _strip_nulls(a: pa.Array, tokens: list) -> pa.Array:
    if tokens:
        a = pc.if_else(pc.is_in(a, value_set=pa.array(tokens, pa.string())), pa.scalar(None, pa.string()), a)
    return a


def _trim(a: pa.Array) -> pa.Array:
    a = pc.utf8_trim_whitespace(a)
    return pc.if_else(pc.equal(a, ""), pa.scalar(None, pa.string()), a)


def _ungroup(a: pa.Array) -> pa.Array:
    return pc.if_else(pc.match_substring_regex(a, _GROUPED), pc.replace_substring(a, ",", ""), a)


def _arrow_to_impala(t: pa.DataType) -> str:
    if pa.types.is_dictionary(t):
        t = t.value_type
    if pa.types.is_boolean(t):
        return "BOOLEAN"
    if pa.types.is_integer(t):
        if t == pa.uint64():
            return "DECIMAL(20,0)"
        return "BIGINT" if t in (pa.int64(), pa.uint32()) else "INT"
    if t in (pa.float16(), pa.float32()):
        return "FLOAT"
    if t == pa.float64():
        return "DOUBLE"
    if pa.types.is_decimal(t) and 0 <= t.scale <= t.precision <= 38:
        return f"DECIMAL({t.precision},{t.scale})"
    if pa.types.is_date(t):
        return "DATE"
    if pa.types.is_timestamp(t):
        return "TIMESTAMP"
    return "STRING"


def profile(src: Source, null_tokens: list, preview_rows: int = 50) -> Profile:
    """파일 전체를 훑어 행 수와 타입을 구한다 (표본만 보면 뒤쪽 값에서 적재가 깨진다)."""
    n = len(src.headers)
    preview, rows = [], 0
    if src.kind == "parquet":
        f = pq.ParquetFile(src.path)
        types = [_arrow_to_impala(x.type) for x in f.schema_arrow]
        tz = any(pa.types.is_timestamp(x.type) and x.type.tz for x in f.schema_arrow)
        for cols in iter_batches(src):
            preview = [list(r) for r in zip(*(c.slice(0, preview_rows).to_pylist() for c in cols))]
            break
        return Profile(f.metadata.num_rows, types, preview, tz)

    # JSON 에서 따옴표로 감싼 숫자("00123", "12345")는 코드일 수 있어 문자열로 둔다
    cand = [dict.fromkeys(("DATE", "TIMESTAMP") if i in src.text else _INFER) for i in range(n)]
    seen, ints, scale = [False] * n, [1] * n, [0] * n
    for cols in iter_batches(src):
        if rows < preview_rows:
            preview += [list(r) for r in zip(*(c.slice(0, preview_rows - rows).to_pylist() for c in cols))]
        rows += len(cols[0])
        for i, a in enumerate(cols):
            if seen[i] and not cand[i]:
                continue
            a = _ungroup(_trim(_strip_nulls(a, null_tokens))).drop_null()
            if not len(a):
                continue
            seen[i] = True
            for t in list(cand[i]):
                if not pc.all(pc.match_substring_regex(a, _INFER[t])).as_py():
                    del cand[i][t]
            if "DECIMAL" in cand[i]:
                p = pc.extract_regex(a, r"^-?(?P<i>\d+)(?:\.(?P<f>\d+))?$")
                ints[i] = max(ints[i], pc.max(pc.utf8_length(p.field(0))).as_py())
                scale[i] = max(scale[i], pc.max(pc.utf8_length(p.field(1))).as_py() or 0)
    types = []
    for i in range(n):
        t = next(iter(cand[i]), "STRING") if seen[i] else "STRING"
        if t == "DECIMAL":
            total = ints[i] + scale[i]
            if scale[i] <= 6 and total <= 38:
                t = f"DECIMAL({18 if total <= 18 else 38},{scale[i]})"
            else:
                t = "DOUBLE" if scale[i] else "STRING"   # 39자리 이상 정수는 숫자가 아니라 코드로 본다
        types.append(t)
    return Profile(rows, types, preview)


# ---------------------------------------------------------------- 변환
def arrow_type(t: str) -> pa.DataType:
    m = re.match(r"DECIMAL\((\d+),(\d+)\)", t)
    if m:
        return pa.decimal128(int(m.group(1)), int(m.group(2)))
    return {"STRING": pa.string(), "INT": pa.int32(), "BIGINT": pa.int64(), "FLOAT": pa.float32(),
            "DOUBLE": pa.float64(), "BOOLEAN": pa.bool_(), "DATE": pa.date32(),
            "TIMESTAMP": pa.timestamp("us")}[t]


def _bisect_cast(a: pa.Array, fn, target: pa.DataType) -> pa.Array:
    """한 값이 실패해도 배치 전체가 실패하므로, 반씩 나눠 실패한 값만 NULL 로 만든다."""
    try:
        return fn(a)
    except pa.ArrowInvalid:
        if len(a) == 1:
            return pa.nulls(1, target)
        h = len(a) // 2
        return pa.concat_arrays([_bisect_cast(a.slice(0, h), fn, target), _bisect_cast(a.slice(h), fn, target)])


def _keep(a: pa.Array, regex: str) -> pa.Array:
    return pc.if_else(pc.match_substring_regex(a, regex), a, pa.scalar(None, pa.string()))


def _from_string(a: pa.Array, t: str) -> pa.Array:
    """형식이 맞지 않는 값은 NULL 이 된다 (호출한 쪽에서 원본과 비교해 오류로 센다)."""
    R = pc.replace_substring_regex
    target = arrow_type(t)
    base = t.split("(")[0]
    if base == "BOOLEAN":
        low = pc.utf8_lower(a)
        yes = pc.is_in(low, value_set=pa.array(["true", "t", "y", "yes", "1"]))
        no = pc.is_in(low, value_set=pa.array(["false", "f", "n", "no", "0"]))
        return pc.if_else(yes, True, pc.if_else(no, False, pa.scalar(None, pa.bool_())))
    if base in ("DATE", "TIMESTAMP"):
        a = R(a, r"^(\d{4})[-/.](\d{1,2})[-/.](\d{1,2})", r"\1-\2-\3")
        for _ in range(2):
            a = R(a, r"^(\d{4}(?:-\d{2})?)-(\d)([- T]|$)", r"\1-0\2\3")
        a = R(a, r"^(\d{4})(\d{2})(\d{2})$", r"\1-\2-\3")
        a = R(a, r"^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})$", r"\1-\2-\3 \4:\5:\6")
        if base == "DATE":
            a = _keep(R(a, r"[ T]0?0:00(:00(\.0+)?)?$", ""), r"^\d{4}-\d{2}-\d{2}$")
        else:
            a = R(a, r"([ T])(\d):", r"\10\2:")
            a = R(a, r"([ T]\d{2}:\d{2})$", r"\1:00")
            a = R(a, r"(\.\d{6})\d+$", r"\1")
            # Impala TIMESTAMP 범위는 1400년부터
            a = _keep(a, r"^(1[4-9]|[2-9]\d)\d{2}-\d{2}-\d{2}([ T]\d{2}:\d{2}:\d{2}(\.\d{1,6})?)?$")
    else:
        a = _ungroup(a)
        a = R(a, r"^\+", "")
        if base in ("INT", "BIGINT"):
            a = _keep(R(a, r"\.0*$", ""), r"^-?\d+$")
        elif base == "DECIMAL":
            a = _keep(a, r"^-?(\d+(\.\d*)?|\.\d+)$")
            a = R(R(a, r"(\.\d*?)0+$", r"\1"), r"\.$", "")       # 1.500 → 1.5 (스케일 초과 오판 방지)
            a = R(a, r"^(-?)\.", r"\10.")
        else:
            a = _keep(a, r"^-?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
    out = _bisect_cast(a, lambda x: pc.cast(x, target), target)
    if base in ("FLOAT", "DOUBLE"):
        out = pc.if_else(pc.is_finite(out), out, pa.scalar(None, target))
    return out


def _json(v):
    return None if v is None else json.dumps(v, ensure_ascii=False, default=str)


def convert_column(a: pa.Array, t: str, null_tokens: list, tz: str) -> tuple:
    """(변환 결과, 실패 여부 마스크, 비교용 원본)"""
    if pa.types.is_dictionary(a.type):
        a = a.dictionary_decode()
    if pa.types.is_large_string(a.type) or a.type == pa.string_view():
        a = a.cast(pa.string())
    target = arrow_type(t)

    if pa.types.is_string(a.type):
        a = _strip_nulls(a, null_tokens)
        if t == "STRING":
            out = a
        else:
            a = _trim(a)
            out = _from_string(a, t)
    elif t == "STRING":
        if pa.types.is_nested(a.type):
            out = pa.array([_json(v) for v in a.to_pylist()], pa.string())
        else:
            out = _bisect_cast(a, lambda x: pc.cast(x, pa.string()), pa.string())
    else:
        if pa.types.is_floating(a.type):       # pandas 가 만든 parquet 의 NaN 은 NULL 로 본다
            a = pc.if_else(pc.is_nan(a), pa.scalar(None, a.type), a)
        if pa.types.is_timestamp(a.type) and a.type.tz:
            zone = tz or "UTC"
            a = pc.local_timestamp(pc.cast(a, pa.timestamp(a.type.unit, zone)))
        opts = pc.CastOptions(target_type=target, allow_time_truncate=t == "TIMESTAMP",
                              allow_float_truncate=False)
        try:
            out = _bisect_cast(a, lambda x: pc.cast(x, options=opts), target)
        except (pa.ArrowNotImplementedError, pa.ArrowTypeError) as e:
            raise FileError(tr("{0} 값을 {1} 로 변환할 수 없습니다. 대상 타입을 바꿔 주세요.", a.type, t)) from e
    if isinstance(out, pa.ChunkedArray):
        out = out.combine_chunks()
    return out, pc.and_(pc.is_valid(a), pc.is_null(out)), a


def convert(src: Source, targets: list, out_path: str, null_tokens: list, tz: str = "",
            progress=None) -> ConvertResult:
    """targets: [(컬럼명, Impala 타입, 원본 컬럼 위치 또는 None)] → 스테이징용 Parquet 파일."""
    schema = pa.schema([(n, arrow_type(t)) for n, t, _ in targets])
    rows, counts, samples = 0, {}, []
    # INT96: Impala 가 버전/플래그와 무관하게 시간대 변환 없이 읽는 표현
    with pq.ParquetWriter(out_path, schema, use_deprecated_int96_timestamps=True) as w:
        for cols in iter_batches(src):
            size, arrays = len(cols[0]), []
            for name, t, idx in targets:
                if idx is None:
                    arrays.append(pa.nulls(size, arrow_type(t)))
                    continue
                try:
                    out, bad, orig = convert_column(cols[idx], t, null_tokens, tz)
                except FileError as e:
                    raise FileError(tr("컬럼 '{0}': {1}", name, e)) from e
                n_bad = pc.sum(bad).as_py() or 0
                if n_bad:
                    counts[name] = counts.get(name, 0) + n_bad
                    for i in pc.indices_nonzero(bad).to_pylist()[:max(0, MAX_SAMPLES - len(samples))]:
                        samples.append({"데이터 행": rows + i + 1, "컬럼": name,
                                        "값": str(orig[i].as_py())[:100], "대상 타입": t})
                arrays.append(out)
            w.write_batch(pa.record_batch(arrays, schema=schema))
            rows += size
            if progress:
                progress(rows)
    return ConvertResult(rows, counts, samples)
