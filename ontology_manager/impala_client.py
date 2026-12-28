"""Impala 접속과 메타데이터 조회. 식별자는 모두 ddl.check_ident 를 거친 값만 받는다."""
from __future__ import annotations

import inspect
from dataclasses import dataclass, field

from config import Settings
from ddl import Column, DdlError, map_type
from i18n import tr


class ImpalaError(RuntimeError):
    pass


@dataclass
class TableInfo:
    is_iceberg: bool
    format_version: str            # 확인하지 못하면 ""
    columns: list = field(default_factory=list)


def connect(cfg: Settings):
    if cfg.impala_connection:
        try:
            import cml.data_v1 as cmldata
        except ImportError as e:
            raise ImpalaError(tr("cml 라이브러리가 없습니다. CAI Runtime 안에서 실행하거나 IMPALA_HOST 를 쓰세요.")) from e
        kw = {}
        if cfg.impala_password:
            kw = {"USERNAME": cfg.impala_user, "PASSWORD": cfg.impala_password}
        return cmldata.get_connection(cfg.impala_connection, kw) if kw \
            else cmldata.get_connection(cfg.impala_connection)
    if not cfg.impala_host:
        raise ImpalaError(tr("IMPALA_CONNECTION_NAME 또는 IMPALA_HOST 를 설정하세요."))
    from impala.dbapi import connect as impyla_connect
    kw = dict(host=cfg.impala_host, port=cfg.impala_port, auth_mechanism=cfg.impala_auth,
              use_ssl=cfg.impala_ssl, kerberos_service_name=cfg.impala_krb_service)
    if cfg.impala_auth != "GSSAPI" and cfg.impala_user:
        kw.update(user=cfg.impala_user, password=cfg.impala_password)
    if cfg.impala_ca_cert:
        kw["ca_cert"] = cfg.impala_ca_cert
        if "verify_cert" in inspect.signature(impyla_connect).parameters:
            kw["verify_cert"] = True
    if cfg.impala_http:
        kw.update(use_http_transport=True, http_path=cfg.impala_http_path)
    return impyla_connect(**kw)


class Impala:
    def __init__(self, cfg: Settings):
        self.cfg = cfg

    def __enter__(self):
        try:
            self.conn = connect(self.cfg)
            # cml.data 연결은 get_cursor(), impyla 연결은 cursor()
            self.cur = self.conn.get_cursor() if hasattr(self.conn, "get_cursor") else self.conn.cursor()
        except ImpalaError:
            raise
        except Exception as e:  # thrift/sasl/kerberos 등 예외 종류가 제각각이다
            raise ImpalaError(tr("Impala 접속 실패: {0}", e)) from e
        return self

    def __exit__(self, *_):
        for close in (self.cur.close, self.conn.close):
            try:
                close()
            except Exception:
                pass

    def execute(self, sql: str) -> None:
        try:
            if self.cfg.impala_options:
                self.cur.execute(sql, configuration=self.cfg.impala_options)
            else:
                self.cur.execute(sql)
        except Exception as e:
            raise ImpalaError(str(e).strip()) from e

    def query(self, sql: str) -> list:
        self.execute(sql)
        try:
            return self.cur.fetchall()
        except Exception as e:
            raise ImpalaError(str(e).strip()) from e

    def databases(self) -> list:
        return sorted(r[0] for r in self.query("SHOW DATABASES"))

    def tables(self, db: str) -> list:
        return sorted(r[0] for r in self.query(f"SHOW TABLES IN `{db}`"))

    def exists(self, db: str, table: str) -> bool:
        return any(r[0].lower() == table for r in self.query(f"SHOW TABLES IN `{db}` LIKE '{table}'"))

    def count(self, db: str, table: str) -> int:
        return int(self.query(f"SELECT COUNT(*) FROM `{db}`.`{table}`")[0][0])

    def describe(self, db: str, table: str) -> TableInfo:
        cols = []
        for r in self.query(f"DESCRIBE `{db}`.`{table}`"):
            try:
                cols.append(Column(r[0], map_type(r[1])[0], (r[2] or "") if len(r) > 2 else ""))
            except DdlError as e:
                raise ImpalaError(tr("컬럼 '{0}': {1}", r[0], e)) from e
        iceberg, version = False, ""
        for r in self.query(f"DESCRIBE FORMATTED `{db}`.`{table}`"):
            cells = [str(c).strip() for c in r if c is not None and str(c).strip()]
            for k, v in zip(cells, cells[1:]):
                k = k.rstrip(":").lower()
                if k == "format-version":
                    version = v
                elif (k == "table_type" and v.upper() == "ICEBERG") or \
                        (k == "storage_handler" and "iceberg" in v.lower()):
                    iceberg = True
        return TableInfo(iceberg, version, cols)
