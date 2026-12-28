"""일괄 적재: 여러 데이터 파일 + DDL → 테이블별 계획 → 순서대로 적재. 화면과 무관하다."""
from __future__ import annotations

import os
import posixpath
import re
import shutil
import tempfile
from collections import Counter
from dataclasses import dataclass, field

import files
from config import Settings
from ddl import Column, DdlError, TableSpec, _name_parts, _QNAME, _scan, _split, build_ddl, normalize_names, parse_ddl
from hdfs import HdfsError, check_folder, get_store, safe_filename
from i18n import tr
from impala_client import Impala, ImpalaError
from services import LoadError, LoadReport, LoadRequest, _target_path, check_db, load, match_columns

DDL_EXTENSIONS = ["sql", "ddl"]
ERRORS = (DdlError, HdfsError, ImpalaError, LoadError, files.FileError)
_CREATE = re.compile(rf"\s*CREATE\s+(?:EXTERNAL\s+|GLOBAL\s+|TEMPORARY\s+|TRANSACTIONAL\s+)*TABLE\s+"
                     rf"(?:IF\s+NOT\s+EXISTS\s+)?({_QNAME})", re.I)
_COMMENT_ON = re.compile(rf"\s*COMMENT\s+ON\s+(TABLE|COLUMN)\s+({_QNAME})\s+IS\b", re.I)


@dataclass
class Entry:
    """작업 폴더의 파일 하나. remote 가 있으면 이미 저장소에 있는 파일이다."""
    name: str
    local: str
    size: int = 0
    remote: str = ""

    @property
    def ext(self) -> str:
        return self.name.rsplit(".", 1)[-1].lower() if "." in self.name else ""

    @property
    def is_ddl(self) -> bool:
        return self.ext in DDL_EXTENSIONS


@dataclass
class DdlItem:
    table: str
    sql: str
    file: str


@dataclass
class Options:
    db: str
    storage: str = "hdfs"
    folder: str = ""
    on_conflict: str = "rename"         # 같은 이름의 원본 파일: rename | overwrite | fail
    exists: str = "skip"                # 같은 이름의 테이블: skip | append | overwrite
    bad_values: str = "fail"
    null_tokens: list = field(default_factory=list)
    has_header: bool = True
    timezone: str = "Asia/Seoul"
    create_db: bool = False
    stop_on_error: bool = False
    location: str = ""                  # 비우면 DB 기본 위치, 있으면 <location>/<테이블>


@dataclass
class Plan:
    table: str
    spec: TableSpec | None = None
    origin: str = ""                    # DDL 파일명 또는 "파일에서 추론"
    parts: list = field(default_factory=list)       # [(Entry, Source)]
    converted: list = field(default_factory=list)   # DDL 을 Iceberg v2 로 바꾸며 달라진 점
    notes: list = field(default_factory=list)       # 사람이 확인할 점
    error: str = ""


@dataclass
class Result:
    table: str
    status: str                         # 완료 | 건너뜀 | 실패 | 미실행
    message: str = ""
    report: LoadReport | None = None
    error: Exception | None = None


# ---------------------------------------------------------------- DDL
def read_sql(path: str) -> str:
    if os.path.getsize(path) == 0:
        return ""
    enc = files.detect_encoding(path)
    with open(path, encoding="utf-8-sig" if enc == "utf-8" else enc) as f:
        return f.read()


def split_ddl(text: str, file: str) -> tuple[list, list]:
    """스크립트 하나 → (테이블별 DdlItem, 실행하지 않는 문장). COMMENT ON 은 해당 테이블에 붙인다."""
    sql, mask = _scan(text)
    text_, mask_ = list(sql), list(mask)
    for m in re.finditer(r"(?im)^[ \t]*(?:/|GO)[ \t]*$", mask):      # Oracle '/' 와 MSSQL 'GO' 구분자
        text_[m.start():m.end()] = mask_[m.start():m.end()] = ";" + " " * (m.end() - m.start() - 1)
    sql, mask = "".join(text_), "".join(mask_)
    items, comments, ignored = [], [], []
    for t, _ in _split(sql, mask, ";"):
        if m := _CREATE.match(t):
            items.append(DdlItem(_name_parts(m.group(1))[-1].lower(), t.strip(), file))
        elif m := _COMMENT_ON.match(t):
            names = _name_parts(m.group(2))
            comments.append((names[-2 if m.group(1).upper() == "COLUMN" else -1].lower() if len(names) > 1
                             or m.group(1).upper() == "TABLE" else "", t.strip()))
        else:
            ignored.append(" ".join(t.split())[:80])
    for it in items:
        it.sql = ";\n".join([it.sql, *(c for name, c in comments if name == it.table)])
    return items, ignored


# ---------------------------------------------------------------- 파일 ↔ 테이블
def _norm(s: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]+", "_", s.lower()).strip("_")


def guess_table(name: str, tables: list, index: int = 1) -> str:
    """orders.csv, sales.orders.csv, orders_20240101.csv, orders_part2.csv → orders"""
    stem = name.rsplit(".", 1)[0]
    keys = [_norm(stem), _norm(stem.rsplit(".", 1)[-1])]
    for k in keys:
        if k in tables:
            return k
    for t in sorted(tables, key=len, reverse=True):
        if any(re.fullmatch(re.escape(t) + r"_?(?:part|p|chunk|split)?_?\d[\d_]*", k) for k in keys):
            return t
    guess = normalize_names([keys[1]])[0]
    return f"table_{index}" if guess.startswith("col_") and not keys[1].startswith("col_") else guess


def _merge_types(a: str, b: str) -> str:
    if a == b:
        return a
    pair = {a, b}
    if pair == {"INT", "BIGINT"}:
        return "BIGINT"
    if pair == {"FLOAT", "DOUBLE"}:
        return "DOUBLE"
    if pair == {"DATE", "TIMESTAMP"}:
        return "TIMESTAMP"
    dec = [re.match(r"DECIMAL\((\d+),(\d+)\)", x if x.startswith("DECIMAL") else
                    {"INT": "DECIMAL(10,0)", "BIGINT": "DECIMAL(19,0)"}.get(x, "")) for x in (a, b)]
    if all(dec):
        scale = max(int(m.group(2)) for m in dec)
        whole = max(int(m.group(1)) - int(m.group(2)) for m in dec)
        if scale + whole <= 38:
            return f"DECIMAL({scale + whole},{scale})"
    return "STRING"


def _infer_spec(db: str, table: str, parts: list, nulls: list) -> tuple:
    """DDL 이 없는 테이블: 모든 파일을 끝까지 읽어 컬럼과 타입을 정한다."""
    names, notes, cols = None, [], {}
    for entry, src in parts:
        prof = files.profile(src, nulls)
        norm = normalize_names(src.headers)
        if names is None:
            names = norm
            head = dict(zip(norm, src.headers))
        elif norm != names:
            raise LoadError(tr("{0} 의 컬럼이 {1} 과 다릅니다. DDL 을 함께 올리거나 테이블을 나누세요.", entry.name, parts[0][0].name))
        for n, t in zip(norm, prof.types):
            new = _merge_types(cols[n], t) if n in cols else t
            if n in cols and new != cols[n]:
                notes.append(tr("{0}: 파일마다 타입이 달라 {1} 로 정했습니다.", n, new))
            cols[n] = new
    columns = [Column(n, cols[n], head[n][:256] if head[n].lower() != n else "") for n in names]
    return TableSpec(db, table, columns), notes


def make_plans(cfg: Settings, ddls: list, assigned: list, opt: Options, on_step=lambda m: None) -> list:
    """assigned: [(Entry, 테이블명)]. DDL 의 DB 이름과 LOCATION 은 쓰지 않고 선택한 DB 로 맞춘다."""
    db = check_db(cfg, opt.db)
    counts = Counter(d.table for d in ddls)
    groups: dict = {d.table: [] for d in ddls}
    for e, t in assigned:
        groups.setdefault(str(t or "").strip().lower(), []).append(e)
    by_name = {d.table: d for d in ddls}
    plans = []
    for table, entries in groups.items():
        on_step(tr("{0} 확인", table or tr("(이름 없음)")))
        p = Plan(table)
        plans.append(p)
        try:
            if counts[table] > 1:
                where = ", ".join(dict.fromkeys(d.file for d in ddls if d.table == table))
                raise LoadError(tr("같은 테이블의 DDL 이 {0}개 있습니다 ({1}).", counts[table], where))
            if table in by_name:
                p.origin = by_name[table].file
                p.spec = parse_ddl(by_name[table].sql, db)
                p.converted += p.spec.notes
                if p.spec.location:
                    p.converted.append(tr("DDL 의 LOCATION 은 쓰지 않습니다: {0}", p.spec.location))
                p.spec.db, p.spec.location = db, ""
            for e in sorted(entries, key=lambda x: x.name):
                try:
                    p.parts.append((e, files.open_source(e.local, e.name, has_header=opt.has_header)))
                except files.FileError as err:
                    raise LoadError(f"{e.name}: {err}") from err
            if p.spec is None:
                p.origin = tr("파일에서 추론")
                p.spec, notes = _infer_spec(db, table, p.parts, opt.null_tokens)
                p.notes += notes
            if opt.location:
                p.spec.location = opt.location.rstrip("/") + "/" + table
            build_ddl(p.spec)
            for e, src in p.parts:
                p.notes += mapping_notes(e.name, p.spec.columns, src)
            if not p.parts:
                p.notes.append(tr("데이터 파일이 없어 빈 테이블만 만듭니다."))
        except ERRORS as err:
            p.error = str(err)
    return plans


def _mapping(columns: list, src: files.Source) -> dict:
    return match_columns(columns, src.headers, normalize_names(src.headers))


def mapping_notes(name: str, columns: list, src: files.Source) -> list:
    m = _mapping(columns, src)
    used = {i for i in m.values() if i is not None}
    if not used:
        raise LoadError(tr("{0}: 테이블과 이름이 맞는 컬럼이 없고 컬럼 수도 다릅니다 (테이블 {1}개, 파일 {2}개).", name, len(columns), len(src.headers)))
    norm = normalize_names(src.headers)
    named = {c.name for c in columns} | {c.comment.strip().lower() for c in columns if c.comment}
    out = []
    if not named & {*norm, *(h.strip().lower() for h in src.headers)}:
        out.append(tr("{0}: 맞는 컬럼 이름이 없어 순서대로 연결합니다.", name))
    if src.records:
        out.append(tr("{0}: '{1}' 목록을 행으로 읽고 목록 밖의 값은 넣지 않습니다.", name, '.'.join(src.records)))
    empty = [k for k, v in m.items() if v is None]
    unused = [h for i, h in enumerate(src.headers) if i not in used]
    if empty:
        out.append(tr("{0}: NULL 로 채워지는 컬럼 {1}", name, ', '.join(empty)))
    if unused:
        out.append(tr("{0}: 적재되지 않는 파일 컬럼 {1}", name, ', '.join(unused)))
    return out


# ---------------------------------------------------------------- 저장소
def upload_all(store, entries: list, folder: str, on_conflict: str) -> dict:
    """원본(데이터+DDL)을 폴더에 한꺼번에 올린다 → {로컬 경로: 저장 경로}"""
    todo = [e for e in entries if not e.remote]
    done = {e.local: e.remote for e in entries if e.remote}
    if not todo:
        return done
    store.prepare(folder)
    store.mkdirs(folder)
    existing = {i["이름"] for i in store.listdir(folder)}
    taken = set(existing)

    class Known:                        # 파일마다 exists 를 부르지 않도록 목록으로 대신한다
        @staticmethod
        def exists(path):
            return posixpath.basename(path) in taken

    # 결과가 파일 순서에 따라 달라지지 않도록 이름을 먼저 모두 정한 뒤 올린다
    names = {}
    for e in todo:
        name = safe_filename(e.name)
        if name in names.values():      # 이번에 올리는 파일끼리 이름이 겹침
            path = _target_path(Known, folder, name, "rename")[0]
        else:
            path = _target_path(Known, folder, name, on_conflict)[0]
        names[e.local] = posixpath.basename(path)
        taken.add(names[e.local])
        done[e.local] = path
    with tempfile.TemporaryDirectory(prefix="iceberg_put_") as tmp:
        paths = []
        for local, name in names.items():
            p = os.path.join(tmp, name)
            try:
                os.link(local, p)
            except OSError:
                shutil.copyfile(local, p)
            paths.append(p)
        store.put_many(paths, folder, on_conflict == "overwrite")
    return done


# ---------------------------------------------------------------- 실행
def _run_one(cfg: Settings, p: Plan, opt: Options, stored: dict, on_step) -> Result:
    with Impala(cfg) as imp:
        exists = imp.exists(p.spec.db, p.table)
        if exists and opt.exists == "skip":
            return Result(p.table, "건너뜀", tr("같은 이름의 테이블이 이미 있습니다."))
        if not p.parts:
            if exists:
                return Result(p.table, "건너뜀", tr("테이블이 이미 있고 넣을 데이터 파일이 없습니다."))
            sql = build_ddl(p.spec)
            imp.execute(sql)
            info = imp.describe(p.spec.db, p.table)
            return Result(p.table, "완료", tr("빈 테이블 생성"),
                          LoadReport(f"{p.spec.db}.{p.table}", format_version=info.format_version, sql=[sql]))
        columns = imp.describe(p.spec.db, p.table).columns if exists else p.spec.columns
    if exists:                          # 이미 있는 테이블은 DDL 이 아니라 실제 구조에 맞춘다
        for e, src in p.parts:
            mapping_notes(e.name, columns, src)
    loads = [(src, e.name, _mapping(columns, src)) for e, src in p.parts]
    (src, name, mapping), *extra = loads
    rep = load(cfg, LoadRequest(
        src, name, opt.folder, p.spec, mapping, opt.exists if exists else "create", opt.on_conflict, opt.bad_values,
        opt.null_tokens, opt.timezone, opt.storage, extra, [stored[e.local] for e, _ in p.parts]), on_step)
    return Result(p.table, "완료", {"append": tr("기존 테이블에 추가"), "overwrite": tr("기존 데이터 교체")}[opt.exists]
                  if exists else tr("새 테이블 생성"), rep)


def run(cfg: Settings, entries: list, plans: list, opt: Options, on_step=lambda m: None,
        on_result=lambda i, r: None) -> list:
    """원본 업로드가 실패하면 예외. 그 뒤로는 테이블마다 독립적으로 처리하고 결과를 모은다."""
    bad = [p.table for p in plans if p.error]
    if bad:
        raise LoadError(tr("오류가 있는 테이블을 먼저 고치거나 제외하세요: {0}", ', '.join(bad)))
    db = check_db(cfg, opt.db)
    opt.folder = check_folder(cfg, opt.storage, opt.folder)
    # DB 를 먼저 확인해, 접속이나 이름 문제라면 파일을 올리기 전에 멈춘다
    on_step(tr("데이터베이스 확인 ({0})", db))
    with Impala(cfg) as imp:
        if db not in [d.lower() for d in imp.databases()]:
            if not opt.create_db:
                raise LoadError(tr("데이터베이스가 없습니다: {0}", db))
            imp.execute(f"CREATE DATABASE IF NOT EXISTS `{db}`")
    on_step(tr("원본 파일 {0}개 업로드 ({1})", sum(not e.remote for e in entries), opt.folder))
    stored = upload_all(get_store(cfg, opt.storage), entries, opt.folder, opt.on_conflict)
    out, stop = [], False
    for i, p in enumerate(plans):
        if stop:
            r = Result(p.table, "미실행", tr("앞 테이블이 실패해 중단했습니다."))
        else:
            try:
                r = _run_one(cfg, p, opt, stored, lambda m, t=p.table: on_step(f"{t}: {m}"))
            except ERRORS as e:
                r = Result(p.table, "실패", str(e), error=e)
                stop = opt.stop_on_error
        out.append(r)
        on_result(i, r)
    return out
