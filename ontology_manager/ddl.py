"""DDL 파싱/생성. 어떤 DDL 이 들어와도 결과는 항상 Impala Iceberg v2 CREATE TABLE 이다."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from i18n import tr

IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,127}$")
SIMPLE_TYPES = ["STRING", "INT", "BIGINT", "DOUBLE", "FLOAT", "BOOLEAN", "DATE", "TIMESTAMP"]


class DdlError(ValueError):
    pass


@dataclass
class Column:
    name: str
    type: str
    comment: str = ""


@dataclass
class TableSpec:
    db: str
    table: str
    columns: list[Column]
    partitions: list[str] = field(default_factory=list)   # 예: ["region", "DAY(ts)", "BUCKET(16, id)"]
    comment: str = ""
    location: str = ""
    properties: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)        # 변환 과정에서 바뀐 점


# ---------------------------------------------------------------- 공통 유틸
def quote_str(s: str) -> str:
    s = s.replace("\\", "\\\\").replace("'", "\\'")
    return "'" + re.sub(r"[\r\n]+", " ", s) + "'"


def check_ident(name: str, what: str) -> str:
    n = name.strip().lower()
    if not IDENT.match(n):
        raise DdlError(tr("{0} 이름 '{1}' 은(는) 사용할 수 없습니다. 영문 소문자·숫자·밑줄만 쓰고 숫자로 시작하지 않아야 합니다.", what, name))
    return n


def normalize_names(headers: list[str]) -> list[str]:
    """파일 헤더 → Impala 컬럼명. 한글만 있는 헤더는 col_N 이 된다."""
    out, seen = [], set()
    for i, h in enumerate(headers, 1):
        n = re.sub(r"[^a-z0-9]+", "_", str(h).strip().lower()).strip("_")
        if not n:
            n = f"col_{i}"
        elif n[0].isdigit():
            n = "c_" + n
        n = base = n[:120]
        k = 2
        while n in seen:
            n = f"{base}_{k}"
            k += 1
        seen.add(n)
        out.append(n)
    return out


# ---------------------------------------------------------------- 타입 매핑
_INT = {"TINYINT", "SMALLINT", "MEDIUMINT", "INT", "INTEGER", "INT2", "INT4", "SERIAL"}
_BIG = {"BIGINT", "INT8", "BIGSERIAL"}
_DBL = {"DOUBLE", "DOUBLE PRECISION", "FLOAT8", "BINARY_DOUBLE"}
_DEC = {"DECIMAL", "NUMERIC", "DEC", "NUMBER"}
_STR = {"STRING", "CHAR", "VARCHAR", "VARCHAR2", "NVARCHAR", "NVARCHAR2", "NCHAR", "BPCHAR",
        "CHARACTER", "CHARACTER VARYING", "CHAR VARYING", "TEXT", "TINYTEXT", "MEDIUMTEXT",
        "LONGTEXT", "NTEXT", "CLOB", "NCLOB", "UUID", "JSON", "JSONB", "ENUM"}
_TS = {"TIMESTAMP", "DATETIME", "DATETIME2", "SMALLDATETIME", "TIMESTAMP_NTZ", "TIMESTAMPTZ"}
_TYPE_RE = re.compile(
    r"^\s*([A-Za-z_]\w*(?:\s+(?:PRECISION|VARYING))?)\s*(\([^)]*\))?"
    r"(\s+UNSIGNED\b|\s+WITH(?:\s+LOCAL)?\s+TIME\s+ZONE\b|\s+WITHOUT\s+TIME\s+ZONE\b)?(.*)$",
    re.I | re.S)


def map_type(text: str) -> tuple[str, str, str]:
    """'VARCHAR2(20) NOT NULL' → ('STRING', 원본 타입, 나머지). 지원하지 않으면 DdlError."""
    m = _TYPE_RE.match(text)
    if not m:
        raise DdlError(tr("타입을 해석할 수 없습니다: '{0}'", text.strip()))
    base = re.sub(r"\s+", " ", m.group(1)).upper()
    suffix = re.sub(r"\s+", " ", m.group(3) or "").strip().upper()
    raw = (base + (m.group(2) or "") + (" " + suffix if suffix else "")).upper()
    args = [int(x) for x in re.findall(r"-?\d+", m.group(2) or "")]
    rest = m.group(4)

    if base in ("BOOLEAN", "BOOL"):
        t = "BOOLEAN"
    elif base in _INT:
        t = "BIGINT" if suffix == "UNSIGNED" else "INT"
    elif base in _BIG:
        t = "DECIMAL(20,0)" if suffix == "UNSIGNED" else "BIGINT"
    elif base in ("FLOAT", "REAL", "FLOAT4", "BINARY_FLOAT"):
        t = "DOUBLE" if args and args[0] > 24 else "FLOAT"
    elif base in _DBL:
        t = "DOUBLE"
    elif base in _DEC:
        if args:
            p, s = args[0], args[1] if len(args) > 1 else 0
            if s < 0:
                p, s = p - s, 0
        else:
            p, s = (38, 10) if base == "NUMBER" else (9, 0)
        if not (1 <= p <= 38 and 0 <= s <= p):
            raise DdlError(tr("{0}: DECIMAL 은 정밀도 1~38, 스케일은 정밀도 이하여야 합니다.", raw))
        t = f"DECIMAL({p},{s})"
    elif base in _STR:
        t = "STRING"
    elif base == "DATE":
        t = "DATE"
    elif base in _TS:
        t = "TIMESTAMP"
    else:
        raise DdlError(tr("지원하지 않는 타입입니다: {0}", raw))
    return t, raw, rest


# ---------------------------------------------------------------- 파싱
def _scan(sql: str) -> tuple[str, str]:
    """주석을 지운 SQL 과, 따옴표 안을 'x' 로 가린 같은 길이의 마스크를 돌려준다."""
    out, mask, i, n = [], [], 0, len(sql)
    while i < n:
        c = sql[i]
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j
        elif sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            if j < 0:
                raise DdlError(tr("닫히지 않은 주석(/*)이 있습니다."))
            out.append(" "); mask.append(" ")
            i = j + 2
        elif c in "'\"`":
            j = i + 1
            while j < n:
                if sql[j] == "\\" and c != "`":
                    j += 2
                elif sql[j] == c:
                    if sql[j + 1:j + 2] == c:
                        j += 2
                    else:
                        break
                else:
                    j += 1
            if j >= n:
                raise DdlError(tr("닫히지 않은 따옴표({0})가 있습니다.", c))
            out.append(sql[i:j + 1]); mask.append(c + "x" * (j - i - 1) + c)
            i = j + 1
        else:
            out.append(c); mask.append(c)
            i += 1
    return "".join(out), "".join(mask)


def _split(text: str, mask: str, sep: str) -> list[tuple[str, str]]:
    parts, depth, start = [], 0, 0
    for i, c in enumerate(mask):
        if c in "(<":
            depth += 1
        elif c in ")>":
            depth -= 1
        elif c == sep and depth == 0:
            parts.append((text[start:i], mask[start:i]))
            start = i + 1
    parts.append((text[start:], mask[start:]))
    return [(t, m) for t, m in parts if t.strip()]


def _close(mask: str, start: int) -> int:
    depth = 0
    for i in range(start, len(mask)):
        depth += {"(": 1, ")": -1}.get(mask[i], 0)
        if depth == 0:
            return i
    raise DdlError(tr("괄호가 닫히지 않았습니다."))


def _unquote(s: str) -> str:
    s = s.strip()
    q = s[0]
    s = s[1:-1].replace(q * 2, q)
    return re.sub(r"\\(.)", r"\1", s)


_NAME = r"(?:`[^`]+`|\"[^\"]+\"|\[[^\]]+\]|[\w$#]+)"
_QNAME = rf"{_NAME}(?:\s*\.\s*{_NAME})*"


def _name_parts(q: str) -> list[str]:
    return [p.strip("`\"[] ") for p in re.findall(_NAME, q)]


def _comment(text: str, mask: str) -> str:
    m = re.search(r"\bCOMMENT\s*=?\s*(['\"]x*['\"])", mask, re.I)
    return _unquote(text[m.start(1):m.end(1)]) if m else ""


def _partition(item: str) -> str:
    item = item.strip()
    m = re.match(rf"^(\w+)\s*\(\s*(?:(\d+)\s*,\s*)?({_NAME})\s*(?:,\s*(\d+)\s*)?\)$", item)
    if m:
        fn = m.group(1).upper()
        if fn.endswith("S") and fn[:-1] in ("YEAR", "MONTH", "DAY", "HOUR"):
            fn = fn[:-1]
        col = m.group(3).strip("`\"[]").lower()
        num = m.group(2) or m.group(4)
        if fn == "IDENTITY":
            return col
        return f"{fn}({num}, {col})" if num else f"{fn}({col})"
    m = re.match(rf"^({_NAME})(?:\s+IDENTITY)?$", item, re.I)
    if m:
        return m.group(1).strip("`\"[]").lower()
    raise DdlError(tr("파티션 정의를 해석할 수 없습니다: '{0}'", item))


def parse_ddl(sql: str, default_db: str) -> TableSpec:
    """Impala/Hive/Oracle/MySQL/PostgreSQL 류의 CREATE TABLE 을 TableSpec 으로 바꾼다."""
    text, mask = _scan(sql)
    create, col_comments, notes, table_comment = None, {}, [], ""
    for t, m in _split(text, mask, ";"):
        if re.match(r"\s*CREATE\s+(?:EXTERNAL\s+|GLOBAL\s+|TEMPORARY\s+|TRANSACTIONAL\s+)*TABLE\b", m, re.I):
            if create:
                raise DdlError(tr("CREATE TABLE 문은 한 번에 하나만 처리할 수 있습니다."))
            create = (t, m)
            continue
        c = re.match(rf"\s*COMMENT\s+ON\s+(TABLE|COLUMN)\s+({_QNAME})\s+IS\s+('.*')\s*$", t, re.I | re.S)
        if c and c.group(1).upper() == "COLUMN":
            col_comments[_name_parts(c.group(2))[-1].lower()] = _unquote(c.group(3))
        elif c:
            table_comment = _unquote(c.group(3))
        else:
            notes.append(tr("실행하지 않고 무시한 문장: {0}", ' '.join(t.split())[:60]))
    if not create:
        raise DdlError(tr("CREATE TABLE 문을 찾지 못했습니다."))

    t, m = create
    head = re.match(rf"\s*CREATE\s+(.*?)TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?({_QNAME})\s*(\()?", t, re.I | re.S)
    if not head or not head.group(3):
        raise DdlError(tr("컬럼 목록이 있는 CREATE TABLE 문만 지원합니다 (LIKE / AS SELECT 는 불가)."))
    if "EXTERNAL" in head.group(1).upper():
        notes.append(tr("EXTERNAL 제거 — Impala 는 새 Iceberg 테이블을 CREATE TABLE 로 만듭니다."))
    parts = _name_parts(head.group(2))
    table = check_ident(parts[-1], tr("테이블"))
    db = check_ident(parts[-2] if len(parts) > 1 else default_db, tr("데이터베이스"))

    open_, close = head.end() - 1, _close(m, head.end() - 1)
    columns: list[Column] = []

    def add_column(ct: str, cm: str) -> None:
        mm = re.match(rf"\s*({_NAME})\s+(.*)$", ct, re.S)
        if not mm:
            raise DdlError(tr("컬럼 정의를 해석할 수 없습니다: '{0}'", ct.strip()))
        name = check_ident(mm.group(1).strip("`\"[]"), tr("컬럼"))
        if any(c.name == name for c in columns):
            raise DdlError(tr("컬럼 '{0}' 이(가) 중복되었습니다.", name))
        off = mm.start(2)
        # 타입 뒤의 COMMENT 를 떼고 타입만 해석
        cpos = re.search(r"\bCOMMENT\b", cm[off:], re.I)
        body = ct[off:off + cpos.start()] if cpos else ct[off:]
        typ, raw, rest = map_type(body)
        if raw.replace(" ", "") != typ and not (raw == "INTEGER" and typ == "INT"):
            notes.append(f"{name}: {raw} → {typ}")
        if rest.strip():
            notes.append(tr("{0}: '{1}' 제약은 적용되지 않습니다.", name, ' '.join(rest.split())))
        columns.append(Column(name, typ, _comment(ct, cm) or col_comments.get(name, "")))

    for ct, cm in _split(t[open_ + 1:close], m[open_ + 1:close], ","):
        if re.match(r"\s*(CONSTRAINT|PRIMARY\s+KEY|FOREIGN\s+KEY|UNIQUE|CHECK|INDEX|KEY)\b", cm, re.I):
            notes.append(tr("제약/인덱스 무시: {0}", ' '.join(ct.split())[:60]))
        else:
            add_column(ct, cm)

    # ---- 컬럼 목록 뒤쪽 절
    tail, tmask = t[close + 1:], m[close + 1:]
    leftover = list(tmask)

    def take(pattern: str):
        mm = re.search(pattern, tmask, re.I)
        if not mm:
            return None
        end = mm.end()
        if tmask[end - 1] == "(":
            end = _close(tmask, end - 1) + 1
        leftover[mm.start():end] = " " * (end - mm.start())
        return mm, end

    if re.match(r"\s*AS\b", tmask, re.I) or re.search(r"\bSELECT\b", tmask, re.I):
        raise DdlError(tr("CREATE TABLE ... AS SELECT 는 지원하지 않습니다."))

    partitions: list[str] = []
    got = take(r"\bPARTITIONED\s+BY\s*(?:SPEC\s*)?\(")
    if got:
        mm, end = got
        for pt, pm in _split(tail[mm.end():end - 1], tmask[mm.end():end - 1], ","):
            typed = re.match(rf"^\s*({_NAME})\s+(?!IDENTITY\b)\w+", pt, re.I)
            if typed:  # Hive 식 PARTITIONED BY (dt STRING)
                add_column(pt, pm)
                partitions.append(columns[-1].name)
            else:
                partitions.append(_partition(pt))

    props = {}
    got = take(r"\bTBLPROPERTIES\s*\(")
    if got:
        mm, end = got
        for k, v in re.findall(r"(['\"].*?['\"])\s*=\s*(['\"].*?['\"])", tail[mm.end():end - 1], re.S):
            props[_unquote(k)] = _unquote(v)
    location = ""
    got = take(r"\bLOCATION\s+['\"]x*['\"]")
    if got:
        seg = tail[got[0].start():got[1]]
        location = _unquote(seg[re.search(r"['\"]", seg).start():])
    got = take(r"\bCOMMENT\s*=?\s*['\"]x*['\"]")
    if got:
        table_comment = _comment(tail, tmask)
    take(r"\bSTORED\s+(?:BY|AS)\s+ICEBERG\b")
    extra = " ".join("".join(leftover).split())
    if extra:
        notes.append(tr("무시한 절: {0}", extra[:80]))

    if props.pop("format-version", "2") != "2":
        notes.append(tr("format-version 을 '2' 로 고정했습니다."))
    for k in ("transactional", "transactional_properties"):
        if props.pop(k, None) is not None:
            notes.append(tr("TBLPROPERTIES '{0}' 제거 (Hive ACID 전용)", k))

    spec = TableSpec(db, table, columns, partitions, table_comment, location, props, notes)
    validate(spec)
    return spec


# ---------------------------------------------------------------- 검증/생성
_ALLOWED = {
    "YEAR": ("DATE", "TIMESTAMP"), "MONTH": ("DATE", "TIMESTAMP"), "DAY": ("DATE", "TIMESTAMP"),
    "HOUR": ("TIMESTAMP",),
    "BUCKET": ("INT", "BIGINT", "DECIMAL", "DATE", "TIMESTAMP", "STRING"),
    "TRUNCATE": ("INT", "BIGINT", "DECIMAL", "STRING"),
}


def validate(spec: TableSpec) -> None:
    check_ident(spec.db, tr("데이터베이스"))
    check_ident(spec.table, tr("테이블"))
    if not spec.columns:
        raise DdlError(tr("컬럼이 하나도 없습니다."))
    types = {}
    for c in spec.columns:
        c.name = check_ident(c.name, tr("컬럼"))
        if c.name in types:
            raise DdlError(tr("컬럼 이름 '{0}' 이(가) 중복되었습니다.", c.name))
        c.type = map_type(c.type)[0]
        types[c.name] = c.type
        if len(c.comment) > 256:
            raise DdlError(tr("컬럼 '{0}' 의 COMMENT 는 256자 이하여야 합니다.", c.name))
    for p in spec.partitions:
        m = re.match(r"^(?:([A-Z]+)\((?:(\d+), )?)?([a-z0-9_]+)\)?$", p)
        if not m or m.group(3) not in types:
            raise DdlError(tr("파티션 '{0}' 의 컬럼이 테이블에 없습니다.", p))
        fn, num, col = m.groups()
        if not fn:
            continue
        if fn not in _ALLOWED:
            raise DdlError(tr("지원하지 않는 파티션 변환입니다: {0}", fn))
        if (fn in ("BUCKET", "TRUNCATE")) != bool(num and int(num) > 0):
            raise DdlError(tr("파티션 '{0}': {1} 의 숫자 인자를 확인하세요.", p, fn))
        if types[col].split("(")[0] not in _ALLOWED[fn]:
            raise DdlError(tr("파티션 '{0}': {1} 컬럼에는 {2} 을(를) 쓸 수 없습니다.", p, types[col], fn))


def build_ddl(spec: TableSpec) -> str:
    validate(spec)
    w = max(len(c.name) for c in spec.columns) + 2
    cols = ",\n".join(
        f"  {'`' + c.name + '`':<{w}} {c.type}" + (f" COMMENT {quote_str(c.comment)}" if c.comment else "")
        for c in spec.columns)
    out = [f"CREATE TABLE `{spec.db}`.`{spec.table}` (\n{cols}\n)"]
    if spec.partitions:
        items = [re.sub(r"([a-z0-9_]+)(\)?)$", r"`\1`\2", p) for p in spec.partitions]
        out.append(f"PARTITIONED BY SPEC ({', '.join(items)})")
    if spec.comment:
        out.append(f"COMMENT {quote_str(spec.comment)}")
    out.append("STORED BY ICEBERG")
    if spec.location:
        out.append(f"LOCATION {quote_str(spec.location)}")
    props = {"format-version": "2", **{k: v for k, v in spec.properties.items() if k != "format-version"}}
    out.append("TBLPROPERTIES (" + ", ".join(f"{quote_str(k)}={quote_str(v)}" for k, v in props.items()) + ")")
    return "\n".join(out)
