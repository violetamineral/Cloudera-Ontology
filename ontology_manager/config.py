"""환경변수 → 설정 객체."""
from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field


def _bool(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _list(name: str) -> list[str]:
    return [x.strip() for x in os.environ.get(name, "").split(",") if x.strip()]


def detect_ozone_service() -> str:
    """ozone-site.xml 의 ozone.om.service.ids 첫 번째 값."""
    for d in (os.environ.get("OZONE_CONF_DIR"), os.environ.get("HADOOP_CONF_DIR"), "/etc/hadoop/conf"):
        try:
            root = ET.parse(os.path.join(d, "ozone-site.xml")).getroot() if d else None
        except (OSError, ET.ParseError):
            continue
        for p in root.iter("property") if root is not None else ():
            if (p.findtext("name") or "").strip() == "ozone.om.service.ids":
                return (p.findtext("value") or "").split(",")[0].strip()
    return ""


@dataclass
class Settings:
    # Impala
    impala_connection: str = ""      # CAI Data Connection 이름 (있으면 아래 값보다 우선)
    impala_host: str = ""
    impala_port: int = 21050
    impala_auth: str = "GSSAPI"      # GSSAPI | LDAP | PLAIN | NOSASL
    impala_user: str = ""
    impala_password: str = field(default="", repr=False)
    impala_ssl: bool = False
    impala_ca_cert: str = ""
    impala_http: bool = False
    impala_http_path: str = "cliservice"
    impala_krb_service: str = "impala"
    impala_options: dict = field(default_factory=dict)
    default_db: str = "default"
    staging_db: str = ""             # 비우면 대상 테이블과 같은 DB
    # HDFS
    hdfs_backend: str = "auto"       # auto | cli | webhdfs
    webhdfs_url: str = ""
    webhdfs_auth: str = "simple"     # simple | basic | kerberos
    webhdfs_ca_cert: str = ""
    hdfs_user: str = ""
    hdfs_password: str = field(default="", repr=False)
    hdfs_default_dir: str = "/tmp/iceberg_loader/files"
    hdfs_staging_dir: str = "/tmp/iceberg_loader/staging"
    # Ozone (ofs://서비스ID/볼륨/버킷/...)
    ozone_service: str = ""          # 비우면 ozone-site.xml 에서 찾는다
    ozone_default_dir: str = ""
    ozone_staging_dir: str = ""      # 비우면 업로드 폴더와 같은 버킷의 iceberg_loader_staging
    # 가드레일 (환경변수로만 바꿀 수 있다)
    allowed_ozone: list = field(default_factory=list)
    allowed_hdfs: list = field(default_factory=list)
    allowed_dbs: list = field(default_factory=list)

    @classmethod
    def from_env(cls) -> "Settings":
        e = os.environ.get
        user = e("IMPALA_USER") or e("WORKLOAD_USER", "")
        password = e("IMPALA_PASSWORD") or e("WORKLOAD_PASSWORD", "")
        opts = dict(kv.split("=", 1) for kv in _list("IMPALA_QUERY_OPTIONS") if "=" in kv)
        return cls(
            impala_connection=e("IMPALA_CONNECTION_NAME", ""),
            impala_host=e("IMPALA_HOST", ""),
            impala_port=int(e("IMPALA_PORT") or 21050),
            impala_auth=(e("IMPALA_AUTH") or "GSSAPI").upper(),
            impala_user=user,
            impala_password=password,
            impala_ssl=_bool("IMPALA_USE_SSL"),
            impala_ca_cert=e("IMPALA_CA_CERT", ""),
            impala_http=_bool("IMPALA_USE_HTTP"),
            impala_http_path=e("IMPALA_HTTP_PATH") or "cliservice",
            impala_krb_service=e("IMPALA_KRB_SERVICE") or "impala",
            impala_options=opts,
            default_db=e("IMPALA_DATABASE") or "default",
            staging_db=e("IMPALA_STAGING_DB", ""),
            hdfs_backend=(e("HDFS_BACKEND") or "auto").lower(),
            webhdfs_url=e("WEBHDFS_URL", "").rstrip("/"),
            webhdfs_auth=(e("WEBHDFS_AUTH") or "simple").lower(),
            webhdfs_ca_cert=e("WEBHDFS_CA_CERT", ""),
            hdfs_user=e("HDFS_USER") or e("HADOOP_USER_NAME") or user,
            hdfs_password=e("HDFS_PASSWORD") or password,
            hdfs_default_dir=e("HDFS_DEFAULT_DIR") or cls.hdfs_default_dir,
            hdfs_staging_dir=e("HDFS_STAGING_DIR") or cls.hdfs_staging_dir,
            ozone_service=e("OZONE_SERVICE_ID") or detect_ozone_service(),
            ozone_default_dir=e("OZONE_DEFAULT_DIR", ""),
            ozone_staging_dir=e("OZONE_STAGING_DIR", ""),
            allowed_ozone=_list("ALLOWED_OZONE_PATHS"),
            allowed_hdfs=_list("ALLOWED_HDFS_PATHS"),
            allowed_dbs=[d.lower() for d in _list("ALLOWED_DATABASES")],
        )
