"""적재 파이프라인. 웹 프레임워크와 무관하며, 진행 상황은 on_step 콜백으로 알린다."""
from __future__ import annotations

import datetime as dt
import os
import posixpath
import tempfile
import uuid
from dataclasses import dataclass, field

import files
from config import Settings
from ddl import TableSpec, build_ddl, check_ident, quote_str
from hdfs import HdfsError, check_folder, check_location, get_store, safe_filename, staging_root
from i18n import tr
from impala_client import Impala, ImpalaError


class LoadError(RuntimeError):
    def __init__(self, msg: str, samples: list | None = None):
        super().__init__(msg)
        self.samples = samples or []
        self.warnings: list = []


@dataclass
class LoadRequest:
    source: files.Source
    file_name: str
    hdfs_dir: str
    spec: TableSpec                     # existing 모드에서는 db/table 만 사용
    mapping: dict                       # {테이블 컬럼명: 원본 컬럼 위치 | None}
    mode: str = "create"                # create | append | overwrite
    on_conflict: str = "rename"         # rename | overwrite | fail
    bad_values: str = "fail"            # fail | null
    null_tokens: list = field(default_factory=list)
    timezone: str = ""
    storage: str = "hdfs"               # hdfs | ozone
    extra: list = field(default_factory=list)      # 같은 테이블에 함께 넣을 [(Source, 파일명, mapping)]
    stored: list = field(default_factory=list)     # 원본이 이미 저장소에 있으면 그 경로들 (업로드 생략)


@dataclass
class LoadReport:
    table: str = ""
    hdfs_path: str = ""
    file_rows: int = 0
    table_rows: int = 0
    format_version: str = ""
    nulled: dict = field(default_factory=dict)
    samples: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    sql: list = field(default_factory=list)


def check_db(cfg: Settings, db: str) -> str:
    db = check_ident(db, tr("데이터베이스"))
    if cfg.allowed_dbs and db not in cfg.allowed_dbs:
        raise LoadError(tr("허용되지 않은 데이터베이스입니다: {0} (허용: {1})", db, ', '.join(cfg.allowed_dbs)))
    return db


def match_columns(table_columns: list, headers: list, normalized: list) -> dict:
    """테이블 컬럼 ↔ 파일 컬럼 자동 연결: 이름 → COMMENT → (아무것도 못 찾고 개수가 같으면) 순서."""
    raw = [str(h).strip().lower() for h in headers]
    out = {}
    for c in table_columns:
        idx = None
        for pool, key in ((raw, c.name), (normalized, c.name), (raw, c.comment.strip().lower())):
            if key and key in pool:
                idx = pool.index(key)
                break
        out[c.name] = idx
    if all(v is None for v in out.values()) and len(table_columns) == len(headers):
        out = {c.name: i for i, c in enumerate(table_columns)}
    return out


def _target_path(hdfs, folder: str, name: str, on_conflict: str) -> tuple:
    path = posixpath.join(folder, name)
    if on_conflict == "overwrite" or not hdfs.exists(path):
        return path, on_conflict == "overwrite"
    if on_conflict == "fail":
        raise LoadError(tr("같은 이름의 파일이 이미 있습니다: {0}", path))
    stem, ext = posixpath.splitext(name)
    return posixpath.join(folder, f"{stem}_{dt.datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:4]}{ext}"), False


def load(cfg: Settings, req: LoadRequest, on_step=lambda msg: None) -> LoadReport:
    db, table = check_db(cfg, req.spec.db), check_ident(req.spec.table, tr("테이블"))
    folder = check_folder(cfg, req.storage, req.hdfs_dir)
    if req.spec.location:
        req.spec.location = check_location(cfg, req.spec.location)
    ddl = build_ddl(req.spec) if req.mode == "create" else ""
    stg_db = check_ident(cfg.staging_db, tr("스테이징 DB")) if cfg.staging_db else db
    run_id = f"{dt.datetime.now():%Y%m%d%H%M%S}_{uuid.uuid4().hex[:8]}"
    stg_table = f"stg_{run_id}"
    stg_dir = posixpath.join(staging_root(cfg, req.storage, folder), run_id)
    rep = LoadReport(table=f"{db}.{table}")
    stg_dir_made = stg_table_made = False
    created = False

    def run(imp, sql):
        rep.sql.append(sql)
        imp.execute(sql)

    with Impala(cfg) as imp:
        # 1. 대상 테이블 상태 확인
        on_step(tr("대상 테이블 확인"))
        exists = imp.exists(db, table)
        if req.mode == "create":
            if exists:
                raise LoadError(tr("{0}.{1} 이(가) 이미 있습니다. '기존 테이블에 적재' 를 선택하거나 이름을 바꾸세요.", db, table))
            columns, before = req.spec.columns, 0
        else:
            if not exists:
                raise LoadError(tr("{0}.{1} 테이블이 없습니다.", db, table))
            info = imp.describe(db, table)
            if not info.is_iceberg:
                raise LoadError(tr("{0}.{1} 은(는) Iceberg 테이블이 아닙니다.", db, table))
            if info.format_version == "1":
                raise LoadError(tr("{0}.{1} 은(는) Iceberg v1 입니다. 먼저 v2 로 올려 주세요 (되돌릴 수 없음):\nALTER TABLE `{2}`.`{3}` SET TBLPROPERTIES('format-version'='2')", db, table, db, table))
            if not info.format_version:
                rep.warnings.append(tr("기존 테이블의 format-version 을 확인하지 못했습니다."))
            rep.format_version = info.format_version
            columns, before = info.columns, imp.count(db, table)
        parts = [(req.source, req.file_name, req.mapping), *req.extra]
        many = len(parts) > 1
        for _, name, mapping in parts:
            if all(mapping.get(c.name) is None for c in columns):
                raise LoadError((f"{name}: " if many else "") + tr("파일 컬럼과 연결된 테이블 컬럼이 없습니다."))

        with tempfile.TemporaryDirectory(prefix="iceberg_loader_") as tmp:
            # 2. 로컬에서 타입 변환·검증 — 실패하면 HDFS/Impala 는 아직 아무것도 바뀌지 않은 상태
            on_step(tr("타입 변환 및 검증"))
            res, parquets = files.ConvertResult(0, {}, []), []
            for n, (source, name, mapping) in enumerate(parts):
                p = os.path.join(tmp, f"data_{n:05d}.parquet")
                try:
                    r = files.convert(source, [(c.name, c.type, mapping.get(c.name)) for c in columns], p,
                                      req.null_tokens, req.timezone)
                except files.FileError as e:
                    raise LoadError(f"{name}: {e}") from e
                res.rows += r.rows
                for k, v in r.error_counts.items():
                    res.error_counts[k] = res.error_counts.get(k, 0) + v
                room = files.MAX_SAMPLES - len(res.samples)
                res.samples += [{"파일": name, **s} if many else s for s in r.samples[:room]]
                if r.rows:
                    parquets.append(p)
            if res.rows == 0:
                raise LoadError(tr("적재할 데이터 행이 없습니다."))
            if res.error_counts and req.bad_values == "fail":
                detail = ", ".join(tr("{0} {1:,}건", k, v) for k, v in res.error_counts.items())
                raise LoadError(tr("대상 타입으로 바꿀 수 없는 값이 있어 중단했습니다: {0}", detail), res.samples)
            rep.file_rows, rep.nulled, rep.samples = res.rows, res.error_counts, res.samples

            hdfs = get_store(cfg, req.storage)
            try:
                # 3. 원본 파일 업로드
                if req.stored:
                    rep.hdfs_path = ", ".join(hdfs.uri(p) for p in req.stored)
                else:
                    on_step(tr("원본 파일을 {0} 에 업로드 ({1})", 'Ozone' if req.storage == 'ozone' else 'HDFS', folder))
                    hdfs.prepare(folder)
                    paths = []
                    for source, name, _ in parts:
                        path, overwrite = _target_path(hdfs, folder, safe_filename(name), req.on_conflict)
                        hdfs.mkdirs(folder)
                        hdfs.put(source.path, path, overwrite)
                        paths.append(hdfs.uri(path))
                        rep.hdfs_path = ", ".join(paths)

                # 4. 스테이징 Parquet 업로드 + 임시 외부 테이블
                on_step(tr("스테이징 데이터 준비"))
                stg_dir_made = True
                hdfs.mkdirs(stg_dir)
                hdfs.put_many(parquets, stg_dir)
                cols = ", ".join(f"`{c.name}` {c.type}" for c in columns)
                stg_table_made = True
                run(imp, f"CREATE EXTERNAL TABLE `{stg_db}`.`{stg_table}` ({cols}) "
                         f"STORED AS PARQUET LOCATION {quote_str(hdfs.uri(stg_dir))}")
                seen = imp.count(stg_db, stg_table)
                if seen != res.rows:
                    raise LoadError(tr("Impala 가 스테이징 데이터를 {0:,}행만 읽었습니다 (파일 {1:,}행). {2} 에 대한 impala 사용자의 읽기 권한을 확인하세요.", seen, res.rows, stg_dir))

                # 5. Iceberg v2 테이블 생성
                if req.mode == "create":
                    on_step(tr("Iceberg v2 테이블 생성 ({0}.{1})", db, table))
                    run(imp, ddl)
                    created = True
                    info = imp.describe(db, table)
                    rep.format_version = info.format_version
                    if info.format_version not in ("2", ""):
                        raise LoadError(tr("생성된 테이블의 format-version 이 {0} 입니다.", info.format_version))
                    if not info.format_version:
                        rep.warnings.append(tr("생성된 테이블의 format-version 을 조회하지 못했습니다."))

                # 6. 적재. 컬럼 순서는 실제 테이블(DESCRIBE) 기준
                on_step(tr("데이터 적재"))
                verb = "INSERT OVERWRITE" if req.mode == "overwrite" else "INSERT INTO"
                select = ", ".join(f"`{c.name}`" for c in info.columns)
                run(imp, f"{verb} `{db}`.`{table}` SELECT {select} FROM `{stg_db}`.`{stg_table}`")

                # 7. 건수 검증
                on_step(tr("건수 검증"))
                rep.table_rows = imp.count(db, table)
                if req.mode == "overwrite":
                    if rep.table_rows > res.rows:
                        rep.warnings.append(tr("파티션 테이블이라 이번 데이터에 포함된 파티션만 교체되고 나머지는 남아 있습니다."))
                    elif rep.table_rows < res.rows:
                        rep.warnings.append(tr("테이블이 {0:,}행으로 파일({1:,}행)보다 적습니다.", rep.table_rows, res.rows))
                elif rep.table_rows - before != res.rows:
                    rep.warnings.append(tr("증가한 행 수({0:,})가 파일({1:,})과 다릅니다. 같은 시각에 다른 작업이 이 테이블을 바꿨는지 확인하세요.", rep.table_rows - before, res.rows))
            except (HdfsError, ImpalaError, LoadError) as e:
                left = []
                if rep.hdfs_path:
                    left.append(tr("원본 파일은 {0} 에 남아 있습니다.", rep.hdfs_path))
                if created:
                    left.append(tr("{0}.{1} 테이블은 생성되었습니다. '기존 테이블에 적재' 로 다시 시도할 수 있습니다.", db, table))
                err = LoadError("\n\n".join([str(e), *left]))
                err.warnings = rep.warnings      # 아래 정리 단계에서 추가되는 경고까지 함께 전달
                raise err from e
            finally:
                # 스테이징은 성공/실패와 관계없이 정리. 이번 실행이 만든 run_id 경로만 지운다
                if stg_table_made:
                    try:
                        run(imp, f"DROP TABLE IF EXISTS `{stg_db}`.`{stg_table}`")
                    except ImpalaError as e:
                        rep.warnings.append(tr("스테이징 테이블 {0}.{1} 을 지우지 못했습니다: {2}", stg_db, stg_table, e))
                if stg_dir_made:
                    try:
                        hdfs.delete_dir(stg_dir)
                    except HdfsError as e:
                        rep.warnings.append(tr("스테이징 폴더 {0} 를 지우지 못했습니다: {1}", stg_dir, e))
    return rep
