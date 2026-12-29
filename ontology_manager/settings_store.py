"""화면(관리)에서 바꾼 연결 정보. 환경변수 위에 덮어쓰며 비밀번호는 저장하지 않는다."""
from __future__ import annotations

import json
import os
import tempfile
from dataclasses import replace

from config import Settings
from i18n import tr

PATH = os.environ.get("OM_SETTINGS") or os.path.join(
    os.path.expanduser("~"), ".ontology_manager", "settings.json")
HDFS_KEYS = {"backend": "hdfs_backend", "webhdfs_url": "webhdfs_url", "webhdfs_auth": "webhdfs_auth",
             "webhdfs_ca_cert": "webhdfs_ca_cert", "user": "hdfs_user",
             "default_dir": "hdfs_default_dir", "staging_dir": "hdfs_staging_dir"}
OZONE_KEYS = {"service": "ozone_service", "default_dir": "ozone_default_dir", "staging_dir": "ozone_staging_dir"}
DIRECT_KEYS = {"host": "impala_host", "port": "impala_port", "auth": "impala_auth", "user": "impala_user",
               "ssl": "impala_ssl", "http": "impala_http", "http_path": "impala_http_path",
               "krb_service": "impala_krb_service", "ca_cert": "impala_ca_cert"}


# Atlas / Ranger / Knox. 이름과 기본값은 data-assistant 와 같다
GOV_KEYS = {"atlas_url": ("ATLAS_URL", ""), "ranger_url": ("RANGER_URL", ""),
            "auth": ("ATLAS_RANGER_AUTH", "kerberos"), "tag_service": ("RANGER_TAG_SERVICE", "cm_tag"),
            "hive_service": ("RANGER_HIVE_SERVICE", "cm_hive"), "relation_tag": ("ATLAS_RELATION_TAG", "JOIN_KEY"), "glossary": ("ATLAS_GLOSSARY", "업무 용어집"),
            "knox_url": ("KNOX_GATEWAY_URL", ""), "sso_path": ("KNOX_SSO_PATH", "knoxsso/api/v1/websso"),
            "token_path": ("KNOX_TOKEN_PATH", "homepage/knoxtoken/api/v1/token"), "ca_bundle": ("CA_BUNDLE", "")}


# 문서 검색(OpenSearch 와 임베딩). 등급 → 볼 수 있는 역할은 doc_classes 에 따로 둔다
DOCS_KEYS = {"url": ("OPENSEARCH_URL", ""), "auth": ("OPENSEARCH_AUTH", "kerberos"), "user": ("OPENSEARCH_USER", ""), "ca": ("OPENSEARCH_CA_PEM", ""),
             "embed_url": ("EMBED_BASE_URL", ""), "embed_model": ("EMBED_MODEL", ""), "embed_input": ("EMBED_INPUT", "none"),
             # 아래 두 모델은 선택. 주소를 비우면 텍스트 임베딩과 같은 서버를 쓴다
             "image_url": ("IMAGE_EMBED_BASE_URL", ""), "image_model": ("IMAGE_EMBED_MODEL", ""),
             "rerank_url": ("RERANK_BASE_URL", ""), "rerank_model": ("RERANK_MODEL", ""), "rerank_top": ("RERANK_TOP", "30")}


class SettingsError(ValueError):
    pass


def initial(env: Settings) -> dict:
    """저장된 설정이 없을 때: 환경변수 구성을 그대로 연결 하나로 보여준다."""
    impala = []
    if env.impala_connection:
        impala.append({"name": env.impala_connection, "kind": "cml"})
    elif env.impala_host:
        impala.append({"name": env.impala_host, "kind": "direct",
                       **{k: getattr(env, a) for k, a in DIRECT_KEYS.items()}})
    return {"impala": impala, "default_impala": impala[0]["name"] if impala else "",
            "default_db": env.default_db, "staging_db": env.staging_db,
            "hdfs": {k: getattr(env, a) for k, a in HDFS_KEYS.items()},
            "ozone": {k: getattr(env, a) for k, a in OZONE_KEYS.items()},
            "gov": {k: os.environ.get(e) or d for k, (e, d) in GOV_KEYS.items()},
            "llm": {"base_url": os.environ.get("LLM_BASE_URL", ""), "model": os.environ.get("LLM_MODEL", ""),
                    "auth": os.environ.get("LLM_AUTH") or "token", "cdp_url": os.environ.get("CDP_ENDPOINT_URL", "")},
            "docs": {k: os.environ.get(e) or d for k, (e, d) in DOCS_KEYS.items()},
            "doc_classes": {"공개": [], "사내": [], "기밀": []},
            # 문서 원본을 둘 기본 위치와, 그 폴더의 Ranger 정책을 넣을 서비스
            "doc_raw": {"storage": "", "folder": "", "only": True, "hdfs_service": os.environ.get("RANGER_HDFS_SERVICE") or "cm_hdfs", "ozone_service": os.environ.get("RANGER_OZONE_SERVICE") or "cm_ozone"}}


def load(env: Settings, path: str = "") -> dict:
    data = initial(env)
    try:
        with open(path or PATH, encoding="utf-8") as f:
            saved = json.load(f)
    except FileNotFoundError:
        return data
    except (OSError, ValueError) as e:
        raise SettingsError(tr("설정 파일을 읽을 수 없습니다: {0} ({1})", path or PATH, e)) from e
    for k, v in saved.items():
        if k == "doc_classes" and isinstance(v, dict):
            data[k] = v             # 지운 등급이 기본값으로 되살아나지 않게 통째로 바꾼다
        elif isinstance(data.get(k), dict) and isinstance(v, dict):
            data[k].update(v)
        elif k in data:
            data[k] = v
    return data


def save(data: dict, path: str = "") -> None:
    path = path or PATH
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder)          # mkstemp 는 0600 으로 만든다
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


def effective(env: Settings, data: dict, impala_name: str = "", secrets: dict | None = None) -> Settings:
    """화면 설정 + 환경변수 → 실제로 쓸 Settings.

    환경변수로 받은 비밀번호는 환경변수에 적힌 서버로만 보낸다. 화면에서 서버 주소를 바꾸면
    비밀번호를 다시 입력해야 한다 (앱 사용자가 배포자의 비밀번호를 다른 서버로 보내지 못하게)."""
    secrets = secrets or {}
    kw = {a: data["hdfs"][k] for k, a in HDFS_KEYS.items() if k in data["hdfs"]}
    kw.update({a: data["ozone"][k] for k, a in OZONE_KEYS.items() if k in data["ozone"]})
    kw["webhdfs_url"] = kw.get("webhdfs_url", "").rstrip("/")
    kw["hdfs_password"] = secrets.get("hdfs") or (env.hdfs_password if kw["webhdfs_url"] == env.webhdfs_url else "")
    kw.update(default_db=data["default_db"] or "default", staging_db=data["staging_db"])
    name = impala_name or data["default_impala"]
    prof = next((p for p in data["impala"] if p["name"] == name), None)
    if prof is None:
        kw.update(impala_connection="", impala_host="")
    elif prof["kind"] == "cml":
        kw.update(impala_connection=prof["name"], impala_host="")
    else:
        kw.update({a: prof[k] for k, a in DIRECT_KEYS.items() if k in prof}, impala_connection="")
        same = (kw.get("impala_host"), int(kw.get("impala_port", 0))) == (env.impala_host, env.impala_port)
        kw["impala_password"] = secrets.get(f"impala:{name}") or (env.impala_password if same else "")
    return replace(env, **kw)
